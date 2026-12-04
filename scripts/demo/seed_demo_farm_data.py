"""DEMO farm data for the cooperative HTX-DEMO-001 and its two quick-login accounts.

Round 19 (owner directive "DEMO FARM DATA SEEDING"): signing in with the demo buttons of the Web
and the Android app (`farmer@agricarbon.local`, `manager@agricarbon.local`) must show a full,
consistent dataset, so a demonstration needs no manual input. This script is independent of the
chatbot: it writes farm data through the normal tables; Web, Android and the chatbot read it from
the same database.

    cd backend          # SUPABASE_URL / SUPABASE_DB_URL / SUPABASE_SERVICE_ROLE_KEY set EXPLICITLY
    python ../scripts/demo/seed_demo_farm_data.py --dry-run          # everything in one transaction, rolled back
    python ../scripts/demo/seed_demo_farm_data.py                    # seed (idempotent) + Carbon Engine
    python ../scripts/demo/seed_demo_farm_data.py --verify           # read-only consistency report
    python ../scripts/demo/seed_demo_farm_data.py --purge --dry-run  # what a purge would delete
    python ../scripts/demo/seed_demo_farm_data.py --purge --confirm-purge HTX-DEMO-001-R19
    # optional: --reference-csv <owner's AgriCarbon_Vietnam_Rice_Demo.csv> (years + provenance check)
    # local stack only: --local-bootstrap (creates the org and the two accounts; passwords from
    #   DEMO_FARMER_PASSWORD / DEMO_MANAGER_PASSWORD, never printed)

WHAT IS REAL AND WHAT IS DEMO
* Every farm, plot, season and activity is SYNTHETIC demo data (plausible Mekong-delta values:
  Cần Thơ, Đông Xuân / Hè Thu, IR50404 / OM5451 / ST25 / Đài Thơm 8). Activity notes carry a tag
  (`[DEMO-HTX-001]` for the baseline, `[DEMO-FARM-R19]` for this round's additions) and new farm
  and plot names say "(demo)". Nothing is presented as field data of a real household.
* FAOSTAT (national statistics) is NEVER copied into a farm, plot or season: national area or CH4
  is not divided among households. The owner's Viet Nam extract is used only as the time frame of
  the history (its years 2015–2021) and is validated (columns, units, sha256, missing values kept
  missing) when `--reference-csv` is given. The file itself is not part of the repository.
* CO2e is never written here: the REAL Carbon Engine (`CarbonService.calculate`, persist) computes
  every result from the activities with the published factor set; formulas and factors untouched.
  A season the engine cannot calculate keeps its warning: diesel is still PENDING_VERIFICATION in
  the factor set, so a season with recorded fuel (the current season, PLOT-024 Hè Thu 2026) shows
  the engine's fuel warning instead of a number. Stored recommendations come from the
  real M05 rules, run as the demo farmer (needs DEMO_FARMER_PASSWORD; otherwise skipped).
* No MRV verification, certificate or carbon credit is created or changed.

DATASET (12 households, 26 plots, ~42.8 ha)
* Baseline (already on hosted since 2026-10-29, reproduced on a local stack): FARM-DEMO-001..008,
  PLOT-001..012, seasons HTX-DX-2025 / HTX-HT-2025 / HTX-DX-2026. On hosted every baseline row
  exists and is SKIPPED: a season that already has activities is never touched.
* Round 19 additions: FARM-DEMO-009..012 (no app accounts: the manager sees them, the farmer does
  not), PLOT-013 (the demo farmer's history plot) and PLOT-014..026; history LS-DX-2015..2021 on the
  FAOSTAT years (continuous flooding until 2018, AWD from 2019), LS-HT-2022 (harvested, fertilizer
  not recorded = data gap), LS-DX-2023, LS-HT-2023, LS-DX-2024; recent HTX-HT-2026; the current
  HTX-DX-2027 (sown 2026-11-20, partly recorded); HTX-HT-2027 planned.

SAFETY
* Refuses a non-local Supabase unless `--hosted-ref <ref> --approval-ref <text>` name the target
  (an owner step). backend/.env points at HOSTED: set the variables explicitly.
* Refuses unless the organization HTX-DEMO-001 exists, the two demo accounts are members with the
  expected roles, nobody else is a member, and every farm of the organization is a FARM-DEMO-* farm.
* Phase 1 (rows) is ONE Postgres transaction over SUPABASE_DB_URL: all or nothing; --dry-run rolls
  it back. Phase 2 (Carbon Engine) and phase 3 (M05) run per season and are safe to re-run.
* Re-running creates nothing twice (natural keys: farm_code, plot_code, season_code, batch_code;
  activities only into a season that has none). Existing rows are never overwritten: only empty
  (NULL) address / coordinate / profile fields are filled.
* Passwords and tokens are never printed or logged.

PURGE deletes ONLY the Round 19 additions: FARM-DEMO-009..012 and PLOT-013..026 with everything
under them. It refuses (deleting nothing) when a guarded row is not demo data: a member on those
farms, an activity not tagged [DEMO-FARM-R19], an MRV / benchmark / recommendation-history link.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

ORG_CODE = "HTX-DEMO-001"
ORG_NAME = "HTX Nông nghiệp Số Cần Thơ (AgriCarbon)"
FARMER_EMAIL = "farmer@agricarbon.local"
MANAGER_EMAIL = "manager@agricarbon.local"
BASE_TAG = "[DEMO-HTX-001]"
TAG = "[DEMO-FARM-R19]"
PURGE_CONFIRM = "HTX-DEMO-001-R19"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}

#: The owner's Viet Nam extract (Round 17), validated when supplied; never committed.
REFERENCE_CSV_SHA256 = "0a9bc9cbc5c4b4d5acb1e6d5aee993f94e398dc1a32536567a9c6f42ae1ff8ee"
REFERENCE_COLUMNS = ("area_m49", "area", "year", "crop", "ch4_kt", "harvested_area_ha", "source", "emission_flag",
                     "emission_source_file", "area_source_file", "data_scope", "usage")
HISTORY_YEARS = tuple(range(2015, 2022))


# ---------------------------------------------------------------------------------------- plan

@dataclass(frozen=True)
class Farm:
    code: str
    name: str
    district: str
    commune: str
    new: bool


@dataclass(frozen=True)
class Plot:
    code: str
    farm: str
    name: str
    area_ha: float
    lat: float | None
    lon: float | None
    new: bool


@dataclass(frozen=True)
class Season:
    plot: str
    code: str
    variety: str
    planting: date
    harvest: date | None          # actual harvest (None = not harvested yet)
    status: str                   # crop_status
    awd: bool
    yield_t_ha: float | None
    urea_kg_ha: float             # urea (46 % N) per hectare, split over two applications
    straw: str = "incorporated"   # straw_management_method of the previous residue
    complete: bool = True         # False = only the first operations are recorded so far
    missing: tuple[str, ...] = () # recorded gaps: "fertilizer", "irrigation", "cost", "harvest"
    tag: str = TAG
    pesticide: bool = True
    #: diesel recorded. The published factor set keeps diesel PENDING_VERIFICATION, so the Carbon
    #: Engine refuses such a season: fuel is recorded only where that warning is the point.
    fuel: bool = False

    @property
    def expected_harvest(self) -> date:
        return self.harvest or self.planting + timedelta(days=100)


FARMS: tuple[Farm, ...] = (
    Farm("FARM-DEMO-001", "Hộ Nguyễn Văn Nông Dân (Demo)", "Thới Lai", "Định Môn", False),
    Farm("FARM-DEMO-002", "Hộ Trần Văn Lúa", "Thới Lai", "Định Môn", False),
    Farm("FARM-DEMO-003", "Hộ Lê Thị Hoa", "Thới Lai", "Trường Thành", False),
    Farm("FARM-DEMO-004", "Hộ Phạm Văn Đồng", "Cờ Đỏ", "Thới Hưng", False),
    Farm("FARM-DEMO-005", "Hộ Huỳnh Văn Ruộng", "Cờ Đỏ", "Đông Hiệp", False),
    Farm("FARM-DEMO-006", "Hộ Võ Thị Mai", "Phong Điền", "Tân Thới", False),
    Farm("FARM-DEMO-007", "Hộ Đỗ Văn Thắng", "Thới Lai", "Định Môn", False),
    Farm("FARM-DEMO-008", "Hộ Nguyễn Thị Thảo", "Cờ Đỏ", "Thới Hưng", False),
    Farm("FARM-DEMO-009", "Hộ Trương Văn Phát (demo)", "Phong Điền", "Nhơn Ái", True),
    Farm("FARM-DEMO-010", "Hộ Lâm Thị Ngọc (demo)", "Cờ Đỏ", "Trung Hưng", True),
    Farm("FARM-DEMO-011", "Hộ Dương Văn Hậu (demo)", "Thới Lai", "Trường Xuân", True),
    Farm("FARM-DEMO-012", "Hộ Châu Thị Kim (demo)", "Vĩnh Thạnh", "Thạnh An", True),
)
FARMER_FARM = "FARM-DEMO-001"
NEW_FARMS = tuple(f.code for f in FARMS if f.new)

PLOTS: tuple[Plot, ...] = (
    Plot("PLOT-001", "FARM-DEMO-001", "Thửa ruộng số 1 - Đồng Sau", 1.25, None, None, False),
    Plot("PLOT-002", "FARM-DEMO-001", "Thửa ruộng số 2 - Bờ Tây", 1.50, None, None, False),
    Plot("PLOT-003", "FARM-DEMO-002", "Thửa Gò Mối", 1.20, None, None, False),
    Plot("PLOT-004", "FARM-DEMO-002", "Thửa Kênh Xáng", 0.90, None, None, False),
    Plot("PLOT-005", "FARM-DEMO-003", "Thửa Bưng Tròn", 1.80, None, None, False),
    Plot("PLOT-006", "FARM-DEMO-004", "Thửa Đồng Giữa", 2.10, None, None, False),
    Plot("PLOT-007", "FARM-DEMO-004", "Thửa Vàm Răng", 1.40, None, None, False),
    Plot("PLOT-008", "FARM-DEMO-005", "Thửa Cầu Cháy", 1.60, None, None, False),
    Plot("PLOT-009", "FARM-DEMO-006", "Thửa Xẻo Bướm (Cảnh báo thiếu nước)", 1.15, None, None, False),
    Plot("PLOT-010", "FARM-DEMO-007", "Thửa Lung Môn", 1.75, None, None, False),
    Plot("PLOT-011", "FARM-DEMO-007", "Thửa Bà Chiêm (Cảnh báo thiếu chi phí)", 1.30, None, None, False),
    Plot("PLOT-012", "FARM-DEMO-008", "Thửa Bờ Tràm (Đang canh tác)", 2.00, None, None, False),
    # Round 19. The schema has no soil column: the soil type is part of the plot name.
    Plot("PLOT-013", "FARM-DEMO-001", "Thửa Bến Đình - đất phù sa (demo)", 1.60, 10.0712, 105.5614, True),
    Plot("PLOT-014", "FARM-DEMO-009", "Thửa Rạch Gừa - đất phù sa (demo)", 2.20, 10.0154, 105.6721, True),
    Plot("PLOT-015", "FARM-DEMO-009", "Thửa Bờ Đê - đất phù sa glây (demo)", 1.80, 10.0178, 105.6693, True),
    Plot("PLOT-016", "FARM-DEMO-009", "Thửa Cây Me - đất phù sa (demo)", 1.40, 10.0131, 105.6747, True),
    Plot("PLOT-017", "FARM-DEMO-010", "Thửa Kênh Ranh - đất phèn nhẹ (demo)", 2.50, 10.1043, 105.4312, True),
    Plot("PLOT-018", "FARM-DEMO-010", "Thửa Lò Gạch - đất phèn nhẹ (demo)", 1.90, 10.1067, 105.4288, True),
    Plot("PLOT-019", "FARM-DEMO-010", "Thửa Mương Lộ - đất phù sa glây (demo)", 1.30, 10.1021, 105.4335, True),
    Plot("PLOT-020", "FARM-DEMO-011", "Thửa Ông Hai - đất phù sa (demo)", 1.70, 10.0835, 105.5502, True),
    Plot("PLOT-021", "FARM-DEMO-011", "Thửa Đìa Sen - đất phù sa glây (demo)", 2.30, 10.0861, 105.5478, True),
    Plot("PLOT-022", "FARM-DEMO-011", "Thửa Gốc Gòn - đất phù sa (demo)", 1.20, 10.0812, 105.5529, True),
    Plot("PLOT-023", "FARM-DEMO-011", "Thửa Xẻo Lá - đất phèn nhẹ (demo)", 1.50, 10.0889, 105.5455, True),
    Plot("PLOT-024", "FARM-DEMO-012", "Thửa Kinh Tám - đất phèn trung bình (demo)", 2.60, 10.2287, 105.4021, True),
    Plot("PLOT-025", "FARM-DEMO-012", "Thửa Cái Sắn - đất phèn nhẹ (demo)", 1.80, 10.2311, 105.3996, True),
    Plot("PLOT-026", "FARM-DEMO-012", "Thửa Bờ Bao - đất phèn trung bình (demo)", 1.10, 10.2264, 105.4047, True),
)
NEW_PLOTS = tuple(p.code for p in PLOTS if p.new)

#: Per new farm: the water regime and practices that make the HTX comparison interesting.
_FARM_STYLE = {
    #            DX awd, HT awd, urea kg/ha, straw method,  yield DX, yield HT
    "FARM-DEMO-009": (True, False, 165.0, "incorporated", 6.9, 5.6),
    "FARM-DEMO-010": (False, False, 240.0, "burned", 6.3, 5.2),
    "FARM-DEMO-011": (True, True, 185.0, "composted", 6.7, 5.9),
    "FARM-DEMO-012": (False, False, 225.0, "removed", 6.1, 5.0),
}


def _dx(year: int) -> tuple[date, date]:
    """Đông Xuân `year`: sown late November of year-1, harvested early March of `year`."""
    return date(year - 1, 11, 22), date(year, 3, 4)


def _ht(year: int) -> tuple[date, date]:
    return date(year, 5, 14), date(year, 8, 26)


def baseline_seasons() -> list[Season]:
    """The 2026-10-29 HTX dataset (on hosted already; reproduced locally). Tag [DEMO-HTX-001]."""
    plans = []
    for plot in ("PLOT-001", "PLOT-003", "PLOT-005", "PLOT-006", "PLOT-008", "PLOT-010"):
        plans.append(Season(plot, "HTX-DX-2025", "ST25", date(2024, 11, 20), date(2025, 3, 2), "harvested", True, 6.8,
                            190.0, tag=BASE_TAG))
    for plot in ("PLOT-001", "PLOT-002", "PLOT-003", "PLOT-005", "PLOT-006", "PLOT-008", "PLOT-010", "PLOT-012"):
        plans.append(Season(plot, "HTX-HT-2025", "OM5451", date(2025, 5, 15), date(2025, 8, 28), "harvested", False,
                            5.4, 230.0, tag=BASE_TAG))
    for n in range(1, 13):
        plot = f"PLOT-{n:03d}"
        missing = {"PLOT-009": ("irrigation",), "PLOT-011": ("cost",), "PLOT-012": ("harvest",)}.get(plot, ())
        plans.append(Season(plot, "HTX-DX-2026", "Đài Thơm 8", date(2025, 11, 22), date(2026, 3, 5), "active", True,
                            6.6, 200.0, missing=missing, tag=BASE_TAG))
    return plans


def farmer_history(years: Iterable[int] = HISTORY_YEARS) -> list[Season]:
    """The demo farmer's own plot PLOT-013: a decade of seasons showing the change of practice."""
    variety = {2015: "IR50404", 2016: "IR50404", 2017: "OM5451", 2018: "OM5451", 2019: "ST25", 2020: "ST25",
               2021: "Đài Thơm 8"}
    yields = {2015: 6.0, 2016: 5.3, 2017: 6.1, 2018: 6.2, 2019: 6.5, 2020: 6.4, 2021: 6.7}  # 2016: drought/salinity
    urea = {2015: 240.0, 2016: 235.0, 2017: 230.0, 2018: 225.0, 2019: 195.0, 2020: 190.0, 2021: 185.0}
    plans = []
    for year in years:
        planting, harvest = _dx(year)
        plans.append(Season("PLOT-013", f"LS-DX-{year}", variety[year], planting, harvest, "harvested", year >= 2019,
                            yields[year], urea[year], straw="burned" if year <= 2016 else "incorporated"))
    planting, harvest = _ht(2022)
    plans.append(Season("PLOT-013", "LS-HT-2022", "OM5451", planting, harvest, "harvested", False, 5.5, 220.0,
                        missing=("fertilizer",)))  # harvested, fertilizer never recorded: a real data gap
    for code, (planting, harvest), var, awd, y, u in (
            ("LS-DX-2023", _dx(2023), "ST25", True, 6.6, 185.0),
            ("LS-HT-2023", _ht(2023), "OM5451", True, 5.8, 200.0),
            ("LS-DX-2024", _dx(2024), "ST25", True, 6.8, 180.0)):
        plans.append(Season("PLOT-013", code, var, planting, harvest, "harvested", awd, y, u))
    planting, harvest = _ht(2026)
    plans.append(Season("PLOT-013", "HTX-HT-2026", "OM5451", planting, harvest, "harvested", True, 5.9, 195.0))
    plans += current_and_planned("PLOT-013", awd=True, urea=180.0)
    return plans


