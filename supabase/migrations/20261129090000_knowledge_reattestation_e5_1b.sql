-- RAG V1.5 M7 E5.1-b: owner re-attestation of an UNCHANGED approved version after a re-pin (local/CI only).
--
-- Problem (E5.1 §9 decision E5.1-b, E5.2-a/b): every pin change is a new generation (E5.2), so every approval made
-- under the old pin stops being admissible. The only way back was a new document version and a new expert review
-- (D-REVIEW), even when the stored text, the claim set the expert reviewed and the (empty) finding list are exactly the
-- same under the new pin. With no expert available (E4) that suspends the whole verified corpus at every extractor,
-- registry, code-digest or attestation-mode change.
--
-- Owner decision (Round 15, 2026-11-29): build the re-attestation path in an isolated branch. Its rule: a re-attested
-- version admits NOTHING the human expert did not already review. All of these must hold, checked in the database:
--   1. the version is approved with verified assurance, its source too (not archived/superseded, quarantined,
--      rejected or demo);
--   2. it is NOT admitted in the current generation (nothing to re-attest otherwise);
--   3. its latest human approval record (verified, decision approve, generation-stamped: never a pre-E5.2 NULL stamp)
--      reviewed a report of the SAME generation that had a `reproduced` verification and no `mismatch`, and that
--      report had ZERO findings (findings carry dispositions that are a human judgement; they never carry over);
--   4. the new report was recorded inside an owner re-attestation transaction, in the current generation and tuple,
--      is not stale (report_problem), has zero findings, and has the same document AND source snapshot as the
--      human-approved report (content-version binding);
--   5. the claim set under the current extractor is identical to the human-reviewed one (claim-set digest and count);
--   6. an independent `reproduced` verification of the new report exists in the current generation, by an active key
--      under the current attestation mode (the E7.1 verifier, unchanged), and no `mismatch`.
-- The re-attestation is an append-only row stamped with the current generation. It is admission for THIS generation
-- only: the next pin change suspends the version again (E5.2 unchanged), and it never touches the approval history.
--
-- Not changed: E2 / E7 / E7.1 gates for versions under review, E5.2 generation stamping and its rollback, E3 (a
-- re-attested version has no finding to contest), retrieval scope and tenant predicates, demo isolation, dev3-01.
-- Who: the database owner only (no client role, not service_role, not the verifier). Rollback: supabase/rollbacks/
-- 20261129090000_knowledge_reattestation_e5_1b.down.sql (re-attested versions are suspended again: fail-closed; the rows are kept under a new name).

-- ================================================================== tables (private, append-only)

create table private.knowledge_reattestation_requests (
  id bigint generated always as identity primary key,
  document_pk uuid not null references public.knowledge_documents (id),
  pin_generation bigint,
  requested_xact xid8 not null default pg_catalog.pg_current_xact_id(),
  requested_at timestamptz not null default clock_timestamp(),
  session_user_name text not null default session_user
);
create index knowledge_reatt_requests_doc_idx
  on private.knowledge_reattestation_requests (document_pk, requested_xact);

create table private.knowledge_reattestations (
  id bigint generated always as identity primary key,
  document_pk uuid not null references public.knowledge_documents (id),
  report_id uuid not null unique references public.knowledge_integrity_reports (id),
  report_sha256 text not null,
  verification_id bigint not null references public.knowledge_integrity_verifications (id),
  prior_approval_record_id uuid not null references public.knowledge_approval_records (id),
  prior_review_id uuid not null references public.knowledge_expert_reviews (id),
  prior_report_id uuid not null references public.knowledge_integrity_reports (id),
  prior_report_sha256 text not null,
  prior_pin_generation bigint not null,
  document_snapshot_sha256 text not null,
  source_snapshot_sha256 text not null,
  claim_set_digest text not null,
  claim_count integer not null,
  justification text not null,
  pin_generation bigint,
  recorded_at timestamptz not null default clock_timestamp(),
  recorded_xact xid8 not null default pg_catalog.pg_current_xact_id(),
  session_user_name text not null default session_user,
  constraint knowledge_reattestations_justification_chk check (length(btrim(justification)) between 20 and 2000),
  constraint knowledge_reattestations_not_self check (prior_report_id <> report_id)
);
create index knowledge_reatt_doc_idx on private.knowledge_reattestations (document_pk, pin_generation);

alter table private.knowledge_reattestation_requests enable row level security;
alter table private.knowledge_reattestations enable row level security;
revoke all on private.knowledge_reattestation_requests, private.knowledge_reattestations
  from public, anon, authenticated, service_role;

-- append-only for everyone, the owner included; the transaction id is the database's, never a supplied value
create or replace function private.knowledge_reattestation_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if tg_table_name = 'knowledge_reattestation_requests' then
      new.requested_xact := pg_catalog.pg_current_xact_id();
    else
      new.recorded_xact := pg_catalog.pg_current_xact_id();
    end if;
    new.session_user_name := session_user;
    return new;
  end if;
  raise exception '%: re-attestation evidence is append-only (% refused)', tg_table_name, tg_op using errcode = '42501';
end;
$$;
revoke all on function private.knowledge_reattestation_guard() from public, anon, authenticated, service_role;

create or replace function private.knowledge_reattestation_no_truncate()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  raise exception '%: re-attestation evidence cannot be truncated', tg_table_name using errcode = '42501';
end;
$$;
revoke all on function private.knowledge_reattestation_no_truncate() from public, anon, authenticated, service_role;

create trigger knowledge_reattestation_requests_guard
  before insert or update or delete on private.knowledge_reattestation_requests
  for each row execute function private.knowledge_reattestation_guard();
create trigger knowledge_reattestation_requests_no_truncate
  before truncate on private.knowledge_reattestation_requests
  for each statement execute function private.knowledge_reattestation_no_truncate();
