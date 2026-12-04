"""Drift check and owner-approved restore for the HTX-DEMO-001 demo data.

Round 21. The demo accounts' passwords are public (#111), so anyone can edit the demo cooperative.
Before a demonstration this tool shows what changed since the seeded baseline and, only after the
owner approves, puts the demo rows back. It never builds a new dataset and never touches anything
outside the demo cooperative.

    cd backend          # SUPABASE_URL / SUPABASE_DB_URL set EXPLICITLY (backend/.env points at hosted)
    python ../scripts/demo/demo_data_drift.py snapshot --out ../.tmp/demo-baseline/htx-demo-001.json
    python ../scripts/demo/demo_data_drift.py diff --baseline ../.tmp/demo-baseline/htx-demo-001.json
    python ../scripts/demo/demo_data_drift.py restore --baseline <file>                 # DRY RUN (default)
    python ../scripts/demo/demo_data_drift.py restore --baseline <file> --apply --confirm <sha256[:12]> --refresh-plan-out <private-receipt>
    python ../scripts/demo/demo_data_drift.py refresh --baseline <file> --refresh-plan <private-receipt> --api-url <backend URL>
    # hosted (any command): --hosted-ref <project ref> --approval-ref <owner approval>
    # hosted apply/refresh: --approval-file <owner-supplied private JSON outside the repo>

THE BASELINE is a snapshot (read-only, canonical JSON with a sha256 bound to the organization id
and database endpoint) of every row of the demo cooperative, taken right after the seed and
accepted by the owner. Because the passwords are
public, the live data may already hold someone's edits, and a snapshot would make them the
baseline: `snapshot` therefore runs the seed's `--verify` and a plan check (farms, plots, areas and
seasons exactly the seed plan's; every activity carries a demo tag; nothing soft-deleted; only the
demo accounts are members) and refuses to write unless both pass (`--accept-anomalies` records
  them in the file instead). The owner reviews and accepts the file by its sha256; the plan check
  cannot prove that tagged activity quantities were never edited. The seed alone cannot be the
baseline: the 2026-10-29 rows on hosted were written by an older script, and the seed skips them.
`diff` compares the live rows with it, table by table, by primary key:
* NEW      a row that is not in the baseline (someone added it);
* MISSING  a baseline row that is gone (deleted; a soft delete shows as MODIFIED `deleted_at`);
* MODIFIED a row whose columns differ (the changed columns, old -> new, are printed).
Columns that change on every write (`updated_at`, `row_version`, `server_received_at`) are ignored.
Carbon results and stored recommendations are DERIVED: they are reported, never restored.
After a restore, recalculate affected seasons through POST /v1/carbon/calculate and refresh
recommendations separately. Re-running the seed is NOT enough: it skips seasons with any
succeeded Carbon calculation, including one made from edited data.

RESTORE locks the demo graph and runs every statement in ONE serializable transaction: MODIFIED rows get their baseline values back,
MISSING rows are re-inserted with their baseline id; NEW rows are only listed unless
`--delete-new` is given. FK children are checked before every deletion so no cascade changes an
unplanned row. The default is a dry run that executes the plan and rolls it back, so it
proves the plan applies. `--apply` needs `--confirm` with the baseline's sha256 prefix (the owner
names the exact baseline) and, on hosted, an independent approval file plus the project/review refs.
DATA RESTORED does not mean DERIVED REFRESHED. A private receipt tracks both states separately.

SAFETY
* Scope: every query starts from the organization HTX-DEMO-001; restore refuses unless the seed's
  preflight passes (only the two demo accounts are members, every farm is FARM-DEMO-*) and the
  baseline's organization id is the live one. A restore never writes a row outside that scope.
* Refuses a non-local Supabase without `--hosted-ref` / `--approval-ref`, even read-only.
* Never prints passwords or tokens; the snapshot holds demo rows and the two demo accounts' ids.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_SEED_PATH = Path(__file__).resolve().with_name("seed_demo_farm_data.py")
_spec = importlib.util.spec_from_file_location("seed_demo_farm_data", _SEED_PATH)
seed = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("seed_demo_farm_data", seed)
_spec.loader.exec_module(seed)

FORMAT = "agricarbon-demo-baseline/2"
REFRESH_FORMAT = "agricarbon-demo-derived-refresh/1"
ORG_CODE = seed.ORG_CODE
#: Written by triggers on every update: never a difference.
VOLATILE = frozenset({"updated_at", "row_version", "server_received_at"})

_FARMS = "select id from public.farms where cooperative_id = %(org)s"
_PLOTS = f"select id from public.plots where farm_id in ({_FARMS})"
_SEASONS = f"select id from public.crop_seasons where plot_id in ({_PLOTS})"
_BATCHES = f"select id from public.production_batches where crop_season_id in ({_SEASONS})"
_ACTIVITIES = f"select id from public.activities where production_batch_id in ({_BATCHES})"

#: Restorable tables, parents first (insert/update order; deletes run in reverse), with the
#: scope that keeps every query inside the demo cooperative.
TABLES: tuple[tuple[str, str], ...] = (
    ("organizations", "id = %(org)s"),
    ("organization_memberships", "organization_id = %(org)s"),
    ("farms", "cooperative_id = %(org)s"),
    ("farm_members", f"farm_id in ({_FARMS})"),
    ("plots", f"farm_id in ({_FARMS})"),
    ("crop_seasons", f"plot_id in ({_PLOTS})"),
    ("production_batches", f"crop_season_id in ({_SEASONS})"),
    ("activities", f"production_batch_id in ({_BATCHES})"),
    *((t, f"activity_id in ({_ACTIVITIES})") for t in (
        "seeding_events", "fertilizer_applications", "irrigation_events", "pesticide_applications",
        "fuel_usages", "straw_management_events", "harvest_events")),
)
#: Derived by the Carbon Engine / M05 rules: compared, never written by this tool.
DERIVED: tuple[tuple[str, str], ...] = (
    ("carbon_calculations", f"production_batch_id in ({_BATCHES})"),
    ("season_recommendations", f"crop_season_id in ({_SEASONS})"),
)
RESTORABLE = tuple(t for t, _ in TABLES)


# ------------------------------------------------------------------------------- pure functions

def canonical(value: Any) -> Any:
    """JSON-stable form: sorted keys, numbers as JSON gives them, nothing else changed."""
    return json.loads(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str))


def target_id(db_url: str) -> str:
    """Bind a baseline to one database endpoint without recording credentials."""
    parsed = urlparse(db_url)
    return f"{parsed.hostname}:{parsed.port or 5432}"


def baseline_sha256(tables: Mapping[str, Any], organization_id: str, target: str) -> str:
    payload = {"format": FORMAT, "organization_code": ORG_CODE,
               "organization_id": organization_id, "target": target, "tables": tables}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def row_key(row: Mapping[str, Any], pk: Sequence[str]) -> str:
    return "|".join(str(row.get(c)) for c in pk)


@dataclass
class TableDrift:
    table: str
    pk: tuple[str, ...]
    new: list[dict[str, Any]] = field(default_factory=list)
    missing: list[dict[str, Any]] = field(default_factory=list)
    #: (baseline row, live row, {column: (baseline, live)})
    modified: list[tuple[dict[str, Any], dict[str, Any], dict[str, tuple[Any, Any]]]] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not (self.new or self.missing or self.modified)


def diff_table(table: str, pk: Sequence[str], baseline: Iterable[Mapping[str, Any]],
               live: Iterable[Mapping[str, Any]]) -> TableDrift:
    """NEW / MISSING / MODIFIED rows of one table, by primary key; volatile columns ignored. A
    column present on one side only (a migration added it) differs only when its value is set."""
    base = {row_key(r, pk): dict(r) for r in baseline}
    now = {row_key(r, pk): dict(r) for r in live}
    out = TableDrift(table, tuple(pk))
    for key in sorted(now.keys() - base.keys()):
        out.new.append(now[key])
    for key in sorted(base.keys() - now.keys()):
        out.missing.append(base[key])
    for key in sorted(base.keys() & now.keys()):
        b, n = base[key], now[key]
        changes = {c: (b.get(c), n.get(c)) for c in sorted(set(b) | set(n))
                   if c not in VOLATILE and b.get(c) != n.get(c)}
        if changes:
            out.modified.append((b, n, changes))
    return out


def describe(table: str, row: Mapping[str, Any]) -> str:
    """A human label for a row: natural keys where the table has them, else the id."""
    for col in ("farm_code", "plot_code", "season_code", "batch_code", "organization_code"):
        if row.get(col):
            return f"{col}={row[col]}"
    if table == "activities":
        return f"{row.get('activity_type')} {row.get('occurred_at')} ({str(row.get('note') or '')[:40]})"
    if "user_id" in row:
        return f"user_id={row['user_id']}"
    return f"id={row.get('id') or row.get('activity_id')}"


@dataclass(frozen=True)
class Statement:
    table: str
    action: str          # update | insert | delete
    label: str
    sql: str
    params: tuple[Any, ...]


def restore_plan(drifts: Mapping[str, TableDrift], columns: Mapping[str, Sequence[str]], *,
                 delete_new: bool) -> list[Statement]:
    """Statements that put every restorable table back to the baseline. `columns` = the
    writable (non-generated) columns of each table on the live database. Optional deletes run
    children first, then inserts and updates run parents first. This also handles a row recreated
    with a different id but the same unique natural key."""
    plan: list[Statement] = []
    if delete_new:
        for table in reversed(RESTORABLE):
            d = drifts.get(table)
            if d is None:
                continue
            for live in d.new:
                cond = " and ".join(f"{c} = %s" for c in d.pk)
                plan.append(Statement(table, "delete", describe(table, live),
                                      f"delete from public.{table} where {cond}", tuple(live[c] for c in d.pk)))
    for table in RESTORABLE:
        d = drifts.get(table)
        if d is None:
            continue
        cols = list(columns[table])
        for base, _live, changes in d.modified:
            writable = [c for c in changes if c in cols and c not in d.pk]
            if not writable:
                continue
            sets = ", ".join(f"{c} = (s.r).{c}" for c in writable)
            plan.append(Statement(table, "update", f"{describe(table, base)}: {', '.join(writable)}",
                                  f"update public.{table} t set {sets} from (select jsonb_populate_record("
                                  f"null::public.{table}, %s::jsonb) as r) s where " +
                                  " and ".join(f"t.{c} = (s.r).{c}" for c in d.pk),
                                  (json.dumps(base, ensure_ascii=False),)))
        for base in d.missing:
            present = [c for c in cols if c in base]
            plan.append(Statement(table, "insert", describe(table, base),
                                  f"insert into public.{table} ({', '.join(present)}) select "
                                  + ", ".join(f"(s.r).{c}" for c in present)
                                  + f" from (select jsonb_populate_record(null::public.{table}, %s::jsonb) as r) s",
                                  (json.dumps(base, ensure_ascii=False),)))
    return plan


def seasons_to_recompute(drifts: Mapping[str, TableDrift], baseline: Mapping[str, Any],
                         live: Mapping[str, Any] | None = None) -> list[str]:
    """Conservative union of seasons touched through either the old or current FK graph.

    A new activity may belong to a newly created batch, and an activity may have been moved
    between batches. Looking only at baseline relationships misses both. Plot/season/batch edits
    can also change Carbon inputs without changing an activity row.
    """
    from collections import defaultdict

    current = live or baseline
    farm_plots: dict[str, set[str]] = defaultdict(set)
    plot_seasons: dict[str, set[str]] = defaultdict(set)
    batch_seasons: dict[str, set[str]] = defaultdict(set)
    activity_batches: dict[str, set[str]] = defaultdict(set)
    for source in (baseline, current):
        for row in source.get("plots", []):
            farm_plots[row["farm_id"]].add(row["id"])
        for row in source.get("crop_seasons", []):
            plot_seasons[row["plot_id"]].add(row["id"])
        for row in source.get("production_batches", []):
            batch_seasons[row["id"]].add(row["crop_season_id"])
        for row in source.get("activities", []):
            activity_batches[row["id"]].add(row["production_batch_id"])

    touched: set[str] = set()
    for table in RESTORABLE[RESTORABLE.index("farms"):]:
        d = drifts.get(table)
        if d is None:
            continue
        rows = [*d.new, *d.missing, *(b for b, _n, _c in d.modified), *(n for _b, n, _c in d.modified)]
        for row in rows:
            if table == "farms":
                for plot_id in farm_plots[row["id"]]:
                    touched.update(plot_seasons[plot_id])
            elif table == "plots":
                touched.update(plot_seasons[row["id"]])
            elif table == "crop_seasons":
                touched.add(row["id"])
            elif table == "production_batches":
                touched.update(batch_seasons[row["id"]])
            else:
                aid = row.get("id") if table == "activities" else row.get("activity_id")
                batches = {row["production_batch_id"]} if table == "activities" else activity_batches[aid]
                for batch_id in batches:
                    touched.update(batch_seasons[batch_id])
    return sorted(touched)


DEMO_TAGS = (seed.BASE_TAG, seed.TAG)


def plan_check(tables: Mapping[str, Sequence[Mapping[str, Any]]], accounts: Mapping[str, str] | None = None
               ) -> list[str]:
    """Anomalies of a would-be baseline against the seed plan. The demo passwords are public, so
    the live data may already hold someone's edits; a snapshot must not turn them into the
    baseline. Checks: farms, plots (and areas) and seasons are exactly the plan's; every activity
    carries a demo tag; nothing is soft-deleted; only the two demo accounts are members."""
    out: list[str] = []
    farm_code = {r["id"]: r.get("farm_code") for r in tables.get("farms", [])}
    plot_code = {r["id"]: r.get("plot_code") for r in tables.get("plots", [])}
    want_farms = {f.code for f in seed.FARMS}
    have_farms = set(farm_code.values())
    out += [f"farm not in the seed plan: {c}" for c in sorted(have_farms - want_farms, key=str)]
    out += [f"farm of the seed plan missing: {c}" for c in sorted(want_farms - have_farms)]
    want_plots = {p.code: p for p in seed.PLOTS}
    for r in tables.get("plots", []):
        plan = want_plots.get(r.get("plot_code"))
        if plan is None or farm_code.get(r.get("farm_id")) != plan.farm:
            out.append(f"plot not in the seed plan: {r.get('plot_code')} on {farm_code.get(r.get('farm_id'))}")
        elif r.get("area_ha") is not None and abs(float(r["area_ha"]) - plan.area_ha) > 1e-6:
            out.append(f"plot area differs from the plan: {r['plot_code']} {r['area_ha']} != {plan.area_ha}")
        if r.get("deleted_at"):
            out.append(f"plot soft-deleted: {r.get('plot_code')}")
    out += [f"plot of the seed plan missing: {c}" for c in sorted(set(want_plots) - set(plot_code.values()))]
    want_seasons = {(s.plot, s.code) for s in seed.full_plan()}
    have_seasons = {(plot_code.get(r.get("plot_id")), r.get("season_code")) for r in tables.get("crop_seasons", [])}
    out += [f"season not in the seed plan: {p} {c}" for p, c in sorted(have_seasons - want_seasons, key=str)]
    out += [f"season of the seed plan missing: {p} {c}" for p, c in sorted(want_seasons - have_seasons)]
    untagged = [r for r in tables.get("activities", []) if not str(r.get("note") or "").startswith(DEMO_TAGS)]
    if untagged:
        out.append(f"{len(untagged)} activit{'y' if len(untagged) == 1 else 'ies'} without a demo tag "
                   f"(added by someone, not by a seed)")
    deleted = [r for r in tables.get("activities", []) if r.get("deleted_at")]
    if deleted:
        out.append(f"{len(deleted)} activit{'y' if len(deleted) == 1 else 'ies'} soft-deleted")
    if accounts is not None:
        demo_ids = set(accounts.values())
        others = [r for r in tables.get("organization_memberships", []) if r.get("user_id") not in demo_ids]
        if others:
            out.append(f"{len(others)} organization member(s) are not the demo accounts")
        extra = [r for r in tables.get("farm_members", [])
                 if r.get("user_id") != accounts.get(seed.FARMER_EMAIL) or farm_code.get(r.get("farm_id")) != seed.FARMER_FARM]
        if extra:
            out.append(f"{len(extra)} farm member link(s) besides the demo farmer on {seed.FARMER_FARM}")
    return out


# ----------------------------------------------------------------------------------------- database

def primary_key(cur: Any, table: str) -> tuple[str, ...]:
    cur.execute("""select a.attname from pg_index i
                   join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
                   where i.indrelid = %s::regclass and i.indisprimary order by array_position(i.indkey, a.attnum)""",
                (f"public.{table}",))
    return tuple(r[0] for r in cur.fetchall())


def writable_columns(cur: Any, table: str) -> list[str]:
    cur.execute("""select attname from pg_attribute where attrelid = %s::regclass and attnum > 0
                   and not attisdropped and attgenerated = '' order by attnum""", (f"public.{table}",))
    return [r[0] for r in cur.fetchall()]


def fetch(cur: Any, table: str, scope: str, org_id: str) -> list[dict[str, Any]]:
    cur.execute(f"select to_jsonb(t) from public.{table} t where {scope}", {"org": org_id})
    return [canonical(r[0]) for r in cur.fetchall()]


def read_all(cur: Any, org_id: str) -> dict[str, list[dict[str, Any]]]:
    return {t: fetch(cur, t, scope, org_id) for t, scope in (*TABLES, *DERIVED)}


def lock_tenant_rows(cur: Any, org_id: str) -> None:
    """Freeze the existing demo graph before comparing it with the baseline.

    Parent row FOR UPDATE locks also block inserts into their FK children (which request KEY
    SHARE), so a new activity/detail cannot appear after the plan is formed. A concurrent update
    that won before these locks causes a serialization failure instead of an unsafe stale plan.
    """
    for table, scope in TABLES:
        cur.execute(f"select 1 from public.{table} t where {scope} for update of t", {"org": org_id})
        cur.fetchall()


def delete_dependents(cur: Any, table: str, row: Mapping[str, Any]) -> list[str]:
    """Find every remaining FK child, including derived and non-demo tables.

    PostgreSQL CASCADE/SET NULL must never silently change a child outside this restore plan.
    This catalog check runs immediately before each DELETE, after planned child deletes.
    """
    from psycopg import sql

    cur.execute("""select child_ns.nspname, child.relname,
                          array_agg(child_att.attname order by fk.ord),
                          array_agg(parent_att.attname order by fk.ord)
                   from pg_constraint c
                   join pg_class child on child.oid = c.conrelid
                   join pg_namespace child_ns on child_ns.oid = child.relnamespace
                   cross join lateral unnest(c.conkey, c.confkey) with ordinality
                       as fk(child_num, parent_num, ord)
                   join pg_attribute child_att on child_att.attrelid = c.conrelid
                       and child_att.attnum = fk.child_num
                   join pg_attribute parent_att on parent_att.attrelid = c.confrelid
                       and parent_att.attnum = fk.parent_num
                   where c.contype = 'f' and c.confrelid = %s::regclass
                   group by c.oid, child_ns.nspname, child.relname""", (f"public.{table}",))
    references = cur.fetchall()
    blockers = []
    for schema, child, child_cols, parent_cols in references:
        if any(col not in row for col in parent_cols):
            blockers.append(f"{schema}.{child} (baseline lacks referenced columns)")
            continue
        clause = sql.SQL(" and ").join(sql.SQL("{} = %s").format(sql.Identifier(col)) for col in child_cols)
        query = sql.SQL("select exists(select 1 from {}.{} where {})").format(
            sql.Identifier(schema), sql.Identifier(child), clause)
        cur.execute(query, tuple(row[col] for col in parent_cols))
        if cur.fetchone()[0]:
            blockers.append(f"{schema}.{child}")
    return blockers


def org_id_of(cur: Any) -> str | None:
    cur.execute("select id::text from public.organizations where organization_code = %s", (ORG_CODE,))
    row = cur.fetchone()
    return row[0] if row else None


def load_baseline(path: Path) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("format") != FORMAT:
        sys.exit(f"refusing: {path} is not a {FORMAT} file")
    if doc.get("organization_code") != ORG_CODE:
        sys.exit(f"refusing: baseline is not for {ORG_CODE}")
    if baseline_sha256(doc["tables"], doc["organization_id"], doc["target"]) != doc["sha256"]:
        sys.exit(f"refusing: {path} was changed after it was written (sha256 mismatch)")
    return doc


def check_owner_approval(path: Path | None, baseline_path: Path, doc: Mapping[str, Any],
                         approval_ref: str | None) -> str | None:
    """Require an owner-supplied attestation separate from the baseline for hosted apply."""
    if path is None:
        return "hosted apply needs --approval-file supplied by the owner"
    if path.resolve() == baseline_path.resolve() or path.resolve().is_relative_to(seed.ROOT.resolve()):
        return "approval file must be separate from the baseline and outside the repository"
    try:
        approval = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "approval file cannot be read as JSON"
    expected = {"approved_sha256": doc["sha256"], "organization_code": ORG_CODE,
                "organization_id": doc["organization_id"], "target": doc["target"],
                "approval_ref": approval_ref}
    if any(approval.get(key) != value for key, value in expected.items()):
        return "approval file does not match the baseline, target and approval reference"
    if not approval.get("approved_by") or not approval.get("approved_at"):
        return "approval file needs approved_by and approved_at"
    return None


def api_status(method: str, url: str, token: str,
               payload: Mapping[str, Any] | None = None) -> tuple[int | None, dict[str, Any] | None]:
    """One authenticated API call. No automatic retry of a mutation and no token in output."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(url, data=body, method=method,
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=45) as response:
            body = json.loads(response.read())
            return response.status, body if isinstance(body, dict) else None
    except HTTPError as exc:
        exc.close()
        return exc.code, None
    except (URLError, ValueError):
        return None, None


