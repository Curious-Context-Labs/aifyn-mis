# MIS Tool — source package for the developer

**Product name:** MIS Tool (AiFyn (AI for your needs) by Accofyn)  
**Snapshot:** 29 November 2026, Asia/Calcutta  
**Source this was taken from:** the live copy on the owner's PC, folder `NEW CASH FLOW TOOL v3`  
**Latest code in this snapshot:** 25 November 2026 (`qa3.py`, `mis_qa.py`, `_tests/test_month_year.py` — month/year parsing, e.g. "receipt in may 26" means May 2026). The internal build string in `mis.py` still says `3-1122-night` and has not been bumped after later updates.  
**This zip is source only.** It does not include client books, access codes, tokens, Google Sheet URLs, or the Whisper voice model.

The older files `DEVELOPER_GUIDE.md` and `DEVELOPER_GUIDE_telegram_update.md` are useful background, but they describe earlier handovers that included live data. Treat **this file** as the current instructions.

---

## 1. What the tool does

A local, Windows, read-only management MIS on top of **TallyPrime**. Python reads Tally over its XML port, keeps a SQLite copy, and serves a browser dashboard on `127.0.0.1` only.

It gives management a bird's-eye view (today's position, customers, suppliers, cash, ratios, billed item-wise sales and purchases) plus an "Ask your books" bar (English and Hinglish) and a Telegram bot that uses the same questions and access codes. WhatsApp is built but not live (waiting on Meta setup). An optional Google Sheet backup can store the activity log; the URL and secret are not in this package.

Everything runs on the office PC. Tally is **read-only — never send import or write XML to Tally**.

---

## 2. Architecture

```
TallyPrime  (XML server, default port 9000, READ-ONLY)
    |
    v
tally_sync.py  -->  warehouse.py  -->  data/mis_warehouse.db  (SQLite, WAL)
    |
    +-- analytics.py, item_sales.py, parties.py, mgmt.py, ratios.py, ux.py, ops.py
    |
    v
mis.py   HTTP server on 127.0.0.1:8766
    |-- OPEN MIS.bat        -->  /      original dashboard (mis_dashboard.html)
    |-- OPEN MIS NEW.bat    -->  /v2    current "new design" UI (mis_dashboard_v2.html)
    |-- /old                classic / fallback dashboard
    |-- /api/*  and  /api/v2/*   (see v2_api.md)
    |-- Ask bar: qa3.py + mis_qa.py  (rule-based, offline; no cloud AI required)
    |-- Access, owner settings, Telegram setup pages
    |
    +-- telegram_bot.py   outbound long-poll to api.telegram.org (no inbound port)
    +-- whatsapp.py       webhook on port 8767 (not live)
```

### Main files (`app/`)

| File | Role |
|---|---|
| `mis.py` | Entry point, HTTP server, routes, auto-sync, starts Telegram / WhatsApp |
| `tally_sync.py` | Read-only Tally XML sync (monthly, incremental every 15 min, daily deep check, invoice item lines) |
| `warehouse.py` | SQLite schema and roll-ups into summary tables |
| `analytics.py` | Dashboard and Q&A figures as SQL |
| `qa3.py` / `mis_qa.py` | Natural-language questions |
| `item_sales.py` | Billed item-wise sales and purchases from invoice lines only |
| `access.py` | Per-person access codes (`data/access.db`) |
| `telegram_bot.py` | Telegram bot, voice notes, briefs |
| `whatsapp.py` | WhatsApp Cloud API (not live) |
| `ops.py` | Activity log and optional Google Sheet backup |
| `v2api.py`, `ux.py`, `parties.py`, `mgmt.py`, `ratios.py` | New dashboard APIs and wording |
| `mis_dashboard_v2.html` | New UI (open this with `OPEN MIS NEW.bat`) |
| `mis_dashboard.html` | Original UI (kept as it was) |
| `config.json` | Ports, sync timings, voice, etc. Each key has a `_help` note |
| `sheet_backup_script.gs` | Apps Script to paste into the owner's Sheet (placeholder secret only) |
| `set_telegram_token.py` / `install_voice.py` | Token helper and Whisper model installer |
| `_tests/` | Regression tests, including a mock Tally and a mock Telegram API |