def current_and_planned(plot: str, *, awd: bool, urea: float) -> list[Season]:
    current = Season(plot, "HTX-DX-2027", "ST25", date(2026, 11, 20), None, "active", awd, None, urea,
                     complete=False, fuel=True)
    planned = Season(plot, "HTX-HT-2027", "OM5451", date(2027, 5, 12), None, "planned", awd, None, urea,
                     complete=False, pesticide=False, fuel=False)
    return [current, planned]


def new_farm_seasons() -> list[Season]:
    plans = []
    for plot in PLOTS:
        if not plot.new or plot.farm == FARMER_FARM:
            continue
        dx_awd, ht_awd, urea, straw, y_dx, y_ht = _FARM_STYLE[plot.farm]
        for code, (planting, harvest), awd, var, y in (
                ("HTX-DX-2025", (date(2024, 11, 20), date(2025, 3, 2)), dx_awd, "ST25", y_dx),
                ("HTX-HT-2025", (date(2025, 5, 15), date(2025, 8, 28)), ht_awd, "OM5451", y_ht),
                ("HTX-DX-2026", (date(2025, 11, 22), date(2026, 3, 5)), dx_awd, "Đài Thơm 8", y_dx + 0.1),
                ("HTX-HT-2026", _ht(2026), ht_awd, "OM5451", y_ht + 0.1)):
            missing: tuple[str, ...] = ()
            if plot.code == "PLOT-019" and code == "HTX-HT-2026":
                missing = ("harvest",)            # harvested on paper, yield not recorded yet
            if plot.code == "PLOT-022" and code == "HTX-HT-2026":
                missing = ("cost",)
            fuel = plot.code == "PLOT-024" and code == "HTX-HT-2026"  # diesel factor pending: no CO2e
            plans.append(Season(plot.code, code, var, planting, harvest, "harvested", awd, y, urea, straw=straw,
                                missing=missing, fuel=fuel))
        plans.append(current_and_planned(plot.code, awd=dx_awd, urea=urea)[0])
    return plans