def refresh_one(season_id: str, api_url: str, token: str, call: Any = api_status) -> dict[str, Any]:
    """Refresh actual Carbon first, then M05; verify both through their read endpoints."""
    from urllib.parse import quote

    root = api_url.rstrip("/") + "/v1"
    season = quote(season_id, safe="")
    carbon, posted = call("POST", root + "/carbon/calculate", token,
                          {"crop_season_id": season_id, "water_regime_scenario": "as_recorded"})
    carbon_read, stored = (call("GET", root + f"/crop-seasons/{season}/carbon?scenario=as_recorded", token)
                           if carbon is not None and 200 <= carbon < 300 else (None, None))
    readiness, current = (call("GET", root + f"/crop-seasons/{season}/carbon/readiness", token)
                          if carbon_read is not None and 200 <= carbon_read < 300 else (None, None))
    recommendations, generated = call("POST", root + f"/crop-seasons/{season}/recommendations/generate", token)
    recommendations_read, listed = (call("GET", root + f"/crop-seasons/{season}/recommendations", token)
                                    if recommendations is not None and 200 <= recommendations < 300 else (None, None))
    calc_id = posted.get("calculation_id") if isinstance(posted, dict) else None
    current_hash = current.get("input_hash") if isinstance(current, dict) else None
    stored_hash = stored.get("input_hash") if isinstance(stored, dict) else None
    generated_items = generated.get("items") if isinstance(generated, dict) else None
    listed_items = listed.get("items") if isinstance(listed, dict) else None
    rec_ids_match = (isinstance(generated_items, list) and isinstance(listed_items, list) and
                     {item.get("id") for item in generated_items if isinstance(item, dict)} ==
                     {item.get("id") for item in listed_items if isinstance(item, dict)})
    complete = (all(status is not None and 200 <= status < 300 for status in
                    (carbon, carbon_read, readiness, recommendations, recommendations_read))
                and bool(calc_id) and isinstance(stored, dict) and stored.get("calculation_id") == calc_id
                and bool(current_hash) and current_hash == stored_hash and rec_ids_match)
    return {"carbon_post": carbon, "carbon_get": carbon_read, "readiness_get": readiness,
            "recommendations_post": recommendations, "recommendations_get": recommendations_read,
            "calculation_id": calc_id, "current_input_hash": current_hash,
            "recommendation_ids": [item.get("id") for item in generated_items if isinstance(item, dict)]
            if isinstance(generated_items, list) else [],
            "complete": complete}


