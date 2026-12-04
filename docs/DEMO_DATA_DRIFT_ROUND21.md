# Round 21 — Demo data drift and restore

## Scope

`scripts/demo/demo_data_drift.py` snapshots the rows under `HTX-DEMO-001`, compares the live cooperative with an owner-accepted baseline, and prepares a scoped restore. This round did not read from or mutate the hosted project. The baseline created below is **local test evidence**, not a baseline for hosted use.

## Safety contract

- A snapshot requires the seed's structural `--verify` check and a plan check for the expected farms, plots, areas, seasons, demo tags, non-deleted rows and demo membership. These checks cannot prove that a tagged activity's quantity was never changed. The owner must review a proposed hosted baseline before accepting its SHA-256.
- Baseline format `agricarbon-demo-baseline/2` hashes the data **and** organization ID, organization code and database endpoint. A baseline from one endpoint is refused at another endpoint, even on `diff`.
- `restore` uses a serializable transaction and locks the demo organization, farms, plots, seasons, batches, activities and details before comparing. New FK children cannot appear between the plan and its execution. The command rolls back by default. With `--delete-new`, children are deleted first; before each deletion the tool checks **all** PostgreSQL foreign keys for remaining dependents, including derived and non-demo tables, and refuses any cascading or `SET NULL` side effect. Parents are inserted or updated afterward.
- Hosted apply requires both `--confirm` and an **independent owner approval JSON file outside the repository**. Its full SHA-256, organization ID, endpoint and approval reference must match the baseline. A prefix copied from the baseline itself does not count as owner acceptance.
- Carbon calculations and stored recommendations are compared but not rewritten by `restore`. The output distinguishes `DATA RESTORED` from `DERIVED REFRESH PENDING`. Running the seed again does not replace an existing succeeded Carbon calculation.
- The private refresh plan records every affected surviving season, removed season and derived row difference. A separate `refresh` command calls the actual Carbon API, checks its stored result against the current readiness input hash **and the target database**, then generates and reads M05 recommendations. It reports completion only if every listed season passes all checks. Failed or unverified seasons remain pending; unrelated derived differences need owner review.
- Hosted operations require explicit project and approval references. Do not reuse the local SHA below for hosted data.

## Local verification (2026-12-04)

Isolated Supabase stack: `tec2026-r21`, API `127.0.0.1:55621`, Postgres `127.0.0.1:55622`. The setup inserted only synthetic demo accounts and seed rows into this stack. Seed verification passed: 12 farms, 26 plots, 42.85 ha, 105 seasons, 950 activities. No Carbon or recommendation rows were generated for this fixture.

1. Snapshot: seed verify PASS, plan check 0 anomalies; local baseline v1 SHA `bc2c77939b23`.
2. Changed one activity note, removed one fertilizer detail, added one activity. `diff` reported 1 MODIFIED, 1 MISSING and 1 NEW row, and 2 affected seasons.
3. `restore --delete-new` dry run executed all 3 statements and rolled back. `restore --delete-new --apply --confirm bc2c77939b23` applied 3 statements. The next `diff` returned `NO DRIFT`.
4. After the metadata binding fix, created a clean v2 local baseline with SHA `95434d2f70f1`; its `diff` returned `NO DRIFT`. Pointing that baseline at a different local DB port was refused before connecting.
5. `python -m pytest tests/test_demo_data_drift.py -q`: **16 passed**. The suite covers drift classification, restore planning and order, generated columns, baseline tamper rejection, target binding and plan anomalies.

The local stack remains seeded and clean relative to the v2 local baseline. No hosted baseline was created or accepted, and no hosted restore was run.

## Continuation verification (2026-12-04)

- Unit tests: **19 passed**. A one-off isolated local DB integration check showed a concurrent activity update timing out behind the restore locks and an existing fertilizer detail blocking deletion of its parent activity. That environment-dependent check is recorded here rather than skipped in the default suite, because CI has a strict no-new-skips policy.
- Local `--delete-new` dry run and apply succeeded after the safety changes. An unrelated organization `HTX-OUTSIDE-R21` remained present; the demo baseline returned `NO DRIFT`.
- Local apply with `--refresh-plan-out` produced a private receipt and printed the affected season ID. It reported `DATA RESTORED` and `DERIVED REFRESH PENDING` as separate states.
- An HTTP mock returned **200 for all five** Carbon POST/GET/readiness and M05 POST/GET calls without writing a Carbon row to the target DB. The refresh command returned an incomplete status and left the receipt `failed`, as required. This is a safety test, **not** a real Carbon calculation. The production refresh command compares the stored calculation and readiness fingerprint with the target database before reporting success.
- The Windows global Python environment could not collect the unfiltered backend suite: its installed `torchvision` fails to load `torchvision::nms`, and `hypothesis` is missing. With the two CV test modules excluded, the suite completed **2331 passed, 756 skipped, 3 failed**. Those three failures are in `test_route_auth_inventory.py`: this host's FastAPI version lacks the `_IncludedRouter` wrapper expected by that test. The new focused suite passed; the PR's Linux CI remains the full regression gate.
- Final review caught and fixed a local variable collision in `restore`: handling a new row for deletion overwrote the live graph used to list affected seasons. The graph now remains intact for the Carbon refresh plan.

## Owner runbook for hosted use (prepared; not executed)

1. Set the three Supabase connection variables **in the process environment** to the intended project. Choose private paths outside every public checkout. Run `snapshot --out <private-baseline> --hosted-ref <ref> --approval-ref <review-id>`. Review its seed check, plan anomalies, row counts and sampled values. A clean plan check cannot prove that tagged quantities were never edited.
2. The owner creates a **separate private** JSON approval record after review:

   ```json
   {"approved_sha256":"<full 64-character baseline SHA>","organization_code":"HTX-DEMO-001","organization_id":"<ID from baseline>","target":"<DB host:port from baseline>","approval_ref":"<review-id>","approved_by":"<owner>","approved_at":"<UTC timestamp>"}
   ```

3. Run `diff --baseline <private-baseline>` and `restore --baseline <private-baseline> --delete-new` as a dry run. Inspect every proposed deletion. If any FK blocker appears, stop and investigate; the command rolls back.
4. When the owner explicitly authorizes the chosen plan, run `restore --baseline <private-baseline> --delete-new --apply --confirm <SHA prefix> --approval-file <private-approval> --refresh-plan-out <private-receipt> --hosted-ref <ref> --approval-ref <review-id>`. The receipt initially says `pending_commit`; only a successful commit changes it to `restored`. If it remains `pending_commit`, verify the DB before proceeding.
5. Provide a farmer or other properly authorized bearer token through `DEMO_REFRESH_BEARER_TOKEN` (never a CLI argument or tracked file). Run `refresh --baseline <private-baseline> --refresh-plan <private-receipt> --api-url <backend URL without /v1> --approval-file <private-approval> --hosted-ref <ref> --approval-ref <review-id>`. The command does not retry a failed POST automatically. Inspect the receipt's per-season status and repeat only after resolving the cause.
6. Report **data restored** when the restore transaction committed. Report **derived refreshed** only when the receipt says `refreshed_via_api`; `failed`, `pending` and `review_required` remain open. A Carbon 422, stale fingerprint, missing DB row, mismatched recommendation list or wrong API target cannot be called complete.

No baseline, approval record, receipt, bearer token or hosted endpoint belongs in the repository or PR.
