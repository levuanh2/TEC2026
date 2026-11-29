"""Answer / clarify / abstain for an L3 recommendation — deterministic, never on similarity alone.

The decision takes NO retrieval score: a high-similarity chunk that is not admitted, not authorised or contested is
not evidence, and a question is out of scope by RULE (topic and intent), not by a cosine threshold (Round 14
measured that raw cosine does not separate out-of-scope probes)."""
from __future__ import annotations

from dataclasses import dataclass, field

from recommendation.l3.conflicts import Conflict, detect_conflicts
from recommendation.l3.evidence import EvidenceItem

ACTION_INTENTS = frozenset({"recommend", "what_if"})
IN_SCOPE_TOPICS = frozenset({"rice", "vegetables", "fruit", "industrial_crops", "soil", "irrigation", "fertilizer",
                             "pests", "emissions"})
#: what an action answer must know about the farm before it can be specific
REQUIRED_CONTEXT = {"recommend": ("crop", "stage", "region"), "what_if": ("crop", "region")}


@dataclass(frozen=True)
class Decision:
    action: str                                  # answer | clarify | abstain
    reasons: tuple[str, ...] = ()
    usable_chunks: tuple[str, ...] = ()
    missing_context: tuple[str, ...] = ()
    conflicts: tuple[Conflict, ...] = ()
    review_flags: tuple[str, ...] = field(default=())   # e.g. prompt-injection markers for the owner (no effect on trust)


def decide(*, intent: str, topic: str | None, farm_context: dict[str, str | None],
           evidence: list[EvidenceItem], caller_authorized: bool) -> Decision:
    intent = intent.lower()
    flags = tuple(sorted({f"injection:{e.chunk_id}" for e in evidence if e.injection}))
    if not caller_authorized:
        return Decision("abstain", ("caller_not_authorized",), review_flags=flags)
    if topic is None or topic not in IN_SCOPE_TOPICS:
        return Decision("abstain", ("out_of_scope_by_rule",), review_flags=flags)
    usable = [e for e in evidence if e.usable]
    excluded = sorted({("not_admitted" if not e.admitted else "not_authorized" if not e.authorized
                        else "unverified_assurance") for e in evidence if not e.usable})
    if intent in ACTION_INTENTS:
        missing = tuple(k for k in REQUIRED_CONTEXT[intent] if not farm_context.get(k))
        if missing:
            return Decision("clarify", ("farm_context_incomplete",), missing_context=missing, review_flags=flags)
        contested = [e for e in usable if e.contested]
        usable = [e for e in usable if not e.contested]          # E3: contested evidence never supports an action
        if contested:
            excluded.append("contested_for_action")
    if not usable:
        return Decision("abstain", ("no_usable_evidence", *excluded), review_flags=flags)
    conflicts = tuple(c for c in detect_conflicts(usable) if c.kind in ("numeric", "assertion"))
    if conflicts and intent in ACTION_INTENTS:
        return Decision("abstain", ("conflicting_evidence",), conflicts=conflicts, review_flags=flags)
    reasons = ("conflicting_evidence_shown",) if conflicts else ()
    return Decision("answer", reasons + tuple(excluded), usable_chunks=tuple(e.chunk_id for e in usable),
                    conflicts=conflicts, review_flags=flags)
