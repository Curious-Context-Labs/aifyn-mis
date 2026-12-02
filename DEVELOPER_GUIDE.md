# Client Management MIS (v3) - Developer Handover

This is a local, read-only MIS and cash-flow tool on top of **TallyPrime**. Everything runs on one Windows PC. Python reads Tally over its XML port, stores a copy in SQLite and serves a browser dashboard on `127.0.0.1`. WhatsApp Q&A (Meta Cloud API) has been built and is waiting on Meta business verification.

This package includes the **full live data** (`app/data/mis_warehouse.db`), so the tool runs **without Tally**. When Tally is not reachable, it simply serves the stored copy.

## 1. Run it
1. Install Python 3.10+ (Windows: python.org, tick "Add to PATH"). There are no pip packages for the core app; it uses only the standard library.
2. Double-click `OPEN MIS.bat`, or run `cd app && python mis.py`.
3. The dashboard opens at http://127.0.0.1:8766. The chip at the top right says "Tally offline", which is expected without Tally.
4. Optional live Tally: open TallyPrime with a company, then F1 > Settings > Connectivity > "TallyPrime acts as" = Server/Both, port 9000. Sync is incremental every 15 minutes (`auto_sync_minutes`), plus a deep deleted-voucher check every 24 hours.

**Hard rule: Tally is read-only. Never send import/write XML to Tally.**

