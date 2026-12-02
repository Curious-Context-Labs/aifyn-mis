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
| `telegram_bot.py` | Optional Telegram bot (see 5). Long polling only, no inbound port. Pages: `telegram_setup.html` (`/telegram-setup`). Helpers: `set_telegram_token.py`, `install_voice.py`. |
| `mis_dashboard.html` | Main UI (Brief and Tiles views, charts are hand-written SVG in `bars()`, answer tile in `renderAnswerTile()`). It is read from disk on every request, so edit and Ctrl+F5. |
| `companies.html`, `access.html`, `cashflow_detail.html` | Company fetch page, access codes page, cash-flow drill page. |
| `config.json` | All settings (ports, sync timings, `sync_items`, voice, etc.). Each key has a `_help` note. |
| `mis_engine.py`, `mis_legacy.py`, `connector_panel.py`, `tally_connector.py`, `mis_dashboard_classic.html` | v2 / older code kept for reference and fallback. |
| `_tests/` | `mock_tally.py` (fake Tally XML server for testing sync), stress and regression tests (`test_ask_period.py`, `test_item_sales.py`, `test_access.py`, `test_sync.py`, `crosscheck_v3.py`). |
| `_misc/` | Very old v1 fund-flow scripts. They can be ignored. |
| `tally_exports/` | Old file-mode XML/JSON exports (v1/v2). Not used by v3. |

## 3. Data (`app/data/mis_warehouse.db`)
Companies are 1 ACME TRADING PRIVATE LIMITED, 2 Client B Beverages, 3 Client C Infra (`companies` table).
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
- All processing stays local. The only outbound traffic is WhatsApp (Cloud API) and, if a token is set, Telegram (outbound HTTPS to api.telegram.org). Voice is transcribed offline.
- It must scale to Rs 500-1000 Cr turnover companies (incremental sync and summary tables, no full re-pulls).

## 5. Telegram bot (optional, demo)
- Starts only when a token exists: `MIS_TELEGRAM_TOKEN` env var, else `data/telegram_token.txt` (save it on http://127.0.0.1:8766/telegram-setup or with `SET TELEGRAM TOKEN.bat`). The token is never printed or logged; errors pass through `telegram_bot.scrub()`.
- `mis.py` builds `TG = TelegramBot(...)` and calls `TG.start()` in `main()`. The bot runs in a background thread with `getUpdates` long polling, a retry/back-off on network errors, and waits on 401 (token rejected), 409 (another copy polling) and 429. It cannot crash the MIS.
- People log in with the same access codes as WhatsApp (`access.py`). Links are kept in `access.db` table `tg_users` (tg_id -> person, chosen companies); the poll offset is in `tg_state`. A new or stopped code on the Access page unlinks Telegram on the next message. Groups never get figures.
- Answers use `tg_ask()`: the same `qa3` engine and neutral wording as the v2 Ask bar (`/api/v2/ask`), for the person's selected companies, with the default period this FY to date. Replies are Telegram HTML, tables in `<pre>`, split under 4096 characters (`pack()`). Charts are drawn with matplotlib if it is installed, otherwise skipped.
- Voice notes: faster-whisper `small` (int8, CPU), model in `app/models/small` (about 464 MB), loaded with `local_files_only`. `task="translate"` and a prompt with the company names make Hindi and Hinglish come out as English questions. The audio is decoded by `_decode_audio()` (PyAV), which also fixes the dashboard mic on new PyAV versions. Install with `INSTALL TELEGRAM VOICE.bat`.
- Test it with `python _tests/test_telegram.py`. It runs a temporary copy of the MIS against `_tests/mock_telegram.py` (a fake api.telegram.org), with the voice clips in `_tests/voice/`. `MIS_TELEGRAM_API` or config `telegram_api_base` change the API URL.

## 6. Pending / ideas
- WhatsApp go-live: after Meta verification, set the permanent system-user token, phone_number_id, app secret and verify token in `data/whatsapp_private.json` (via the Access page), set up the cloudflared tunnel and register the webhook URL in Meta, then test with an access code.
- Known risk: in `warehouse.import_vouchers(items=False)` item lines could be wiped if `sync_items` is set to false. Guard this before exposing the setting.
- Ideas: "profit till December" as Apr-Dec YTD, intercompany elimination in All companies, better fonts on WhatsApp chart images, best/worst month as a direct question, and a visual QA pass over all tiles and charts at different screen sizes.