def compare(cur: Any, org_id: str, doc: Mapping[str, Any],
            live: Mapping[str, Any] | None = None) -> dict[str, TableDrift]:
    live = live if live is not None else read_all(cur, org_id)
    return {t: diff_table(t, primary_key(cur, t), doc["tables"].get(t, []), live[t])
            for t, _ in (*TABLES, *DERIVED)}


def print_drift(drifts: Mapping[str, TableDrift], *, limit: int = 20) -> int:
    total = 0
    for table, d in drifts.items():
        derived = table not in RESTORABLE
        n = len(d.new) + len(d.missing) + len(d.modified)
        total += 0 if derived else n
        flag = " (derived: reported, never restored)" if derived else ""
        print(f"  {table}: new={len(d.new)} missing={len(d.missing)} modified={len(d.modified)}{flag}")
        for kind, rows in (("NEW", d.new), ("MISSING", d.missing)):
            for row in rows[:limit]:
                print(f"    {kind:8} {describe(table, row)}")
        for base, _live, changes in d.modified[:limit]:
            shown = "; ".join(f"{c}: {b!r} -> {n!r}" for c, (b, n) in list(changes.items())[:6])
            print(f"    MODIFIED {describe(table, base)}: {shown}")
        if n > limit * 3:
            print(f"    ... {n} rows in all")
    return total