def full_plan(years: Iterable[int] = HISTORY_YEARS) -> list[Season]:
    return baseline_seasons() + farmer_history(years) + new_farm_seasons()


def _at(day: date, hour: int, minute: int = 0) -> str:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def activities_for(season: Season, area_ha: float) -> list[tuple[str, str, str, dict[str, Any]]]:
    """(activity_type, occurred_at, detail table, detail row). Synthetic, per-hectare consistent values;
    a recorded gap leaves the record out (never a zero)."""
    if season.status == "planned":
        return []
    p, a = season.planting, area_ha
    cost = "cost" not in season.missing

    def vnd(amount: float) -> float | None:
        return round(amount) if cost else None

    acts: list[tuple[str, str, str, dict[str, Any]]] = [
        ("straw_management", _at(p - timedelta(days=25), 9), "straw_management_events",
         {"method": season.straw, "straw_mass_kg": round(a * 5200, 1), "days_before_cultivation": 25,
          "dry_matter_fraction": 0.85, "returned_to_field": season.straw in ("incorporated", "composted"),
          "total_cost_vnd": vnd(a * 450_000)}),
        ("fuel", _at(p - timedelta(days=5), 7), "fuel_usages",
         {"fuel_type": "diesel", "amount_liter": round(a * 18, 1), "equipment_name": "Máy cày xới",
          "total_cost_vnd": vnd(a * 18 * 21_000)}) if season.fuel else None,
        ("seeding", _at(p, 6, 30), "seeding_events",
         {"variety_name": season.variety, "seed_kg": round(a * 100, 1), "seeding_method": "sạ hàng",
          "cost_vnd": vnd(a * 1_800_000)}),
    ]
    if "fertilizer" not in season.missing:
        acts.append(("fertilizer", _at(p + timedelta(days=10), 7), "fertilizer_applications",
                     {"fertilizer_name": "DAP", "fertilizer_type": "chemical", "amount_kg": round(a * 80, 1),
                      "nitrogen_percent": 18.0, "phosphorus_percent": 46.0, "potassium_percent": 0.0,
                      "total_cost_vnd": vnd(a * 80 * 19_000)}))
    acts = [x for x in acts if x is not None]
    if not season.complete:
        return acts  # current season: only what has happened so far
    if "fertilizer" not in season.missing:
        for days, share, name in ((22, 0.6, "Urê"), (45, 0.4, "Urê + Kali (đón đòng)")):
            acts.append(("fertilizer", _at(p + timedelta(days=days), 7), "fertilizer_applications",
                         {"fertilizer_name": name, "fertilizer_type": "chemical",
                          "amount_kg": round(a * season.urea_kg_ha * share, 1), "nitrogen_percent": 46.0,
                          "phosphorus_percent": 0.0, "potassium_percent": 0.0,
                          "total_cost_vnd": vnd(a * season.urea_kg_ha * share * 11_000)}))
    if "irrigation" not in season.missing:
        method = "awd" if season.awd else "continuous_flooding"
        for days, m3_ha, level in ((15, 300, 5.0), (40, 320, 6.0), (70, 260, 4.0)):
            acts.append(("irrigation", _at(p + timedelta(days=days), 8), "irrigation_events",
                         {"method": method, "water_volume_m3": round(a * m3_ha * (0.72 if season.awd else 1.0), 1),
                          "water_level_cm": level, "duration_minutes": 180,
                          "pump_energy_kwh": round(a * (16 if season.awd else 22), 1),
                          "total_cost_vnd": vnd(a * 300_000)}))
    if season.pesticide:
        acts.append(("pesticide", _at(p + timedelta(days=35), 7, 30), "pesticide_applications",
                     {"product_name": "Thuốc trừ sâu sinh học (demo)", "active_ingredient": "Bacillus thuringiensis",
                      "amount": round(a * 1.5, 2), "unit": "lít", "total_cost_vnd": vnd(a * 480_000)}))
    if season.harvest is not None and season.yield_t_ha is not None and "harvest" not in season.missing:
        acts.append(("fuel", _at(season.harvest, 7), "fuel_usages",
                     {"fuel_type": "diesel", "amount_liter": round(a * 12, 1), "equipment_name": "Máy gặt đập liên hợp",
                      "total_cost_vnd": vnd(a * 12 * 21_000)}) if season.fuel else None)
        acts.append(("harvest", _at(season.harvest, 14), "harvest_events",
                     {"yield_kg": round(a * season.yield_t_ha * 1000, 1), "harvested_area_ha": a,
                      "moisture_percent": 14.0, "total_cost_vnd": vnd(a * 2_800_000)}))
    return [x for x in acts if x is not None]