## 2. Layout (`app/`)
| File | Role |
|---|---|
| `mis.py` | Entry point. HTTP server (port 8766), routes `/api/*`, serves the HTML pages, starts auto-sync and the WhatsApp webhook. |
| `tally_sync.py` | Read-only sync engine: Tally XML (port 9000) to the warehouse, month by month, auto-splitting big months into weeks/days, plus the incremental and deep check. Also pulls invoice item lines (`sync_items`). |
| `warehouse.py` | SQLite schema (WAL mode) and import and roll-up into the summary tables. |
| `analytics.py` | Every dashboard and Q&A number as SQL on the warehouse. |
| `qa3.py` | "Ask your books" natural-language Q&A, offline and rule-based. Questions follow the period selected on screen unless the question names a date ("bank today"). |
| `mis_qa.py` | Older Q&A layer still used by some answers and charts. |
| `item_sales.py` | Billed item-wise sales and purchases from invoice lines only (Sold = Sales minus Credit Notes, Bought = Purchase minus Debit Notes). No stock, consumption or BOM by design. |
| `access.py` | Per-person access codes (each code unlocks only that person's companies), audit and rate limits, in `data/access.db`. |
| `whatsapp.py` | WhatsApp Cloud API webhook (port 8767, own port), sender and cloudflared tunnel. Secrets go in `data/whatsapp_private.json`. |
| `mis_dashboard.html` | Main UI (Brief and Tiles views, charts are hand-written SVG in `bars()`, answer tile in `renderAnswerTile()`). It is read from disk on every request, so edit and Ctrl+F5. |
| `companies.html`, `access.html`, `cashflow_detail.html` | Company fetch page, access codes page, cash-flow drill page. |
| `config.json` | All settings (ports, sync timings, `sync_items`, voice, etc.). Each key has a `_help` note. |
| `mis_engine.py`, `mis_legacy.py`, `connector_panel.py`, `tally_connector.py`, `mis_dashboard_classic.html` | v2 / older code kept for reference and fallback. |
| `_tests/` | `mock_tally.py` (fake Tally XML server for testing sync), stress and regression tests (`test_ask_period.py`, `test_item_sales.py`, `test_access.py`, `test_sync.py`, `crosscheck_v3.py`). |
| `_misc/` | Very old v1 fund-flow scripts. They can be ignored. |
| `tally_exports/` | Old file-mode XML/JSON exports (v1/v2). Not used by v3. |

## 3. Data (`app/data/mis_warehouse.db`)
Companies are listed in the `companies` table (11 companies as of 19 Nov 2026, including ALPHA PLYWOOD, ACME TRADING PRIVATE LIMITED, Client B Beverages, Client C Infra, DELTA INDIA LIMITED, EPSILON INDIA PVT LTD and Beta Infra and Energy Private Limited). Each company's data runs only as far as its last Tally sync.
- Raw tables are `groups`, `ledgers`, `vouchers`, `entries` (ledger lines) and `bills`.
- Item lines are in `inv_lines` (company_id, master_id, date, kind S/P/CN/DN, item, qty, unit, amt, party, vtype), with `inv_months` recording which months have been pulled.
- Summary tables are `sum_month`, `sum_day`, `cash_day`, `cash_month`, `party_day`, `party_month`, `bal_month` and `cat_month`. They are rebuilt by `warehouse.py` after each import.
- Sync state is in `month_state`, `chk_month`, `sync_log`, `kv` and `vtypes`.
- Open it with DB Browser for SQLite, or `python -c "import sqlite3"`. Stop the MIS first or open the file read-only, since it is in WAL mode.

## 4. Product rules (agreed with the owner, keep these)
- Clean, light consulting style (Big 4/BCG feel). No dark or blue backgrounds. Keep it simple.
- With several companies selected, every account shown must say which company it belongs to, without cluttering the view.
- Cash questions list cash in hand and each bank separately.
- Charts keep every month labelled and show a quiet month as 0, never as a gap.
- Never show a personal user name in the UI (`display_name` stays empty).
- Item-wise figures are always labelled "billed / from invoices", never a stock position. Never invent numbers if item lines are missing.
- All processing stays local. The only outbound traffic is WhatsApp, via the Cloud API.
- It must scale to Rs 500-1000 Cr turnover companies (incremental sync and summary tables, no full re-pulls).

## 5. Pending / ideas
- WhatsApp go-live: after Meta verification, set the permanent system-user token, phone_number_id, app secret and verify token in `data/whatsapp_private.json` (via the Access page), set up the cloudflared tunnel and register the webhook URL in Meta, then test with an access code.
- Known risk: in `warehouse.import_vouchers(items=False)` item lines could be wiped if `sync_items` is set to false. Guard this before exposing the setting.
- Ideas: "profit till December" as Apr-Dec YTD, intercompany elimination in All companies, better fonts on WhatsApp chart images, best/worst month as a direct question, and a visual QA pass over all tiles and charts at different screen sizes.

## 6. New dashboard (v2, added 18-19 Nov 2026)
A second, redesigned UI ("command centre") runs from the same server and data. The original dashboard is kept exactly as it was.
- Open it with `OPEN MIS NEW.bat` (runs `mis.py --new`), or go to http://127.0.0.1:8766/v2. The original stays at `/`, and it has a "New dashboard ->" link in its header.
- Files: `mis_dashboard_v2.html` (UI), `v2api.py` (the `/api/v2/*` endpoints), `ux.py` (briefing, story slides and plain-language wording), `parties.py` (customer and supplier views, ageing buckets), `mgmt.py` (management figures). The endpoints are documented in `v2_api.md` in the top folder.
- Screens: Today (briefing), Customers, Suppliers, Cash, and a Story mode with a period picker (7 period options), plus the "Ask your books" bar.
- Tests: `cd app && python _tests\test_ux.py` (should report 8/8).

### Rules for v2 (agreed with the owner)
- The MIS must not become another Tally. Give a bird's-eye view with little on each screen and detail on demand ("See more", never "See proof"). The UI should not depend on the data source.
- Company names are shown exactly as they appear in Tally for whichever company's data is on screen. Only a trailing period tag like " - (2021-23)" is dropped. Never rename a company to a group or short name. The optional `company_display_names` key in `config.json` is empty by default and should stay that way unless the owner asks.
- No bank-readiness score.
- Lists show the top 5 with "See all". Charts show every month, with a quiet month shown as 0.
- Negative DSCR or ISCR reads "negative (loss)" or "n/a (negative base)" on v2. The original Ratios page still shows the raw figure.
- If the books are older than today (for example last synced 31 May), forward-looking tiles such as "Expected in, next 4 weeks" show an explanatory line instead of empty bars.

### Pitfall: shared CSS
`mis_dashboard_v2.html` inherits CSS from the original page, so a class name used by both pages picks up the other page's styling. This happened with class `.t`: the original tile style (overflow hidden, 22px rounded corners) cut off the first letters of the briefing lines. It was renamed to `blt`. Use distinct class names in v2, and check every screen at several window sizes and Windows scaling levels (100%, 125%, 150%) before shipping.

