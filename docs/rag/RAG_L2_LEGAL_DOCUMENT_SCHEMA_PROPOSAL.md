# L2 legal-document schema — PROPOSAL (not a migration, not applied anywhere)

Status: design for owner review (D-C2). The SQL below lives in a docs file on purpose: it is not under
`supabase/migrations/`, no CI job applies it, and nothing was run on hosted or local databases.

## 1. What exists (M3, H-C) and what is missing

| Need | Today | Proposal |
|---|---|---|
| Số hiệu | free text in `document_version` / `title` | `legal_number text` (+ unique per source when set) |
| Ngày ban hành | `published_at` (also used for "published") | `issued_on date` (as printed; `published_at` stays the web publication date) |
| Ngày hiệu lực / hết hiệu lực | `effective_from`, `effective_to` | unchanged |
| Cơ quan ban hành | `knowledge_sources.owner` + publisher registry (H-C) | unchanged |
| Thay thế toàn bộ | `supersedes_document_pk` + atomic archive on approval (M3) | unchanged |
| Sửa đổi, bổ sung một phần | — | `knowledge_document_amendments` (below) |
| Lịch sử phiên bản | chain of `supersedes_document_pk` + `document_version` | a read view that walks the chain (below) |
| Trạng thái pháp lý | derived ad hoc in queries | `knowledge_document_legal_state` view (below) |

## 2. Proposed SQL (for review)

```sql
-- PROPOSAL ONLY. Would need: a migration file + manifest entry, M2 freeze coverage (the new columns and the
-- amendment rows must be covered by the expert-review hash), RLS tests, and an upgrade test.
alter table public.knowledge_documents
  add column legal_number text,
  add column issued_on date,
  add constraint knowledge_documents_legal_number_chk
    check (legal_number is null or btrim(legal_number) <> ''),
  add constraint knowledge_documents_issued_chk
    check (issued_on is null or effective_from is null or issued_on <= effective_from);
create unique index knowledge_documents_legal_number_uq
  on public.knowledge_documents (source_id, legal_number, document_version) where legal_number is not null;

-- A document that amends PART of another one (sửa đổi, bổ sung / bãi bỏ một phần). Full replacement keeps
-- using supersedes_document_pk; this table never archives anything.
create table public.knowledge_document_amendments (
  amending_document_pk uuid not null references public.knowledge_documents(id) on delete restrict,
  amended_document_pk  uuid not null references public.knowledge_documents(id) on delete restrict,
  relation text not null check (relation in ('amends', 'partially_repeals', 'corrects')),
  sections text[] not null check (cardinality(sections) > 0),   -- section paths of the amended document
  effective_from date not null,
  evidence_note text not null check (btrim(evidence_note) <> ''),  -- where the amending text says so
  recorded_by uuid not null references auth.users(id) on delete restrict,
  recorded_at timestamptz not null default now(),
  primary key (amending_document_pk, amended_document_pk, relation),
  check (amending_document_pk <> amended_document_pk)
);
alter table public.knowledge_document_amendments enable row level security;
-- read: same visibility as the amended document (platform or same tenant); write: only through a
-- SECURITY DEFINER transition function, like the M1 status transitions (no direct INSERT/UPDATE/DELETE grant).

create view public.knowledge_document_legal_state with (security_invoker = true) as
select d.id,
       case
         -- only an APPROVED successor already in force supersedes (a future one leaves d in force until then)
         when exists (select 1 from public.knowledge_documents s
                       where s.supersedes_document_pk = d.id and s.status = 'approved'
                         and (s.effective_from is null or s.effective_from <= current_date)) then 'superseded'
         when d.effective_to is not null and d.effective_to < current_date then 'expired'
         when d.effective_from is not null and d.effective_from > current_date then 'not_yet_in_force'
         -- only an APPROVED amending document in force changes d (a draft / rejected one must not hide sections)
         when exists (select 1 from public.knowledge_document_amendments a
                        join public.knowledge_documents am on am.id = a.amending_document_pk
                       where a.amended_document_pk = d.id and a.effective_from <= current_date
                         and am.status = 'approved') then 'in_force_partially_amended'
         else 'in_force'
       end as legal_state
  from public.knowledge_documents d;
```

## 3. Retrieval and citation rules that come with it
- `superseded`, `expired`, `not_yet_in_force`: never retrieved (already true through M3 admission).
- `in_force_partially_amended`: chunks whose `section_path` is in an amendment's `sections` are NOT admitted;
  the amending document's own chunks answer instead. Other sections stay citable, and the citation shows
  "đã được sửa đổi một phần bởi <legal_number>".
- An answer never presents a non-`in_force*` document as current; answer-time re-validation (E5) re-reads the state.

## 4. Tests required before any migration
1. A superseded / expired / future version is not retrieved and not citable (existing M3 tests + the view).
2. A partly amended document: amended sections excluded, others admitted, label shown; a draft, rejected or
   not-yet-effective amending / superseding document changes nothing (#109 re-review N1).
3. Amendment rows are frozen with the version under expert review (M2 hash) and cannot be written directly.
4. RLS: a tenant cannot see amendments of another tenant's documents; anon reads nothing.
5. Upgrade test from a seeded base (`migration_upgrade.sh`): existing rows unchanged, new columns null.