def calculable(season: Season) -> bool:
    """Seasons handed to the Carbon Engine: complete records (the engine still decides)."""
    return season.complete and season.status != "planned" and "irrigation" not in season.missing


# ------------------------------------------------------------------------------- reference CSV

class ReferenceCsvError(ValueError):
    pass


@dataclass
class ReferenceSummary:
    sha256: str
    pinned: bool
    years: tuple[int, ...]
    missing_area_years: tuple[int, ...]
    source_files: tuple[str, ...]


def validate_reference_csv(raw: bytes) -> ReferenceSummary:
    """Columns, Viet Nam / rice only, numeric units (kt CH4, ha), unique years; an empty harvested
    area stays missing (never 0). Values are not used anywhere else."""
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if tuple(reader.fieldnames or ()) != REFERENCE_COLUMNS:
        raise ReferenceCsvError(f"unexpected columns {reader.fieldnames}")
    years: list[int] = []
    missing: list[int] = []
    files: set[str] = set()
    for n, row in enumerate(reader, start=2):
        if row["area_m49"] != "704" or row["area"] != "Viet Nam" or row["crop"] != "Rice":
            raise ReferenceCsvError(f"line {n}: not Viet Nam rice")
        try:
            year = int(row["year"])
            float(row["ch4_kt"])
            if row["harvested_area_ha"].strip():
                float(row["harvested_area_ha"])
            else:
                missing.append(year)
        except ValueError as exc:
            raise ReferenceCsvError(f"line {n}: malformed number") from exc
        if year in years:
            raise ReferenceCsvError(f"line {n}: duplicate year {year}")
        years.append(year)
        files.update(x for x in (row["emission_source_file"], row["area_source_file"]) if x)
    if not years:
        raise ReferenceCsvError("no rows")
    digest = hashlib.sha256(raw).hexdigest()
    return ReferenceSummary(digest, digest == REFERENCE_CSV_SHA256, tuple(sorted(years)), tuple(sorted(missing)),
                            tuple(sorted(files)))