Older compatibility code kept for reference: `mis_engine.py`, `mis_legacy.py`, `connector_panel.py`, `tally_connector.py`, `mis_dashboard_classic.html`.

### Data tables (created after a Tally sync)

Raw: `companies`, `groups`, `ledgers`, `vouchers`, `entries`, `bills`.  
Item lines: `inv_lines`, `inv_months`.  
Summaries: `sum_month`, `sum_day`, `cash_day`, `cash_month`, `party_day`, `party_month`, `bal_month`, `cat_month`.  
Sync state: `month_state`, `chk_month`, `sync_log`, `kv`, `vtypes`.

---

## 3. How to install and run

1. Install **Python 3.10 or later** (python.org, tick "Add to PATH"). The owner's PC runs 3.14.6. The core app uses only the standard library. The web server is FastAPI + uvicorn when installed (`py -m pip install fastapi==0.163.2 uvicorn==0.54.0 pydantic==2.14.3`, the pins in requirements.txt); without them `mis.py` uses the built-in server, and `py mis.py --legacy-server` forces it.
2. Unzip this folder to a working directory. Keep the `OPEN MIS.bat` files at the top level, next to `app\`.
3. Optional, for Telegram voice notes and charts (needs internet, one time, about 0.6 GB):
   - Double-click `INSTALL TELEGRAM VOICE.bat`
   - This runs `pip install faster-whisper matplotlib` and downloads the Whisper `small` model into `app\models\small` (about 464 MB). After that, voice works offline.
4. Start the tool:
   - `OPEN MIS NEW.bat` — current design, at http://127.0.0.1:8766/v2
   - `OPEN MIS.bat` — original design, at http://127.0.0.1:8766/
   - Or: `cd app` and `py mis.py --new` / `py mis.py`
   Keep the black console window open while you use it.
5. Without a warehouse database, the dashboard will start empty. To fill it:
   - Open TallyPrime with the companies loaded.
   - One-time Tally setting: F1 (Help) > Settings > Connectivity > "TallyPrime acts as" = Server or Both, **Port = 9000**.
   - Use the **Companies** page in the MIS to fetch companies. Sync is incremental every 15 minutes, with a deep deleted-voucher check every 24 hours.
   - `app\Full-Resync-From-Tally.bat` recopies every month; only needed if figures look wrong after a big change in Tally.
6. Telegram (optional): create a bot with @BotFather, then paste the token at http://127.0.0.1:8766/telegram-setup or run `SET TELEGRAM TOKEN.bat`. People log in with the same access codes as on the Access page. Group chats never get figures.
7. Google Sheet activity-log backup (optional): follow `app\SHEET_BACKUP_GUIDE.md`. Use the owner's Sheet URL and shared secret (not in this package). The script in `app\sheet_backup_script.gs` still has the placeholder `CHANGE-ME-to-your-own-long-secret`.
8. WhatsApp is not live. When the owner is ready, fill `app\data\whatsapp_private.json` from the example file (token, phone_number_id, app_secret, verify_token) via the Access page. Do not ask the owner to log into Meta or Facebook from anyone else's browser.

**Demo without Tally:** `python tools/demo.py` (or `DEMO.bat`) runs the tool on synthetic books at http://127.0.0.1:8790/v2. Walk-through: `docs/DEMO.md`.

### Useful tests (from `app\`)

```
py _tests\test_month_year.py
py _tests\test_telegram.py
py _tests\test_ux.py
py _tests\test_cash_bank.py
py _tests\test_item_sales.py
```

Some tests expect a warehouse DB (`data\mis_warehouse.db`, or set `MIS_TEST_DB`). They are skipped or will fail on an empty package until a database is present. Do not point tests at a production file without making a copy.

---

## 4. Config keys and secrets the developer will need from the owner

### `app\config.json` (already in this package, no secrets)

| Key | Typical value | Meaning |
|---|---|---|
| `tally_default_host` / `tally_default_port` | 127.0.0.1 / 9000 | Tally XML port |
| `server_port` | 8766 | Dashboard bind port (localhost only) |
| `db_path` | data/mis_warehouse.db | Warehouse path |
| `auto_sync_minutes` | 15 | Incremental sync |
| `deep_check_every_hours` | 24 | Deleted-voucher check |
| `sync_companies` | [] | Empty = all companies; or a list of names |
| `display_name` | "" | **Leave empty.** Never show the owner's personal name in the UI. |
| `voice` / `whisper_model` / `whisper_model_dir` | auto / small / models | Offline voice |
| `ollama` | off | Optional local LLM for odd wording; not required |
| `currency`, `stale_after_days`, sync timeout/chunk keys | see `_help` notes in the file | |

A `sync_items` flag may exist in code (item-line pull). Do not expose a setting that runs `warehouse.import_vouchers(items=False)` — that can wipe existing item lines. This is a known risk; guard it before making it user-facing.

### Secrets — not in this package (blank examples only)

Ask the owner privately. Do not put them in git, tickets, or chat.

| Item | Where it goes | Notes |
|---|---|---|
| Telegram bot token | `app\data\telegram_token.txt` or env `MIS_TELEGRAM_TOKEN` | Also settable at `/telegram-setup` |
| Google Sheet web-app URL | `owner_settings.json` → `sheet.url` | Apps Script /exec URL |
| Google Sheet shared secret | `owner_settings.json` → `sheet.secret` | Same value as `const SECRET` in the Apps Script |
| WhatsApp Cloud API token, phone_number_id, app_secret, verify_token | `app\data\whatsapp_private.json` | Only when WhatsApp is to go live |
| Cloudflare tunnel token / public URL | same file | Only for the WhatsApp webhook |
| A copy of `mis_warehouse.db` (optional, for offline demo) | `app\data\` | Client data — handle as confidential accounts data |

Environment variable templates are in `.env.example` at the top of this zip (values left blank). The app reads the process environment; it does not load a `.env` file by itself.

---

## 5. Data sources

- **System of record:** TallyPrime, read-only, over the local XML port.
- **Item-wise sales and purchases:** invoice / bill lines only (Sold = Sales minus Credit Notes, Bought = Purchase minus Debit Notes), billed, before GST. Not stock, not consumption, not BOM, not closing stock. If invoices have no item lines, the answer says so; it never estimates.
- **Cash & bank:** Cash-in-Hand + Bank Accounts in credit only. CC/OD is a separate line and is never mixed into bank. Fixed deposits are a separate line, plus a "Cash, bank & FDs" total. Security / rent / EMD deposits stay under advances.
- **Ask bar dates:** on the desktop, answers follow the year/period open at the top, unless the question says today / now / current / abhi. Every balance names "As on [date]" and "Last entry in Tally [date]" per company. Flows name the exact date range. Telegram has no year selector and defaults to today / this financial year, with the same as-on and last-entry lines.
- **"may 26"** means the month May 2026 when that year exists in the books (fix of 25 Nov 2026). A calendar day is used only when unambiguous ("26 may", "26 may 2026", "may 26th").
- Activity log: last 6 hours on screen, with "Load older"; optional continuous backup to the owner's Google Sheet (Date, Time, Person, Role, Company, Channel, Question, Heard, Answer, OK, Time taken, Feedback). The owner's name is stored as "Owner", never the personal name.

---

## 6. Product rules (agreed with the owner — keep these)

- The MIS must not become another Tally. Little information per screen; detail on demand ("See more", never "See proof"). The UI should not depend on the data source (Tally / SAP / Marg later).
- Brand the product **MIS Tool**, not "Client MIS". For one company, the heading is that company's exact Tally name (only a trailing period tag like " - (2021-23)" is dropped). For several companies: "MIS Tool" and a neutral count line such as "3 companies selected".
- With several companies selected, every account must show which company it belongs to, without cluttering the view.
- Never show a personal user name in the UI.
- Do not use "Cr" for crore (it is confused with credit). Write "crore" / "lakh".
- Charts: every month labelled; a quiet month is 0, never a gap.
- Amounts on Telegram should read like a short phone message (headline, short lines, no code boxes).
- Daily brief (Telegram): one simple line each for sales, purchases, cash collected, payments, debtors, creditors, cash, bank, loan; CC/OD on its own line; plus fixed deposits. Commands: `/brief on|off|morning|evening|both|now`. Morning ~9:00 am IST (previous day), evening ~7:00 pm IST.
- Owner-only "Remove company" deletes that company's data from the MIS only (never from Tally), drops it from everyone's access list, and allows a later re-sync.
- All processing stays local. Outbound traffic is only Telegram (`api.telegram.org`) if a token is set, WhatsApp Cloud API if enabled, and the optional Sheet backup if enabled.

---

## 7. Known issues and next steps

- **Excel export** was deferred. A sample layout was discussed (Summary, Sales by month, Debtors ageing 0–30 / 31–60 / 61–90 / 90+, Cash & Bank with CC/OD marked as not counted in cash) but is **not locked** — do not build the export until the owner signs off the table layout.
- **WhatsApp go-live** is still pending Meta / business setup.
- **Known risk:** `warehouse.import_vouchers(items=False)` can wipe item lines if item sync is turned off. Guard this before exposing the setting.
- **`MIS_BUILD`** in `mis.py` is still `"3-1122-night"` even though later patches (1122b–e and the 25 Nov month/year fix) are in this tree. Consider bumping it when you next ship.
- Ideas that were noted but not built: "profit till December" as Apr–Dec YTD; intercompany elimination when "All companies" is selected; a visual QA pass at 100% / 125% / 150% Windows scaling.
- Pitfall: `mis_dashboard_v2.html` inherited CSS from the original page. Shared class names pick up the wrong style (class `.t` was renamed to `blt` after it clipped briefing text). Use distinct class names in the new UI.

---

## 8. What was left out of this zip (on purpose)

| Excluded | Why |
|---|---|
| `app\data\mis_warehouse.db` and `-wal` / `-shm` (about 110 MB) | Live client books |
| `app\data\access.db` | Access codes and Telegram user links |
| `app\data\telegram_token.txt` | Live Telegram token |
| `app\data\owner_settings.json` | Includes the Google Sheet URL and shared secret |
| `app\data\whatsapp_private.json` | WhatsApp secrets (even unused fields) |
| `app\_backup\` | Old code snapshots and multi-70 MB database backups |
| `app\__pycache__\` | Compiled bytecode |
| `app\tally_exports\` | Old file-mode Tally dumps with client data |
| `app\models\` (Whisper `small`, about 464 MB) | Large downloadable model; install with `INSTALL TELEGRAM VOICE.bat` |
| `app\_misc\` | Very old v1 fund-flow scripts, plus a legacy database and client mapping CSVs |
| `venv` / `node_modules` / logs | None were present in the live folder |

Blank templates for the secret files are in `app\data\` (`*.example.json`, `telegram_token.example.txt`) and in `.env.example`.

---

## 9. Hard rules

1. **Tally is read-only.** Never create, alter or delete anything in Tally from this tool.
2. Keep secrets on the owner's PC or a private store. Do not paste tokens, Sheet URLs or passwords into chat, tickets or source control.
3. Do not add new folders on the owner's Desktop. Work inside this project folder.