create trigger knowledge_reattestations_guard
  before insert or update or delete on private.knowledge_reattestations
  for each row execute function private.knowledge_reattestation_guard();
create trigger knowledge_reattestations_no_truncate
  before truncate on private.knowledge_reattestations
  for each statement execute function private.knowledge_reattestation_no_truncate();
-- E5.2's trusted stamp (share-locks the pin row; any supplied value is ignored). Runs after the guard (name order).
create trigger knowledge_reattestation_requests_pin_generation
  before insert on private.knowledge_reattestation_requests
  for each row execute function private.knowledge_stamp_pin_generation();
create trigger knowledge_reattestations_pin_generation
  before insert on private.knowledge_reattestations
  for each row execute function private.knowledge_stamp_pin_generation();

-- ================================================================== verifier key status (owner decision E5.1-b-K)

-- E7 had two states: active and revoked. E5.1-b-K (Round 16) distinguishes:
--   active       signs now; its verifications count everywhere (E7 / E5.1 / E5.2 unchanged: they still require it)
--   retired      ordinary rotation: signs nothing new; its PAST verifications stay trusted as the human-approved
--                baseline of a re-attestation (the version is re-attested under the new key, no expert review)
--   revoked      signs nothing new; its past verifications are NOT trusted (E7's meaning; fixtures use it for
--                "key compromised"), so they cannot be a re-attestation baseline
--   compromised  explicit compromise: past verifications untrusted, same as revoked, and terminal
-- Anything else (a missing key row, an unknown state) is untrusted: every check lists the trusted states.
-- Transitions: active -> retired | revoked | compromised; retired | revoked -> compromised. Never back to active.
alter table public.knowledge_integrity_verifier_keys drop constraint knowledge_integrity_verifier_keys_status_chk;
alter table public.knowledge_integrity_verifier_keys add constraint knowledge_integrity_verifier_keys_status_chk
  check (status in ('active', 'retired', 'revoked', 'compromised') and (status = 'active') = (revoked_at is null));

create or replace function private.knowledge_verifier_key_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if not private.knowledge_m2_write_authorized('knowledge_integrity_verifier_keys') then
    raise exception 'verifier keys are registered, retired, revoked and marked compromised only by the owner'
      ' functions (% refused)', tg_op using errcode = '42501';
  end if;
  if tg_op = 'UPDATE' and not (
       ((old.status = 'active' and new.status in ('retired', 'revoked', 'compromised'))
        or (old.status in ('retired', 'revoked') and new.status = 'compromised'))
       and (new.key_id, new.public_key, new.label, new.registered_at) is not distinct from
           (old.key_id, old.public_key, old.label, old.registered_at)
       and (old.revoked_at is null or new.revoked_at is not distinct from old.revoked_at)) then
    raise exception 'a verifier key goes from active to retired, revoked or compromised, or from retired/revoked to'
      ' compromised; never back' using errcode = '42501';
  end if;
  if tg_op = 'DELETE' then
    raise exception 'verifier keys are never deleted (retire, revoke or mark compromised instead)' using errcode = '42501';
  end if;
  return coalesce(new, old);
end;
$$;
revoke all on function private.knowledge_verifier_key_guard() from public, anon, authenticated, service_role;