# --------------------------------------------------------------------------------------- write

def check_target(url: str, db_url: str, hosted_ref: str | None, approval_ref: str | None) -> bool:
    """True when the target is local. Exits when it is hosted without the owner's references."""
    hosts = {urlparse(url).hostname, urlparse(db_url).hostname}
    if hosts <= LOCAL_HOSTS:
        return True
    if not (hosted_ref and approval_ref):
        sys.exit("refusing: SUPABASE_URL / SUPABASE_DB_URL are not local. Seeding hosted is an owner step "
                 "(--hosted-ref <project ref> --approval-ref <owner approval id>). backend/.env points at hosted: "
                 "set the local stack's values explicitly.")
    if hosted_ref not in (urlparse(url).hostname or ""):
        sys.exit(f"refusing: --hosted-ref {hosted_ref!r} does not match SUPABASE_URL")
    return False


@dataclass
class Report:
    added: dict[str, int] = field(default_factory=dict)
    updated: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)  # the Carbon Engine refused a season with a recorded gap
    errors: list[str] = field(default_factory=list)

    def bump(self, kind: str, table: str, n: int = 1) -> None:
        bucket = getattr(self, kind)
        bucket[table] = bucket.get(table, 0) + n

    def print(self) -> None:
        for kind in ("added", "updated", "skipped"):
            bucket = getattr(self, kind)
            print(f"  {kind:8}: " + (", ".join(f"{k}={v}" for k, v in sorted(bucket.items())) or "nothing"))
        for name in ("warnings", "errors"):
            items = getattr(self, name)
            print(f"  {name:8}: {len(items)}" + "".join(f"\n    - {e}" for e in items))


class Writer:
    """Phase 1: every row in one psycopg transaction (service connection, RLS bypassed)."""

    def __init__(self, cur: Any, report: Report) -> None:
        self.cur, self.report = cur, report

    def one(self, sql: str, params: Sequence[Any] = ()) -> Any:
        self.cur.execute(sql, params)
        row = self.cur.fetchone()
        return row[0] if row else None

    def get_or_create(self, table: str, match: dict[str, Any], values: dict[str, Any]) -> str:
        where = " and ".join(f"{k} = %s" for k in match)
        found = self.one(f"select id from {table} where {where}", list(match.values()))
        if found:
            self.report.bump("skipped", table)
            return str(found)
        cols = {**match, **values}
        self.cur.execute(f"insert into {table} ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))}) "
                         "returning id", list(cols.values()))
        self.report.bump("added", table)
        return str(self.cur.fetchone()[0])

    def fill_nulls(self, table: str, row_id: str, values: dict[str, Any]) -> None:
        changed = False
        for col, value in values.items():
            self.cur.execute(f"update {table} set {col} = %s where id = %s and {col} is null", (value, row_id))
            changed |= self.cur.rowcount > 0
        if changed:
            self.report.bump("updated", table)

    def ensure_link(self, table: str, match: dict[str, Any], values: dict[str, Any]) -> None:
        where = " and ".join(f"{k} = %s" for k in match)
        if self.one(f"select 1 from {table} where {where}", list(match.values())):
            self.report.bump("skipped", table)
            return
        cols = {**match, **values}
        self.cur.execute(f"insert into {table} ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))})",
                         list(cols.values()))
        self.report.bump("added", table)


def demo_accounts(cur: Any) -> dict[str, str]:
    cur.execute("select email, id from auth.users where email = any(%s)", ([FARMER_EMAIL, MANAGER_EMAIL],))
    return {email: str(uid) for email, uid in cur.fetchall()}


def preflight(cur: Any, accounts: dict[str, str]) -> tuple[str | None, list[str]]:
    """The organization id, or refusals that keep real users and farms out of reach."""
    problems = [f"account {e} not found" for e in (FARMER_EMAIL, MANAGER_EMAIL) if e not in accounts]
    cur.execute("select id from organizations where organization_code = %s", (ORG_CODE,))
    org = cur.fetchone()
    if not org:
        return None, problems + [f"organization {ORG_CODE} not found"]
    org_id = str(org[0])
    cur.execute("select user_id::text, role::text from organization_memberships where organization_id = %s", (org_id,))
    members = dict(cur.fetchall())
    expected = {accounts.get(FARMER_EMAIL): "farmer", accounts.get(MANAGER_EMAIL): "cooperative_manager"}
    for uid, role in expected.items():
        if uid and members.get(uid) != role:
            problems.append(f"a demo account is not a {role} of {ORG_CODE}")
    others = [u for u in members if u not in expected]
    if others:
        problems.append(f"{len(others)} member(s) of {ORG_CODE} are not the demo accounts")
    cur.execute("select count(*) from farms where cooperative_id = %s and farm_code not like 'FARM-DEMO-%%'", (org_id,))
    if cur.fetchone()[0]:
        problems.append(f"{ORG_CODE} has farms that are not FARM-DEMO-*")
    if accounts.get(FARMER_EMAIL):
        cur.execute("select count(*) from farm_members fm join farms f on f.id = fm.farm_id "
                    "where fm.user_id = %s and f.cooperative_id <> %s", (accounts[FARMER_EMAIL], org_id))
        if cur.fetchone()[0]:
            problems.append("the demo farmer is a member of a farm outside the demo cooperative")
    return org_id, problems


