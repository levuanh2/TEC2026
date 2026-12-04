"""RAG V1.5 M7 E5.1-b (migration 20261129090000): owner re-attestation of an UNCHANGED approved version after a
re-pin, on the database.

The rule under test: a re-attestation admits nothing the human expert did not already review. Same content (document
and source snapshot), same claim set, zero findings before and after, a fresh independent verification in the current
generation, a generation-bound human approval to chain to, the database owner only, admission for one generation only,
and the approval history untouched.

TEST ONLY: every text, identity, reviewer, disposition, approval and verifier key is a SYNTHETIC FIXTURE. Each test is
one rolled-back transaction, except `test_a_re_attestation_and_a_pin_change_serialize_on_the_pin_row`, which opens a
second session that only takes (and releases) a lock: nothing is committed. Skipped without SUPABASE_DB_URL.
dev3-01 stays OPEN; nothing here is a scientific approval. LOCAL/CI ONLY, BLOCKED FOR HOSTED.
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from infrastructure.knowledge_claims_repo import PsycopgClaimStore, record_reattestation_report
from knowledge.integrity.claims import CLAIM_EXTRACTOR_VERSION
from tests import knowledge_status_paths as paths
from tests.test_rag_knowledge_kn_claims_4_transition import pin
from tests.test_rag_knowledge_m2_approval import as_role, m2  # noqa: F401
from tests.test_rag_knowledge_m7_e5_1_pin_admission import (SPELLED_ZERO_POISON, approve_now, approve_under_kn3,
                                                             problem, real_pin, status_for)
from tests.test_rag_knowledge_m7_e5_2_pin_generation import clean_doc, current_tuple, gen, repin_same, retrieved
from tests.test_rag_knowledge_m7_e5_answer_time import AWD_TEXT, EQ_DOC, ask
from tests.test_rag_knowledge_status_events import ROOT, _without_tx_control
from tests.test_rag_knowledge_storage import CHECK_VIOLATION, PERMISSION_DENIED, psycopg, pytestmark, tx  # noqa: F401

__all__ = ["pytestmark", "tx", "m2"]

E5_1B_MIGRATION = ROOT / "supabase/migrations/20261129090000_knowledge_reattestation_e5_1b.sql"
E5_1B_ROLLBACK = ROOT / "supabase/rollbacks/20261129090000_knowledge_reattestation_e5_1b.down.sql"
JUSTIFICATION = "TEST FIXTURE: re-pin without extraction change; claim set and text unchanged"
RECORD = "select private.knowledge_record_reattestation(%s, %s)"
#: one extracted claim (a growth stage) and no finding under kn-claims-4 and kn-claims-3: a non-empty claim set to compare
CLAIMED_TEXT = AWD_TEXT + " Giai đoạn đẻ nhánh có thể để ruộng khô."
LOCK_NOT_AVAILABLE = "55P03"


# ------------------------------------------------------------------ helpers

def reattest_report(tx, doc):
    """Step 1 (owner): the re-attestation report of `doc` under the current pin."""
    return record_reattestation_report(PsycopgClaimStore(tx.cur.connection), str(doc), paths.integrity_registry(),
                                       as_of=date.today())


def reattest(tx, m2, doc):
    """Steps 1-3: report (owner), independent verification (the E7.1 verifier, synthetic key), re-attestation (owner).
    Returns (re-attestation id, report id)."""
    report = reattest_report(tx, doc)
    m2.verify_report(report)
    tx.cur.execute(RECORD, (doc, JUSTIFICATION))
    return tx.cur.fetchone()[0], report


def refused(tx, fn, *args, **kwargs):
    """(sqlstate, message) of a refused call, inside a savepoint so the test transaction continues."""
    tx.cur.execute("savepoint refused")
    try:
        fn(*args, **kwargs)
    except psycopg.Error as exc:
        tx.cur.execute("rollback to savepoint refused")
        return exc.sqlstate, str(exc)
    tx.cur.execute("release savepoint refused")
    raise AssertionError("the call was not refused")


def approval_history(tx, doc):
    tx.cur.execute("select id, decision, assurance, pin_generation, review_id, snapshot_sha256, status_event_id"
                   " from public.knowledge_approval_records where document_pk = %s order by decided_at, id", (doc,))
    return tx.cur.fetchall()


def record_rpc(tx, doc, findings="[]"):
    """The owner RPC called directly with the pinned tuple (no Python extraction step)."""
    tx.cur.execute("select extractor_version, review_version, registry_version, registry_digest"
                   " from private.knowledge_integrity_policy")
    ev, rv, regv, regd = tx.cur.fetchone()
    tx.cur.execute("select private.knowledge_record_reattestation_report(%s, %s, %s, %s, %s, %s::jsonb, '[]',"
                   " %s::jsonb)", (doc, ev, rv, regv, regd, findings, '["TEST FIXTURE limitation text"]'))


def report_count(tx, doc):
    tx.cur.execute("select count(*) from public.knowledge_integrity_reports where document_pk = %s", (doc,))
    return tx.cur.fetchone()[0]


def claim_count(tx, doc):
    tx.cur.execute("select count(*) from public.knowledge_claims where document_pk = %s and extractor_version = %s",
                   (doc, CLAIM_EXTRACTOR_VERSION))
    return tx.cur.fetchone()[0]


def suspended_clean_doc(tx, m2):
    """A clean version approved (by the real path) in generation G, then suspended by an identical re-pin."""
    doc, src, chunk = clean_doc(tx, m2, content=CLAIMED_TEXT)
    assert claim_count(tx, doc) >= 1
    repin_same(tx)
    assert problem(tx, doc) == "report_from_earlier_generation" and chunk not in retrieved(tx)
    return doc, src, chunk


# ================================================================== the path

def test_an_unchanged_clean_version_is_re_attested_and_served_again_without_touching_its_approval(tx, m2):
    doc, src, chunk = suspended_clean_doc(tx, m2)
    history = approval_history(tx, doc)
    rid, report = reattest(tx, m2, doc)
    assert problem(tx, doc) is None
    assert chunk in retrieved(tx) and status_for(tx, chunk) == ["current"]
    body, _ = ask(tx, (src, chunk))
    assert body["status"] == "generated" and [c["chunk_id"] for c in body["citations"]] == [chunk]
    # the approval history is immutable: no new approval record, none changed, the version is still the same row
    assert approval_history(tx, doc) == history and tx.status_of("document", doc) == "approved"
    tx.cur.execute("select r.pin_generation, r.document_pk, r.report_id, r.prior_report_id <> r.report_id,"
                   " r.prior_pin_generation < r.pin_generation, r.prior_approval_record_id"
                   " from private.knowledge_reattestations r where r.id = %s", (rid,))
    g, d, rep, distinct, older, prior_approval = tx.cur.fetchone()
    assert (g, str(d), str(rep), distinct, older) == (gen(tx), str(doc), str(report), True, True)
    assert prior_approval == history[-1][0]


def test_a_re_attestation_admits_one_generation_only_and_is_never_revived(tx, m2):
    doc, _, chunk = suspended_clean_doc(tx, m2)
    reattest(tx, m2, doc)
    a = current_tuple(tx)
    repin_same(tx)                                                  # the next pin change suspends it again
    assert problem(tx, doc) == "report_from_earlier_generation" and chunk not in retrieved(tx)
    pin(tx, "kn-claims-next-fixture", "9" * 64)                     # A -> B -> A revives nothing either
    tx.cur.execute("select private.knowledge_set_integrity_policy(%s, %s, %s, %s)", a[:4])
    tx.cur.execute("select private.knowledge_set_integrity_code_digest(%s)", (a[4],))
    tx.cur.execute("select private.knowledge_set_attestation_mode(%s)", (a[5],))
    assert problem(tx, doc) == "report_from_earlier_generation" and chunk not in retrieved(tx)
    # a second re-attestation in the new generation still chains to the ORIGINAL human approval
    history = approval_history(tx, doc)
    rid, _ = reattest(tx, m2, doc)
    assert problem(tx, doc) is None and chunk in retrieved(tx)
    tx.cur.execute("select prior_approval_record_id from private.knowledge_reattestations where id = %s", (rid,))
    assert tx.cur.fetchone()[0] == history[-1][0] and approval_history(tx, doc) == history


# ================================================================== refused: not an unchanged, clean, approved version

def test_an_admitted_version_needs_no_re_attestation(tx, m2):
    doc, _, _ = clean_doc(tx, m2)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "already_admitted" in msg


def test_a_superseded_version_cannot_be_re_attested(tx, m2):
    doc, src, chunk = suspended_clean_doc(tx, m2)
    approve_now(tx, m2, src, AWD_TEXT + " Bản rà soát lại.", doc_version="v2", supersedes_document_pk=doc)
    assert tx.status_of("document", doc) == "archived"
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "not_an_approved_verified_version" in msg and chunk not in retrieved(tx)


def test_a_quarantined_version_cannot_be_re_attested_and_loses_a_re_attestation(tx, m2):
    doc, _, chunk = suspended_clean_doc(tx, m2)
    reattest(tx, m2, doc)
    as_role(tx, "service_role", EQ_DOC, (doc, "harmful_content_report", "TEST FIXTURE: E5.1-b quarantine", "TEST-E51B"))
    assert chunk not in retrieved(tx) and status_for(tx, chunk) == []
    repin_same(tx)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "not_an_approved_verified_version" in msg


def test_a_version_approved_with_findings_needs_a_new_expert_review(tx, m2, monkeypatch):
    """The human dispositions of findings (dev3-01's mistaken-expert path included) never carry over."""
    real_pin(tx)
    src = tx.source()
    doc, chunk = _approve_with_dismissal(tx, m2, src)
    repin_same(tx)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "human_approved_report_had_findings" in msg
    assert chunk not in retrieved(tx)


def _approve_with_dismissal(tx, m2, src):
    from tests.test_rag_knowledge_m3_validity import version
    doc, chunk = version(tx, m2, src, version="v1", document_id="poison", content=SPELLED_ZERO_POISON)
    review = m2.start(doc)
    m2.dismiss_blocking_findings(doc)                               # TEST FIXTURE: the mistaken-expert path
    m2.submit(review)
    m2.decide(review, tx.approver)
    assert tx.status_of("document", doc) == "approved"
    tx.cur.execute("select finding_count from private.knowledge_integrity_current_report(%s)", (doc,))
    assert tx.cur.fetchone()[0] > 0
    return doc, chunk


def test_a_pre_e5_2_approval_without_a_generation_stamp_is_not_legitimized(tx, m2):
    doc, _, _ = suspended_clean_doc(tx, m2)
    tx.cur.execute("alter table public.knowledge_approval_records disable trigger user")
    tx.cur.execute("update public.knowledge_approval_records set pin_generation = null where document_pk = %s", (doc,))
    tx.cur.execute("alter table public.knowledge_approval_records enable trigger user")
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "no_generation_bound_human_approval" in msg


def test_an_extractor_bump_with_an_unchanged_claim_set_is_re_attested(tx, m2, monkeypatch):
    """The case E5.1-b exists for: approved under kn-claims-3, re-pinned to kn-claims-4, the same text yields the same
    claim set and no finding, so the version is served again without a new expert review."""
    doc, src, chunk = approve_under_kn3(tx, m2, monkeypatch, CLAIMED_TEXT)
    real_pin(tx)
    assert problem(tx, doc) is not None and chunk not in retrieved(tx)
    history = approval_history(tx, doc)
    rid, _ = reattest(tx, m2, doc)
    assert problem(tx, doc) is None and chunk in retrieved(tx) and approval_history(tx, doc) == history
    tx.cur.execute("select r.claim_set_digest, (select extractor_version from public.knowledge_integrity_reports"
                   " where id = r.prior_report_id) from private.knowledge_reattestations r where r.id = %s", (rid,))
    digest, prior_extractor = tx.cur.fetchone()
    tx.cur.execute("select private.knowledge_claim_set_digest(%s, %s)", (doc, prior_extractor))
    assert prior_extractor != CLAIM_EXTRACTOR_VERSION and tx.cur.fetchone()[0] == digest


def test_a_claim_set_that_differs_from_the_reviewed_one_is_refused_as_claims_changed(tx, m2, monkeypatch):
    """Modified (extractor): approved under kn-claims-3; the kn-claims-4 claim set of the same text differs (simulated by
    an owner edit of the NEW extractor's rows; the reviewed kn-claims-3 rows are untouched). Refused before any report."""
    from infrastructure.knowledge_claims_repo import extract_document_claims
    doc, _, chunk = approve_under_kn3(tx, m2, monkeypatch, CLAIMED_TEXT)
    real_pin(tx)
    extract_document_claims(PsycopgClaimStore(tx.cur.connection), str(doc))
    tx.cur.execute("alter table public.knowledge_claims disable trigger user")
    tx.cur.execute("update public.knowledge_claims set stage = 'flowering' where id = (select min(id) from"
                   " public.knowledge_claims where document_pk = %s and extractor_version = %s)",
                   (doc, CLAIM_EXTRACTOR_VERSION))
    assert tx.cur.rowcount == 1
    tx.cur.execute("alter table public.knowledge_claims enable trigger user")
    reports = report_count(tx, doc)
    # the Python helper would re-extract first and be refused by the claim store's own idempotency check; the owner
    # RPC is called directly so the database's claims_changed check is what refuses
    state, msg = refused(tx, record_rpc, tx, doc)
    assert state == CHECK_VIOLATION and "claims_changed" in msg, msg
    assert report_count(tx, doc) == reports                          # nothing written (agy F5)
    assert problem(tx, doc) is not None and chunk not in retrieved(tx)


def test_reviewed_claims_altered_after_the_approval_disqualify_the_approval(tx, m2, monkeypatch):
    """The human-approved report's verification must still match the reviewed claim rows as stored now (agy F1)."""
    doc, _, chunk = approve_under_kn3(tx, m2, monkeypatch, CLAIMED_TEXT)
    real_pin(tx)
    tx.cur.execute("alter table public.knowledge_claims disable trigger user")
    tx.cur.execute("update public.knowledge_claims set stage = 'flowering' where id = (select min(id) from"
                   " public.knowledge_claims where document_pk = %s and extractor_version <> %s)",
                   (doc, CLAIM_EXTRACTOR_VERSION))
    assert tx.cur.rowcount == 1
    tx.cur.execute("alter table public.knowledge_claims enable trigger user")
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "no_generation_bound_human_approval" in msg, msg
    assert chunk not in retrieved(tx)


def test_a_changed_source_is_refused_as_content_changed_before_any_report(tx, m2):
    doc, src, chunk = suspended_clean_doc(tx, m2)
    tx.cur.execute("alter table public.knowledge_sources disable trigger user")
    tx.cur.execute("update public.knowledge_sources set title = title || ' (TEST FIXTURE: edited)' where source_id = %s",
                   (src,))
    tx.cur.execute("alter table public.knowledge_sources enable trigger user")
    reports = report_count(tx, doc)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "content_changed" in msg, msg
    assert report_count(tx, doc) == reports and chunk not in retrieved(tx)


def test_a_version_without_claims_is_compared_as_an_empty_set(tx, m2):
    """0 -> 0 claims (no extracted claim in the text) is an unchanged claim set: re-attestable."""
    doc, _, chunk = clean_doc(tx, m2)                                 # AWD_TEXT: no claim
    assert claim_count(tx, doc) == 0
    repin_same(tx)
    reattest(tx, m2, doc)
    assert problem(tx, doc) is None and chunk in retrieved(tx)


def test_findings_in_the_current_review_are_refused_before_any_report(tx, m2):
    doc, _, _ = suspended_clean_doc(tx, m2)
    reports = report_count(tx, doc)
    finding = '[{"finding_type": "unresolved_claim", "claim_ids": [], "detail": "TEST FIXTURE"}]'
    state, msg = refused(tx, record_rpc, tx, doc, finding)
    assert state == CHECK_VIOLATION and "1 finding(s)" in msg, msg
    assert report_count(tx, doc) == reports


def test_the_direct_chunk_read_follows_the_re_attestation(tx, m2):
    """#108: authenticated members read chunk text only of versions admitted now; a re-attestation admits it for this
    generation, and the next pin change hides it again."""
    sql = "select count(*) from public.knowledge_chunks where chunk_id = %s"
    doc, _, chunk = suspended_clean_doc(tx, m2)
    assert tx.as_user(tx.member, sql, (chunk,)) == ("ok", [(0,)])
    reattest(tx, m2, doc)
    assert tx.as_user(tx.member, sql, (chunk,)) == ("ok", [(1,)])
    repin_same(tx)
    assert tx.as_user(tx.member, sql, (chunk,)) == ("ok", [(0,)])


def test_stored_claims_altered_after_the_approval_are_never_re_attested(tx, m2):
    """Modified (storage): a stored claim no longer says what the unchanged text says. With the same extractor label the
    reviewed and current rows are the same rows: the human-approved report's verification no longer matches them
    (agy F1), and the independent verifier would not reproduce them either."""
    doc, _, chunk = suspended_clean_doc(tx, m2)
    tx.cur.execute("alter table public.knowledge_claims disable trigger user")
    tx.cur.execute("update public.knowledge_claims set stage = 'flowering' where id ="
                   " (select min(id) from public.knowledge_claims where document_pk = %s)", (doc,))
    tx.cur.execute("alter table public.knowledge_claims enable trigger user")
    def attempt():
        report = reattest_report(tx, doc)                           # may be refused by the claim store already
        m2.verify_report(report)                                    # records a `mismatch`, or is refused
        tx.cur.execute(RECORD, (doc, JUSTIFICATION))

    state, msg = refused(tx, attempt)
    assert state in (CHECK_VIOLATION, "P0001", "23514"), msg
    assert problem(tx, doc) is not None and chunk not in retrieved(tx)


# ================================================================== refused: stale, unverified, revoked

def test_an_unverified_re_attestation_report_is_refused(tx, m2):
    doc, _, chunk = suspended_clean_doc(tx, m2)
    reattest_report(tx, doc)                                        # no independent verification
    state, msg = refused(tx, lambda: tx.cur.execute(RECORD, (doc, JUSTIFICATION)))
    assert state == CHECK_VIOLATION and "independent verification" in msg and chunk not in retrieved(tx)


def test_a_pin_change_after_the_report_makes_it_stale(tx, m2):
    doc, _, chunk = suspended_clean_doc(tx, m2)
    report = reattest_report(tx, doc)
    m2.verify_report(report)
    repin_same(tx)                                                  # the report and verification are now of G-1
    state, msg = refused(tx, lambda: tx.cur.execute(RECORD, (doc, JUSTIFICATION)))
    assert state == CHECK_VIOLATION and "earlier pin generation" in msg and chunk not in retrieved(tx)


def test_a_revoked_verifier_key_suspends_a_re_attested_version(tx, m2):
    doc, _, chunk = suspended_clean_doc(tx, m2)
    reattest(tx, m2, doc)
    key_id, _ = paths.test_verifier_key()
    tx.cur.execute("select private.knowledge_revoke_verifier_key(%s, %s)", (key_id, "TEST FIXTURE: key compromised"))
    assert problem(tx, doc) == "not_verified_under_current_pin"
    assert chunk not in retrieved(tx) and status_for(tx, chunk) == ["not_current"]


def test_a_stray_report_is_not_a_re_attestation_report(tx, m2):
    """The report path for an approved version opens only inside the owner's request transaction; the recorded report
    must be the request's (the latest report of the version)."""
    doc, _, _ = suspended_clean_doc(tx, m2)
    state, _ = refused(tx, lambda: tx.cur.execute(RECORD, (doc, JUSTIFICATION)))   # the latest is the old report
    assert state == CHECK_VIOLATION
    # the ordinary report path (operator pipeline, even run by the owner) refuses an approved version without the
    # owner's re-attestation request in the same transaction
    from infrastructure.knowledge_claims_repo import record_integrity_report
    state, msg = refused(tx, record_integrity_report, PsycopgClaimStore(tx.cur.connection), str(doc),
                         paths.integrity_registry(), as_of=date.today())
    assert state == CHECK_VIOLATION and "recorded before approval" in msg


# ================================================================== concurrency

def test_a_second_re_attestation_of_the_same_version_is_refused(tx, m2):
    doc, _, _ = suspended_clean_doc(tx, m2)
    rid, report = reattest(tx, m2, doc)
    state, msg = refused(tx, lambda: tx.cur.execute(RECORD, (doc, JUSTIFICATION)))
    assert state == CHECK_VIOLATION and "already_admitted" in msg
    tx.cur.execute("select count(*) from private.knowledge_reattestations where report_id = %s", (report,))
    assert tx.cur.fetchone()[0] == 1


def test_a_re_attestation_and_a_pin_change_serialize_on_the_pin_row(tx, m2):
    """While a re-attestation is uncommitted it holds the pin row FOR SHARE: a concurrent pin change (FOR UPDATE)
    cannot proceed. After that commit the new generation would make the re-attestation of an earlier generation."""
    doc, _, _ = suspended_clean_doc(tx, m2)
    reattest(tx, m2, doc)
    with psycopg.connect(os.environ["SUPABASE_DB_URL"]) as other:
        with pytest.raises(psycopg.Error) as exc:
            other.execute("select 1 from private.knowledge_integrity_policy where singleton for update nowait")
        assert exc.value.sqlstate == LOCK_NOT_AVAILABLE
        other.rollback()


# ================================================================== who may

@pytest.mark.parametrize("role", ["anon", "authenticated", "service_role", "knowledge_integrity_verifier"])
def test_only_the_database_owner_can_re_attest_or_read_the_evidence(tx, m2, role):
    doc, _, _ = suspended_clean_doc(tx, m2)
    m2.grant_verifier_to_self()
    for sql, args in (
            ("select private.knowledge_record_reattestation(%s, %s)", (doc, JUSTIFICATION)),
            ("select private.knowledge_record_reattestation_report(%s, 'x', 'x', 'x', 'x', '[]', '[]', '[\"x\"]')", (doc,)),
            ("select private.knowledge_reattestation_precondition_problem(%s)", (doc,)),
            ("select count(*) from private.knowledge_reattestations where document_pk = %s", (doc,)),
            ("select count(*) from private.knowledge_reattestation_requests where document_pk = %s", (doc,))):
        assert as_role(tx, role, sql, args) == ("err", PERMISSION_DENIED), (role, sql)


def test_the_evidence_is_append_only_even_for_the_owner(tx, m2):
    doc, _, _ = suspended_clean_doc(tx, m2)
    rid, _ = reattest(tx, m2, doc)
    for sql in ("update private.knowledge_reattestations set justification = justification || '!' where id = %s",
                "delete from private.knowledge_reattestations where id = %s",
                "update private.knowledge_reattestation_requests set document_pk = document_pk where %s is not null",
                "delete from private.knowledge_reattestation_requests where %s is not null"):
        state, _ = refused(tx, lambda s=sql: tx.cur.execute(s, (rid,)))
        assert state == PERMISSION_DENIED
    for table in ("knowledge_reattestations", "knowledge_reattestation_requests"):
        state, _ = refused(tx, lambda t=table: tx.cur.execute(f"truncate private.{t}"))
        assert state == PERMISSION_DENIED


def test_a_supplied_generation_or_transaction_id_is_ignored(tx, m2):
    doc, _, _ = suspended_clean_doc(tx, m2)
    tx.cur.execute("insert into private.knowledge_reattestation_requests (document_pk, pin_generation, requested_xact)"
                   " values (%s, 1, '1'::xid8) returning pin_generation, requested_xact = pg_current_xact_id()", (doc,))
    assert tx.cur.fetchone() == (gen(tx), True)


# ================================================================== rollback

def test_the_rollback_is_fail_closed_keeps_the_evidence_and_a_re_apply_revives_nothing(tx, m2):
    doc, _, chunk = suspended_clean_doc(tx, m2)
    rid, _ = reattest(tx, m2, doc)
    assert chunk in retrieved(tx)
    tx.cur.execute(_without_tx_control(E5_1B_ROLLBACK))
    assert problem(tx, doc) in ("approval_from_earlier_generation", "approval_not_bound_to_report")
    assert chunk not in retrieved(tx)
    tx.cur.execute("select to_regprocedure('private.knowledge_record_reattestation(uuid,text)') is null,"
                   " to_regclass('private.knowledge_reattestations') is null")
    assert tx.cur.fetchone() == (True, True)
    tx.cur.execute("select c.relname from pg_class c where c.relnamespace = 'private'::regnamespace"
                   " and c.relkind = 'r' and c.relname like 'knowledge_reattestation%%_rb%%' order by 1")
    kept = [r[0] for r in tx.cur.fetchall()]
    assert len(kept) == 2
    tx.cur.execute(f"select count(*) from private.{[k for k in kept if k.startswith('knowledge_reattestations_')][0]}"
                   " where id = %s", (rid,))
    assert tx.cur.fetchone()[0] == 1
    tx.cur.execute(E5_1B_MIGRATION.read_text(encoding="utf-8"))     # re-apply: fresh tables, nothing revived
    assert problem(tx, doc) is not None and chunk not in retrieved(tx)
    reattest(tx, m2, doc)
    assert problem(tx, doc) is None and chunk in retrieved(tx)


# ================================================================== E5.1-b-K: verifier key status (Round 16)

SET_STATUS = "select private.knowledge_set_verifier_key_status(%s, %s, %s)"


def second_key(tx, m2):
    """A second synthetic verifier key (TEST FIXTURE, generated in memory), registered by the owner."""
    import uuid

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from infrastructure.integrity_verifier import public_key_bytes
    key, key_id = Ed25519PrivateKey.generate(), f"test-fixture-rotated-{uuid.uuid4().hex[:12]}"
    tx.cur.execute("select private.knowledge_register_verifier_key(%s, %s, %s)",
                   (key_id, public_key_bytes(key), "TEST FIXTURE rotated verifier (synthetic key)"))
    return key_id, key


def verify_with(m2, report, key_id, key):
    from infrastructure import integrity_verifier
    m2.grant_verifier_to_self()
    return m2.as_verifier(lambda: integrity_verifier.verify(m2.db, m2.db, str(report), key, key_id))


def key_status(tx, key_id):
    tx.cur.execute("select status, revoked_reason from public.knowledge_integrity_verifier_keys where key_id = %s",
                   (key_id,))
    return tx.cur.fetchone()


def approved_with_default_key(tx, m2):
    doc, src, chunk = clean_doc(tx, m2, content=CLAIMED_TEXT)
    old_id, _ = paths.test_verifier_key()
    return doc, src, chunk, old_id


def test_an_ordinary_key_rotation_is_re_attested_under_the_new_key_in_the_same_generation(tx, m2):
    doc, src, chunk, old_id = approved_with_default_key(tx, m2)
    g = gen(tx)
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: scheduled rotation"))
    # E7 / E5.1 / E5.2 unchanged: only an ACTIVE key's verification admits, so the rotation suspends the version
    assert problem(tx, doc) == "not_verified_under_current_pin" and chunk not in retrieved(tx)
    new_id, new_key = second_key(tx, m2)
    history = approval_history(tx, doc)
    report = reattest_report(tx, doc)
    verify_with(m2, report, new_id, new_key)
    tx.cur.execute(RECORD, (doc, JUSTIFICATION))
    assert gen(tx) == g and problem(tx, doc) is None and chunk in retrieved(tx)
    assert approval_history(tx, doc) == history                      # still the original human approval
    body, _ = ask(tx, (src, chunk))
    assert body["status"] == "generated"


@pytest.mark.parametrize("how", ["compromised", "revoked"])
def test_a_compromised_or_revoked_key_is_never_a_re_attestation_baseline(tx, m2, how):
    doc, _, chunk, old_id = approved_with_default_key(tx, m2)
    if how == "compromised":
        tx.cur.execute(SET_STATUS, (old_id, "compromised", "TEST FIXTURE: key material leaked"))
    else:
        tx.cur.execute("select private.knowledge_revoke_verifier_key(%s, %s)", (old_id, "TEST FIXTURE: revoked"))
    new_id, new_key = second_key(tx, m2)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "no_generation_bound_human_approval" in msg, msg
    assert problem(tx, doc) is not None and chunk not in retrieved(tx)


def test_a_rotated_key_later_marked_compromised_loses_its_baseline(tx, m2):
    doc, _, chunk, old_id = approved_with_default_key(tx, m2)
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: rotation"))
    tx.cur.execute(SET_STATUS, (old_id, "compromised", "TEST FIXTURE: leak found after the rotation"))
    assert key_status(tx, old_id) == ("compromised", "TEST FIXTURE: rotation | compromised: TEST FIXTURE: leak found"
                                                     " after the rotation")
    second_key(tx, m2)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "no_generation_bound_human_approval" in msg


def test_key_status_transitions_never_go_back(tx, m2):
    _, _, _, old_id = approved_with_default_key(tx, m2)
    for status in ("active", "revoked", "unknown", None):
        state, _ = refused(tx, lambda s=status: tx.cur.execute(SET_STATUS, (old_id, s, "TEST FIXTURE reason")))
        assert state == "22023", status
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: rotation"))
    state, _ = refused(tx, lambda: tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: again")))
    assert state == PERMISSION_DENIED                                 # retired -> retired is not a transition
    # E7's revoke updates active keys only. PRE-EXISTING E7 defect (Round 16 finding): its `if not found` follows a
    # later PERFORM, so revoking a non-active key is a silent no-op instead of P0002. The invariant that matters:
    # a retired key is not changed by it.
    tx.cur.execute("select private.knowledge_revoke_verifier_key(%s, %s)", (old_id, "TEST FIXTURE: revoke a retired key"))
    assert key_status(tx, old_id) == ("retired", "TEST FIXTURE: rotation")
    tx.cur.execute(SET_STATUS, (old_id, "compromised", "TEST FIXTURE: escalation"))
    state, _ = refused(tx, lambda: tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: downgrade")))
    assert state == PERMISSION_DENIED
    state, _ = refused(tx, lambda: tx.cur.execute(
        "update public.knowledge_integrity_verifier_keys set status = 'active', revoked_at = null where key_id = %s",
        (old_id,)))
    assert state == PERMISSION_DENIED                                 # never back to active, even for the owner


def test_a_retired_key_cannot_sign_a_new_verification(tx, m2):
    doc, _, _, old_id = approved_with_default_key(tx, m2)
    repin_same(tx)
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: rotation"))
    report = reattest_report(tx, doc)
    _, old_key = paths.test_verifier_key()
    state, msg = refused(tx, verify_with, m2, report, old_id, old_key)
    assert state == PERMISSION_DENIED and "not an active registered verifier key" in msg


@pytest.mark.parametrize("role", ["anon", "authenticated", "service_role", "knowledge_integrity_verifier"])
def test_only_the_owner_changes_a_key_status(tx, m2, role):
    _, _, _, old_id = approved_with_default_key(tx, m2)
    m2.grant_verifier_to_self()
    assert as_role(tx, role, SET_STATUS, (old_id, "retired", "TEST FIXTURE")) == ("err", PERMISSION_DENIED)
    assert key_status(tx, old_id)[0] == "active"


def test_the_rollback_maps_retired_and_compromised_keys_to_revoked(tx, m2):
    _, _, _, old_id = approved_with_default_key(tx, m2)
    second_id, _ = second_key(tx, m2)
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: rotation"))
    tx.cur.execute(SET_STATUS, (second_id, "compromised", "TEST FIXTURE: leak"))
    tx.cur.execute(_without_tx_control(E5_1B_ROLLBACK))
    assert key_status(tx, old_id) == ("revoked", "TEST FIXTURE: rotation | rollback 20261129090000: retired -> revoked")
    assert key_status(tx, second_id)[0] == "revoked"
    tx.cur.execute("select pg_get_constraintdef(oid) from pg_constraint"
                   " where conname = 'knowledge_integrity_verifier_keys_status_chk'")
    assert "'retired'" not in tx.cur.fetchone()[0]
    tx.cur.execute(E5_1B_MIGRATION.read_text(encoding="utf-8"))      # re-apply: revoked stays revoked
    assert key_status(tx, old_id)[0] == "revoked"


def test_revoked_keys_can_still_be_marked_compromised_and_unknown_keys_are_refused(tx, m2):
    """agy round 3 gaps: revoked -> compromised is allowed (escalation); an unknown key id is refused."""
    _, _, _, old_id = approved_with_default_key(tx, m2)
    tx.cur.execute("select private.knowledge_revoke_verifier_key(%s, %s)", (old_id, "TEST FIXTURE: revoked"))
    tx.cur.execute(SET_STATUS, (old_id, "compromised", "TEST FIXTURE: compromise confirmed"))
    assert key_status(tx, old_id)[0] == "compromised"
    state, _ = refused(tx, lambda: tx.cur.execute(SET_STATUS, ("no-such-key", "retired", "TEST FIXTURE reason")))
    assert state == "P0002"


def test_after_a_rollback_and_re_apply_a_formerly_retired_key_is_no_baseline(tx, m2):
    """Rollback maps retired -> revoked (fail closed); after the re-apply the version needs D-REVIEW."""
    doc, _, chunk, old_id = approved_with_default_key(tx, m2)
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: rotation"))
    tx.cur.execute(_without_tx_control(E5_1B_ROLLBACK))
    tx.cur.execute("select to_regprocedure('private.knowledge_set_verifier_key_status(text,text,text)') is null")
    assert tx.cur.fetchone()[0] is True
    tx.cur.execute(E5_1B_MIGRATION.read_text(encoding="utf-8"))
    second_key(tx, m2)
    state, msg = refused(tx, reattest_report, tx, doc)
    assert state == CHECK_VIOLATION and "no_generation_bound_human_approval" in msg
    assert chunk not in retrieved(tx)


def test_two_consecutive_rotations_chain_to_the_original_human_approval(tx, m2):
    doc, _, chunk, old_id = approved_with_default_key(tx, m2)
    history = approval_history(tx, doc)
    tx.cur.execute(SET_STATUS, (old_id, "retired", "TEST FIXTURE: rotation 1"))
    k2_id, k2 = second_key(tx, m2)
    report = reattest_report(tx, doc)
    verify_with(m2, report, k2_id, k2)
    tx.cur.execute(RECORD, (doc, JUSTIFICATION))
    tx.cur.execute(SET_STATUS, (k2_id, "retired", "TEST FIXTURE: rotation 2"))
    assert problem(tx, doc) == "not_verified_under_current_pin"
    k3_id, k3 = second_key(tx, m2)
    report = reattest_report(tx, doc)
    verify_with(m2, report, k3_id, k3)
    tx.cur.execute(RECORD, (doc, JUSTIFICATION))
    assert problem(tx, doc) is None and chunk in retrieved(tx) and approval_history(tx, doc) == history
