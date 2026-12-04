"""Local research harness for retrieval comparisons; never wired to the question API.

Only caller-supplied, rights-cleared chunks may be used outside synthetic tests. Dense
vectors come from a caller-supplied local encoder; this module never downloads a model.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from knowledge.chunking import chunk
from knowledge.models import ParsedDocument
from knowledge.normalize import normalize

_WORDS = re.compile(r"\w+", re.UNICODE)


def _terms(value: str) -> tuple[str, ...]:
    # Search-only canonicalisation. The cited source text remains untouched.
    return tuple(_WORDS.findall(unicodedata.normalize("NFC", value).casefold()))


@dataclass(frozen=True)
class LocalChunk:
    chunk_id: str
    source_id: str
    document_id: str
    document_version: str
    content: str
    content_sha256: str
    crop: str
    region: str
    visibility: str = "public"
    organization_id: str | None = None
    approved: bool = False
    rights_cleared: bool = False
    effective_from: date | None = None
    effective_to: date | None = None
    claim_key: str | None = None
    claim_value: str | None = None


def prepare(parsed: ParsedDocument, *, source_id: str, document_id: str,
            document_version: str, crop: str, region: str) -> tuple[LocalChunk, ...]:
    """Reuse the production normalizer and section-aware chunker, with no DB write."""
    parts = chunk(normalize(parsed), source_id=source_id, document_id=document_id,
                  document_version=document_version)
    return tuple(LocalChunk(p.chunk_id, source_id, document_id, document_version,
                            p.content, p.content_sha256, crop, region) for p in parts)


@dataclass(frozen=True)
class Filter:
    crop: str
    region: str
    organization_id: str | None = None
    today: date | None = None


def eligible(part: LocalChunk, scope: Filter) -> bool:
    if not part.approved or not part.rights_cleared or part.crop != scope.crop:
        return False
    if part.region not in (scope.region, "all"):
        return False
    if part.visibility == "tenant":
        if not scope.organization_id or part.organization_id != scope.organization_id:
            return False
    elif part.visibility != "public":
        return False
    if scope.today is None:
        return False  # caller must supply the effective-date context
    return not ((part.effective_from and scope.today < part.effective_from) or
                (part.effective_to and scope.today > part.effective_to))


def bm25(query: str, parts: Sequence[LocalChunk]) -> dict[str, float]:
    """Okapi BM25, k1=1.2, b=0.75. Deterministic local baseline only."""
    terms = _terms(query)
    if not terms or not parts:
        return {}
    docs = [Counter(_terms(p.content)) for p in parts]
    lengths = [sum(d.values()) for d in docs]
    avg = sum(lengths) / len(lengths) or 1
    df = Counter(t for d in docs for t in d)
    scores = {}
    for p, counts, length in zip(parts, docs, lengths):
        value = 0.0
        for term in set(terms):
            freq = counts[term]
            if freq:
                idf = math.log(1 + (len(parts) - df[term] + .5) / (df[term] + .5))
                value += idf * freq * 2.2 / (freq + 1.2 * (.25 + .75 * length / avg))
        if value > 0:
            scores[p.chunk_id] = value
    return scores


Encoder = Callable[[str], Sequence[float]]


def dense(query: str, parts: Sequence[LocalChunk], encoder: Encoder) -> dict[str, float]:
    """Cosine similarity via a caller-owned local encoder; invalid vectors fail closed."""
    q = tuple(float(x) for x in encoder(query))
    if not q or not all(math.isfinite(x) for x in q):
        raise ValueError("invalid query embedding")
    qnorm = math.sqrt(sum(x*x for x in q))
    if not qnorm:
        raise ValueError("zero query embedding")
    scores = {}
    for part in parts:
        v = tuple(float(x) for x in encoder(part.content))
        if len(v) != len(q) or not all(math.isfinite(x) for x in v):
            raise ValueError("invalid document embedding")
        norm = math.sqrt(sum(x*x for x in v))
        if norm:
            similarity = sum(a*b for a, b in zip(q, v)) / (qnorm * norm)
            if similarity > 0:
                scores[part.chunk_id] = similarity
    return scores


def _order(scores: Mapping[str, float]) -> list[str]:
    return sorted(scores, key=lambda key: (-scores[key], key))


def hybrid(lexical: Mapping[str, float], semantic: Mapping[str, float], k: int = 60) -> dict[str, float]:
    """Reciprocal rank fusion; only retrieved IDs receive a score."""
    if k <= 0:
        raise ValueError("k must be positive")
    fused: dict[str, float] = {}
    for scores in (lexical, semantic):
        for rank, key in enumerate(_order(scores), 1):
            fused[key] = fused.get(key, 0.0) + 1 / (k + rank)
    return fused


def rerank(query: str, parts: Sequence[LocalChunk], fused: Mapping[str, float]) -> list[LocalChunk]:
    """Deterministic overlap reranker for local comparison; not a learned model."""
    terms = set(_terms(query))
    return sorted((p for p in parts if p.chunk_id in fused),
                  key=lambda p: (-(fused[p.chunk_id] + .01 * len(terms & set(_terms(p.content)))), p.chunk_id))


def search(query: str, parts: Sequence[LocalChunk], scope: Filter, *,
           encoder: Encoder | None = None, limit: int = 10) -> tuple[LocalChunk, ...]:
    if limit < 1:
        raise ValueError("limit must be positive")
    allowed = [p for p in parts if eligible(p, scope)]
    lexical = bm25(query, allowed)
    semantic = dense(query, allowed, encoder) if encoder else {}
    return tuple(rerank(query, allowed, hybrid(lexical, semantic))[:limit])


def verify_citations(refs: Sequence[tuple[str, str, str]], evidence: Sequence[LocalChunk]) -> bool:
    """Exact source/chunk/version membership; caller must still verify claim support."""
    served = {(p.source_id, p.chunk_id, p.document_version) for p in evidence}
    return len(set(refs)) == len(refs) and all(ref in served for ref in refs)


def conflict_candidates(evidence: Sequence[LocalChunk]) -> tuple[tuple[str, str], ...]:
    """Flag declared conflicting claim values for review, never resolve scientifically."""
    found = []
    for i, left in enumerate(evidence):
        for right in evidence[i+1:]:
            if (left.source_id != right.source_id and left.claim_key and
                    left.claim_key == right.claim_key and left.claim_value is not None and
                    right.claim_value is not None and left.claim_value != right.claim_value):
                found.append((left.chunk_id, right.chunk_id))
    return tuple(found)


def abstain(evidence: Sequence[LocalChunk], *, min_sources: int = 1) -> bool:
    """No evidence or unresolved declared conflict => abstain. No automatic answer generation."""
    return len({p.source_id for p in evidence}) < min_sources or bool(conflict_candidates(evidence))