# ---------------------------------------------------------------------------------------------- main

def _connect_target(args: argparse.Namespace) -> tuple[str, bool]:
    from infrastructure.config import load_settings

    settings = load_settings()
    url, _ = settings.require_supabase()
    db_url = settings.supabase_db_url or ""
    local = seed.check_target(url, db_url, args.hosted_ref, args.approval_ref)
    print(f"target: {urlparse(url).hostname} ({'local' if local else 'HOSTED, approval ' + args.approval_ref})")
    return db_url, local


def cmd_snapshot(cur: Any, org_id: str, args: argparse.Namespace, target: str) -> int:
    tables = read_all(cur, org_id)
    print("seed --verify:")
    verified = seed.verify(cur, org_id) == 0
    anomalies = plan_check(tables, seed.demo_accounts(cur))
    print(f"plan check: {len(anomalies)} anomal{'y' if len(anomalies) == 1 else 'ies'}"
          + "".join(f"\n  - {a}" for a in anomalies[:40]))
    if (anomalies or not verified) and not args.accept_anomalies:
        print("SNAPSHOT REFUSED (nothing written): the live data does not look like the seeded dataset. "
              "Inspect it first; a baseline taken now would keep those edits. --accept-anomalies records them.")
        return 1
    digest = baseline_sha256(tables, org_id, target)
    doc = {"format": FORMAT, "organization_code": ORG_CODE, "organization_id": org_id, "target": target,
           "taken_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "sha256": digest,
           "seed_verify": "PASS" if verified else "FAIL", "plan_anomalies": anomalies,
           "counts": {t: len(rows) for t, rows in tables.items()}, "tables": tables}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists() and not args.overwrite:
        sys.exit(f"refusing: {args.out} exists (a baseline is never replaced silently; --overwrite)")
    args.out.write_text(json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1), encoding="utf-8")
    print("  " + ", ".join(f"{t}={n}" for t, n in doc["counts"].items()))
    print(f"SNAPSHOT {args.out} sha256 {digest} (the owner accepts it as the baseline by this hash)")
    return 0