def write_rows(cur: Any, org_id: str, accounts: dict[str, str], plan: list[Season], report: Report
               ) -> dict[str, tuple[str, Season]]:
    """Phase 1. Returns {season_id: (plot_code, plan)} for the seasons in the plan."""
    w = Writer(cur, report)
    w.fill_nulls("organizations", org_id, {"name": ORG_NAME, "province_name": "Cần Thơ", "district_name": "Thới Lai",
                                           "commune_name": "Định Môn"})
    w.fill_nulls("profiles", accounts[FARMER_EMAIL], {"full_name": "Nguyễn Văn Nông Dân (Demo)"})
    w.fill_nulls("profiles", accounts[MANAGER_EMAIL], {"full_name": "Quản lý HTX (Demo)"})
    farms = {}
    for farm in FARMS:
        farms[farm.code] = w.get_or_create("farms", {"cooperative_id": org_id, "farm_code": farm.code},
                                           {"farm_name": farm.name, "province_name": "Cần Thơ",
                                            "district_name": farm.district, "commune_name": farm.commune})
        w.fill_nulls("farms", farms[farm.code], {"province_name": "Cần Thơ", "district_name": farm.district,
                                                 "commune_name": farm.commune})
    w.ensure_link("farm_members", {"farm_id": farms[FARMER_FARM], "user_id": accounts[FARMER_EMAIL]},
                  {"farm_role": "owner"})
    plots = {}
    for plot in PLOTS:
        plots[plot.code] = w.get_or_create("plots", {"farm_id": farms[plot.farm], "plot_code": plot.code},
                                           {"name": plot.name, "area_ha": plot.area_ha, "latitude": plot.lat,
                                            "longitude": plot.lon})
    seasons: dict[str, tuple[str, Season]] = {}
    for s in plan:
        cur.execute("select area_ha from plots where id = %s", (plots[s.plot],))
        area = float(cur.fetchone()[0])
        sid = w.get_or_create("crop_seasons", {"plot_id": plots[s.plot], "season_code": s.code}, {
            "crop_type": "rice", "variety_name": s.variety, "planting_date": s.planting,
            "expected_harvest_date": s.expected_harvest, "actual_harvest_date": s.harvest, "status": s.status,
            "default_irrigation_method": "awd" if s.awd else "continuous_flooding",
            "ipcc_water_regime": "irrigated_multiple_drainage" if s.awd else "irrigated_continuous_flooding",
            "pre_season_water_regime": "non_flooded_pre_season_lt_180d",
            "cultivation_days": (s.harvest - s.planting).days if s.harvest else None,
            "drainage_event_count": 3 if s.awd else 0,
        })
        seasons[sid] = (s.plot, s)
        bid = w.get_or_create("production_batches", {"crop_season_id": sid, "batch_code": "default"},
                              {"name": f"Lô {s.plot} - {s.code} (demo)",
                               "status": "planned" if s.status == "planned" else "active"})
        planned = activities_for(s, area)
        if w.one("select count(*) from activities where production_batch_id = %s", (bid,)):
            report.bump("skipped", "activities (season already has a journal)", len(planned))
            continue
        for act_type, occurred, detail_table, detail in planned:
            aid = w.one("insert into activities (production_batch_id, activity_type, occurred_at, recorded_at, source, "
                        "note) values (%s, %s, %s, %s, 'web', %s) returning id",
                        (bid, act_type, occurred, occurred, f"{s.tag} dữ liệu demo - {s.code} - {s.variety}"))
            cols = {"activity_id": aid, **detail}
            cur.execute(f"insert into {detail_table} ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))})",
                        list(cols.values()))
            report.bump("added", "activities")
            report.bump("added", detail_table)
    return seasons


def run_carbon(settings: Any, seasons: dict[str, tuple[str, Season]], db_url: str, report: Report) -> None:
    """Phase 2: the real Carbon Engine for calculable seasons without a stored result."""
    from supabase import create_client

    from carbon import ParameterSet
    from infrastructure.supabase_repo import SupabaseCarbonRepository
    from service import CarbonService

    url, key = settings.require_supabase()
    service = CarbonService(SupabaseCarbonRepository(settings, create_client(url, key)),
                            ParameterSet.load(settings.ef_config_path))
    import psycopg

    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute("select distinct crop_season_id::text from carbon_calculations where status = 'succeeded' "
                    "and crop_season_id = any(%s::uuid[])", (list(seasons),))
        done = {r[0] for r in cur.fetchall()}
    for sid, (plot, plan) in sorted(seasons.items(), key=lambda kv: (kv[1][0], kv[1][1].planting)):
        if not calculable(plan):
            continue
        if sid in done:
            report.bump("skipped", "carbon_calculations")
            continue
        try:
            outcome = service.calculate(sid, "as_recorded", persist=True)
            report.bump("added", "carbon_calculations")
            print(f"  carbon {plot} {plan.code}: {outcome.result.total_co2e_kg:,.1f} kg CO2e (Carbon Engine)")
        except Exception as exc:  # noqa: BLE001 - keep the engine's verdict, go on with the next season
            entry = f"carbon {plot} {plan.code}: {type(exc).__name__}: {str(exc)[:160]}"
            # A season with a recorded gap may be refused by the engine: that is the demo's
            # "insufficient data" state, not a seeding error.
            expected = plan.missing or (plan.fuel and type(exc).__name__ == "MissingEmissionFactorError")
            (report.warnings if expected else report.errors).append(entry)