-- Owner only (no grant). SECURITY DEFINER for the M2 write marker, like E7's register / revoke.
create or replace function private.knowledge_set_verifier_key_status(p_key_id text, p_status text, p_reason text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_old text;
begin
  if p_status is null or p_status not in ('retired', 'compromised') then
    raise exception 'use retired (rotation) or compromised; revoke with private.knowledge_revoke_verifier_key'
      using errcode = '22023';
  end if;
  if p_reason is null or length(btrim(p_reason)) < 5 then
    raise exception 'a key status change needs a reason' using errcode = '22023';
  end if;
  select k.status into v_old from public.knowledge_integrity_verifier_keys k where k.key_id = p_key_id for update;
  if v_old is null then
    raise exception 'no verifier key %', p_key_id using errcode = 'P0002';
  end if;
  perform private.knowledge_m2_set_marker('knowledge_integrity_verifier_keys');
  update public.knowledge_integrity_verifier_keys
     set status = p_status, revoked_at = coalesce(revoked_at, pg_catalog.now()),
         revoked_reason = case when revoked_reason is null then p_reason
                               else revoked_reason || ' | ' || p_status || ': ' || p_reason end
   where key_id = p_key_id;
  perform private.knowledge_m2_set_marker(null);
end;
$$;
revoke all on function private.knowledge_set_verifier_key_status(text, text, text)
  from public, anon, authenticated, service_role;

-- ================================================================== the human approval a re-attestation chains to

-- The version's latest document approval record, when it is a verified, generation-stamped approval whose review
-- acknowledged a report of the same generation that was reproduced (and never found a mismatch). Null otherwise.
create or replace function private.knowledge_reattestation_prior(p_document_pk uuid)
returns table (approval_record_id uuid, review_id uuid, report_id uuid, report_sha256 text, pin_generation bigint,
               extractor_version text, document_snapshot_sha256 text, source_snapshot_sha256 text,
               claim_count integer, finding_count integer)
language sql
stable
set search_path = ''
as $$
  with latest as (
    select a.* from public.knowledge_approval_records a
     where a.entity_type = 'document' and a.document_pk = p_document_pk
     order by a.decided_at desc, a.recorded_xact desc, a.status_event_id desc
     limit 1
  )
  select a.id, a.review_id, r.id, r.report_sha256, r.pin_generation, r.extractor_version, r.document_snapshot_sha256,
         r.source_snapshot_sha256, r.claim_count, r.finding_count
    from latest a
    join public.knowledge_integrity_dispositions x
      on x.review_id = a.review_id and x.finding_id is null and x.disposition = 'report_reviewed'
    join public.knowledge_integrity_reports r
      on r.id = x.report_id and r.report_sha256 = x.report_sha256 and r.document_pk = p_document_pk
   where a.decision = 'approve' and a.assurance = 'verified' and a.review_id is not null
     and a.pin_generation is not null and r.pin_generation = a.pin_generation
     -- the reviewed report was reproduced in its own generation, for its own snapshot, extractor and registry, over
     -- the claim rows AS STORED NOW (an edit of the reviewed claims after the approval disqualifies it), by a key whose
     -- past signatures are still TRUSTED: active or retired (ordinary rotation). A revoked or compromised key, or any
     -- other state, disqualifies the baseline (owner decision E5.1-b-K, Round 16). The new report needs a fresh
     -- verification by an ACTIVE key anyway.
     and exists (select 1 from public.knowledge_integrity_verifications v
                   join public.knowledge_integrity_verifier_keys k
                     on k.key_id = v.key_id and k.status in ('active', 'retired')
                  where v.report_id = r.id and v.report_sha256 = r.report_sha256 and v.verdict = 'reproduced'
                    and v.pin_generation = r.pin_generation
                    and v.document_snapshot_sha256 = r.document_snapshot_sha256
                    and v.extractor_version = r.extractor_version and v.registry_digest = r.registry_digest
                    and v.claim_set_digest = private.knowledge_claim_set_digest(p_document_pk, r.extractor_version))
     and not exists (select 1 from public.knowledge_integrity_verifications v
                      where v.report_id = r.id and v.verdict = 'mismatch')
   order by r.recorded_at desc, r.id desc
   limit 1;
$$;
revoke all on function private.knowledge_reattestation_prior(uuid) from public, anon, authenticated, service_role;

-- Why `p_document_pk` cannot be re-attested before any report is written, or null (checks 1-3; owner-only).
create or replace function private.knowledge_reattestation_precondition_problem(p_document_pk uuid)
returns text
language plpgsql
stable
set search_path = ''
as $$
declare
  v_doc record;
  v_prior record;
begin
  select d.status::text as status, d.approval_assurance, s.status::text as source_status,
         s.approval_assurance as source_assurance
    into v_doc
    from public.knowledge_documents d join public.knowledge_sources s on s.source_id = d.source_id
   where d.id = p_document_pk;
  if not found then
    return 'not_found';
  end if;
  if v_doc.status <> 'approved' or v_doc.approval_assurance <> 'verified'
     or v_doc.source_status <> 'approved' or v_doc.source_assurance <> 'verified' then
    return 'not_an_approved_verified_version';
  end if;
  if private.knowledge_integrity_admission_problem(p_document_pk) is null then
    return 'already_admitted';
  end if;
  select * into v_prior from private.knowledge_reattestation_prior(p_document_pk);
  if v_prior.report_id is null then
    return 'no_generation_bound_human_approval';
  end if;
  if v_prior.finding_count <> 0 then
    return 'human_approved_report_had_findings';
  end if;
  return null;
end;
$$;
revoke all on function private.knowledge_reattestation_precondition_problem(uuid)
  from public, anon, authenticated, service_role;

-- ================================================================== step 1: the re-attestation report (owner)

-- The operator pipeline's report (same arguments as private.knowledge_record_integrity_report), for an APPROVED
-- version, written only after the preconditions hold and only without findings. The request row it writes is what
-- lets the report function (and later the verifier's input) accept an approved version, and only in this transaction.
create or replace function private.knowledge_record_reattestation_report(
  p_document_pk uuid, p_extractor_version text, p_review_version text, p_registry_version text,
  p_registry_digest text, p_findings jsonb, p_supported jsonb, p_limitations jsonb)
returns uuid
language plpgsql
set search_path = ''
as $$
declare
  v_problem text;
  v_prior record;
  v_source text;
begin
  -- lock order (both owner functions): pin row FOR SHARE, then the version FOR UPDATE, then its source FOR SHARE
  perform 1 from private.knowledge_integrity_policy where singleton for share;
  select d.source_id into v_source from public.knowledge_documents d where d.id = p_document_pk for update;
  perform 1 from public.knowledge_sources s where s.source_id = v_source for share;
  v_problem := private.knowledge_reattestation_precondition_problem(p_document_pk);
  if v_problem is not null then
    raise exception 'E5.1-b: document % cannot be re-attested (%): a new version and an expert review are needed'
      ' (D-REVIEW)', p_document_pk, v_problem using errcode = '23514';
  end if;
  -- content and claims are compared BEFORE anything is written (the claims of p_extractor_version are stored by the
  -- caller's extraction step, as for the ordinary report)
  select * into v_prior from private.knowledge_reattestation_prior(p_document_pk);
  if (v_prior.document_snapshot_sha256, v_prior.source_snapshot_sha256)
     is distinct from (private.knowledge_snapshot_sha256(private.knowledge_document_snapshot(p_document_pk)),
                       private.knowledge_snapshot_sha256(private.knowledge_source_snapshot(v_source))) then
    raise exception 'E5.1-b: content_changed: the version or its source is not the one the expert reviewed'
      using errcode = '23514';
  end if;
  if v_prior.claim_count <> (select count(*) from public.knowledge_claims c
                              where c.document_pk = p_document_pk and c.extractor_version = p_extractor_version)
     or private.knowledge_claim_set_digest(p_document_pk, p_extractor_version)
        is distinct from private.knowledge_claim_set_digest(p_document_pk, v_prior.extractor_version) then
    raise exception 'E5.1-b: claims_changed: the claim set under the current extractor is not the one the expert'
      ' reviewed: a new version and an expert review are needed (D-REVIEW)' using errcode = '23514';
  end if;
  if pg_catalog.jsonb_typeof(coalesce(p_findings, 'null')) <> 'array' then
    raise exception 'a report has a findings array' using errcode = '22023';
  end if;
  if pg_catalog.jsonb_array_length(p_findings) <> 0 then
    raise exception 'E5.1-b: the current review of document % raises % finding(s); re-attestation is only for'
      ' versions without findings: a new version and an expert review are needed (D-REVIEW)', p_document_pk,
      pg_catalog.jsonb_array_length(p_findings) using errcode = '23514';
  end if;
  insert into private.knowledge_reattestation_requests (document_pk) values (p_document_pk);
  return private.knowledge_record_integrity_report(p_document_pk, p_extractor_version, p_review_version,
    p_registry_version, p_registry_digest, p_findings, p_supported, p_limitations);
end;
$$;
revoke all on function private.knowledge_record_reattestation_report(uuid, text, text, text, text, jsonb, jsonb, jsonb)
  from public, anon, authenticated, service_role;

-- ================================================================== step 3: the re-attestation (owner)

-- After the independent verifier reproduced the re-attestation report (E7.1, unchanged), the owner records the
-- re-attestation. Every condition of the header is re-checked here, under the pin share lock and the version's row
-- lock (a concurrent pin change, approval of a successor or second re-attestation serializes with this one).
create or replace function private.knowledge_record_reattestation(p_document_pk uuid, p_justification text)
returns bigint
language plpgsql
set search_path = ''
as $$
declare
  v_pin record;
  v_report public.knowledge_integrity_reports;
  v_prior record;
  v_problem text;
  v_verification bigint;
  v_digest text;
  v_id bigint;
  v_source text;
begin
  if p_justification is null or length(btrim(p_justification)) not between 20 and 2000 then
    raise exception 'a re-attestation states why (20-2000 characters)' using errcode = '22023';
  end if;
  select * into v_pin from private.knowledge_integrity_policy where singleton for share;
  if v_pin.registry_digest is null or v_pin.extractor_code_digest is null or v_pin.attestation_mode is null
     or v_pin.generation is null then
    raise exception 'E5.1-b: the pin is not complete: nothing can be re-attested' using errcode = '42501';
  end if;
  select d.source_id into v_source from public.knowledge_documents d where d.id = p_document_pk for update;
  perform 1 from public.knowledge_sources s where s.source_id = v_source for share;
  v_problem := private.knowledge_reattestation_precondition_problem(p_document_pk);
  if v_problem is not null then
    raise exception 'E5.1-b: document % cannot be re-attested (%)', p_document_pk, v_problem using errcode = '23514';
  end if;
  v_report := private.knowledge_integrity_current_report(p_document_pk);
  if v_report.id is null or not exists (
       select 1 from private.knowledge_reattestation_requests q
        where q.document_pk = p_document_pk and q.requested_xact = v_report.recorded_xact) then
    raise exception 'E5.1-b: the latest report of document % is not a re-attestation report'
      ' (private.knowledge_record_reattestation_report)', p_document_pk using errcode = '23514';
  end if;
  v_problem := private.knowledge_integrity_report_problem(v_report);
  if v_problem is not null then
    raise exception 'E5.1-b: the re-attestation report cannot be relied on: %', v_problem using errcode = '23514';
  end if;
  if v_report.finding_count <> 0 then
    raise exception 'E5.1-b: the re-attestation report has findings' using errcode = '23514';
  end if;
  v_problem := private.knowledge_integrity_verification_problem(v_report);
  if v_problem is not null then
    raise exception 'E5.1-b: %', v_problem using errcode = '23514';
  end if;
  v_digest := private.knowledge_claim_set_digest(p_document_pk, v_report.extractor_version);
  select v.id into v_verification
    from public.knowledge_integrity_verifications v
    join public.knowledge_integrity_verifier_keys k on k.key_id = v.key_id and k.status = 'active'
   where v.report_id = v_report.id and v.report_sha256 = v_report.report_sha256 and v.verdict = 'reproduced'
     and v.document_snapshot_sha256 = v_report.document_snapshot_sha256
     and v.extractor_version = v_pin.extractor_version and v.extractor_code_digest = v_pin.extractor_code_digest
     and v.registry_digest = v_pin.registry_digest and v.pin_generation = v_pin.generation
     and (v.signature_checked_in_db or v_pin.attestation_mode = 'offline_signature_audit')
     and v.claim_set_digest = v_digest
   order by v.id desc
   limit 1
   for share of k;
  select * into v_prior from private.knowledge_reattestation_prior(p_document_pk);
  -- E5.1-b-K (agy round 3): share-lock the baseline's key and re-check it is still trusted UNDER the lock, so a
  -- concurrent retire -> compromised (which locks the key FOR UPDATE) serializes with this re-attestation
  perform 1 from public.knowledge_integrity_verifications v
    join public.knowledge_integrity_verifier_keys k on k.key_id = v.key_id and k.status in ('active', 'retired')
   where v.report_id = v_prior.report_id and v.verdict = 'reproduced' and v.pin_generation = v_prior.pin_generation
   for share of k;
  if not found then
    raise exception 'E5.1-b: the human-approved baseline is no longer signed by a trusted key' using errcode = '23514';
  end if;
  -- the same generation is allowed (E5.1-b-K: a key rotation suspends a version without a pin change; it is
  -- re-attested under the new key in the same generation)
  if v_prior.report_id = v_report.id or v_prior.pin_generation > v_report.pin_generation then
    raise exception 'E5.1-b: the re-attestation report must not be older than the human-approved one'
      using errcode = '23514';
  end if;
  if (v_prior.document_snapshot_sha256, v_prior.source_snapshot_sha256)
     is distinct from (v_report.document_snapshot_sha256, v_report.source_snapshot_sha256) then
    raise exception 'E5.1-b: content_changed: the version or its source is not the one the expert reviewed'
      using errcode = '23514';
  end if;
  if v_prior.claim_count <> v_report.claim_count
     or v_digest is distinct from private.knowledge_claim_set_digest(p_document_pk, v_prior.extractor_version) then
    raise exception 'E5.1-b: claims_changed: the claim set under the current extractor is not the one the expert'
      ' reviewed: a new version and an expert review are needed (D-REVIEW)' using errcode = '23514';
  end if;
  insert into private.knowledge_reattestations (document_pk, report_id, report_sha256, verification_id,
    prior_approval_record_id, prior_review_id, prior_report_id, prior_report_sha256, prior_pin_generation,
    document_snapshot_sha256, source_snapshot_sha256, claim_set_digest, claim_count, justification)
  values (p_document_pk, v_report.id, v_report.report_sha256, v_verification, v_prior.approval_record_id,
    v_prior.review_id, v_prior.report_id, v_prior.report_sha256, v_prior.pin_generation,
    v_report.document_snapshot_sha256, v_report.source_snapshot_sha256, v_digest, v_report.claim_count,
    p_justification)
  returning id into v_id;
  v_problem := private.knowledge_integrity_admission_problem(p_document_pk);
  if v_problem is not null then                                  -- defence in depth: never a dead re-attestation
    raise exception 'E5.1-b: the re-attestation does not admit document % (%)', p_document_pk, v_problem
      using errcode = '23514';
  end if;
  return v_id;
end;
$$;
revoke all on function private.knowledge_record_reattestation(uuid, text) from public, anon, authenticated, service_role;

-- ================================================================== the report path accepts the owner's request

create or replace function private.knowledge_record_integrity_report(
  p_document_pk uuid, p_extractor_version text, p_review_version text, p_registry_version text,
  p_registry_digest text, p_findings jsonb, p_supported jsonb, p_limitations jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_pin record;
  v_doc record;
  v_snap jsonb;
  v_src_snap jsonb;
  v_item jsonb;
  v_missing text;
  v_id uuid := gen_random_uuid();
  v_claims integer;
  v_findings jsonb := '[]'::jsonb;
  v_sha text;
begin
  select * into v_pin from private.knowledge_integrity_policy where singleton;
  if v_pin.registry_digest is null then
    raise exception 'the integrity policy is not pinned (private.knowledge_set_integrity_policy): no report is accepted'
      using errcode = '42501';
  end if;
  if (p_extractor_version, p_review_version, p_registry_version, p_registry_digest)
     is distinct from (v_pin.extractor_version, v_pin.review_version, v_pin.registry_version, v_pin.registry_digest) then
    raise exception 'the report was not produced with the pinned extractor, review and registry (% / % / % %)',
      v_pin.extractor_version, v_pin.review_version, v_pin.registry_version, v_pin.registry_digest using errcode = '23514';
  end if;
  if pg_catalog.jsonb_typeof(coalesce(p_findings, 'null')) <> 'array' or pg_catalog.jsonb_array_length(p_findings) > 2000
     or pg_catalog.jsonb_typeof(coalesce(p_supported, 'null')) <> 'array'
     or pg_catalog.jsonb_typeof(coalesce(p_limitations, 'null')) <> 'array' or pg_catalog.jsonb_array_length(p_limitations) = 0
     or exists (select 1 from pg_catalog.jsonb_array_elements(p_limitations) l
                 where pg_catalog.jsonb_typeof(l) <> 'string' or length(btrim(l #>> '{}')) < 10) then
    raise exception 'a report has findings and supported arrays and at least one stated limitation' using errcode = '22023';
  end if;
  -- the document version must still be under review; the share lock serializes with its approval
  select d.id, d.source_id, d.document_id, d.document_version, d.status, d.file_sha256, d.normalized_sha256 into v_doc
    from public.knowledge_documents d where d.id = p_document_pk for share;
  if not found then
    raise exception 'knowledge document % does not exist', p_document_pk using errcode = 'P0002';
  end if;
  -- E5.1-b: an APPROVED version gets a report only inside the owner's re-attestation transaction
  -- (private.knowledge_record_reattestation_report wrote a request row in THIS transaction) and only without findings
  if v_doc.status not in ('review_required', 'expert_review')
     and not (v_doc.status = 'approved' and pg_catalog.jsonb_array_length(p_findings) = 0
              and exists (select 1 from private.knowledge_reattestation_requests q
                           where q.document_pk = p_document_pk
                             and q.requested_xact = pg_catalog.pg_current_xact_id())) then
    raise exception 'knowledge document %: status is %; integrity reports are recorded before approval', p_document_pk,
      v_doc.status using errcode = '23514';
  end if;
  v_snap := private.knowledge_document_snapshot(p_document_pk);
  v_src_snap := private.knowledge_source_snapshot(v_doc.source_id);
  select count(*) into v_claims from public.knowledge_claims c
   where c.document_pk = p_document_pk and c.extractor_version = p_extractor_version;
  -- every stored claim the report names must be a claim of this version, recorded on the current chunk text
  for v_item in select e from pg_catalog.jsonb_array_elements(p_findings) e loop
    if pg_catalog.jsonb_typeof(v_item) <> 'object'
       or private.knowledge_integrity_finding_blocking(v_item ->> 'finding_type') is null
       or pg_catalog.jsonb_typeof(v_item -> 'claim_ids') is distinct from 'array'
       or pg_catalog.jsonb_typeof(coalesce(v_item -> 'reference_ids', '[]')) <> 'array'
       or length(coalesce(v_item ->> 'detail', '')) not between 1 and 2000 then
      raise exception 'a finding has a known finding_type, claim_ids, reference_ids and a detail' using errcode = '22023';
    end if;
    select x into v_missing from pg_catalog.jsonb_array_elements_text(v_item -> 'claim_ids') x
     where not exists (select 1 from public.knowledge_claims c join public.knowledge_chunks k on k.id = c.chunk_pk
                        where c.document_pk = p_document_pk and c.extractor_version = p_extractor_version
                          and c.claim_id = x and c.chunk_content_sha256 = k.content_sha256)
     limit 1;
    if v_missing is not null then
      raise exception 'finding names claim %, which is not a stored claim of this version and chunk text', v_missing
        using errcode = '23503';
    end if;
    v_findings := v_findings || pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object(
      'finding_type', v_item ->> 'finding_type',
      'needs_expert_review', private.knowledge_integrity_finding_blocking(v_item ->> 'finding_type'),
      'claim_ids', (select coalesce(pg_catalog.jsonb_agg(x order by x), '[]') from
                      (select distinct pg_catalog.jsonb_array_elements_text(v_item -> 'claim_ids') x) q),
      'reference_ids', (select coalesce(pg_catalog.jsonb_agg(x order by x), '[]') from
                          (select distinct pg_catalog.jsonb_array_elements_text(coalesce(v_item -> 'reference_ids', '[]')) x) q),
      'detail', v_item ->> 'detail'));
  end loop;
  if exists (select 1 from pg_catalog.jsonb_array_elements(p_supported) s
              where pg_catalog.jsonb_typeof(s) <> 'object' or length(coalesce(s ->> 'reference_id', '')) = 0
                 or not exists (select 1 from public.knowledge_claims c where c.document_pk = p_document_pk
                                  and c.extractor_version = p_extractor_version and c.claim_id = s ->> 'claim_id'
                                  and c.kind = 'assertion')) then
    raise exception 'a supported claim names a stored assertion claim of this version and the reference that supports it'
      using errcode = '22023';
  end if;
  -- completeness: no stored assertion and no unreadable claim may be left out
  select c.claim_id into v_missing from public.knowledge_claims c
   where c.document_pk = p_document_pk and c.extractor_version = p_extractor_version
     and ((c.kind = 'assertion' and c.status = 'extracted'
           and not exists (select 1 from pg_catalog.jsonb_array_elements(v_findings) f
                            where (f ->> 'needs_expert_review')::boolean and f -> 'claim_ids' ? c.claim_id)
           and not exists (select 1 from pg_catalog.jsonb_array_elements(p_supported) s where s ->> 'claim_id' = c.claim_id))
       or (c.status <> 'extracted'
           and not exists (select 1 from pg_catalog.jsonb_array_elements(v_findings) f
                            where f ->> 'finding_type' = 'unresolved_claim' and f -> 'claim_ids' ? c.claim_id)))
   order by c.claim_id limit 1;
  if v_missing is not null then
    raise exception 'the report omits stored claim % (an assertion needs a finding or a supporting reference; an'
      ' unreadable claim needs an unresolved_claim finding)', v_missing using errcode = '23514';
  end if;
  v_sha := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(pg_catalog.jsonb_build_object(
    'document_pk', p_document_pk, 'document_snapshot_sha256', private.knowledge_snapshot_sha256(v_snap),
    'source_snapshot_sha256', private.knowledge_snapshot_sha256(v_src_snap), 'extractor_version', p_extractor_version,
    'review_version', p_review_version, 'registry_version', p_registry_version, 'registry_digest', p_registry_digest,
    'claim_count', v_claims, 'findings', v_findings, 'supported', p_supported, 'limitations', p_limitations,
    'report_id', v_id)::text, 'UTF8')), 'hex');
  perform private.knowledge_m2_set_marker('knowledge_integrity_reports');
  insert into public.knowledge_integrity_reports (id, document_pk, source_id, document_id, document_version,
    document_snapshot_sha256, source_snapshot_sha256, file_sha256, normalized_sha256, chunk_manifest_sha256, chunk_count,
    extractor_version, review_version, registry_version, registry_digest, claim_count, finding_count, blocking_count,
    supported_claims, limitations, report_sha256, actor_role, session_user_name)
  values (v_id, p_document_pk, v_doc.source_id, v_doc.document_id, v_doc.document_version,
    private.knowledge_snapshot_sha256(v_snap), private.knowledge_snapshot_sha256(v_src_snap), v_doc.file_sha256,
    v_doc.normalized_sha256, v_snap -> 'chunks' ->> 'manifest_sha256', (v_snap -> 'chunks' ->> 'count')::integer,
    p_extractor_version, p_review_version, p_registry_version, p_registry_digest, v_claims,
    pg_catalog.jsonb_array_length(v_findings),
    (select count(*) from pg_catalog.jsonb_array_elements(v_findings) f where (f ->> 'needs_expert_review')::boolean),
    p_supported, p_limitations, v_sha, coalesce(nullif(current_setting('role', true), 'none'), session_user), session_user);
  perform private.knowledge_m2_set_marker('knowledge_integrity_findings');
  insert into public.knowledge_integrity_findings (report_id, finding_key, finding_type, needs_expert_review, claim_ids,
    reference_ids, detail, evidence)
  select v_id,
         pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to((f ->> 'finding_type') || '|' || (f -> 'claim_ids')::text
           || '|' || (f -> 'reference_ids')::text || '|' || (f ->> 'detail'), 'UTF8')), 'hex'),
         f ->> 'finding_type', (f ->> 'needs_expert_review')::boolean,
         array(select pg_catalog.jsonb_array_elements_text(f -> 'claim_ids')),
         array(select pg_catalog.jsonb_array_elements_text(f -> 'reference_ids')), f ->> 'detail',
         (select coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('claim_id', c.claim_id, 'chunk_id', c.chunk_id,
                   'span', pg_catalog.jsonb_build_array(c.span_start, c.span_end), 'raw_text', c.raw_text,
                   'parameter', c.parameter, 'chunk_content_sha256', c.chunk_content_sha256) order by c.claim_id), '[]')
            from public.knowledge_claims c
           where c.document_pk = p_document_pk and c.extractor_version = p_extractor_version
             and f -> 'claim_ids' ? c.claim_id)
    from (select distinct e as f from pg_catalog.jsonb_array_elements(v_findings) e) q;
  perform private.knowledge_m2_set_marker(null);
  return v_id;
