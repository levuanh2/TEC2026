"""Round 20 patch scripts/demo/close_harvested_demo_seasons.py, without a database: a season is closed
only when the diary already records its harvest; nothing is invented; hosted writes need owner refs."""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "close_harvested_demo_seasons.py"
_spec = importlib.util.spec_from_file_location("close_harvested_demo_seasons", _PATH)
patch = importlib.util.module_from_spec(_spec)
sys.modules["close_harvested_demo_seasons"] = patch
_spec.loader.exec_module(patch)

TODAY = date(2026, 12, 4)
PLANTED = date(2025, 11, 22)


def row(recorded, status="active", actual=None, planting=PLANTED):
    return ("id-1", "PLOT-001", "FARM-DEMO-001", planting, status, actual, recorded)


def test_a_recorded_harvest_closes_the_season():
    assert patch.decide(row(date(2026, 3, 5)), TODAY) == (True, "harvest recorded on 2026-03-05")


@pytest.mark.parametrize("candidate, reason", [
    (row(None), "no harvest recorded"),
    (row(date(2025, 11, 1)), "before planting"),
    (row(date(2027, 1, 1)), "in the future"),
    (row(date(2026, 3, 5), status="harvested"), "not an open season"),
    (row(date(2026, 3, 5), actual=date(2026, 3, 5)), "not an open season"),
])
def test_anything_else_stays_as_it_is(candidate, reason):
    close, why = patch.decide(candidate, TODAY)
    assert close is False and reason in why


def test_scope_is_the_demo_cooperative_and_one_season_code():
    assert patch.ORG_CODE == "HTX-DEMO-001" and patch.SEASON_CODE == "HTX-DX-2026"
    assert "farm_code like 'FARM-DEMO-%%'" in patch.CANDIDATES
    assert "status = 'active'" in patch.CLOSE and "actual_harvest_date is null" in patch.CLOSE
    for word in ("insert", "delete"):
        assert word not in (patch.CANDIDATES + patch.CLOSE).lower()


def test_hosted_apply_needs_the_owner_references():
    local = ("http://127.0.0.1:54321", "postgresql://u@localhost:54322/p")
    hosted = ("https://abc.supabase.co", "postgresql://u@db.abc.supabase.co/p")
    patch.check_target(*local, None, None, True)
    patch.check_target(*hosted, None, None, False)          # dry-run may read hosted
    with pytest.raises(SystemExit):
        patch.check_target(*hosted, None, None, True)
    with pytest.raises(SystemExit):
        patch.check_target(*hosted, "other", "ref", True)
    patch.check_target(*hosted, "abc", "ref", True)
