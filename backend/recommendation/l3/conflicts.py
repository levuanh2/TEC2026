"""Deterministic evidence-conflict detection over STRUCTURED claims (no text similarity, no model).

Two claims are compared only when they state the same parameter, in the same canonical unit, for overlapping scope
and the same stage. Numeric conflict = disjoint intervals beyond the stated tolerance; assertion conflict = same
parameter, opposite polarity. Claims that cannot be compared (unit mismatch, missing values) are reported as
`not_comparable`, never silently treated as agreement."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

from recommendation.l3.evidence import EvidenceClaim, EvidenceItem


@dataclass(frozen=True)
class Conflict:
    kind: str                       # numeric | assertion | not_comparable
    parameter: str
    a: tuple[str, str]              # (chunk_id, claim_id)
    b: tuple[str, str]
    detail: str


def _interval(c: EvidenceClaim) -> tuple[float, float] | None:
    lo = c.value_min if c.value_min is not None else c.value_max
    hi = c.value_max if c.value_max is not None else c.value_min
    return None if lo is None or hi is None else (min(lo, hi), max(lo, hi))


def _scopes_overlap(a: EvidenceClaim, b: EvidenceClaim) -> bool:
    # an unscoped claim applies everywhere it is cited: it overlaps any scope
    return not a.scope or not b.scope or bool(set(a.scope) & set(b.scope))


def detect_conflicts(items: list[EvidenceItem], *, relative_tolerance: float = 0.0) -> list[Conflict]:
    """Conflicts among the claims of the given evidence (pairs from different chunks only). Deterministic order."""
    if relative_tolerance < 0:
        raise ValueError("tolerance cannot be negative")
    flat = [(item.chunk_id, c) for item in items for c in item.claims if c.parameter]
    flat.sort(key=lambda x: (x[0], x[1].claim_id))
    out: list[Conflict] = []
    for (ca, a), (cb, b) in combinations(flat, 2):
        if ca == cb or a.parameter != b.parameter or not _scopes_overlap(a, b) or (a.stage or b.stage) and a.stage != b.stage:
            continue
        ref = ((ca, a.claim_id), (cb, b.claim_id))
        if a.kind == "assertion" or b.kind == "assertion":
            if a.kind == b.kind == "assertion" and None not in (a.polarity, b.polarity) and a.polarity != b.polarity:
                out.append(Conflict("assertion", a.parameter, *ref, "one source affirms, the other denies"))
            continue
        if a.unit != b.unit:
            out.append(Conflict("not_comparable", a.parameter, *ref, f"units {a.unit!r} vs {b.unit!r}"))
            continue
        ia, ib = _interval(a), _interval(b)
        if ia is None or ib is None:
            out.append(Conflict("not_comparable", a.parameter, *ref, "a value is missing"))
            continue
        slack = relative_tolerance * max(abs(ia[1]), abs(ib[1]))
        if ia[1] + slack < ib[0] or ib[1] + slack < ia[0]:
            out.append(Conflict("numeric", a.parameter, *ref, f"[{ia[0]}, {ia[1]}] vs [{ib[0]}, {ib[1]}] {a.unit}"))
    return out
