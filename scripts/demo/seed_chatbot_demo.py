"""Round 17 chatbot demo data: one demo cooperative, a demo farmer, rice seasons built on the
FAOSTAT years of `backend/reference_data/faostat_vn_rice_ch4.csv`.

    cd backend
    DEMO_CHATBOT_FARMER_PASSWORD=... DEMO_CHATBOT_MANAGER_PASSWORD=... \
        python ../scripts/demo/seed_chatbot_demo.py            # seed (idempotent)
    python ../scripts/demo/seed_chatbot_demo.py --verify       # read-only check
    python ../scripts/demo/seed_chatbot_demo.py --dry-run      # print the plan, write nothing
    python ../scripts/demo/seed_chatbot_demo.py --purge --dry-run   # what a purge would delete (rolled back)
    python ../scripts/demo/seed_chatbot_demo.py --purge --confirm-purge DEMO-CHATBOT-2026   # delete the demo only

WHAT IS REAL AND WHAT IS DEMO
* FAOSTAT national values (CH4 kt, harvested area, years, source, flag) are NOT copied into any
  table: the chatbot reads them from the pinned CSV and labels them as national statistics. The
  two years without a harvested area (2020, 2021) stay without one.
* Every farm, plot, season and activity below is SYNTHETIC demo data (Round 17 owner request:
  "trường thiếu gì bổ sung vô cho hợp lý"). Each season corresponds to one FAOSTAT year
  (2015–2021, Đông Xuân), with plausible Mekong-delta values for the fields the national file
  does not have (variety, dates, water regime, fertilizer, yield, cost). They are marked
  `[DEMO-R17]` in every activity note and live in their own organization `DEMO-CHATBOT-2026`,
  with reserved-domain accounts (`@agricarbon-demo.local`), separate from real farmers.
* CO2e is never written here: the REAL Carbon Engine (`CarbonService.calculate`, persist) computes
  every result from these activities with the published factor set. Formulas and factors are
  untouched. Stored recommendations come from the real M05 rules, run as the demo farmer.

SAFETY
* Refuses any non-local Supabase unless `--hosted-ref <ref> --approval-ref <text>` both name the
  target (an owner step: the agent never seeds hosted). backend/.env points at HOSTED: set
  SUPABASE_URL / SUPABASE_DB_URL to the local stack explicitly.
* Passwords come only from the process environment and are never printed.
* Re-running creates nothing twice (natural keys: organization_code, farm_code, plot_code,
  season_code, batch_code, activity type + time; the Carbon Engine reuses a result whose input
  hash is unchanged; M05 replaces a season's stored outcomes).

PURGE (Round 18): `--purge` deletes ONLY the demo organization `DEMO-CHATBOT-2026`, its farms,
plots, seasons and everything under them (activities, Carbon results, stored recommendations), and
the two `@agricarbon-demo.local` accounts (their Q&A rate-limit rows go with them). One Postgres
transaction over SUPABASE_DB_URL. It REFUSES, deleting nothing, when any guarded row is not demo
data: a member, farm or farm member outside the demo set, a demo account with a membership
elsewhere, or a row the seed never creates (MRV cases, knowledge sources/approvals, benchmark
snapshots, data grants, ingestion batches). `--dry-run` runs the same statements and rolls back.
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

ORG_CODE = "DEMO-CHATBOT-2026"
ORG_NAME = "HTX Demo Chatbot AgriCarbon (dữ liệu demo)"
TAG = "[DEMO-R17]"
FARMER_EMAIL = "demo-chatbot-farmer@agricarbon-demo.local"
MANAGER_EMAIL = "demo-chatbot-manager@agricarbon-demo.local"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
#: Seasons are built on these FAOSTAT years (Round 17: no future data, Viet Nam rice only).
SEASON_YEARS = range(2015, 2022)


@dataclass(frozen=True)
class SeasonPlan:
    farm_code: str
    plot_code: str
    season_code: str
    variety: str
    planting: date
    harvest: date | None
    status: str
    awd: bool
    yield_t_per_ha: float | None
    urea_kg_per_ha: float
    complete: bool = True


def _dong_xuan(year: int) -> tuple[date, date]:
    return date(year - 1, 11, 25), date(year, 3, 6)


#: Demo values (synthetic, plausible for Đông Xuân in Cần Thơ). Water: continuous flooding until
#: 2018, AWD from 2019 (the change the chatbot can explain and the M05 rules react to). 2016 is
#: lower (the drought/salinity year in the delta), N is trimmed with AWD ("1 phải 5 giảm").
_VARIETY = {2015: "IR50404", 2016: "IR50404", 2017: "OM5451", 2018: "OM5451", 2019: "ST25", 2020: "ST25",
            2021: "Đài Thơm 8"}
_YIELD = {2015: 6.0, 2016: 5.4, 2017: 6.1, 2018: 6.2, 2019: 6.4, 2020: 6.3, 2021: 6.6}
_UREA = {2015: 230.0, 2016: 225.0, 2017: 220.0, 2018: 220.0, 2019: 190.0, 2020: 185.0, 2021: 180.0}


def season_plans(faostat_years: set[int]) -> list[SeasonPlan]:
    plans = []
    for year in SEASON_YEARS:
        if year not in faostat_years:
            continue
        planting, harvest = _dong_xuan(year)
        plans.append(SeasonPlan("DEMO-CB-FARM-01", "DEMO-CB-PLOT-01", f"DEMO-DX-{year}", _VARIETY[year], planting,
                                harvest, "harvested", year >= 2019, _YIELD[year], _UREA[year]))
    # A neighbour farm (no app account): visible to the manager, never to the demo farmer.
    for year, awd in ((2020, False), (2021, False)):
        planting, harvest = _dong_xuan(year)
        plans.append(SeasonPlan("DEMO-CB-FARM-02", "DEMO-CB-PLOT-02", f"DEMO-DX-{year}", "OM18", planting, harvest,
                                "harvested", awd, 5.9 + (year - 2020) * 0.1, 235.0))
    # The current season (planted 2026-11-20, i.e. in the past): partly recorded on purpose, so
    # "Vụ này còn thiếu dữ liệu gì?" has a real answer.
    plans.append(SeasonPlan("DEMO-CB-FARM-01", "DEMO-CB-PLOT-01", "DEMO-DX-2027", "ST25", date(2026, 11, 20), None,
                            "active", True, None, 180.0, complete=False))
    return plans


FARMS = {
    "DEMO-CB-FARM-01": ("Hộ Nguyễn Văn An (demo)", "Thới Lai", "Định Môn"),
    "DEMO-CB-FARM-02": ("Hộ Trần Thị Bình (demo)", "Cờ Đỏ", "Thới Hưng"),
}
PLOTS = {"DEMO-CB-PLOT-01": ("DEMO-CB-FARM-01", "Thửa Đồng Sau (demo)", 1.8),
         "DEMO-CB-PLOT-02": ("DEMO-CB-FARM-02", "Thửa Kênh Xáng (demo)", 1.2)}


def _at(day: date, hour: int) -> str:
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def activities_for(plan: SeasonPlan, area_ha: float) -> list[tuple[str, str, str, dict[str, Any]]]:
    """(activity_type, occurred_at, detail table, detail row) — synthetic demo values."""
    p = plan.planting
    acts: list[tuple[str, str, str, dict[str, Any]]] = [
        ("straw_management", _at(p - timedelta(days=45), 9), "straw_management_events",
         {"method": "incorporated", "straw_mass_kg": round(area_ha * 5000, 1), "days_before_cultivation": 45,
          "dry_matter_fraction": 0.85, "returned_to_field": True, "total_cost_vnd": round(area_ha * 450_000)}),
        ("seeding", _at(p, 6), "seeding_events",
         {"variety_name": plan.variety, "seed_kg": round(area_ha * 100, 1), "seeding_method": "sạ hàng",
          "cost_vnd": round(area_ha * 1_800_000)}),
        ("fertilizer", _at(p + timedelta(days=10), 7), "fertilizer_applications",
         {"fertilizer_name": "DAP", "fertilizer_type": "chemical", "amount_kg": round(area_ha * 80, 1),
          "nitrogen_percent": 18.0, "phosphorus_percent": 46.0, "potassium_percent": 0.0,
          "total_cost_vnd": round(area_ha * 1_500_000)}),
    ]
    if not plan.complete:
        return acts  # the current season: only what has happened so far
    acts += [
        ("fertilizer", _at(p + timedelta(days=22), 7), "fertilizer_applications",
         {"fertilizer_name": "Urê", "fertilizer_type": "chemical", "amount_kg": round(area_ha * plan.urea_kg_per_ha * 0.6, 1),
          "nitrogen_percent": 46.0, "phosphorus_percent": 0.0, "potassium_percent": 0.0,
          "total_cost_vnd": round(area_ha * plan.urea_kg_per_ha * 0.6 * 11_000)}),
        ("fertilizer", _at(p + timedelta(days=45), 7), "fertilizer_applications",
         {"fertilizer_name": "Urê + Kali (đón đòng)", "fertilizer_type": "chemical",
          "amount_kg": round(area_ha * plan.urea_kg_per_ha * 0.4, 1), "nitrogen_percent": 46.0,
          "phosphorus_percent": 0.0, "potassium_percent": 0.0,
          "total_cost_vnd": round(area_ha * plan.urea_kg_per_ha * 0.4 * 11_000)}),
    ]
    method = "awd" if plan.awd else "continuous_flooding"
    for offset, m3_per_ha, level in ((15, 300, 5.0), (40, 320, 6.0), (70, 260, 4.0)):
        acts.append(("irrigation", _at(p + timedelta(days=offset), 8), "irrigation_events",
                     {"method": method, "water_volume_m3": round(area_ha * m3_per_ha * (0.75 if plan.awd else 1.0), 1),
                      "water_level_cm": level, "duration_minutes": 180, "pump_energy_kwh": round(area_ha * 20, 1),
                      "total_cost_vnd": round(area_ha * 300_000)}))
    if plan.harvest is not None and plan.yield_t_per_ha is not None:
        acts.append(("harvest", _at(plan.harvest, 14), "harvest_events",
                     {"yield_kg": round(area_ha * plan.yield_t_per_ha * 1000, 1), "harvested_area_ha": area_ha,
                      "moisture_percent": 14.0, "total_cost_vnd": round(area_ha * 2_800_000)}))
    return acts


def check_target(url: str, db_url: str, hosted_ref: str | None, approval_ref: str | None) -> None:
    hosts = {urlparse(url).hostname, urlparse(db_url).hostname}
    if hosts <= LOCAL_HOSTS:
        return
    if not (hosted_ref and approval_ref):
        sys.exit("refusing: SUPABASE_URL / SUPABASE_DB_URL are not local. Seeding a hosted project is an owner step "
                 "(--hosted-ref <ref> --approval-ref <owner approval id>). backend/.env points at hosted: set the "
                 "local stack's values explicitly.")
    if hosted_ref not in (urlparse(url).hostname or ""):
        sys.exit(f"refusing: --hosted-ref {hosted_ref!r} does not match SUPABASE_URL")


class Seeder:
    def __init__(self, *, dry_run: bool) -> None:
        from supabase import create_client

        from carbon import ParameterSet
        from infrastructure.config import load_settings
        from infrastructure.supabase_repo import SupabaseCarbonRepository
        from service import CarbonService

        self.dry_run = dry_run
        self.settings = load_settings()
        url, key = self.settings.require_supabase()
        self.url = url
        self.admin = create_client(url, key)
        self.carbon = CarbonService(SupabaseCarbonRepository(self.settings, self.admin),
                                    ParameterSet.load(self.settings.ef_config_path))
        self.created: dict[str, int] = {}

    def _count(self, key: str) -> None:
        self.created[key] = self.created.get(key, 0) + 1

    def get_or_create(self, table: str, match: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
        if any(str(v).startswith("dry-") for v in match.values()):  # parent only planned (dry run)
            self._count(table)
            return {**match, **defaults, "id": f"dry-{table}-{self.created[table]}"}
        query = self.admin.table(table).select("*")
        for k, v in match.items():
            query = query.eq(k, v)
        rows = query.execute().data
        if rows:
            return rows[0]
        self._count(table)
        if self.dry_run:
            return {**match, **defaults, "id": f"dry-{table}-{self.created[table]}"}
        return self.admin.table(table).insert({**match, **defaults}).execute().data[0]

    def ensure_user(self, email: str, password_env: str) -> str | None:
        existing = next((u for u in self.admin.auth.admin.list_users() if u.email == email), None)
        if existing:
            return str(existing.id)
        password = os.environ.get(password_env)
        if not password:
            print(f"  ! {password_env} is not set: {email} not created (set it in the process env; never printed)")
            return None
        if self.dry_run:
            self._count("auth.users")
            return None
        user = self.admin.auth.admin.create_user({"email": email, "password": password, "email_confirm": True}).user
        self._count("auth.users")
        return str(user.id)

    def ensure_membership(self, org_id: str, user_id: str | None, role: str) -> None:
        if user_id:
            self.get_or_create("organization_memberships", {"organization_id": org_id, "user_id": user_id},
                               {"role": role})

    def run(self) -> int:
        from reference_data.faostat_vn_rice import load_faostat_vn_rice

        faostat_years = {row.year for row in load_faostat_vn_rice()}
        print(f"=== Round 17 chatbot demo seed {'(DRY RUN) ' if self.dry_run else ''}-> {self.url}")
        org = self.get_or_create("organizations", {"organization_code": ORG_CODE},
                                 {"name": ORG_NAME, "organization_type": "cooperative"})
        farmer_id = self.ensure_user(FARMER_EMAIL, "DEMO_CHATBOT_FARMER_PASSWORD")
        manager_id = self.ensure_user(MANAGER_EMAIL, "DEMO_CHATBOT_MANAGER_PASSWORD")
        self.ensure_membership(org["id"], farmer_id, "farmer")
        self.ensure_membership(org["id"], manager_id, "cooperative_manager")

        farms = {}
        for code, (name, district, commune) in FARMS.items():
            farms[code] = self.get_or_create("farms", {"cooperative_id": org["id"], "farm_code": code},
                                             {"farm_name": name, "province_name": "Cần Thơ",
                                              "district_name": district, "commune_name": commune})
        if farmer_id:
            self.get_or_create("farm_members", {"farm_id": farms["DEMO-CB-FARM-01"]["id"], "user_id": farmer_id},
                               {"farm_role": "owner"})
        plots = {}
        for code, (farm_code, name, area) in PLOTS.items():
            plots[code] = self.get_or_create("plots", {"farm_id": farms[farm_code]["id"], "plot_code": code},
                                             {"name": name, "area_ha": area})

        to_calculate: list[str] = []
        farmer_seasons: list[str] = []
        for plan in season_plans(faostat_years):
            plot = plots[plan.plot_code]
            area = float(plot["area_ha"])
            season = self.get_or_create("crop_seasons", {"plot_id": plot["id"], "season_code": plan.season_code}, {
                "crop_type": "rice", "variety_name": plan.variety, "planting_date": plan.planting.isoformat(),
                "expected_harvest_date": (plan.harvest or plan.planting + timedelta(days=100)).isoformat(),
                "actual_harvest_date": plan.harvest.isoformat() if plan.harvest else None, "status": plan.status,
                "default_irrigation_method": "awd" if plan.awd else "continuous_flooding",
                "ipcc_water_regime": "irrigated_multiple_drainage" if plan.awd else "irrigated_continuous_flooding",
                "pre_season_water_regime": "non_flooded_pre_season_lt_180d",
                "cultivation_days": 101 if plan.complete else None,
                "drainage_event_count": 3 if plan.awd else 0,
            })
            batch = self.get_or_create("production_batches", {"crop_season_id": season["id"], "batch_code": "default"},
                                       {"name": f"Lô {plan.plot_code} {plan.season_code}", "status": "active"})
            for act_type, occurred, detail_table, detail in activities_for(plan, area):
                if str(batch["id"]).startswith("dry-"):
                    self._count("activities")
                    continue
                existing = (self.admin.table("activities").select("id").eq("production_batch_id", batch["id"])
                            .eq("activity_type", act_type).eq("occurred_at", occurred).execute().data)
                if existing:
                    continue
                self._count("activities")
                if self.dry_run:
                    continue
                act = self.admin.table("activities").insert({
                    "production_batch_id": batch["id"], "activity_type": act_type, "occurred_at": occurred,
                    "recorded_at": occurred, "source": "web", "note": f"{TAG} dữ liệu demo — {plan.season_code}",
                }).execute().data[0]
                self.admin.table(detail_table).insert({"activity_id": act["id"], **detail}).execute()
            if plan.complete and not self.dry_run:
                to_calculate.append(season["id"])
            if plan.farm_code == "DEMO-CB-FARM-01":
                farmer_seasons.append(season["id"])

        for season_id in to_calculate:
            outcome = self.carbon.calculate(season_id, "as_recorded", persist=True)
            print(f"  carbon {season_id}: {outcome.result.total_co2e_kg:.1f} kg CO2e (Carbon Engine)")
        self.generate_recommendations(farmer_seasons)
        print("created:", self.created or "nothing (already seeded)")
        print(f"organization {ORG_CODE} id={org['id']}; accounts {FARMER_EMAIL}, {MANAGER_EMAIL} (passwords not printed)")
        return 0

    def generate_recommendations(self, season_ids: list[str]) -> None:
        """Real M05 rules, run as the demo farmer (the route's own service and write check)."""
        password = os.environ.get("DEMO_CHATBOT_FARMER_PASSWORD")
        if self.dry_run or not password or not season_ids:
            print("  recommendations: skipped (dry run, no farmer password, or no season)")
            return
        from supabase import create_client

        from infrastructure.read_repo import SupabaseReadRepository
        from infrastructure.recommendation_repo import PostgresRecommendationRepository
        from service import RecommendationService

        auth = create_client(self.url, self.settings.supabase_publishable_key or "")
        session = auth.auth.sign_in_with_password({"email": FARMER_EMAIL, "password": password}).session
        reader = SupabaseReadRepository(self.settings, session.access_token)
        service = RecommendationService(self.carbon, PostgresRecommendationRepository(self.settings))
        for season_id in season_ids:
            rows = service.generate(read_repository=reader, crop_season_id=season_id)
            print(f"  recommendations {season_id}: {[r.get('rule_code') for r in rows]}")

    def verify(self) -> int:
        org = self.admin.table("organizations").select("id").eq("organization_code", ORG_CODE).execute().data
        if not org:
            print("VERIFY FAIL: organization not seeded")
            return 1
        farms = self.admin.table("farms").select("id,farm_code").eq("cooperative_id", org[0]["id"]).execute().data
        plots = self.admin.table("plots").select("id").in_("farm_id", [f["id"] for f in farms]).execute().data
        seasons = (self.admin.table("crop_seasons").select("id,season_code,status")
                   .in_("plot_id", [p["id"] for p in plots]).execute().data)
        calcs = (self.admin.table("carbon_calculations").select("crop_season_id,total_co2e_kg,status")
                 .in_("crop_season_id", [s["id"] for s in seasons]).eq("status", "succeeded").execute().data)
        codes = sorted(s["season_code"] for s in seasons)
        dupes = len(codes) - len({(s["season_code"], s["id"]) for s in seasons}) if seasons else 0
        print(f"farms={len(farms)} plots={len(plots)} seasons={len(seasons)} seasons_with_carbon="
              f"{len({c['crop_season_id'] for c in calcs})} codes={codes}")
        ok = len(farms) == len(FARMS) and len(plots) == len(PLOTS) and dupes == 0 and calcs
        print("VERIFY PASS" if ok else "VERIFY FAIL")
        return 0 if ok else 1


DEMO_EMAILS = (FARMER_EMAIL, MANAGER_EMAIL)
#: (label, SQL) checks that must all return 0 before anything is deleted. %(org)s / %(users)s bound.
PURGE_GUARDS = (
    ("members outside the demo accounts", "select count(*) from organization_memberships where organization_id = %(org)s "
                                          "and not (user_id = any(%(users)s))"),
    ("farms not DEMO-CB-*", "select count(*) from farms where cooperative_id = %(org)s and farm_code not like 'DEMO-CB-%%'"),
    ("farm members outside the demo accounts", "select count(*) from farm_members fm join farms f on f.id = fm.farm_id "
                                               "where f.cooperative_id = %(org)s and not (fm.user_id = any(%(users)s))"),
    ("demo accounts in another organization", "select count(*) from organization_memberships where user_id = any(%(users)s) "
                                              "and organization_id <> %(org)s"),
    ("demo accounts on a non-demo farm", "select count(*) from farm_members fm join farms f on f.id = fm.farm_id "
                                         "where fm.user_id = any(%(users)s) and f.cooperative_id <> %(org)s"),
    ("MRV cases", "select count(*) from mrv_cases where organization_id = %(org)s"),
    ("knowledge sources", "select count(*) from knowledge_sources where organization_id = %(org)s "
                          "or farm_id in (select id from farms where cooperative_id = %(org)s)"),
    ("knowledge approvals by demo accounts", "select (select count(*) from knowledge_sources where approved_by = any(%(users)s)) "
                                             "+ (select count(*) from knowledge_documents where approved_by = any(%(users)s))"),
    ("benchmark snapshots", "select count(*) from benchmark_snapshots where organization_id = %(org)s"),
    ("data grants", "select count(*) from organization_data_grants where grantee_organization_id = %(org)s "
                    "or source_organization_id = %(org)s"),
    ("ingestion batches", "select count(*) from ingestion_batches where organization_id = %(org)s"),
    ("activities not tagged [DEMO-R17]", "select count(*) from activities a join production_batches b on b.id = a.production_batch_id "
                                         "join crop_seasons s on s.id = b.crop_season_id join plots p on p.id = s.plot_id "
                                         "join farms f on f.id = p.farm_id where f.cooperative_id = %(org)s "
                                         "and coalesce(a.note, '') not like '[DEMO-R17]%%'"),
)
_DEMO_BATCHES = ("select b.id from production_batches b join crop_seasons s on s.id = b.crop_season_id "
                 "join plots p on p.id = s.plot_id join farms f on f.id = p.farm_id where f.cooperative_id = %(org)s")
#: Deletion order: RESTRICT references first, then cascades from seasons / farms / org / users.
PURGE_STEPS = (
    ("recommendations", f"delete from recommendations where production_batch_id in ({_DEMO_BATCHES})"),
    ("resource_metric_snapshots", f"delete from resource_metric_snapshots where production_batch_id in ({_DEMO_BATCHES})"),
    ("benchmark_snapshot_members", f"delete from benchmark_snapshot_members where production_batch_id in ({_DEMO_BATCHES})"),
    ("crop_seasons (+ batches, activities, details, Carbon results, stored recommendations)",
     "delete from crop_seasons where plot_id in (select p.id from plots p join farms f on f.id = p.farm_id "
     "where f.cooperative_id = %(org)s)"),
    ("farms (+ plots, farm members)", "delete from farms where cooperative_id = %(org)s"),
    ("organizations (+ memberships)", "delete from organizations where id = %(org)s"),
    ("auth.users (+ profiles, sessions, Q&A rate-limit rows)", "delete from auth.users where id = any(%(users)s)"),
)


def purge(db_url: str, *, dry_run: bool) -> int:
    import psycopg

    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute("select id from organizations where organization_code = %s", (ORG_CODE,))
        rows = cur.fetchall()
        cur.execute("select id from auth.users where email = any(%s)", (list(DEMO_EMAILS),))
        users = [r[0] for r in cur.fetchall()]
        if not rows and not users:
            print("PURGE: nothing to delete (demo organization and accounts absent)")
            return 0
        if len(rows) > 1:
            print("PURGE REFUSED: more than one organization has the demo code")
            return 1
        params = {"org": rows[0][0] if rows else None, "users": users}
        bad = []
        for label, sql in PURGE_GUARDS:
            cur.execute(sql, params)
            if cur.fetchone()[0]:
                bad.append(label)
        if bad:
            print("PURGE REFUSED (nothing deleted): non-demo rows are attached: " + "; ".join(bad))
            conn.rollback()
            return 1
        print(f"=== purge {ORG_CODE} {'(DRY RUN: rolled back) ' if dry_run else ''}===")
        for label, sql in PURGE_STEPS:
            cur.execute(sql, params)
            print(f"  {label}: {cur.rowcount}")
        if dry_run:
            conn.rollback()
            print("PURGE DRY RUN DONE (rolled back, nothing deleted)")
        else:
            conn.commit()
            print("PURGE DONE")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--hosted-ref")
    parser.add_argument("--approval-ref")
    parser.add_argument("--purge", action="store_true", help="delete ONLY the demo organization and accounts")
    parser.add_argument("--confirm-purge", help=f"must be {ORG_CODE} to purge for real (not needed with --dry-run)")
    args = parser.parse_args(argv)
    from infrastructure.config import load_settings

    settings = load_settings()
    url, _ = settings.require_supabase()
    check_target(url, settings.supabase_db_url or "", args.hosted_ref, args.approval_ref)
    if args.purge:
        if not args.dry_run and args.confirm_purge != ORG_CODE:
            sys.exit(f"refusing: a real purge needs --confirm-purge {ORG_CODE}")
        return purge(settings.supabase_db_url or "", dry_run=args.dry_run)
    seeder = Seeder(dry_run=args.dry_run)
    return seeder.verify() if args.verify else seeder.run()


if __name__ == "__main__":
    raise SystemExit(main())
