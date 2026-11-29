"""Citation verification: EXISTENCE (trusted, deterministic) is separate from SUPPORT.

* existence: the cited chunk was served for this answer, is usable (admitted, authorised, verified assurance) and the
  cited version is the served version. A citation that fails this is refused, whatever the answer says.
* support: `structurally_supported` only when an answer claim matches a structured claim recorded for that chunk
  (same parameter, unit, stage, value within the claim's interval, same polarity). Anything else is
  `support_unverified`: it needs a human (or a separately validated judge) and is NEVER reported as supported.
  Answer text and chunk text are never parsed for support (both are untrusted)."""
from __future__ import annotations

from dataclasses import dataclass

from recommendation.l3.evidence import EvidenceClaim, EvidenceItem


@dataclass(frozen=True)
class AnswerClaim:
    parameter: str | None
    value: float | None = None
    unit: str | None = None
    stage: str | None = None
    polarity: bool | None = None


@dataclass(frozen=True)
class Citation:
    chunk_id: str
    source_id: str
    document_version: str | None
    claim: AnswerClaim | None = None


@dataclass(frozen=True)
class CitationCheck:
    chunk_id: str
    exists: bool
    existence_reason: str          # ok | not_served | not_usable | source_mismatch | version_mismatch | version_missing
    support: str                   # structurally_supported | support_unverified | not_checked


def _matches(c: AnswerClaim, e: EvidenceClaim) -> bool:
    if c.parameter is None or c.parameter != e.parameter or c.stage != e.stage:
        return False
    if e.kind == "assertion":
        return c.polarity is not None and c.polarity == e.polarity
    if c.value is None or c.unit != e.unit:
        return False
    lo = e.value_min if e.value_min is not None else e.value_max
    hi = e.value_max if e.value_max is not None else e.value_min
    return lo is not None and hi is not None and min(lo, hi) <= c.value <= max(lo, hi)


def verify_citations(citations: list[Citation], served: list[EvidenceItem]) -> list[CitationCheck]:
    by_id = {e.chunk_id: e for e in served}
    out = []
    for c in citations:
        e = by_id.get(c.chunk_id)
        if e is None:
            reason = "not_served"
        elif not e.usable:
            reason = "not_usable"
        elif e.source_id != c.source_id:
            reason = "source_mismatch"
        elif c.document_version is None:
            reason = "version_missing"                    # an unknown version cannot be checked: never a pass
        elif c.document_version != e.document_version:
            reason = "version_mismatch"
        else:
            reason = "ok"
        if reason != "ok":
            out.append(CitationCheck(c.chunk_id, False, reason, "not_checked"))
            continue
        supported = c.claim is not None and any(_matches(c.claim, ec) for ec in e.claims)
        out.append(CitationCheck(c.chunk_id, True, "ok", "structurally_supported" if supported else "support_unverified"))
    return out