end;
$$;
revoke all on function private.knowledge_record_integrity_report(uuid, text, text, text, text, jsonb, jsonb, jsonb)
  from public, anon, authenticated, service_role;
grant execute on function private.knowledge_record_integrity_report(uuid, text, text, text, text, jsonb, jsonb, jsonb)
  to service_role;

-- ================================================================== the verifier reads a re-attestation report

create or replace function knowledge_verifier.verification_input(p_report_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_report public.knowledge_integrity_reports;
  v_doc record;
  v_pin record;
begin
  perform private.knowledge_verifier_caller();
  select r.* into v_report from public.knowledge_integrity_reports r where r.id = p_report_id;
  select d.source_id, d.document_id, d.document_version, d.status into v_doc
    from public.knowledge_documents d where d.id = v_report.document_pk;
  -- E5.1-b: a re-attestation report of an approved version (its request row is of the report's transaction)
  if v_report.id is null
     or (v_doc.status::text not in ('review_required', 'expert_review')
         and not (v_doc.status::text = 'approved'
                  and exists (select 1 from private.knowledge_reattestation_requests q
                               where q.document_pk = v_report.document_pk
                                 and q.requested_xact = v_report.recorded_xact))) then
    raise exception 'no integrity report % of a version under review', p_report_id using errcode = 'P0002';
  end if;
  select * into v_pin from private.knowledge_integrity_policy where singleton;
  return pg_catalog.jsonb_build_object(
    'report', pg_catalog.jsonb_build_object('id', v_report.id, 'document_pk', v_report.document_pk,
      'report_sha256', v_report.report_sha256, 'document_snapshot_sha256', v_report.document_snapshot_sha256,
      'source_snapshot_sha256', v_report.source_snapshot_sha256, 'chunk_count', v_report.chunk_count,
      'extractor_version', v_report.extractor_version, 'registry_digest', v_report.registry_digest),
    'document_ref', v_doc.source_id || '/' || v_doc.document_id || '@' || v_doc.document_version,
    'pin', pg_catalog.jsonb_build_object('extractor_version', v_pin.extractor_version,
      'extractor_code_digest', v_pin.extractor_code_digest, 'registry_digest', v_pin.registry_digest),
    'chunks', coalesce((select pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('chunk_id', k.chunk_id,
        'content', k.content, 'content_sha256', k.content_sha256) order by k.ordinal, k.chunk_id)
      from public.knowledge_chunks k where k.document_pk = v_report.document_pk), '[]'::jsonb),
    'claims', coalesce((select pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object('claim_id', c.claim_id,
        'chunk_id', c.chunk_id, 'chunk_content_sha256', c.chunk_content_sha256, 'span_start', c.span_start,
        'span_end', c.span_end, 'kind', c.kind, 'status', c.status, 'parameter', c.parameter,
        'value_min', pg_catalog.trim_scale(c.value_min)::text, 'value_max', pg_catalog.trim_scale(c.value_max)::text,
        'unit', c.unit, 'dimension', c.dimension, 'date_iso', pg_catalog.to_char(c.date_iso, 'YYYY-MM-DD'),
        'stage', c.stage, 'scope_tags', pg_catalog.to_jsonb(c.scope_tags)) order by c.claim_id collate "C")
      from public.knowledge_claims c
     where c.document_pk = v_report.document_pk and c.extractor_version = v_report.extractor_version), '[]'::jsonb));
