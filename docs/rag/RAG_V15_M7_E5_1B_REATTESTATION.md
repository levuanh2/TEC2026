# RAG V1.5 M7 E5.1-b: owner re-attestation of an unchanged approved version

Status: **LOCAL/CI ONLY, 2026-11-29.** Migration `20261129090000_knowledge_reattestation_e5_1b.sql`, rollback in
`supabase/rollbacks/`. Stacked on #108 (refreshed `67e08bc`). Nothing hosted: no hosted migration, no re-pin, no
re-attestation of a real document, no deploy. dev3-01, E1 and E4 stay **OPEN**.

Owner decision (Round 15, 2026-11-29): "Proceed with E5.1-b re-attestation design and implementation in an isolated
branch. Preserve immutable approval history and content-version binding." The hosted rollout is a separate decision
(E5.1-a / E5.2-c).

## 1. Problem

E5.2 makes every pin update a new generation. Every approval made under an earlier generation stops being admissible
(`report_from_earlier_generation`). Before this change the only way back was D-REVIEW: a new document version and a new
expert review. That holds even when nothing the expert judged has changed: same stored text, same claim set, no
finding then and no finding now. With no experts available (E4), any extractor, registry, code-digest or
attestation-mode change would empty the verified corpus for AI answers.

## 2. Rule

A re-attestation admits nothing the human expert did not already review. The database checks every condition.

