-- Rollback for migrations/20261129090000_knowledge_reattestation_e5_1b.sql. Not in migrations/: run by hand, in ONE transaction, then
--   supabase migration repair --status reverted 20261129090000
-- Effect: fail-closed. Every version admitted only by a re-attestation is suspended again (the E5.2 rule: a new
-- version and an expert review). The four functions get their earlier definitions back, verbatim. The evidence is
-- KEPT: both tables are renamed with a `_rb<UTC timestamp>` suffix (with their indexes and identity sequences; their
-- foreign keys are dropped, the values stay), so a
-- re-apply starts with empty tables and can never revive a re-attestation recorded before the rollback.

begin;

drop function private.knowledge_record_reattestation(uuid, text);
drop function private.knowledge_record_reattestation_report(uuid, text, text, text, text, jsonb, jsonb, jsonb);
drop function private.knowledge_reattestation_precondition_problem(uuid);
drop function private.knowledge_reattestation_prior(uuid);
drop function private.knowledge_set_verifier_key_status(text, text, text);

-- E5.1-b-K: E7 knows only active / revoked. Fail-closed mapping: retired and compromised keys become revoked (no
-- trust for new or past signatures), keeping revoked_at and the reason trail; then E7's constraint and guard return.
alter table public.knowledge_integrity_verifier_keys disable trigger knowledge_integrity_verifier_keys_guard;
update public.knowledge_integrity_verifier_keys
   set status = 'revoked', revoked_reason = revoked_reason || ' | rollback 20261129090000: ' || status || ' -> revoked'
 where status in ('retired', 'compromised');
alter table public.knowledge_integrity_verifier_keys enable trigger knowledge_integrity_verifier_keys_guard;
alter table public.knowledge_integrity_verifier_keys drop constraint knowledge_integrity_verifier_keys_status_chk;
alter table public.knowledge_integrity_verifier_keys add constraint knowledge_integrity_verifier_keys_status_chk
  check (status in ('active', 'revoked') and (status = 'active') = (revoked_at is null));
create or replace function private.knowledge_verifier_key_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if not private.knowledge_m2_write_authorized('knowledge_integrity_verifier_keys') then
    raise exception 'verifier keys are registered and revoked only by the owner functions (% refused)', tg_op
      using errcode = '42501';
  end if;
  if tg_op = 'UPDATE' and not (old.status = 'active' and new.status = 'revoked'
      and (new.key_id, new.public_key, new.label, new.registered_at) is not distinct from
          (old.key_id, old.public_key, old.label, old.registered_at)) then
    raise exception 'a verifier key only goes from active to revoked' using errcode = '42501';
  end if;
  if tg_op = 'DELETE' then
    raise exception 'verifier keys are never deleted (revoke instead)' using errcode = '42501';
  end if;
  return coalesce(new, old);
end;
$$;
revoke all on function private.knowledge_verifier_key_guard() from public, anon, authenticated, service_role;

-- the earlier definitions, verbatim (E2 20261113210000, E7.1 20261114090000, E5.2 20261120120000, 20261127090000)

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
  if v_doc.status not in ('review_required', 'expert_review') then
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
  if v_report.id is null or v_doc.status::text not in ('review_required', 'expert_review') then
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
     and exists (select 1 from public.knowledge_approval_records a
                   join public.knowledge_integrity_dispositions x
                     on x.review_id = a.review_id and x.report_id = r.id and x.finding_id is null
                    and x.disposition = 'report_reviewed' and x.report_sha256 = r.report_sha256
                  where a.entity_type = 'document' and a.document_pk = d.id and a.decision = 'approve'
                    and a.assurance = 'verified' and a.pin_generation = pin.generation);
$$;
revoke all on function private.knowledge_admitted_document_pks() from public, anon, authenticated, service_role;
-- authenticated: only through the chunks policy and the E5.2 helper (it returns document ids, never text; the ids of
-- versions a caller cannot see stay unusable: every read of a document goes through its own policy).
grant execute on function private.knowledge_admitted_document_pks() to authenticated, service_role;

-- the kept evidence takes no new rows; its E5.2 stamp triggers go, so the E5.2 rollback can still drop its stamp function
drop trigger knowledge_reattestations_pin_generation on private.knowledge_reattestations;
drop trigger knowledge_reattestation_requests_pin_generation on private.knowledge_reattestation_requests;

do $$
declare
  v_suffix text := '_rb' || pg_catalog.to_char(pg_catalog.clock_timestamp() at time zone 'UTC', 'YYMMDDHH24MISSUS');
  v_table text;
  v_rel record;
begin
  foreach v_table in array array['knowledge_reattestations', 'knowledge_reattestation_requests'] loop
    for v_rel in
      select c.relname, c.relkind
        from pg_catalog.pg_class c
       where c.relnamespace = 'private'::regnamespace
         and (c.oid in (select i.indexrelid from pg_catalog.pg_index i
                         where i.indrelid = ('private.' || v_table)::regclass)
              or c.oid in (select d.objid from pg_catalog.pg_depend d
                            where d.refobjid = ('private.' || v_table)::regclass and d.classid = 'pg_class'::regclass
                              and d.deptype in ('a', 'i')
                              and exists (select 1 from pg_catalog.pg_class s where s.oid = d.objid and s.relkind = 'S')))
    loop
      if v_rel.relkind = 'S' then
        execute pg_catalog.format('alter sequence private.%I rename to %I', v_rel.relname, v_rel.relname || v_suffix);
      else
        execute pg_catalog.format('alter index private.%I rename to %I', v_rel.relname, v_rel.relname || v_suffix);
      end if;
    end loop;
    -- the kept rows are evidence by value: their foreign keys go, so an earlier layer's rollback can drop its tables
    for v_rel in
      select c.conname as relname, 'f'::"char" as relkind from pg_catalog.pg_constraint c
       where c.conrelid = ('private.' || v_table)::regclass and c.contype = 'f'
    loop
      execute pg_catalog.format('alter table private.%I drop constraint %I', v_table, v_rel.relname);
    end loop;
    execute pg_catalog.format('alter table private.%I rename to %I', v_table, v_table || v_suffix);
  end loop;
end;
$$;

commit;