def run_recommendations(settings: Any, seasons: dict[str, tuple[str, Season]], farm_of_plot: dict[str, str],
                        db_url: str, report: Report) -> None:
    """Phase 3: real M05 rules as the demo farmer, for the farmer's harvested Round 19 seasons."""
    password = os.environ.get("DEMO_FARMER_PASSWORD")
    targets = [sid for sid, (plot, plan) in seasons.items()
               if farm_of_plot[plot] == FARMER_FARM and plan.tag == TAG and calculable(plan)]
    import psycopg

    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute("select distinct crop_season_id::text from season_recommendations where crop_season_id = any(%s::uuid[])",
                    (targets,))
        stored = {r[0] for r in cur.fetchall()}
    if stored:
        report.bump("skipped", "season_recommendations (season already has stored ones)", len(stored))
    targets = [sid for sid in targets if sid not in stored]
    if not password or not targets:
        print("  recommendations: nothing to generate (DEMO_FARMER_PASSWORD not set, or no season left)")
        return
    from supabase import create_client

    from infrastructure.read_repo import SupabaseReadRepository
    from infrastructure.recommendation_repo import PostgresRecommendationRepository
    from infrastructure.supabase_repo import SupabaseCarbonRepository
    from carbon import ParameterSet
    from service import CarbonService, RecommendationService

    url, key = settings.require_supabase()
    carbon = CarbonService(SupabaseCarbonRepository(settings, create_client(url, key)),
                           ParameterSet.load(settings.ef_config_path))
    session = create_client(url, settings.supabase_publishable_key or "").auth.sign_in_with_password(
        {"email": FARMER_EMAIL, "password": password}).session
    reader = SupabaseReadRepository(settings, session.access_token)
    service = RecommendationService(carbon, PostgresRecommendationRepository(settings))
    for sid in targets:
        try:
            rows = service.generate(read_repository=reader, crop_season_id=sid)
            if rows:
                report.bump("added", "season_recommendations", len(rows))
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"recommendations {seasons[sid][1].code}: {type(exc).__name__}")


# ----------------------------------------------------------------------------------- verify / purge

def verify(cur: Any, org_id: str) -> int:
    cur.execute("""
        select f.farm_code, count(distinct p.id), count(distinct s.id),
               count(distinct s.id) filter (where s.status = 'active'), count(distinct cc.crop_season_id)
        from farms f left join plots p on p.farm_id = f.id and p.deleted_at is null
        left join crop_seasons s on s.plot_id = p.id
        left join carbon_calculations cc on cc.crop_season_id = s.id and cc.status = 'succeeded'
        where f.cooperative_id = %s group by f.farm_code order by f.farm_code""", (org_id,))
    rows = cur.fetchall()
    cur.execute("select coalesce(sum(p.area_ha), 0), count(*) from plots p join farms f on f.id = p.farm_id "
                "where f.cooperative_id = %s and p.deleted_at is null", (org_id,))
    area, n_plots = cur.fetchone()
    for r in rows:
        print(f"  {r[0]}: plots={r[1]} seasons={r[2]} active={r[3]} with_carbon={r[4]}")
    cur.execute("""select count(*) from (select s.plot_id, s.season_code from crop_seasons s join plots p on p.id = s.plot_id
                   join farms f on f.id = p.farm_id where f.cooperative_id = %s
                   group by 1, 2 having count(*) > 1) d""", (org_id,))
    dupes = cur.fetchone()[0]
    cur.execute("""select count(*) from harvest_events h join activities a on a.id = h.activity_id
                   join production_batches b on b.id = a.production_batch_id join crop_seasons s on s.id = b.crop_season_id
                   join plots p on p.id = s.plot_id join farms f on f.id = p.farm_id
                   where f.cooperative_id = %s and (h.harvested_area_ha > p.area_ha or a.occurred_at::date < s.planting_date)""",
                (org_id,))
    inconsistent = cur.fetchone()[0]
    print(f"  total: farms={len(rows)} plots={n_plots} area_ha={float(area):.2f} duplicate_seasons={dupes} "
          f"inconsistent_harvests={inconsistent}")
    ok = len(rows) == len(FARMS) and n_plots == len(PLOTS) and dupes == 0 and inconsistent == 0
    print("VERIFY PASS" if ok else "VERIFY FAIL")
    return 0 if ok else 1


_R19_PLOTS = ("select p.id from plots p join farms f on f.id = p.farm_id where f.cooperative_id = %(org)s "
              "and p.plot_code = any(%(plots)s)")
_R19_BATCHES = f"select b.id from production_batches b join crop_seasons s on s.id = b.crop_season_id where s.plot_id in ({_R19_PLOTS})"
PURGE_GUARDS = (
    ("members on the Round 19 farms", "select count(*) from farm_members fm join farms f on f.id = fm.farm_id "
                                      "where f.cooperative_id = %(org)s and f.farm_code = any(%(farms)s)"),
    ("Round 19 plots on a farm outside the plan", f"select count(*) from plots p join farms f on f.id = p.farm_id "
                                                  f"where p.id in ({_R19_PLOTS}) and f.farm_code <> all(%(plot_farms)s)"),
    ("plots on the Round 19 farms that are not Round 19 plots",
     "select count(*) from plots p join farms f on f.id = p.farm_id where f.cooperative_id = %(org)s "
     "and f.farm_code = any(%(farms)s) and p.plot_code <> all(%(plots)s)"),
    ("activities not tagged [DEMO-FARM-R19]", f"select count(*) from activities where production_batch_id in ({_R19_BATCHES}) "
                                               "and coalesce(note, '') not like '[DEMO-FARM-R19]%%'"),
    ("MRV case links", f"select count(*) from mrv_case_batches where production_batch_id in ({_R19_BATCHES})"),
    ("benchmark members", f"select count(*) from benchmark_snapshot_members where production_batch_id in ({_R19_BATCHES})"),
    ("MRV evidence", f"select count(*) from mrv_evidence where production_batch_id in ({_R19_BATCHES})"),
    ("knowledge sources on the Round 19 farms", "select count(*) from knowledge_sources k join farms f on f.id = k.farm_id "
                                                "where f.cooperative_id = %(org)s and f.farm_code = any(%(farms)s)"),
)
PURGE_STEPS = (
    ("recommendations (history)", f"delete from recommendations where production_batch_id in ({_R19_BATCHES})"),
    ("resource_metric_snapshots", f"delete from resource_metric_snapshots where production_batch_id in ({_R19_BATCHES})"),
    ("crop_seasons (+ batches, activities, details, Carbon results, stored recommendations)",
     f"delete from crop_seasons where plot_id in ({_R19_PLOTS})"),
    ("plots", f"delete from plots where id in ({_R19_PLOTS})"),
    ("farms", "delete from farms where cooperative_id = %(org)s and farm_code = any(%(farms)s)"),
)


