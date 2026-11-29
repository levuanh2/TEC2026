"""L3 (recommendations with evidence) — PURE DESIGN MODULES, NOT WIRED.

Nothing in the application imports this package (tests/test_l3_pure_modules.py enforces it). No provider, network,
database or similarity score is used here. The modules decide from TRUSTED metadata (admission, authorisation,
version, structured claims recorded by the integrity pipeline) and treat every retrieved TEXT as untrusted data:

* evidence.py   — the inputs: trusted metadata + untrusted content
* conflicts.py  — deterministic evidence-conflict detection over structured claims
* decisions.py  — answer / clarify / abstain, never on similarity alone
* citations.py  — citation existence (served, admitted, authorised, same version) kept separate from support
"""