end;
$$;
revoke all on function knowledge_verifier.verification_input(uuid) from public, anon, authenticated, service_role;
grant execute on function knowledge_verifier.verification_input(uuid) to knowledge_integrity_verifier;

-- ================================================================== admission: approval OR re-attestation (full check)

create or replace function private.knowledge_integrity_admission_problem(p_document_pk uuid)
returns text
language plpgsql
stable
set search_path = ''
as $$
declare
  v_pin record;
  v_report public.knowledge_integrity_reports;
begin
  select * into v_pin from private.knowledge_integrity_policy where singleton;
  if v_pin.registry_digest is null or v_pin.extractor_code_digest is null or v_pin.attestation_mode is null
     or v_pin.generation is null then
    return 'policy_not_pinned';
  end if;
  v_report := private.knowledge_integrity_current_report(p_document_pk);
  if v_report.id is null then
    return 'no_report';
  end if;
  if (v_report.extractor_version, v_report.review_version, v_report.registry_version, v_report.registry_digest)
     is distinct from (v_pin.extractor_version, v_pin.review_version, v_pin.registry_version, v_pin.registry_digest) then
    return 'report_not_under_current_pin';
  end if;
  if v_report.pin_generation is null then
    return 'generation_missing';
  end if;
  if v_report.pin_generation <> v_pin.generation then
    return 'report_from_earlier_generation';
  end if;
  if private.knowledge_integrity_report_problem(v_report) is not null then
    return 'report_stale';
  end if;
  if private.knowledge_chunk_hash_problem(p_document_pk) is not null then
    return 'chunk_hash_inconsistent';
  end if;
  if exists (select 1 from public.knowledge_integrity_verifications v
              where v.report_id = v_report.id and v.verdict = 'mismatch') then
    return 'verification_mismatch';
  end if;
  if not exists (
       select 1
         from public.knowledge_integrity_verifications v
         join public.knowledge_integrity_verifier_keys k on k.key_id = v.key_id and k.status = 'active'
        where v.report_id = v_report.id and v.report_sha256 = v_report.report_sha256 and v.verdict = 'reproduced'
          and v.document_snapshot_sha256 = v_report.document_snapshot_sha256
          and v.extractor_version = v_pin.extractor_version
          and v.extractor_code_digest = v_pin.extractor_code_digest
          and v.registry_digest = v_pin.registry_digest
          and v.pin_generation = v_pin.generation
          and (v.signature_checked_in_db or v_pin.attestation_mode = 'offline_signature_audit')
          and v.claim_set_digest = private.knowledge_claim_set_digest(p_document_pk, v_report.extractor_version)) then
    return 'not_verified_under_current_pin';
  end if;
  -- E5.1-b: an owner re-attestation of THIS report in the CURRENT generation stands in for a new approval (it chains
  -- to the human approval of the same content and claim set: private.knowledge_record_reattestation)
  if exists (select 1 from private.knowledge_reattestations t
              where t.report_id = v_report.id and t.report_sha256 = v_report.report_sha256
                and t.document_pk = p_document_pk and t.pin_generation = v_pin.generation) then
    return null;
  end if;
  if not exists (
       select 1
         from public.knowledge_approval_records a
         join public.knowledge_integrity_dispositions x
           on x.review_id = a.review_id and x.report_id = v_report.id and x.finding_id is null
          and x.disposition = 'report_reviewed' and x.report_sha256 = v_report.report_sha256
        where a.entity_type = 'document' and a.document_pk = p_document_pk and a.decision = 'approve'
          and a.assurance = 'verified') then
    return 'approval_not_bound_to_report';
  end if;
  -- the SAME approval record (one that acknowledged this report) must be of the current generation
  if not exists (
       select 1
         from public.knowledge_approval_records a
         join public.knowledge_integrity_dispositions x
           on x.review_id = a.review_id and x.report_id = v_report.id and x.finding_id is null
          and x.disposition = 'report_reviewed' and x.report_sha256 = v_report.report_sha256
        where a.entity_type = 'document' and a.document_pk = p_document_pk and a.decision = 'approve'
          and a.assurance = 'verified' and a.pin_generation = v_pin.generation) then
    return 'approval_from_earlier_generation';
  end if;
  return null;