def purge(cur: Any, org_id: str, *, dry_run: bool) -> int:
    params = {"org": org_id, "plots": list(NEW_PLOTS), "farms": list(NEW_FARMS),
              "plot_farms": sorted({p.farm for p in PLOTS if p.new})}
    bad = []
    for label, sql in PURGE_GUARDS:
        cur.execute(sql, params)
        if cur.fetchone()[0]:
            bad.append(label)
    if bad:
        print("PURGE REFUSED (nothing deleted): " + "; ".join(bad))
        return 1
    print(f"=== purge of the Round 19 additions {'(DRY RUN: rolled back) ' if dry_run else ''}===")
    for label, sql in PURGE_STEPS:
        cur.execute(sql, params)
        print(f"  {label}: {cur.rowcount}")
    return 0


# ----------------------------------------------------------------------------------------- main

def local_bootstrap(settings: Any, cur: Any) -> None:
    """LOCAL stack only: the organization and the two accounts that exist on hosted."""
    from supabase import create_client

    url, key = settings.require_supabase()
    admin = create_client(url, key)
    for email, env in ((FARMER_EMAIL, "DEMO_FARMER_PASSWORD"), (MANAGER_EMAIL, "DEMO_MANAGER_PASSWORD")):
        cur.execute("select 1 from auth.users where email = %s", (email,))
        if cur.fetchone():
            continue
        password = os.environ.get(env)
        if not password:
            sys.exit(f"--local-bootstrap needs {env} (process env; never printed)")
        admin.auth.admin.create_user({"email": email, "password": password, "email_confirm": True})
    cur.execute("insert into organizations (organization_code, name, organization_type) values (%s, %s, 'cooperative') "
                "on conflict (organization_code) do nothing", (ORG_CODE, ORG_NAME))
    cur.execute("select id from organizations where organization_code = %s", (ORG_CODE,))
    org_id = cur.fetchone()[0]
    accounts = demo_accounts(cur)
    for email, role in ((FARMER_EMAIL, "farmer"), (MANAGER_EMAIL, "cooperative_manager")):
        cur.execute("insert into organization_memberships (organization_id, user_id, role) values (%s, %s, %s) "
                    "on conflict do nothing", (org_id, accounts[email], role))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--purge", action="store_true")
    parser.add_argument("--confirm-purge")
    parser.add_argument("--reference-csv", type=Path)
    parser.add_argument("--local-bootstrap", action="store_true")
    parser.add_argument("--hosted-ref")
    parser.add_argument("--approval-ref")
    args = parser.parse_args(argv)

    import psycopg

    from infrastructure.config import load_settings

    settings = load_settings()
    url, _ = settings.require_supabase()
    db_url = settings.supabase_db_url or ""
    local = check_target(url, db_url, args.hosted_ref, args.approval_ref)
    if args.local_bootstrap and not local:
        sys.exit("refusing: --local-bootstrap is for a local stack only")
    if args.purge and not args.dry_run and args.confirm_purge != PURGE_CONFIRM:
        sys.exit(f"refusing: a real purge needs --confirm-purge {PURGE_CONFIRM}")

    years: tuple[int, ...] = HISTORY_YEARS
    if args.reference_csv:
        summary = validate_reference_csv(args.reference_csv.read_bytes())
        years = tuple(y for y in HISTORY_YEARS if y in summary.years)
        print(f"reference CSV: sha256 {summary.sha256[:16]}… {'= pinned owner extract' if summary.pinned else 'NOT the pinned extract'}; "
              f"years {summary.years[0]}-{summary.years[-1]}; harvested area missing (kept missing) for "
              f"{list(summary.missing_area_years)}; cites {list(summary.source_files)}. Used only as the history's years.")
    else:
        print("reference CSV not supplied: history uses the FAOSTAT years 2015-2021 (no value of the file is used)")

    plan = full_plan(years)
    report = Report()
    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            if args.local_bootstrap:
                local_bootstrap(settings, cur)
            accounts = demo_accounts(cur)
            org_id, problems = preflight(cur, accounts)
            if problems:
                conn.rollback()
                print("REFUSED (nothing written): " + "; ".join(problems))
                return 1
            if args.verify:
                code = verify(cur, org_id)
                conn.rollback()
                return code
            if args.purge:
                code = purge(cur, org_id, dry_run=args.dry_run)
                if code or args.dry_run:
                    conn.rollback()
                else:
                    conn.commit()
                    print("PURGE DONE")
                return code
            print(f"=== demo farm data {'(DRY RUN: one transaction, rolled back) ' if args.dry_run else ''}-> "
                  f"{urlparse(url).hostname} / {ORG_CODE} ===")
            try:
                seasons = write_rows(cur, org_id, accounts, plan, report)
            except Exception as exc:
                conn.rollback()
                print(f"FAILED, rolled back (nothing written): {type(exc).__name__}: {str(exc)[:200]}")
                return 1
            if args.dry_run:
                conn.rollback()
            else:
                conn.commit()
    if not args.dry_run:
        run_carbon(settings, seasons, db_url, report)
        run_recommendations(settings, seasons, {p.code: p.farm for p in PLOTS}, db_url, report)
    print("report:")
    report.print()
    area = sum(p.area_ha for p in PLOTS)
    print(f"plan: farms={len(FARMS)} plots={len(PLOTS)} area_ha={area:.2f} seasons={len(plan)} "
          f"(accounts: farmer + manager of {ORG_CODE}; credentials never printed)")
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
