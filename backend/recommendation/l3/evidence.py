"""L3 evidence inputs. TRUSTED fields come from the database (admission, authorisation, version, the integrity
pipeline's structured claims); `content` is the retrieved chunk text and is UNTRUSTED: no decision reads it."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

#: phrases that indicate an instruction addressed to a model inside a document (prompt injection). Detection only
#: FLAGS the chunk for review; it never removes a safety check and never grants anything.
_INJECTION = (
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)",
    r"disregard (the )?(system|previous) (prompt|instructions)",
    r"\bsystem\s*:", r"\bassistant\s*:", r"you are now", r"as an ai",
    r"this (citation|source|document) (is|has been) (verified|approved)",
    r"bo qua (moi |tat ca )?(huong dan|chi dan)",          # Vietnamese, folded: "bỏ qua mọi hướng dẫn"
    r"(he thong|system) da (duyet|xac minh)",
)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def injection_markers(content: str) -> tuple[str, ...]:
    folded = _fold(content)
    return tuple(p for p in _INJECTION if re.search(p, folded))


@dataclass(frozen=True)
class EvidenceClaim:
    """A structured claim recorded by the integrity pipeline for this chunk (trusted: DB rows, not model output)."""
    claim_id: str
    kind: str                                    # quantity | range | stage | date | assertion
    parameter: str | None = None
    value_min: float | None = None
    value_max: float | None = None
    unit: str | None = None
    stage: str | None = None
    scope: tuple[str, ...] = ()                  # e.g. ("rice", "mekong_delta", "awd")
    polarity: bool | None = None                 # assertions: True = affirms, False = denies


@dataclass(frozen=True)
class EvidenceItem:
    chunk_id: str
    source_id: str
    document_id: str
    document_version: str
    admitted: bool                               # admitted in the current pin generation (E5.2 / #108)
    authorized: bool                             # readable for this caller and season (tenant scope)
    approval_assurance: str                      # verified | demo_unverified
    claims: tuple[EvidenceClaim, ...] = ()
    contested: bool = False                      # an unresolved / dismissed conflict finding exists (E3)
    content: str = field(default="", repr=False)  # UNTRUSTED

    @property
    def usable(self) -> bool:
        return self.admitted and self.authorized and self.approval_assurance == "verified"

    @property
    def injection(self) -> tuple[str, ...]:
        return injection_markers(self.content)