end;
$$;
revoke all on function private.knowledge_integrity_admission_problem(uuid) from public, anon, authenticated, service_role;

-- ================================================================== admission: the one indexed definition (20261127090000)

create or replace function private.knowledge_admitted_document_pks()
returns setof uuid
language sql
stable
security definer
set search_path = ''
as $$
  with pin as (
    select p.* from private.knowledge_integrity_policy p
     where p.singleton and p.registry_digest is not null and p.extractor_code_digest is not null
       and p.attestation_mode is not null
  )
  select d.id
    from public.knowledge_documents d
    join public.knowledge_sources s on s.source_id = d.source_id and s.status = 'approved'
     and s.approval_assurance = 'verified'
   cross join pin
   cross join lateral (select r.id, r.report_sha256, r.extractor_version, r.review_version, r.registry_version,
                              r.registry_digest, r.pin_generation
                         from public.knowledge_integrity_reports r where r.document_pk = d.id
                        order by r.recorded_at desc, r.id desc limit 1) r
   where d.status = 'approved' and d.approval_assurance = 'verified'
     and not private.knowledge_read_blocked()
     and r.pin_generation = pin.generation
     and (r.extractor_version, r.review_version, r.registry_version, r.registry_digest)
         = (pin.extractor_version, pin.review_version, pin.registry_version, pin.registry_digest)
     and not exists (select 1 from public.knowledge_integrity_verifications v
                      where v.report_id = r.id and v.verdict = 'mismatch')
     and exists (select 1 from public.knowledge_integrity_verifications v
                   join public.knowledge_integrity_verifier_keys k on k.key_id = v.key_id and k.status = 'active'
                  where v.report_id = r.id and v.report_sha256 = r.report_sha256 and v.verdict = 'reproduced'
                    and v.pin_generation = pin.generation and v.extractor_code_digest = pin.extractor_code_digest
                    and v.extractor_version = pin.extractor_version and v.registry_digest = pin.registry_digest
                    and (v.signature_checked_in_db or pin.attestation_mode = 'offline_signature_audit'))
     and (exists (select 1 from public.knowledge_approval_records a
                    join public.knowledge_integrity_dispositions x
                      on x.review_id = a.review_id and x.report_id = r.id and x.finding_id is null
                     and x.disposition = 'report_reviewed' and x.report_sha256 = r.report_sha256
                   where a.entity_type = 'document' and a.document_pk = d.id and a.decision = 'approve'
                     and a.assurance = 'verified' and a.pin_generation = pin.generation)
          -- E5.1-b: or an owner re-attestation of this report in this generation
          or exists (select 1 from private.knowledge_reattestations t
                      where t.report_id = r.id and t.report_sha256 = r.report_sha256 and t.document_pk = d.id
                        and t.pin_generation = pin.generation));
$$;
revoke all on function private.knowledge_admitted_document_pks() from public, anon, authenticated, service_role;
-- authenticated: only through the chunks policy and the E5.2 helper (it returns document ids, never text; the ids of
-- versions a caller cannot see stay unusable: every read of a document goes through its own policy).
grant execute on function private.knowledge_admitted_document_pks() to authenticated, service_role;
