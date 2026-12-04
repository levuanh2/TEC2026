"""Close the HTX-DEMO-001 baseline seasons HTX-DX-2026 whose harvest is already in the diary.

Round 20. The baseline seed of 2025-10-29 left the 12 Đông Xuân 2025–2026 seasons "active", although
their expected harvest (2026-03-05) is long past and most of them record a harvest. This patch moves a
season to "harvested" ONLY when the diary already proves it; it creates no activity, no harvest and no
number, and leaves every other season alone.

A season is closed when ALL hold:
* organization HTX-DEMO-001, season_code HTX-DX-2026, status 'active', actual_harvest_date NULL;
* at least one harvest activity with a harvest_events row (the recorded harvest);
* that harvest date is on or after the planting date and not in the future.
Its actual_harvest_date becomes the latest recorded harvest date; status active -> harvested (the
lifecycle step the app itself allows). A season without a recorded harvest stays active: no harvest is
invented to force it closed.

    cd backend          # SUPABASE_URL / SUPABASE_DB_URL set EXPLICITLY (backend/.env points at hosted)
    python ../scripts/demo/close_harvested_demo_seasons.py                 # dry-run: one transaction, rolled back
    python ../scripts/demo/close_harvested_demo_seasons.py --apply         # local stack
    python ../scripts/demo/close_harvested_demo_seasons.py --apply --hosted-ref <ref> --approval-ref <owner approval>

Undo (the same rows, by id, printed at apply time): status 'active', actual_harvest_date NULL.
Carbon results, recommendations and activities are not touched, so nothing else needs undoing.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from typing import Any, Sequence
from urllib.parse import urlparse

ORG_CODE = "HTX-DEMO-001"
SEASON_CODE = "HTX-DX-2026"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", None}

#: every HTX-DX-2026 season of the demo cooperative that is still active, with its recorded harvest date
CANDIDATES = """
select s.id::text, p.plot_code, f.farm_code, s.planting_date, s.status::text, s.actual_harvest_date,
       (select max(a.occurred_at)::date from activities a
          join harvest_events h on h.activity_id = a.id
          join production_batches b on b.id = a.production_batch_id
         where b.crop_season_id = s.id) as recorded_harvest
  from crop_seasons s
  join plots p on p.id = s.plot_id
  join farms f on f.id = p.farm_id
  join organizations o on o.id = f.cooperative_id
 where o.organization_code = %(org)s and s.season_code = %(season)s and s.status = 'active'
   and s.actual_harvest_date is null and f.farm_code like 'FARM-DEMO-%%'
 order by p.plot_code
"""

CLOSE = """
update crop_seasons set status = 'harvested', actual_harvest_date = %(harvest)s
 where id = %(id)s and season_code = %(season)s and status = 'active' and actual_harvest_date is null
"""


def check_target(url: str, db_url: str, hosted_ref: str | None, approval_ref: str | None, apply: bool) -> None:
    """A hosted target is written only with the owner's references; a dry-run may read it."""
    hosts = {urlparse(url).hostname, urlparse(db_url).hostname}
    if hosts <= LOCAL_HOSTS or not apply:
        return
    if not (hosted_ref and approval_ref):
        sys.exit("refusing: the target is not local. Applying on hosted is an owner step "
                 "(--hosted-ref <project ref> --approval-ref <owner approval id>).")
    if hosted_ref not in (urlparse(url).hostname or ""):
        sys.exit(f"refusing: --hosted-ref {hosted_ref!r} does not match SUPABASE_URL")


def decide(row: Sequence[Any], today: date) -> tuple[bool, str]:
    """(close?, reason) for one candidate row from CANDIDATES."""
    _id, _plot, _farm, planting, status, actual, recorded = row
    if status != "active" or actual is not None:
        return False, "not an open season"
    if recorded is None:
        return False, "no harvest recorded in the diary: stays active"
    if recorded < planting:
        return False, f"recorded harvest {recorded} is before planting {planting}"
    if recorded > today:
        return False, f"recorded harvest {recorded} is in the future"
    return True, f"harvest recorded on {recorded}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="commit (default: dry-run, rolled back)")
    parser.add_argument("--hosted-ref")
    parser.add_argument("--approval-ref")
    args = parser.parse_args(argv)
    url, db_url = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_DB_URL", "")
    if not db_url:
        sys.exit("refusing: set SUPABASE_URL and SUPABASE_DB_URL explicitly")
    check_target(url, db_url, args.hosted_ref, args.approval_ref, args.apply)

    import psycopg  # backend dependency; imported here so the pure helpers test without it

    today = date.today()
    with psycopg.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute(CANDIDATES, {"org": ORG_CODE, "season": SEASON_CODE})
        rows = cur.fetchall()
        closed = 0
        for row in rows:
            close, reason = decide(row, today)
            print(f"  {row[1]} ({row[2]}) {row[0]}: {'CLOSE' if close else 'keep'} - {reason}")
            if close:
                cur.execute(CLOSE, {"id": row[0], "season": SEASON_CODE, "harvest": row[6]})
                closed += cur.rowcount
        print(f"{ORG_CODE} {SEASON_CODE}: active={len(rows)} to_harvested={closed} kept_active={len(rows) - closed}")
        if args.apply:
            conn.commit()
            print("APPLIED")
        else:
            conn.rollback()
            print("DRY-RUN: rolled back, nothing changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
