# Progress log

Newest entry at the top. Each unattended run adds one entry.

## Status

| Task | State |
|---|---|
| P0-1 … P1-7 | not started |

## Blocked / questions

(none yet)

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
