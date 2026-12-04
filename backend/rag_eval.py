"""Retrieval evaluation for RAG V1 (docs/rag/RAG_V1_RETRIEVAL_EVAL_PLAN.md) — pure metrics.

Labels name document SECTIONS (and optionally chunk ids), never numbers. A query hits at rank r
when the r-th retrieved chunk matches an `expected` (or `acceptable`) label. Negative queries
have `negative: true` and an empty `expected`; any returned chunk is a false positive.

Ranked-list metrics over POSITIVE queries (negatives are judged by `negative_fpr` only), each the
mean of the per-query value (docs/rag/RAG_V15_SCIENTIFIC_EVAL.md):
* relevant chunk = it matches an `expected` or an `acceptable` label;
* precision@k = relevant chunks in the top k / k (a short list is not rewarded);
* recall@k = expected labels matched by at least one chunk in the top k / expected labels;
* f1@k = per-query harmonic mean of precision@k and recall@k (0 when both are 0);
* ndcg@k = DCG / ideal DCG with graded gains (expected 2, acceptable 1), each label credited ONCE at
  its first matching rank, so several chunks of one section do not inflate it, and each retrieved rank
  credits at most ONE label (the assignment with the highest DCG), so a section label and its subsection
  label matching the same chunk cannot push nDCG above 1;
* hit@k and mrr@10 as before (first relevant rank).
The same chunk returned twice (same source, document, version, section, chunk_id) counts once (later repeats are listed in `duplicate_ranks`, never relevant); a label with a
`document_version` matches only chunks of that version (another version of the same document is not relevant).
The runner must retrieve at least max(METRIC_KS) chunks for the @10 values to mean anything.

This module computes; it does not retrieve. The runner (`scripts/eval_retrieval.py`) feeds it
the ranked results of the REAL retriever. HOLDOUT is only ever scored, never used to choose a
parameter: `score()` refuses to mix splits.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HIT_KS = (1, 3, 5, 8)
RECALL_KS = (1, 3, 5, 8, 10)
#: precision / f1 / ndcg cut-offs
METRIC_KS = (1, 3, 5, 10)
MRR_K = 10
EXPECTED_GAIN, ACCEPTABLE_GAIN = 2, 1
#: protocol V2 (Round 15): dev = tuning, validation = choosing between tuned configurations, holdout = one final run
SPLITS = frozenset({"dev", "validation", "holdout", "fixture"})
#: category of the abstention benchmark (aquaculture, livestock, non-agriculture, ...): never mixed with positives
OUT_OF_SCOPE = "out_of_scope"


def is_out_of_scope(category: str) -> bool:
    """Case-, space- and hyphen-insensitive: "OUT_OF_SCOPE", " out_of_scope ", "out-of-scope", "out  of scope"."""
    import re
    return re.sub(r"[\s_-]+", "_", category.strip().lower()) == OUT_OF_SCOPE


def check_scope_separation(queries: Sequence[EvalQuery], where: str) -> None:
    """Protocol (Round 14): an abstention set holds ONLY out-of-scope questions, all negative; a retrieval set holds
    none. In-corpus negatives belong to the retrieval set (V1 plan), never to the abstention set, so the two
    false-positive rates are never pooled. Enforced at load AND in score(), so combining files cannot bypass it."""
    oos = [q for q in queries if is_out_of_scope(q.category)]
    if not oos:
        return
    if any(not q.negative for q in oos):
        raise EvalSetError(f"{where}: an {OUT_OF_SCOPE} question is a negative (abstention) query")
    if len(oos) != len(queries):
        raise EvalSetError(f"{where}: {OUT_OF_SCOPE} questions form a separate abstention set; this set also holds "
                           f"{len(queries) - len(oos)} other question(s) (positive or in-corpus negative)")


class EvalSetError(ValueError):
    pass


@dataclass(frozen=True)
class Label:
    source_id: str
    document_id: str
    section_path: str | None = None
    chunk_ids: tuple[str, ...] = ()
    #: when set, only chunks of THIS document version match (a superseded / newer version is not relevant)
    document_version: str | None = None

    def matches(self, chunk: Mapping[str, Any]) -> bool:
        if chunk.get("source_id") != self.source_id or chunk.get("document_id") != self.document_id:
            return False
        if self.document_version is not None and chunk.get("document_version") != self.document_version:
            return False
        if self.chunk_ids:
            return chunk.get("chunk_id") in self.chunk_ids
        if self.section_path is None:
            return True
        section = chunk.get("section") or ""
        return section == self.section_path or section.startswith(self.section_path + " > ")


@dataclass(frozen=True)
class EvalQuery:
    id: str
    split: str
    group: str
    category: str
    intent: str
    question: str
    negative: bool
    expected: tuple[Label, ...]
    acceptable: tuple[Label, ...] = ()
    set_version: int = 1
    #: pooled passages an expert graded 0 (not relevant). Anything retrieved that matches neither a label nor this
    #: list was NEVER JUDGED: it counts as not relevant in the main metrics (conservative) and is reported as
    #: `unjudged@k`, with condensed precision (unjudged removed) next to it (protocol V2 section 4)
    judged_irrelevant: tuple[Label, ...] = ()


def _labels(rows: Any, where: str) -> tuple[Label, ...]:
    if not isinstance(rows, list):
        raise EvalSetError(f"{where}: must be a list")
    out = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("source_id") or not row.get("document_id"):
            raise EvalSetError(f"{where}: every label needs source_id and document_id")
        version = row.get("document_version")
        if version is not None and (not isinstance(version, str) or not version.strip()):
            raise EvalSetError(f"{where}: document_version must be a non-empty string when given")
        out.append(Label(row["source_id"], row["document_id"], row.get("section_path"), tuple(row.get("chunk_ids") or ()),
                         version))
    return tuple(out)


def _question_key(text: str) -> str:
    """Normalised key for ids, groups and question texts (Unicode form, case and whitespace ignored)."""
    import unicodedata
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def check_disjoint_splits(*query_sets: Sequence["EvalQuery"]) -> None:
    """Protocol V2: sets loaded from SEPARATE files (one per split) share no id, topic group or question, under the
    normalised keys. load_eval_set checks one file; this checks the files against each other."""
    owner: dict[tuple[str, str], str] = {}
    for queries in query_sets:
        for q in queries:
            for kind, value in (("id", q.id), ("group", q.group), ("question", q.question)):
                key = (kind, _question_key(value))
                if owner.setdefault(key, q.split) != q.split:
                    raise EvalSetError(f"{kind} {value!r} appears in splits {owner[key]!r} and {q.split!r}")


def load_eval_set(path: Path) -> list[EvalQuery]:
    queries, seen, groups, questions = [], set(), {}, {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        where = f"{path.name}:{number}"
        for key in ("id", "split", "group", "category", "intent", "question"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise EvalSetError(f"{where}: missing {key}")
        if row["split"] not in SPLITS:
            raise EvalSetError(f"{where}: unknown split {row['split']!r}")
        if _question_key(row["id"]) in seen:
            raise EvalSetError(f"{where}: duplicate id {row['id']}")
        seen.add(_question_key(row["id"]))
        # Anti-leakage (eval plan §3): a topic group lives in exactly one split (normalised: "G1" == " g1").
        if groups.setdefault(_question_key(row["group"]), row["split"]) != row["split"]:
            raise EvalSetError(f"{where}: group {row['group']!r} appears in two splits")
        # Anti-leakage (protocol V2): the same question (case / whitespace / Unicode form ignored) never appears twice,
        # under another id or group, in the same or another split
        previous = questions.setdefault(_question_key(row["question"]), row["id"])
        if previous != row["id"]:
            raise EvalSetError(f"{where}: question duplicates {previous!r}")
        negative = bool(row.get("negative", False))
        expected = _labels(row.get("expected", []), where)
        if negative and (expected or row.get("acceptable")):
            raise EvalSetError(f"{where}: a negative query has no expected or acceptable label")
        if not negative and not expected:
            raise EvalSetError(f"{where}: a positive query needs an expected label")
        queries.append(EvalQuery(row["id"], row["split"], row["group"], row["category"], row["intent"],
                                 row["question"], negative, expected, _labels(row.get("acceptable", []), where),
                                 int(row.get("set_version", 1)), _labels(row.get("judged_irrelevant", []), where)))
    if not queries:
        raise EvalSetError(f"{path.name}: empty")
    check_scope_separation(queries, path.name)
    return queries


@dataclass
class QueryOutcome:
    id: str
    category: str
    negative: bool
    returned: int
    first_rank: int | None
    expected_found: int
    expected_total: int
    latency_ms: float
    top: list[dict[str, Any]] = field(default_factory=list)
    #: ranks (1-based) of every relevant chunk, and the first rank of each expected / acceptable label
    relevant_ranks: tuple[int, ...] = ()
    expected_first_ranks: tuple[int | None, ...] = ()
    acceptable_first_ranks: tuple[int | None, ...] = ()
    #: nDCG: every rank each label (expected, then acceptable) matches, and the label's gain. `ndcg_at` gives each
    #: retrieved rank to at most ONE label, choosing the assignment with the highest DCG (not greedily), so two
    #: labels that match the same chunk cannot push nDCG above 1 and label order cannot drop a match
    label_match_ranks: tuple[tuple[int, ...], ...] = ()
    label_gains: tuple[int, ...] = ()
    #: ranks whose chunk (source, document, version, section, chunk_id) already appeared higher in the list (kept in `returned`, never relevant again)
    duplicate_ranks: tuple[int, ...] = ()
    #: distinct ranks whose chunk matches no label and no judged-irrelevant passage (never judged)
    unjudged_ranks: tuple[int, ...] = ()


def judge(query: EvalQuery, ranked: Sequence[Mapping[str, Any]], latency_ms: float) -> QueryOutcome:
    labels = query.expected + query.acceptable
    # The same chunk (same source, document, version, section and chunk_id) returned twice is relevant at most once: a repeat keeps its rank (the list is what the user saw) but
    # never counts again (precision, nDCG, MRR, hit), so duplicates cannot inflate a score.
    seen: set[tuple[Any, ...]] = set()
    duplicate_ranks: list[int] = []
    for rank, chunk in enumerate(ranked, 1):
        if chunk.get("chunk_id") is None:
            continue
        key = tuple(chunk.get(f) for f in ("source_id", "document_id", "document_version", "section", "chunk_id"))
        if key in seen:
            duplicate_ranks.append(rank)
        seen.add(key)
    dup = set(duplicate_ranks)
    distinct = [(rank, chunk) for rank, chunk in enumerate(ranked, 1) if rank not in dup]
    first = next((rank for rank, chunk in distinct if any(l.matches(chunk) for l in labels)), None)
    # legacy report field: expected labels found in the top HIT_KS[-1] (= 8) chunks; recall@k uses expected_first_ranks
    found = sum(1 for label in query.expected if any(label.matches(chunk) for chunk in ranked[:HIT_KS[-1]]))
    relevant = tuple(rank for rank, chunk in distinct if any(l.matches(chunk) for l in labels))

    def first_ranks(group: tuple[Label, ...]) -> tuple[int | None, ...]:
        return tuple(next((rank for rank, chunk in distinct if label.matches(chunk)), None) for label in group)

    graded = ([(label, EXPECTED_GAIN) for label in query.expected]
              + [(label, ACCEPTABLE_GAIN) for label in query.acceptable])
    match_ranks = tuple(tuple(r for r, chunk in distinct if label.matches(chunk)) for label, _ in graded)
    gains = tuple(gain for _, gain in graded)
    top = [{"rank": rank, "source_id": c.get("source_id"), "document_id": c.get("document_id"),
            "section": c.get("section"), "chunk_id": c.get("chunk_id"), "score": c.get("score")}
           for rank, c in enumerate(ranked[:MRR_K], 1)]
    unjudged = tuple(rank for rank, chunk in distinct if chunk.get("chunk_id") is not None
                     and not any(l.matches(chunk) for l in labels + query.judged_irrelevant))
    return QueryOutcome(query.id, query.category, query.negative, len(ranked), first, found,
                        len(query.expected), latency_ms, top, relevant, first_ranks(query.expected),
                        first_ranks(query.acceptable), match_ranks, gains, tuple(duplicate_ranks), unjudged)


def precision_at(o: QueryOutcome, k: int) -> float:
    return sum(1 for rank in o.relevant_ranks if rank <= k) / k


def unjudged_at(o: QueryOutcome, k: int) -> float:
    """Share of the top k positions holding a passage nobody judged (a short list counts its empty slots as 0)."""
    return sum(1 for rank in o.unjudged_ranks if rank <= k) / k


def condensed_precision_at(o: QueryOutcome, k: int) -> float | None:
    """Precision@k over the list with unjudged passages removed (Sakai's condensed list): judged ranks only."""
    unjudged = set(o.unjudged_ranks)
    judged = [rank for rank in range(1, o.returned + 1) if rank not in unjudged and rank not in o.duplicate_ranks]
    if not judged:
        return None
    top = judged[:k]
    return sum(1 for rank in top if rank in o.relevant_ranks) / k


def recall_at(o: QueryOutcome, k: int) -> float | None:
    if not o.expected_first_ranks:
        return None
    return sum(1 for rank in o.expected_first_ranks if rank is not None and rank <= k) / len(o.expected_first_ranks)


def f1_at(o: QueryOutcome, k: int) -> float | None:
    p, r = precision_at(o, k), recall_at(o, k)
    if r is None:
        return None
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


#: exact assignment search is over the matched ranks within k; more than this is not a realistic label set
MAX_MATCHED_RANKS = 20


def _best_dcg(o: QueryOutcome, k: int) -> float:
    """Highest DCG@k over assignments of distinct ranks to labels (each label at most one rank, each rank at
    most one label). Exact: dynamic programming over labels with the set of used ranks as the state."""
    ranks = sorted({r for rs in o.label_match_ranks for r in rs if r <= k})
    if len(ranks) > MAX_MATCHED_RANKS:
        raise EvalSetError(f"{o.id}: {len(ranks)} matched ranks within k={k}; nDCG assignment is capped at "
                           f"{MAX_MATCHED_RANKS}")
    bit = {r: 1 << i for i, r in enumerate(ranks)}
    best: dict[int, float] = {0: 0.0}
    for rs, gain in zip(o.label_match_ranks, o.label_gains):
        nxt = dict(best)  # this label gets no rank
        for used, value in best.items():
            for r in rs:
                if r > k:
                    break
                if used & bit[r]:
                    continue
                candidate = value + gain / math.log2(r + 1)
                if candidate > nxt.get(used | bit[r], -1.0):
                    nxt[used | bit[r]] = candidate
        best = nxt
    return max(best.values())


def ndcg_at(o: QueryOutcome, k: int) -> float | None:
    if not o.label_gains:
        return None
    dcg = _best_dcg(o, k)
    ideal = sorted(o.label_gains, reverse=True)[:k]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg if idcg else None


def cap_to_top_k(report: dict[str, Any], top_k: int) -> dict[str, Any]:
    """A run that retrieved at most `top_k` chunks cannot measure a cut-off above it: every `<metric>@k` with
    k > top_k becomes None (listed in `capped_by_top_k`) instead of a silently capped number (#109 review F3)."""
    capped = []
    for key in list(report):
        name, sep, cut = key.rpartition("@")
        if sep and name and cut.isdigit() and int(cut) > top_k:
            report[key] = None
            capped.append(key)
    report["capped_by_top_k"] = sorted(capped)
    return report


def _mean(values: Iterable[float | None]) -> float | None:
    xs = [v for v in values if v is not None]
    return sum(xs) / len(xs) if xs else None


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def score(queries: Iterable[EvalQuery], outcomes: Iterable[QueryOutcome]) -> dict[str, Any]:
    queries, outcomes = list(queries), list(outcomes)
    splits = {q.split for q in queries}
    if len(splits) != 1:
        raise EvalSetError(f"score one split at a time, got {sorted(splits)}")
    check_scope_separation(queries, "score()")
    by_id = {o.id: o for o in outcomes}
    positives = [by_id[q.id] for q in queries if not q.negative]
    negatives = [by_id[q.id] for q in queries if q.negative]

    def frac(n: int, d: int) -> dict[str, Any]:
        return {"count": n, "of": d, "rate": (n / d) if d else None}

    hit = {f"hit@{k}": frac(sum(1 for o in positives if o.first_rank and o.first_rank <= k), len(positives)) for k in HIT_KS}
    # recall@k counts the labels found in the top k (before: the top 8 for every k, so recall@5 == recall@8)
    recall = {f"recall@{k}": _mean(recall_at(o, k) for o in positives) for k in RECALL_KS}
    ranked_metrics = {}
    for k in METRIC_KS:
        ranked_metrics[f"precision@{k}"] = _mean(precision_at(o, k) for o in positives)
        ranked_metrics[f"f1@{k}"] = _mean(f1_at(o, k) for o in positives)
        ranked_metrics[f"ndcg@{k}"] = _mean(ndcg_at(o, k) for o in positives)
        ranked_metrics[f"unjudged@{k}"] = _mean(unjudged_at(o, k) for o in positives)
        ranked_metrics[f"condensed_precision@{k}"] = _mean(condensed_precision_at(o, k) for o in positives)
    mrr = (sum(1 / o.first_rank for o in positives if o.first_rank and o.first_rank <= MRR_K) / len(positives)
           if positives else None)
    latencies = [o.latency_ms for o in outcomes]
    categories: dict[str, dict[str, Any]] = {}
    for q in queries:
        o = by_id[q.id]
        cat = categories.setdefault(q.category, {"queries": 0, "hit@5": 0, "negative_false_positive": 0})
        cat["queries"] += 1
        if not q.negative and o.first_rank and o.first_rank <= 5:
            cat["hit@5"] += 1
        if q.negative and o.returned:
            cat["negative_false_positive"] += 1
    return {
        "split": splits.pop(),
        "set_version": max(q.set_version for q in queries),
        "queries": len(queries), "positives": len(positives), "negatives": len(negatives),
        **hit, **recall, **ranked_metrics, "mrr@10": mrr,
        "negative_fpr": frac(sum(1 for o in negatives if o.returned), len(negatives)),
        "empty_result_rate": frac(sum(1 for o in positives if o.returned == 0), len(positives)),
        "latency_ms": {"p50": _percentile(latencies, 0.5), "p95": _percentile(latencies, 0.95)},
        "categories": categories,
        "failed_queries": [o.id for o in positives if not o.first_rank or o.first_rank > 5]
                          + [o.id for o in negatives if o.returned],
    }