| # | Condition | Refusal |
|---|---|---|
| 1 | The version and its source are approved with verified assurance (not archived/superseded, quarantined, rejected, demo) | `not_an_approved_verified_version` |
| 2 | The version is not admitted in the current generation | `already_admitted` |
| 3 | Its latest document approval record is a verified human approval with a pin-generation stamp. That approval's review acknowledged a report of the same generation, the report was `reproduced` and never had a `mismatch` | `no_generation_bound_human_approval` |
| 4 | That human-approved report had zero findings. Dispositions are a human judgement and never carry over (this includes dev3-01's mistaken-expert path) | `human_approved_report_had_findings` |
| 5 | The current review of the stored text raises zero findings | refused before any report is written |
| 6 | The new report was written in an owner re-attestation transaction. It is the version's latest report, of the current tuple and generation, and not stale | `not a re-attestation report` / report problem |
| 7 | Same document snapshot and same source snapshot as the human-approved report (content-version binding) | `content_changed` |
| 8 | The claim set under the current extractor equals the reviewed one (claim-set digest and count) | `claims_changed` |
| 9 | A `reproduced` independent verification of the new report exists in this generation, by an active key under the current attestation mode (E7.1 verifier, unchanged), and there is no `mismatch` | verification problem |

The re-attestation is an append-only row stamped with the current generation (`private.knowledge_reattestations`).
It stands in for "an approval of this generation that acknowledged this report" in both admission definitions:

- `knowledge_integrity_admission_problem`: the full check behind gate 1, gate 2 and the inventory;
- `knowledge_admitted_document_pks`: the indexed check behind retrieval and the direct chunk read.

Everything else in those definitions is unchanged. That includes the verification check, so revoking the verifier key
removes the admission again.

**One generation only.** The next pin change, including A → B → A or A → A, suspends the version again (E5.2
unchanged). A later re-attestation chains to the ORIGINAL human approval and compares against the reviewed claim set,
never against the previous re-attestation, so differences cannot accumulate.

**Approval history.** No approval record, review, disposition, status or document row is written or changed. The
version keeps its row and its status. The only things added are a request row, a report, a verification and the
re-attestation row.

## 3. Procedure (owner session; local first, never hosted without approval)

1. `infrastructure.knowledge_claims_repo.record_reattestation_report(store, doc, registry, as_of=...)`. This is the
   same extraction and offline review as the operator report, recorded through the owner-only
   `private.knowledge_record_reattestation_report`. That function checks 1–5 before writing anything. It writes a
   request row, and only in that transaction does the E2 report function accept an approved version (and only
   without findings).
2. The independent verifier (E7.1, its own role and key) reproduces the report. `verification_input` accepts an
   approved version only when its report is a re-attestation report: a request row from the report's own transaction.
3. `select private.knowledge_record_reattestation(doc, '<why, 20–2000 characters>')`. It re-checks 1–9 under the pin
   share lock and the version's row lock, inserts the row, then confirms the version is admitted. Otherwise the whole
   transaction is refused.

## 4. Who

Only the database owner. There is no EXECUTE for anon, authenticated, service_role or the verifier, and no table
privilege. The ordinary report path (service_role) still refuses an approved version. A request row can be written
only by the owner, and it opens the report path only within its own transaction (`requested_xact` is set by a
trigger; a supplied value is ignored).

## 5. Concurrency

- `record_reattestation` holds the pin row FOR SHARE and the version row FOR UPDATE.
- A pin change waits for it. After that change commits, the re-attestation belongs to an earlier generation.
- Approving a successor (M3 archives this version) and a second re-attestation both serialize on the version row.
  After the wait the second one sees `already_admitted` or `not_an_approved_verified_version`.
- `report_id` is unique.

## 6. Rollback

`supabase/rollbacks/20261129090000_knowledge_reattestation_e5_1b.down.sql`, run in one transaction, then
`supabase migration repair --status reverted 20261129090000`.

- **Fail-closed:** every version admitted only by re-attestation is suspended again.
- The four functions get their earlier definitions back verbatim: E2 report, E7.1 verifier input, E5.2 admission
  problem, 20261127090000 admitted pks.
- **Evidence is kept:** both tables are renamed with a `_rb<UTC timestamp>` suffix, along with their indexes and
  identity sequences. Their foreign keys are dropped and the values stay, so an earlier layer's rollback (E7, E2, M2)
  can still drop its tables. Their E5.2 stamp triggers are dropped, so the E5.2 rollback can still remove its stamp function.
- A re-apply therefore starts with empty tables and never revives an earlier re-attestation (tested).
- The test chain unwinds E5.1-b before 20261127090000 (`unwind_reattestation`).

## 7. Tests

`backend/tests/test_rag_knowledge_e5_1b_reattestation.py` has 23 DB tests, all synthetic fixtures in rolled-back
transactions.

| Case | Test |
|---|---|
| Unchanged clean version re-attested; served and cited; approval history unchanged | `test_an_unchanged_clean_version_is_re_attested_and_served_again_without_touching_its_approval` |
| kn-claims-3 → kn-claims-4 bump with an identical claim set | `test_an_extractor_bump_with_an_unchanged_claim_set_is_re_attested` |
| One generation only; A → B → A revives nothing; a re-attestation chains to the original approval | `test_a_re_attestation_admits_one_generation_only_and_is_never_revived` |
| Already admitted | `test_an_admitted_version_needs_no_re_attestation` |
| Superseded | `test_a_superseded_version_cannot_be_re_attested` |
| Revoked (quarantined) | `test_a_quarantined_version_cannot_be_re_attested_and_loses_a_re_attestation` |
| Revoked verifier key | `test_a_revoked_verifier_key_suspends_a_re_attested_version` |
| Findings / mistaken-expert dismissal do not carry over | `test_a_version_approved_with_findings_needs_a_new_expert_review` |
| Pre-E5.2 (NULL stamp) approval not legitimized | `test_a_pre_e5_2_approval_without_a_generation_stamp_is_not_legitimized` |
| Modified: claim set differs from the reviewed one | `test_a_claim_set_that_differs_from_the_reviewed_one_is_refused_as_claims_changed` |
| Modified: stored claims altered (caught by the verifier) | `test_stored_claims_altered_after_the_approval_are_never_re_attested` |
| Stale: pin changed after the report | `test_a_pin_change_after_the_report_makes_it_stale` |
| Unverified report | `test_an_unverified_re_attestation_report_is_refused` |
| Stray report / service_role report path | `test_a_stray_report_is_not_a_re_attestation_report` |
| Concurrent: second re-attestation; pin-row serialization (two sessions, nothing committed) | `test_a_second_re_attestation_of_the_same_version_is_refused`, `test_a_re_attestation_and_a_pin_change_serialize_on_the_pin_row` |
| Roles (anon, authenticated, service_role, verifier) | `test_only_the_database_owner_can_re_attest_or_read_the_evidence` |
| Append-only, no truncate; supplied stamps ignored | `test_the_evidence_is_append_only_even_for_the_owner`, `test_a_supplied_generation_or_transaction_id_is_ignored` |
| Rollback fail-closed, evidence kept, re-apply revives nothing | `test_the_rollback_is_fail_closed_keeps_the_evidence_and_a_re_apply_revives_nothing` |

**Not tested** (and why):

- Two committed sessions racing a re-attestation against approval of a successor. That would mean committing
  synthetic knowledge to a shared database, and knowledge tables are append-only. The serialization comes from the
  row locks above. The pin-row lock is proven with a second session.
- Demo versions: they are refused by condition 1 (`approval_assurance = 'verified'`), which is not exercised
  separately.

## 8. Residual risks and owner decisions (not accepted silently)

- **R-E51B-1 (policy).** Re-attestation without a new expert review is a policy loosening against D-REVIEW. It is
  bounded by conditions 1–9: zero findings, identical content and claims, independent verification. But the expert's
  judgement is still from the earlier registry: a new registry reference that would have changed the expert's view
  without producing a finding is not caught. **Owner acceptance needed before any hosted use.**
- **R-E51B-2 (operator).** The owner session performs the re-attestation. A compromised owner session can already
  re-pin, approve demo content and run migrations, so this adds no capability beyond that. It is recorded with
  `session_user` and a justification.
- **R-E51B-3 (scope: the existing hosted corpus is NOT rescued).** Versions approved before E5.2 (NULL stamps)
  cannot be re-attested and still need D-REVIEW. This is deliberate (E5.2: "no generation is assigned to old
  approvals to legitimize them").
  - Hosted has no M7 at all: no E2 report, no E7 verification, no `report_reviewed` acknowledgement. Its approvals
    therefore cannot satisfy E5.1-b under any variant, and applying E5.1 alone already makes them `no_report`.
  - Avoiding a corpus-wide expert re-review at the first hosted M7 rollout would need a separate **legacy-bootstrap**
    path. That path would generate reports and verifications for content no expert reviewed against an integrity
    report: a larger loosening than E5.1-b. It is **not built**. Decision **E5.1-b-L** (owner): build it (with its
    own conditions), or accept the re-review at first rollout (recommended while E4 is open; L2 is NO-GO anyway).
- **R-E51B-5 (findings never carry over).** A version whose human-approved report had ANY finding, including one the
  expert dispositioned (e.g. a dismissed conflict), cannot be re-attested and needs D-REVIEW. Carrying a
  disposition forward without a human would carry dev3-01's mistaken-expert path into a new registry. Decision
  **E5.1-b-F** (owner): keep this (recommended), or allow findings whose fingerprints are identical and were
  dispositioned `false_positive` / `contextual_difference` (a further loosening, not built).
- **R-E51B-4 (impact script).** `knowledge_repin_impact.py` does not yet report which versions would be
  re-attestable. That is a follow-up.
- **Decision E5.1-b-H:** apply to hosted only together with E5.1 + E5.2 + #108 (one batch), after E5.2-d (real
  reviewers + a real verifier key). **Not requested now.**

## 9. agy review (2026-11-29) and what changed

agy's read-only adversarial review (`.tmp/pr112-review/REPORT.md`) found no Critical or High issue and returned
REQUEST_CHANGES. Each claim was re-checked against the code. Fixed in the follow-up commit:

- **F1 (Medium):** the human-approved report's verification must now match that report's snapshot, extractor and
  registry, and the claim rows **as stored now**. An edit of the reviewed claims after the approval disqualifies
  the approval (tested).
  - The prior key's current status is deliberately NOT required: a routine key rotation must not retire every
    approval, and the new report needs a fresh verification by an active key.
  - **Owner decision E5.1-b-K:** confirm this, or require an active prior key (then a rotation means D-REVIEW).
- **F2 (Low):** the latest approval is tie-broken by `status_event_id`. Report ordering is left identical to E2's
  `knowledge_integrity_current_report`: `recorded_at` is `clock_timestamp()`, and a different order would make the
  full and indexed admission checks disagree.
- **F3 (Low):** both owner functions now lock in the same order (pin row, version, source), so there is no deadlock.
- **F4 (Low):** the source row is locked FOR SHARE. The recorded `verification_id` is filtered by the claim-set
  digest, and its key is share-locked.
- **F5 (Low):** content (document + source snapshot) and claims (count + digest) are checked in step 1, **before**
  any request row or report is written (tested: report count unchanged).
- **F6 (Low):** the rollback suffix has microseconds (`_rbYYMMDDHHMISSUS`), and the index names are shortened.

Tests added for agy's gaps:

- `content_changed` (source edited);
- `claims_changed` (new extractor's set differs);
- reviewed claims edited;
- an empty claim set (0 → 0 is re-attestable);
- findings in the current review refused before any report;
- the direct `knowledge_chunks` read under a member JWT follows the re-attestation.

28 DB tests. The knowledge/retrieval suites: 953 passed locally.

Not added: a demo-version refusal test (condition 1 refuses `demo_unverified`; no demo fixture in this module).

## 10. Owner decisions (Round 16, 2026-11-29) and E5.1-b-K

| Id | Decision | Effect in this branch |
|---|---|---|
| R-E51B-1 | Conditionally accepted for **local/integration development only**. No production residual-risk acceptance | hosted use stays blocked; conditions 1–9 unchanged |
| E5.1-b-L | **Full expert re-review** of the legacy hosted corpus; **no** approval-bypassing legacy bootstrap; never synthesise missing M7 approval or verification evidence | nothing built that admits pre-M7 content. The existing inventory (`knowledge_corpus_integrity_inventory`, `scripts/knowledge_repin_impact.py`) lists what needs re-review |
| E5.1-b-F | **Yes:** earlier findings and expert dispositions never carry over | unchanged (condition 4) |
| E5.1-b-K | Support ordinary key rotation with auditable history; distinguish retirement, revocation, compromise and unknown; fail closed when evidence cannot be trusted | implemented below |

### Key status (E5.1-b-K)

| Status | Signs new verifications | Its past verifications as the re-attestation baseline | Current admission (E7 / E5.1 / E5.2) |
|---|---|---|---|
| `active` | yes | trusted | counts |
| `retired` (new: ordinary rotation) | no | **trusted** | does not count, so the version is suspended and **re-attested under the new key, in the same generation**, without expert review |
| `revoked` (E7) | no | **untrusted** | does not count |
| `compromised` (new) | no | **untrusted** | does not count |
| anything else / missing row | — | untrusted (the checks list the trusted states) | does not count |

- **Transitions** (guard trigger): active → retired | revoked | compromised; retired | revoked → compromised; never
  back to active, never retired → retired. The reason trail is appended (`… | compromised: <reason>`) and
  `revoked_at` keeps the first status change.
- **Who:** owner only, via `private.knowledge_set_verifier_key_status(key, 'retired' | 'compromised', reason)`
  (SECURITY DEFINER for the M2 write marker, no grant). Revocation stays E7's `knowledge_revoke_verifier_key`.
- **Same-generation re-attestation:** a rotation suspends versions without a pin change. Step 3 therefore now refuses
  only a re-attestation report that is OLDER than the human-approved one; the same generation is allowed. The
  report is still distinct, the tuple identical, and a fresh active-key verification is required.
- **Rollback:** fail-closed mapping retired / compromised → revoked (no trust for past signatures), the reason trail
  kept, E7's constraint and guard restored verbatim.
- **Tests (E5.1-b-K):**
  - rotation re-attested in the same generation;
  - compromised / revoked keys never a baseline;
  - rotated-then-compromised loses its baseline;
  - transitions never go back;
  - a retired key cannot sign;
  - roles;
  - rollback mapping + re-apply.
  - Module: 39 tests.
- **Pre-existing E7 defect found (not fixed here):** `knowledge_revoke_verifier_key` checks `if not found` after a
  later `PERFORM`, so revoking a non-active key is a silent no-op instead of an error. Benign (nothing changes).
  To be fixed in a separate E7 change.