def cmd_diff(cur: Any, org_id: str, doc: Mapping[str, Any]) -> int:
    if doc["organization_id"] != org_id:
        print(f"DRIFT: the live {ORG_CODE} has a different id than the baseline (re-created?)")
        return 3
    live = read_all(cur, org_id)
    drifts = compare(cur, org_id, doc, live)
    total = print_drift(drifts)
    recompute = seasons_to_recompute(drifts, doc["tables"], live)
    if recompute:
        print(f"  seasons affected ({len(recompute)}): " + ", ".join(recompute))
    print("NO DRIFT" if total == 0 else f"DRIFT: {total} restorable row(s) differ from baseline {doc['sha256'][:12]}")
    return 0 if total == 0 else 3


def cmd_restore(conn: Any, cur: Any, org_id: str, doc: Mapping[str, Any], args: argparse.Namespace,
                *, local: bool) -> int:
    lock_tenant_rows(cur, org_id)
    accounts = seed.demo_accounts(cur)
    _org, problems = seed.preflight(cur, accounts)
    if doc["organization_id"] != org_id:
        problems.append("the baseline belongs to another organization id")
    if problems:
        print("RESTORE REFUSED (nothing written): " + "; ".join(problems))
        return 1
    if args.apply and not (args.confirm and doc["sha256"].startswith(args.confirm) and len(args.confirm) >= 12):
        print(f"RESTORE REFUSED: --apply needs --confirm <first 12+ chars of the baseline sha256 {doc['sha256'][:12]}>")
        return 1
    if args.apply and not local:
        approval_error = check_owner_approval(args.approval_file, args.baseline, doc, args.approval_ref)
        if approval_error:
            print(f"RESTORE REFUSED: {approval_error}")
            return 1
    live = read_all(cur, org_id)
    drifts = compare(cur, org_id, doc, live)
    plan = restore_plan(drifts, {t: writable_columns(cur, t) for t in RESTORABLE}, delete_new=args.delete_new)
    kept_new = 0 if args.delete_new else sum(len(drifts[t].new) for t in RESTORABLE)
    print(f"=== restore to baseline {doc['sha256'][:12]} {'(APPLY)' if args.apply else '(DRY RUN: executed, rolled back)'} ===")
    for st in plan:
        if st.action == "delete":
            delete_row = next((r for r in drifts[st.table].new if describe(st.table, r) == st.label
                         and tuple(r[c] for c in drifts[st.table].pk) == st.params), None)
            if delete_row is None:
                conn.rollback()
                print(f"RESTORE FAILED (rolled back): delete target was not in scoped drift: {st.table}")
                return 1
            blockers = delete_dependents(cur, st.table, delete_row)
            if blockers:
                conn.rollback()
                print(f"RESTORE REFUSED (rolled back): deleting {st.table} would affect FK children "
                      + ", ".join(blockers))
                return 1
        cur.execute(st.sql, st.params)
        print(f"  {st.action:6} {st.table}: {st.label} [{cur.rowcount}]")
        if cur.rowcount != 1:
            conn.rollback()
            print(f"RESTORE FAILED (rolled back, nothing written): {st.action} {st.table} touched {cur.rowcount} rows")
            return 1
    if kept_new:
        print(f"  {kept_new} NEW row(s) kept (listed by `diff`; --delete-new removes them)")
    after = read_all(cur, org_id)
    residual_drifts = compare(cur, org_id, doc, after)
    residual = sum(len(d.new) * (not args.delete_new) + len(d.missing) + len(d.modified)
                   for t, d in residual_drifts.items() if t in RESTORABLE)
    if residual != kept_new:
        conn.rollback()
        print(f"RESTORE FAILED (rolled back): {residual - kept_new} row(s) still differ after the plan")
        return 1
    recompute = seasons_to_recompute(drifts, doc["tables"], live)
    remaining_seasons = {r["id"] for r in after["crop_seasons"]}
    refresh_seasons = [sid for sid in recompute if sid in remaining_seasons]
    removed_seasons = [sid for sid in recompute if sid not in remaining_seasons]
    derived_drift = sum(len(d.new) + len(d.missing) + len(d.modified)
                        for table, d in residual_drifts.items() if table not in RESTORABLE)
    plan_path = args.refresh_plan_out
    if args.apply and not local and (refresh_seasons or derived_drift) and plan_path is None:
        conn.rollback()
        print("RESTORE REFUSED (rolled back): hosted apply with derived work needs --refresh-plan-out")
        return 1
    if plan_path and (plan_path.resolve() == args.baseline.resolve() or
                      (not local and plan_path.resolve().is_relative_to(seed.ROOT.resolve()))):
        conn.rollback()
        print("RESTORE REFUSED (rolled back): refresh plan must be separate from baseline and outside repo on hosted")
        return 1
    refresh_doc = {"format": REFRESH_FORMAT, "baseline_sha256": doc["sha256"],
                   "organization_code": ORG_CODE, "organization_id": org_id, "target": doc["target"],
                   "affected_season_ids": refresh_seasons, "removed_season_ids": removed_seasons,
                   "derived_drift_count": derived_drift, "data_status": "pending_commit",
                   "derived_status": "pending" if refresh_seasons or derived_drift else "unchanged",
                   "results": {}}
    if args.apply:
        if plan_path:
            try:
                plan_path.parent.mkdir(parents=True, exist_ok=True)
                with plan_path.open("x", encoding="utf-8") as out:
                    json.dump(refresh_doc, out, indent=2)
            except OSError as exc:
                conn.rollback()
                print(f"RESTORE REFUSED (rolled back): cannot create private refresh plan ({type(exc).__name__})")
                return 1
        conn.commit()
        refresh_doc["data_status"] = "partial" if kept_new else "restored"
        if plan_path:
            try:
                plan_path.write_text(json.dumps(refresh_doc, indent=2), encoding="utf-8")
            except OSError as exc:
                print(f"DATA COMMITTED but refresh plan still says pending_commit ({type(exc).__name__}); "
                      "verify the database before any refresh")
                return 2
        print(f"DATA {'PARTIALLY RESTORED' if kept_new else 'RESTORED'}: {len(plan)} statement(s); "
              f"approval {args.approval_ref or 'local'}")
        if refresh_seasons or derived_drift:
            print("DERIVED REFRESH PENDING: Carbon and recommendations are not certified current")
        else:
            print("DERIVED UNCHANGED: no affected surviving seasons or derived row drift detected")
    else:
        conn.rollback()
        print(f"DRY RUN OK: {len(plan)} statement(s) apply cleanly; nothing written")
    if refresh_seasons:
        print(f"  ACTION REQUIRED: recalculate {len(refresh_seasons)} season(s) with POST /v1/carbon/calculate; "
              "re-running the seed skips existing succeeded results. Refresh stored recommendations separately.")
        for season_id in refresh_seasons:
            print(f"    season_id={season_id}")
    if removed_seasons:
        print(f"  {len(removed_seasons)} affected season(s) were removed by the restore; do not call refresh for them")
        for season_id in removed_seasons:
            print(f"    removed_season_id={season_id}")
    return 0


