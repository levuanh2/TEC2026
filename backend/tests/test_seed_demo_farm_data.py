"""The Round 19 demo farm data plan (scripts/demo/seed_demo_farm_data.py), without a database.

The seed itself was run against an isolated local stack (dry-run, seed, re-run, verify, purge);
these tests pin the plan's promises: scale, history, statuses, recorded gaps that stay gaps,
consistent units and dates, no national statistic copied into a farm, and the hosted guard.
"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_farm_data.py"
_spec = importlib.util.spec_from_file_location("seed_demo_farm_data", _PATH)
seed = importlib.util.module_from_spec(_spec)
sys.modules["seed_demo_farm_data"] = seed  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(seed)

PLAN = seed.full_plan()
AREA = {p.code: p.area_ha for p in seed.PLOTS}
FARM_OF = {p.code: p.farm for p in seed.PLOTS}


def acts(season):
    return seed.activities_for(season, AREA[season.plot])


def test_scale_matches_the_directive():
    assert len(seed.FARMS) == 12
    assert 20 <= len(seed.PLOTS) <= 30
    assert 30 <= sum(AREA.values()) <= 60
    assert len({p.code for p in seed.PLOTS}) == len(seed.PLOTS)
    assert {p.farm for p in seed.PLOTS} == {f.code for f in seed.FARMS}


def test_only_the_farmers_farm_is_linked_to_an_account():
    assert seed.FARMER_FARM == "FARM-DEMO-001"
    assert seed.FARMER_FARM not in seed.NEW_FARMS
    assert all(f.new == (f.code in seed.NEW_FARMS) for f in seed.FARMS)


def test_new_rows_say_demo():
    assert all("(demo)" in f.name for f in seed.FARMS if f.new)
    assert all("(demo)" in p.name for p in seed.PLOTS if p.new)


def test_history_changes_practice_in_2019():
    history = {s.code: s for s in PLAN if s.plot == "PLOT-013"}
    for year in range(2015, 2019):
        assert history[f"LS-DX-{year}"].awd is False
    for year in range(2019, 2022):
        assert history[f"LS-DX-{year}"].awd is True
    assert all(s.status == "harvested" for c, s in history.items() if c.startswith("LS-"))


def test_every_status_of_the_directive_is_present():
    statuses = {s.status for s in PLAN}
    assert {"planned", "active", "harvested"} <= statuses
    assert any(s.missing for s in PLAN), "an insufficient-data season"
    assert any(seed.calculable(s) for s in PLAN), "a computed season"
    current = [s for s in PLAN if s.code == "HTX-DX-2027"]
    assert current and all(s.status == "active" and not s.complete for s in current)


def test_season_codes_are_unique_per_plot():
    keys = [(s.plot, s.code) for s in PLAN]
    assert len(keys) == len(set(keys))


def test_at_most_one_active_season_per_plot():
    active = [s.plot for s in PLAN if s.status == "active"]
    assert len(active) == len(set(active))


def test_dates_and_units_are_consistent():
    for s in PLAN:
        if s.harvest:
            assert s.harvest > s.planting
        for kind, occurred, table, row in acts(s):
            when = date.fromisoformat(occurred[:10])
            if kind != "straw_management" and not (kind == "fuel" and when < s.planting):
                assert when >= s.planting, (s.code, kind)
            if table == "harvest_events":
                assert row["harvested_area_ha"] <= AREA[s.plot]
                assert 4000 <= row["yield_kg"] / row["harvested_area_ha"] <= 8000  # kg/ha of paddy
            if table == "fertilizer_applications":
                assert 0 < row["amount_kg"] / AREA[s.plot] < 300
            if table == "pesticide_applications":
                assert row["unit"] == "lít"


def test_a_recorded_gap_leaves_the_record_out_never_zero():
    for s in PLAN:
        rows = acts(s)
        tables = [t for _, _, t, _ in rows]
        if "fertilizer" in s.missing:
            assert "fertilizer_applications" not in tables
        if "irrigation" in s.missing:
            assert "irrigation_events" not in tables
        if "harvest" in s.missing:
            assert "harvest_events" not in tables
        if "cost" in s.missing:
            assert all(r.get("total_cost_vnd", r.get("cost_vnd")) is None for *_, r in rows)
        for *_, r in rows:
            for key in ("amount_kg", "yield_kg", "seed_kg", "amount_liter", "water_volume_m3"):
                assert r.get(key) != 0


def test_planned_seasons_have_no_journal():
    assert all(acts(s) == [] for s in PLAN if s.status == "planned")


def test_fuel_only_where_the_pending_factor_warning_is_intended():
    fuel = {(s.plot, s.code) for s in PLAN if any(k == "fuel" for k, *_ in acts(s))}
    assert fuel
    assert all(code == "HTX-DX-2027" or (plot, code) == ("PLOT-024", "HTX-HT-2026") for plot, code in fuel)


def test_no_national_statistic_reaches_a_farm():
    """FAOSTAT values (kt CH4, national hectares) never appear in a season or activity."""
    for s in PLAN:
        assert s.yield_t_ha is None or s.yield_t_ha < 10
        for *_, row in acts(s):
            assert row.get("harvested_area_ha", 0) < 10


HEADER = ",".join(seed.REFERENCE_COLUMNS)


def _row(year, area="7000000"):
    return (f"704,Viet Nam,{year},Rice,1000.5,{area},FAOSTAT,E,emissions_agriculture_rice_cultivation_e_all_data_norm.csv,"
            f"FAOSTAT_data_en_11-14-2023.csv,national,reference only")


def test_reference_csv_is_validated_and_gaps_stay_missing():
    raw = ("﻿" + "\n".join([HEADER, _row(2015), _row(2020, ""), _row(2021, "")]) + "\n").encode()
    summary = seed.validate_reference_csv(raw)
    assert summary.years == (2015, 2020, 2021)
    assert summary.missing_area_years == (2020, 2021)
    assert summary.sha256 == hashlib.sha256(raw).hexdigest()
    assert summary.pinned is False
    assert seed.full_plan(y for y in seed.HISTORY_YEARS if y in summary.years)


@pytest.mark.parametrize("body", [
    "a,b\n1,2\n",
    HEADER + "\n" + _row(2015).replace("Viet Nam", "Thailand") + "\n",
    HEADER + "\n" + _row(2015) + "\n" + _row(2015) + "\n",
    HEADER + "\n" + _row(2015).replace("1000.5", "n/a") + "\n",
    HEADER + "\n",
])
def test_reference_csv_refuses_other_files(body):
    with pytest.raises(seed.ReferenceCsvError):
        seed.validate_reference_csv(body.encode())


def test_hosted_target_needs_the_owner_references():
    assert seed.check_target("http://127.0.0.1:54321", "postgresql://u@localhost:54322/p", None, None) is True
    with pytest.raises(SystemExit):
        seed.check_target("https://abc.supabase.co", "postgresql://u@db.abc.supabase.co/p", None, None)
    with pytest.raises(SystemExit):
        seed.check_target("https://abc.supabase.co", "postgresql://u@db.abc.supabase.co/p", "other", "ref")
    assert seed.check_target("https://abc.supabase.co", "postgresql://u@db.abc.supabase.co/p", "abc", "ref") is False


def test_purge_only_touches_round_19_rows():
    assert set(seed.NEW_PLOTS) == {f"PLOT-{n:03d}" for n in range(13, 27)}
    assert set(seed.NEW_FARMS) == {f"FARM-DEMO-{n:03d}" for n in range(9, 13)}
    # every delete is scoped to the demo cooperative and to the Round 19 farm or plot codes
    for _, sql in seed.PURGE_STEPS:
        assert sql.startswith("delete from ") and "%(org)s" in sql
        assert "%(plots)s" in sql or "%(farms)s" in sql
    assert seed.PURGE_CONFIRM == "HTX-DEMO-001-R19"
