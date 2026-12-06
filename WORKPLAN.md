# Work plan – unattended runs (Phase 0 and Phase 1)

Do tasks **in order**. Each has a done-check; a task is done only when its check passes and PROGRESS.md says so.
Scope ends after P1-7. Do **not** start installer, updater, relay, AI, encryption or connector work beyond P1-6:
those need decisions and accounts.

**Allowed Python packages:** fastapi, uvicorn, pydantic, httpx, pytest. Pin exact versions in `requirements-dev.txt`
/ `requirements.txt`. The app must still start with only the standard library until P1-3 switches the server.

**Full test command** (update it here when a task adds tests):
```
cd app && for t in _tests/test_*.py; do python3 -W ignore "$t" > /tmp/t.log 2>&1; echo "$t $?"; done
```
plus, from P0-3 on: `cd app && python3 -m pytest _tests/test_snapshots.py -q`. (P1-4 added `test_migrations.py`; it runs in the loop above.)

---

## Phase 0 – baseline (no behaviour change at all)

**P0-1 Baseline report.** Run every test file; record in PROGRESS.md which pass, skip, fail, or need real books,
with the reason for each failure. Fix nothing. Known so far: `test_item_sales` has 1 failure (mock Tally does not
return invoice item lines `<J>`); `test_ratios` has failures/errors; `test_night`, `test_stock_sync`,
`test_telegram` need `MIS_TEST_DB`; `test_sync` needs a folder argument.
*Done when:* the table is in PROGRESS.md.

**P0-2 Fix the mock Tally item lines.** `_tests/mock_tally.py` must return `<J>` inventory lines when the request
asks for them (`MisInvPart` in the request body) and ledger lines only when `MisEntPart` is present.
*Done when:* `test_item_sales.py` passes and nothing else got worse.

**P0-3 Synthetic books.** Add `tools/make_fixture_db.py`: builds a **deterministic** warehouse through the real sync
engine and the mock Tally, so it exercises the same code path as a live sync. It needs 3 companies (one with books
starting this FY, one "stale" with old last entry), about 24 months, customers/suppliers with bills of every age
(0–30 … 180+), customer and supplier advances, cash, two banks, a CC/OD account, an FD, loans, GST ledgers, direct
and indirect expenses, sales/purchase invoices with item lines, credit/debit notes, a few deleted and altered
vouchers, and month-end closing stock values. Fixed random seed and fixed "today" (`today_override` 2026-11-20).
Placeholder names only (see CLAUDE.md).
*Done when:* two runs give byte-identical row counts and sums (printed by the script); every screen in `/v2` shows
non-empty data for "All companies" and for each company.

**P0-4 DB-backed tests on synthetic books.** Make `MIS_TEST_DB` default to the fixture from P0-3 when no real DB is
present, and adapt tests that hard-code real company ids or names to look companies up by role (e.g. "the stale
company"). Keep every assertion's intent. A test that only makes sense on the real books may be marked
`skip("needs real books")` with a one-line reason; list each one in PROGRESS.md.
*Done when:* every test file runs on the fixture with no errors; skips are listed.

**P0-5 Snapshot tests.** Add `_tests/test_snapshots.py` (pytest). Start the app in-process against the fixture, call
every GET endpoint in `v2_api.md` and the original `/api/*` endpoints for: all companies, each single company, and
one two-company set, with each period (mtd, lm, qtd, fy, lfy). Ask at least 150 questions: all in `qa3.HELP`,
`_tests/test_sample_questions.py`, the voice `index.json`, plus Hinglish variants. Store answers as JSON under
`_tests/snapshots/` with volatile fields (timings, sync times, "ms", process ids) removed. Test = current output
equals stored output.
*Done when:* it passes twice in a row, and fails when one rule in `qa3.py` is changed on purpose (then revert).

**P0-6 CI.** GitHub Actions workflow: Python 3.12 on Ubuntu and Windows, builds the fixture, runs the full test
command and the snapshot tests on every push to `dev` and on PRs.
*Done when:* the workflow is green on `dev`.
*Owner decision (5 Dec 2026, Q1/Q2):* re-record the snapshots once with Python 3.12 (`MIS_SNAPSHOT_UPDATE=1`;
3.12+ sums floats more precisely, 1–2 paisa differences). Fix `data_version` so it changes on every write (add a
counter when the clock repeats; Windows clock ~15 ms steps served stale cached answers).

## Phase 1 – restructure (snapshot tests must stay green after every commit)

**P1-1 Package and config.** `pyproject.toml` (name `aifyn-mis`), pinned requirements, `app/` importable as a
package without changing behaviour or entry points (`OPEN MIS.bat` and `py mis.py` still work).
*Done when:* full tests + snapshots green; `python3 mis.py` still serves `/` and `/v2`.

**P1-2 Split `mis.py`.** Move route handlers into modules by area (dashboard, v2 API, access/people, telegram setup,
owner settings, sync control) and keep `mis.py` as start-up only. Pure moves; no logic edits.
*Done when:* green; `mis.py` under 300 lines.

**P1-3 FastAPI server.** Serve the exact same routes, status codes, headers and bodies with FastAPI + uvicorn bound
to 127.0.0.1, including the localhost-only guard and the custom-header check on admin POSTs. Keep the old server
behind `--legacy-server` until this task is done, then remove it in the same task.
*Decision (6 Dec 2026, Q3 option (a), taken in the owner's absence; owner may reverse):* keep the old server as an
automatic fallback (used when FastAPI/uvicorn are not installed, or with `--legacy-server`) until the Phase 2
installer bundles FastAPI; remove it then. Reason: no client PC has FastAPI yet, so removing it would break `OPEN MIS.bat`.
*Done when:* snapshot tests pass against the FastAPI server; manual smoke list in PROGRESS.md (open /, /v2,
/companies, /access, /owner-setup, /telegram-setup).

**P1-4 Migrations.** A small numbered-migration runner (`warehouse/migrations/0001_*.sql` …) with a
`schema_version` table. Migration 0001 = today's schema exactly. Existing databases (built by the 29 Nov code)
upgrade in place.
*Done when:* a DB built by the pre-change code opens, migrates and passes snapshots; a fresh DB equals it.

**P1-5 Book source and capabilities.** Add `source`, `source_ref`, `capabilities`, `enabled` to `companies` via a
migration (all existing books: source `tally`, capabilities `accounts,documents,items`).
*Done when:* green; no screen output changes.

**P1-6 Connector contract.** `connectors/base.py` (contract: discover, full, incremental, reconcile, status,
capabilities) and `connectors/tally/` wrapping the existing `tally_sync.py` logic (moved, not rewritten).
`_tests/connector_contract.py`: a reusable test suite every connector must pass, run against the Tally connector
(via mock Tally) **and** a tiny fake connector in the tests that writes a couple of vouchers, to prove the
contract is source-neutral.
*Done when:* contract suite green for both; sync behaviour unchanged (snapshots, `test_sync` on mock data).

**P1-7 Owner name to settings.** `ops.py` has the owner's name hard-coded (`OWNER_NAMES`, placeholder
"owner person" in this repo). Read it from `data/owner_settings.json` instead, keep "Master Code" behaviour, and
default to an empty list.
*Done when:* green; `test_night`'s owner checks pass using the settings file.

**Stop after P1-7.** Write a Phase 1 summary in PROGRESS.md and leave the PR for review.