def cmd_refresh(conn: Any, cur: Any, org_id: str, doc: Mapping[str, Any], args: argparse.Namespace,
                *, local: bool) -> int:
    """Run the owner-approved API refresh from a private post-restore manifest."""
    path = args.refresh_plan
    if path is None:
        print("REFRESH REFUSED: --refresh-plan is required")
        return 1
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("REFRESH REFUSED: cannot read refresh plan JSON")
        return 1
    if (plan.get("format") != REFRESH_FORMAT or plan.get("baseline_sha256") != doc["sha256"]
            or plan.get("organization_code") != ORG_CODE or plan.get("organization_id") != org_id
            or plan.get("target") != doc["target"] or plan.get("data_status") != "restored"):
        print("REFRESH REFUSED: plan is not a committed, complete restore for this baseline and target")
        return 1
    if not local:
        approval_error = check_owner_approval(args.approval_file, args.baseline, doc, args.approval_ref)
        if approval_error or path.resolve().is_relative_to(seed.ROOT.resolve()):
            print("REFRESH REFUSED: owner approval and a private plan outside the repo are required")
            return 1
    api = urlparse(args.api_url or "")
    if api.scheme not in ("http", "https") or not api.hostname or (
            api.hostname not in seed.LOCAL_HOSTS and
            (api.scheme != "https" or not args.hosted_ref or args.hosted_ref not in api.hostname)):
        print("REFRESH REFUSED: --api-url must be local or match the approved HTTPS hosted ref")
        return 1
    token = os.environ.get("DEMO_REFRESH_BEARER_TOKEN")
    if not token:
        print("REFRESH REFUSED: DEMO_REFRESH_BEARER_TOKEN is required in the process environment")
        return 1
    season_ids = plan.get("affected_season_ids")
    if not isinstance(season_ids, list) or not all(isinstance(sid, str) for sid in season_ids):
        print("REFRESH REFUSED: plan has no valid season id list")
        return 1
    cur.execute("""select s.id::text from public.crop_seasons s
                   join public.plots p on p.id = s.plot_id
                   join public.farms f on f.id = p.farm_id
                   where s.id = any(%s::uuid[]) and f.cooperative_id = %s""", (season_ids, org_id))
    scoped_ids = {row[0] for row in cur.fetchall()}
    if scoped_ids != set(season_ids):
        print("REFRESH REFUSED: a season is missing or outside the demo cooperative")
        return 1
    conn.rollback()  # release the read transaction before HTTP calls
    results = plan.get("results")
    if not isinstance(results, dict):
        print("REFRESH REFUSED: invalid result map in plan")
        return 1
    for season_id in season_ids:
        if results.get(season_id, {}).get("complete") is True:
            continue
        result = refresh_one(season_id, args.api_url, token)
        if result["complete"]:
            from uuid import UUID

            try:
                calc_id = str(UUID(result["calculation_id"]))
                rec_ids = [str(UUID(value)) for value in result["recommendation_ids"]]
            except (TypeError, ValueError, AttributeError):
                result["complete"] = False
            else:
                cur.execute("""select input_hash from public.carbon_calculations
                               where id = %s::uuid and crop_season_id = %s::uuid
                                 and scenario = 'actual' and status = 'succeeded'""",
                            (calc_id, season_id))
                db_row = cur.fetchone()
                result["carbon_db_verified"] = bool(db_row and db_row[0] == result["current_input_hash"])
                if rec_ids:
                    cur.execute("""select count(*) from public.season_recommendations
                                   where crop_season_id = %s::uuid and id = any(%s::uuid[])""",
                                (season_id, rec_ids))
                    result["recommendations_db_verified"] = cur.fetchone()[0] == len(set(rec_ids))
                else:
                    result["recommendations_db_verified"] = True
                result["complete"] = (result["carbon_db_verified"] and result["recommendations_db_verified"])
                conn.rollback()  # release each read transaction before the next HTTP mutation
        results[season_id] = result
        plan["derived_status"] = "pending"
        try:
            temporary = path.with_name(path.name + ".writing")
            temporary.write_text(json.dumps(plan, indent=2), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as exc:
            print(f"REFRESH INCOMPLETE: could not save result for {season_id} ({type(exc).__name__})")
            return 2
        print(f"  season_id={season_id}: Carbon POST/GET/readiness "
              f"{result['carbon_post']}/{result['carbon_get']}/{result['readiness_get']}; "
              f"M05 POST/GET {result['recommendations_post']}/{result['recommendations_get']}; "
              f"target DB verified={result.get('carbon_db_verified', False) and result.get('recommendations_db_verified', False)}")
    completed = all(results.get(sid, {}).get("complete") is True for sid in season_ids)
    plan["derived_status"] = ("review_required" if completed and plan.get("derived_drift_count")
                              else "refreshed_via_api" if completed else "failed")
    temporary = path.with_name(path.name + ".writing")
    temporary.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    if not completed:
        print("DERIVED REFRESH FAILED OR INCOMPLETE; data rows remain restored, review per-season statuses")
        return 2
    if plan["derived_status"] == "review_required":
        print("DERIVED API REFRESHED; other derived drift still requires owner review")
        return 2
    print("DERIVED REFRESHED VIA API: Carbon and M05 read-after-write passed for every listed season")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("snapshot", "diff", "restore", "refresh"))
    parser.add_argument("--out", type=Path, help="snapshot: where to write the baseline")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--accept-anomalies", action="store_true",
                        help="snapshot: write it although seed --verify fails or the plan check finds anomalies")
    parser.add_argument("--baseline", type=Path, help="diff/restore: the owner-accepted baseline file")
    parser.add_argument("--apply", action="store_true", help="restore: commit (default: dry run)")
    parser.add_argument("--confirm", help="restore --apply: the baseline sha256 prefix (12+ chars)")
    parser.add_argument("--delete-new", action="store_true", help="restore: also delete rows not in the baseline")
    parser.add_argument("--hosted-ref")
    parser.add_argument("--approval-ref")
    parser.add_argument("--approval-file", type=Path, help="hosted apply: separate owner attestation JSON outside the repo")
    parser.add_argument("--refresh-plan-out", type=Path, help="restore apply: private JSON receipt for API refresh")
    parser.add_argument("--refresh-plan", type=Path, help="refresh: private JSON receipt from restore apply")
    parser.add_argument("--api-url", help="refresh: backend base URL, without /v1")
    args = parser.parse_args(argv)
    if args.command == "snapshot" and not args.out:
        parser.error("snapshot needs --out")
    if args.command != "snapshot" and not args.baseline:
        parser.error(f"{args.command} needs --baseline")
    doc = load_baseline(args.baseline) if args.baseline else None

    import psycopg

    db_url, local = _connect_target(args)
    if doc and doc["target"] != target_id(db_url):
        sys.exit("refusing: baseline belongs to a different database endpoint")
    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute("set transaction isolation level serializable")
        org_id = org_id_of(cur)
        if org_id is None:
            print(f"REFUSED: organization {ORG_CODE} not found")
            return 1
        try:
            if args.command == "snapshot":
                return cmd_snapshot(cur, org_id, args, target_id(db_url))
            if args.command == "diff":
                return cmd_diff(cur, org_id, doc)
            if args.command == "refresh":
                return cmd_refresh(conn, cur, org_id, doc, args, local=local)
            return cmd_restore(conn, cur, org_id, doc, args, local=local)
        finally:
            if conn.info.transaction_status != 0:  # anything not committed above is rolled back
                conn.rollback()


if __name__ == "__main__":
    raise SystemExit(main())
