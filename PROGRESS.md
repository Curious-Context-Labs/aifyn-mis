# Progress log

Newest entry at the top. Each unattended run adds one entry.

## Status

| Task | State |
|---|---|
| P0-1 Baseline report | done (2 Dec 2026) |
| P0-2 Mock Tally item lines | done (3 Dec 2026) |
| P0-3 … P1-7 | not started |

## Blocked / questions

(none yet)

## 2026-12-03 UTC – P0-2 Fix the mock Tally item lines (done)

**What changed:** `app/_tests/mock_tally.py` only (test helper; no app code touched).
- The mock now answers like Tally for the lean voucher report: `<J>` inventory lines (K, Q, U, M, Y) only when the
  request explodes `MisInvPart`; `<E>` ledger lines only when it explodes `MisEntPart`; `<N>` only when the request
  asks for `MvN` (the items-only refill request omits it). ids-only requests are unchanged.
- Voucher dicts may carry `J=[(K,Q,U,M,Y)]`; `load_folder` keeps any captured `<J>` lines as tuples.

**Tests (full command from WORKPLAN.md):** 11 files exit 0, 5 non-zero (baseline: 10 / 6).
`test_item_sales.py` now OK (24 tests). All other files identical to baseline table A: night, stock_sync, telegram
need real books; sample_questions, ux need the running dashboard; sync needs CLI arguments.

**Next:** P0-3 – synthetic books (`tools/make_fixture_db.py`).

**Uncertain / notes:** `test_sync.py` (needs a folder of captured Tally responses) could not be exercised here; the
`load_folder` change only adds `J` and does not alter `E` handling. P0-3 should build `J` lines into synthetic vouchers.

## 2026-12-02 15:40 UTC – P0-1 Baseline report (done)

**What changed:** PROGRESS.md only (this report). No code or test changes; nothing fixed.
Environment: cloud container, Python 3.11.18, Linux, clean checkout of `dev` (no `app/data/mis_warehouse.db`,
`MIS_TEST_DB` unset). Full test command from WORKPLAN.md run twice in this state with identical results.

### A. Clean checkout, dashboard NOT running (the reference baseline for later runs)

| Test file | Exit | Result | Reason / needs |
|---|---|---|---|
| test_access.py | 0 | 26/26 passed | – |
| test_ask_period.py | 0 | OK, 6 tests | – |
| test_cash_bank.py | 0 | OK, 8 tests, 5 skipped | skips need real books |
| test_cash_cc.py | 0 | OK, 6 tests, 2 skipped | skips need the dashboard running with books |
| test_item_sales.py | 1 | 24 tests, **1 failure** | `test_backfill_then_refill_items`: mock Tally returns no `<J>` item lines (P0-2) |
| test_mgmt.py | 0 | OK, 12 tests, 7 skipped | skips need real books |
| test_month_year.py | 0 | OK, 16 tests, 7 skipped | skips need real books |
| test_night.py | 1 | error at import | needs real books: copies `data/mis_warehouse.db` (FileNotFoundError) |
| test_ratio_panels.py | 0 | OK, 3 tests, 3 skipped | skips need the dashboard running with books |
| test_ratios.py | 0 | OK, 13 tests, 11 skipped | skips need real books |
| test_sample_questions.py | 1 | **1 error** | needs dashboard on 127.0.0.1:8766 (connection refused) |
| test_stock_sync.py | 1 | error at import | needs real books (`MIS_TEST_DB` or `data/mis_warehouse.db`) |
| test_sync.py | 1 | error at import | needs two arguments: export folder and DB path (`IndexError` on `sys.argv`) |
| test_telegram.py | 1 | error at import | needs real books (FileNotFoundError on `data/mis_warehouse.db`) |
| test_ux.py | 1 | error at import | needs dashboard on 127.0.0.1:8766 (connection refused while building `COS`) |
| test_v2_consistency.py | 0 | OK, 3 classes skipped | skips itself when dashboard not running |

Totals: 10 files exit 0, 6 exit non-zero. Of the 6: 1 real failure (item_sales, P0-2), 3 need real books
(night, stock_sync, telegram), 2 need the running dashboard (sample_questions, ux), 1 needs CLI arguments (sync).

### B. For information: dashboard running (`python3 mis.py --no-browser --no-sync`) with NO books

Starting the server creates an **empty** `data/mis_warehouse.db` (plus `access.db`, `whatsapp_private.json`).
Tests that skip when the DB file is missing then run against empty books and fail, so this state is worse than A:
- test_cash_bank: 2 failures ('cash' not found – empty books); test_cash_cc: 1 error (KeyError 'positions')
- test_month_year: several failures (all figures ₹0, comparisons missing)
- test_ratio_panels: 1 failure; test_ratios: 1 failure + 3 errors (this matches the setup-time baseline note,
  which was evidently taken with a DB file present)
- test_sample_questions: 1 failure (catalogue questions give no answer on empty books)
- test_ux: 1 failure + 4 errors (KeyError 'lines'/'alerts'/'buckets'); test_v2_consistency: 3 errors
  (KeyError 'kpi'/'positions'; `Screen.test_today_screen` also needs the Python `playwright` package, not installed)
- test_night: IndexError (no companies); test_stock_sync: KeyError 'kpi'; test_telegram: KeyError 11
- unchanged: access, ask_period, mgmt pass; item_sales 1 failure; sync needs arguments.
I deleted the generated files after the run (they are git-ignored; nothing was committed).

**Tests:** as table A (10 exit 0 / 6 non-zero). Baseline for future runs = table A.

**Next:** P0-2 – make `_tests/mock_tally.py` return `<J>` inventory lines when `MisInvPart` is in the request.

**Uncertain / notes:**
- The setup-time baseline below says `test_ratios` has 1 failure + 3 errors and `test_ux` / `test_sample_questions`
  are OK; in a clean checkout `test_ratios` is OK (11 skipped) and those two can't connect. The difference is
  whether a DB file and a running dashboard were present (state B shows the ratios failures). Table A is what an
  unattended run can reproduce, so later runs should compare against it until P0-3/P0-4 provide synthetic books.
- Tests that hit `127.0.0.1:8766` need the server started by hand; P0-4/P0-5 should make that automatic.

## Baseline before any work (2 Dec 2026, recorded during repo setup)

Source: AiFyn MIS Tool snapshot of 29 Nov 2026. Client names were replaced with placeholders for this repo, and three
voice samples that spoke real names were removed; test results were checked to match the original package.
Results without a real database (`MIS_TEST_DB` unset):

| Test file | Result |
|---|---|
| test_access.py | 26/26 passed |
| test_ask_period.py | OK |
| test_cash_bank.py | OK (5 skipped, need real books) |
| test_cash_cc.py | OK |
| test_item_sales.py | 1 failure (mock Tally has no item lines; P0-2) |
| test_mgmt.py | OK (7 skipped) |
| test_month_year.py | OK (7 skipped) |
| test_night.py | error: needs real books |
| test_ratio_panels.py | OK |
| test_ratios.py | 1 failure, 3 errors, 1 skipped |
| test_sample_questions.py | OK |
| test_stock_sync.py | error: needs real books |
| test_sync.py | needs a folder argument |
| test_telegram.py | error: needs real books |
| test_ux.py | OK |
| test_v2_consistency.py | OK (1 skipped) |
