"""Round 21 demo drift check / restore (scripts/demo/demo_data_drift.py), without a database.

The tool itself was run against an isolated local stack (snapshot, edits, diff, dry-run restore,
apply); these tests pin the classification (new / missing / modified), the restore plan's order and
scope, the baseline hash, and the refusals.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "demo_data_drift.py"
_spec = importlib.util.spec_from_file_location("demo_data_drift", _PATH)
drift = importlib.util.module_from_spec(_spec)
sys.modules["demo_data_drift"] = drift
_spec.loader.exec_module(drift)

ACT = {"id": "a1", "production_batch_id": "b1", "activity_type": "fertilizer", "occurred_at": "2025-12-02T07:00:00+00:00",
       "note": "[DEMO-HTX-001] dữ liệu demo", "deleted_at": None, "updated_at": "t0", "row_version": 1}
FERT = {"activity_id": "a1", "amount_kg": 96.0, "fertilizer_name": "DAP"}


def test_identical_rows_are_clean_and_volatile_columns_are_ignored():
    live = {**ACT, "updated_at": "t9", "row_version": 7, "server_received_at": "x"}
    assert drift.diff_table("activities", ("id",), [ACT], [live]).clean


def test_new_missing_and_modified_are_told_apart():
    other = {**ACT, "id": "a2"}
    added = {**ACT, "id": "a3", "note": "do người dùng thêm"}
    d = drift.diff_table("activities", ("id",), [ACT, other], [{**ACT, "deleted_at": "2026-12-04T00:00:00Z"}, added])
    assert [r["id"] for r in d.new] == ["a3"]
    assert [r["id"] for r in d.missing] == ["a2"]
    (base, live, changes), = d.modified
    assert changes == {"deleted_at": (None, "2026-12-04T00:00:00Z")}  # a soft delete is a modification


def test_a_column_added_by_a_migration_is_no_drift_while_it_is_unset():
    assert drift.diff_table("activities", ("id",), [ACT], [{**ACT, "new_col": None}]).clean
    assert not drift.diff_table("activities", ("id",), [ACT], [{**ACT, "new_col": 1}]).clean


def test_composite_primary_keys():
    m = {"farm_id": "f1", "user_id": "u1", "farm_role": "owner"}
    d = drift.diff_table("farm_members", ("farm_id", "user_id"), [m], [{**m, "farm_role": "viewer"}])
    assert len(d.modified) == 1 and not d.new and not d.missing


def test_baseline_hash_is_order_independent_and_detects_edits():
    a = {"farms": [{"id": "1", "farm_code": "FARM-DEMO-001"}]}
    b = json.loads(json.dumps(a))
    assert drift.baseline_sha256(a, "org-1", "localhost:55622") == drift.baseline_sha256(b, "org-1", "localhost:55622")
    b["farms"][0]["farm_code"] = "X"
    assert drift.baseline_sha256(a, "org-1", "localhost:55622") != drift.baseline_sha256(b, "org-1", "localhost:55622")
    assert drift.baseline_sha256(a, "org-1", "localhost:55622") != drift.baseline_sha256(a, "org-2", "localhost:55622")
    assert drift.baseline_sha256(a, "org-1", "localhost:55622") != drift.baseline_sha256(a, "org-1", "localhost:55623")


def test_load_baseline_refuses_an_edited_file(tmp_path):
    tables = {"farms": [{"id": "1"}]}
    doc = {"format": drift.FORMAT, "organization_code": drift.ORG_CODE, "organization_id": "org-1",
           "target": "localhost:55622", "sha256": drift.baseline_sha256(tables, "org-1", "localhost:55622"),
           "tables": tables}
    path = tmp_path / "b.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert drift.load_baseline(path)["tables"] == tables
    doc["tables"]["farms"][0]["id"] = "2"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        drift.load_baseline(path)


@pytest.mark.parametrize("field,value", [("organization_id", "org-2"), ("target", "localhost:55623")])
def test_baseline_metadata_tampering_is_rejected(tmp_path, field, value):
    tables = {"farms": [{"id": "1"}]}
    doc = {"format": drift.FORMAT, "organization_code": drift.ORG_CODE, "organization_id": "org-1",
           "target": "localhost:55622", "sha256": drift.baseline_sha256(tables, "org-1", "localhost:55622"),
           "tables": tables}
    doc[field] = value
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        drift.load_baseline(path)


def _drifts():
    return {
        "plots": drift.TableDrift("plots", ("id",), missing=[{"id": "p2", "plot_code": "PLOT-002", "area_ha": 1.5}]),
        "activities": drift.diff_table("activities", ("id",), [ACT], [{**ACT, "note": "sửa", "deleted_at": "d"},
                                                                     {**ACT, "id": "a9"}]),
        "fertilizer_applications": drift.diff_table("fertilizer_applications", ("activity_id",), [FERT], []),
    }


COLUMNS = {t: ["id", "activity_id", "production_batch_id", "activity_type", "occurred_at", "note", "deleted_at",
               "plot_code", "area_ha", "amount_kg", "fertilizer_name", "updated_at", "row_version"]
           for t in drift.RESTORABLE}


def test_restore_plan_order_and_contents():
    plan = drift.restore_plan(_drifts(), COLUMNS, delete_new=False)
    assert [(s.table, s.action) for s in plan] == [
        ("plots", "insert"), ("activities", "update"), ("fertilizer_applications", "insert")]
    update = plan[1]
    assert "note = (s.r).note" in update.sql and "deleted_at = (s.r).deleted_at" in update.sql
    assert "updated_at =" not in update.sql and "row_version" not in update.sql
    assert json.loads(update.params[0])["note"] == ACT["note"]  # back to the baseline value
    assert all(s.sql.startswith(("update public.", "insert into public.")) for s in plan)


def test_new_rows_are_deleted_only_on_request_children_first():
    assert all(s.action != "delete" for s in drift.restore_plan(_drifts(), COLUMNS, delete_new=False))
    drifts = {**_drifts(), "plots": drift.TableDrift("plots", ("id",), new=[{"id": "p9", "plot_code": "PLOT-099"}])}
    plan = drift.restore_plan(drifts, COLUMNS, delete_new=True)
    deletes = [s for s in plan if s.action == "delete"]
    assert [(s.table, s.params) for s in deletes] == [("activities", ("a9",)), ("plots", ("p9",))]
    assert [s.action for s in plan[:2]] == ["delete", "delete"]


def test_generated_columns_are_never_written():
    cols = {**COLUMNS, "plots": ["id", "plot_code"]}  # area_ha "generated" on this database
    insert = drift.restore_plan(_drifts(), cols, delete_new=False)[0]
    assert "area_ha" not in insert.sql


def test_seasons_with_a_changed_journal_need_a_carbon_recompute():
    baseline = {"production_batches": [{"id": "b1", "crop_season_id": "s1"}], "activities": [ACT]}
    assert drift.seasons_to_recompute(_drifts(), baseline) == ["s1"]
    assert drift.seasons_to_recompute({}, baseline) == []


def test_affected_seasons_follow_both_baseline_and_live_relationships():
    baseline = {"farms": [{"id": "f1"}], "plots": [{"id": "p1", "farm_id": "f1"}],
                "crop_seasons": [{"id": "s1", "plot_id": "p1"}, {"id": "s2", "plot_id": "p1"}],
                "production_batches": [{"id": "b1", "crop_season_id": "s1"}],
                "activities": [{"id": "a1", "production_batch_id": "b1"}]}
    live = {**baseline, "production_batches": [*baseline["production_batches"],
                                               {"id": "b2", "crop_season_id": "s2"}],
            "activities": [{"id": "a1", "production_batch_id": "b2"}]}
    changed_activity = drift.diff_table("activities", ("id",), baseline["activities"], live["activities"])
    assert drift.seasons_to_recompute({"activities": changed_activity}, baseline, live) == ["s1", "s2"]
    changed_plot = drift.diff_table("plots", ("id",), baseline["plots"],
                                    [{**baseline["plots"][0], "area_ha": 2.0}])
    assert drift.seasons_to_recompute({"plots": changed_plot}, baseline, live) == ["s1", "s2"]
    new_activity = drift.diff_table("activities", ("id",), [], [{"id": "a2", "production_batch_id": "b2"}])
    assert drift.seasons_to_recompute({"activities": new_activity}, baseline, live) == ["s2"]


def test_hosted_apply_needs_independent_matching_owner_approval(tmp_path):
    baseline = tmp_path / "baseline.json"
    baseline.write_text("{}", encoding="utf-8")
    doc = {"sha256": "a" * 64, "organization_id": "org-1", "target": "db.example:5432"}
    assert "needs --approval-file" in drift.check_owner_approval(None, baseline, doc, "owner-1")
    approval = tmp_path / "approval.json"
    data = {"approved_sha256": "a" * 64, "organization_code": drift.ORG_CODE,
            "organization_id": "org-1", "target": "db.example:5432", "approval_ref": "owner-1",
            "approved_by": "Owner", "approved_at": "2026-12-04T00:00:00Z"}
    approval.write_text(json.dumps(data), encoding="utf-8")
    assert drift.check_owner_approval(approval, baseline, doc, "owner-1") is None
    data["approved_sha256"] = "b" * 64
    approval.write_text(json.dumps(data), encoding="utf-8")
    assert "does not match" in drift.check_owner_approval(approval, baseline, doc, "owner-1")


def test_api_refresh_verifies_carbon_and_m05_without_claiming_partial_success():
    calls = []
    calc_id = "11111111-1111-1111-1111-111111111111"

    def succeed(method, url, _token, payload=None):
        calls.append((method, url, payload))
        if url.endswith("/carbon/calculate"):
            return 200, {"calculation_id": calc_id}
        if "/carbon?" in url:
            return 200, {"calculation_id": calc_id, "input_hash": "a" * 64}
        if url.endswith("/carbon/readiness"):
            return 200, {"input_hash": "a" * 64}
        return 200, {"items": []}

    result = drift.refresh_one("season-1", "http://127.0.0.1:8010", "fake", succeed)
    assert result["complete"] is True
    assert [method for method, _, _ in calls] == ["POST", "GET", "GET", "POST", "GET"]
    assert calls[0][2] == {"crop_season_id": "season-1", "water_regime_scenario": "as_recorded"}
    assert calls[3][1].endswith("/crop-seasons/season-1/recommendations/generate")

    def carbon_blocked(method, url, _token, payload=None):
        return (422, None) if url.endswith("/carbon/calculate") else (200, {"items": []})

    incomplete = drift.refresh_one("season-1", "http://127.0.0.1:8010", "fake", carbon_blocked)
    assert incomplete["carbon_post"] == 422
    assert incomplete["carbon_get"] is None
    assert incomplete["recommendations_post"] == 200
    assert incomplete["complete"] is False

    def stale(method, url, token, payload=None):
        status, body = succeed(method, url, token, payload)
        if url.endswith("/carbon/readiness"):
            body = {"input_hash": "b" * 64}
        return status, body

    assert drift.refresh_one("season-1", "http://127.0.0.1:8010", "fake", stale)["complete"] is False


@pytest.mark.skipif(not os.environ.get("R21_LOCAL_DB_URL"), reason="isolated local demo DB not configured")
def test_local_restore_locks_the_demo_graph_and_detects_fk_dependents():
    """Run with R21_LOCAL_DB_URL against a seeded disposable local stack only."""
    import psycopg

    db_url = os.environ["R21_LOCAL_DB_URL"]
    assert drift.target_id(db_url).startswith(("127.0.0.1:", "localhost:"))
    with psycopg.connect(db_url) as first, psycopg.connect(db_url) as concurrent:
        with first.cursor() as cur:
            cur.execute("set transaction isolation level serializable")
            org_id = drift.org_id_of(cur)
            assert org_id is not None
            drift.lock_tenant_rows(cur, org_id)
            cur.execute("select to_jsonb(a) from public.activities a where a.production_batch_id in ("
                        + drift._BATCHES + ") and a.activity_type = 'fertilizer' limit 1", {"org": org_id})
            activity = drift.canonical(cur.fetchone()[0])
            assert "public.fertilizer_applications" in drift.delete_dependents(cur, "activities", activity)
        with concurrent.cursor() as other:
            other.execute("set lock_timeout = '500ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                other.execute("update public.activities set note = note || ' race' where id = %s", (activity["id"],))
        concurrent.rollback()
        first.rollback()


def test_every_query_is_scoped_to_the_demo_cooperative():
    for table, scope in (*drift.TABLES, *drift.DERIVED):
        assert "%(org)s" in scope, table
    assert {"carbon_calculations", "season_recommendations"}.isdisjoint(drift.RESTORABLE)


def test_hosted_needs_owner_refs_even_to_read(monkeypatch):
    with pytest.raises(SystemExit, match="owner step"):
        drift.seed.check_target("https://abc.supabase.co", "postgresql://db.abc.supabase.co/postgres", None, None)


def _seeded_tables():
    """The seed plan as a snapshot would read it (ids = codes)."""
    seed = drift.seed
    farms = [{"id": f.code, "farm_code": f.code} for f in seed.FARMS]
    plots = [{"id": p.code, "farm_id": p.farm, "plot_code": p.code, "area_ha": p.area_ha, "deleted_at": None}
             for p in seed.PLOTS]
    seasons = [{"id": f"{s.plot}/{s.code}", "plot_id": s.plot, "season_code": s.code} for s in seed.full_plan()]
    acts = [{"id": "a1", "note": f"{seed.TAG} dữ liệu demo", "deleted_at": None}]
    return {"farms": farms, "plots": plots, "crop_seasons": seasons, "activities": acts,
            "organization_memberships": [{"user_id": "uf"}, {"user_id": "um"}],
            "farm_members": [{"farm_id": seed.FARMER_FARM, "user_id": "uf"}]}


ACCOUNTS = {drift.seed.FARMER_EMAIL: "uf", drift.seed.MANAGER_EMAIL: "um"}


def test_plan_check_passes_on_the_seeded_dataset():
    assert drift.plan_check(_seeded_tables(), ACCOUNTS) == []


def test_plan_check_catches_edits_a_snapshot_would_otherwise_keep():
    t = _seeded_tables()
    t["activities"].append({"id": "a2", "note": "tôi ghi thêm", "deleted_at": None})
    t["activities"][0]["deleted_at"] = "2026-12-01T00:00:00Z"
    t["plots"][0]["area_ha"] = 9.9
    t["crop_seasons"].append({"id": "x", "plot_id": "PLOT-001", "season_code": "VU-LA"})
    t["crop_seasons"] = [s for s in t["crop_seasons"] if s["id"] != "PLOT-013/LS-DX-2015"]
    t["organization_memberships"].append({"user_id": "stranger"})
    found = "\n".join(drift.plan_check(t, ACCOUNTS))
    for expected in ("1 activity without a demo tag", "1 activity soft-deleted", "plot area differs",
                     "season not in the seed plan: PLOT-001 VU-LA", "season of the seed plan missing: PLOT-013 LS-DX-2015",
                     "1 organization member(s) are not the demo accounts"):
        assert expected in found
