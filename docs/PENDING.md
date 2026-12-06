# What is pending (as of 6 Dec 2026)

Phase 0 (baseline) and Phase 1 (restructure) are done; see `PROGRESS.md`. This file lists everything still open, who
it waits on, and what "done" looks like. Update it when an item moves.

## Before showing the demo

| Item | Notes |
|---|---|
| Fill in the deck placeholders | Cover: prospect name and date. Last slide: pilot terms and price, contact name, phone or email. Deck: https://claude.ai/artifact/5h9aJTR9ofFoBpLi7nc5RF (private to the team). |
| Look through the deck once | Its layout was not previewed in a browser. |

## Decisions taken in the owner's absence (reversible)

| Decision | Why | How to reverse |
|---|---|---|
| Q3: the built-in standard-library server stays as an automatic fallback (FastAPI when installed, otherwise the old server; `--legacy-server` forces it) until the Phase 2 installer bundles FastAPI | No client PC has FastAPI yet; removing it would stop `OPEN MIS.bat` working | Remove the fallback in `mis.py` and `web_handler.Handler`, and require the `server` extra |
| Scheduled cloud runs (routine "AiFyn MIS - productionize (Phase 0-1)") paused on 6 Dec | Nothing left for them up to P1-7; avoids clashing pushes | Re-enable on the routine page only after new tasks are added to `WORKPLAN.md` |

## Phases that need accounts, money or decisions

| Phase | Needs from the owner | Done when |
|---|---|---|
| 2 – Installer, signed updates, licence, heartbeat, transparency page | Windows code-signing certificate; a small server (likely AWS Mumbai) for updates, licence and heartbeat; decision on update channel and rollback policy | One-click Windows install that bundles Python + FastAPI; updates are signed and can roll back; heartbeat carries no business data; then remove the Q3 fallback |
| 3 – Messaging relay and server transcription | Telegram bot token for the single AiFyn bot; WhatsApp Business approval (Meta Cloud API or a BSP – decision needed); a server for the relay and faster-whisper | Telegram and WhatsApp messages pass through the relay without being stored; voice notes transcribed on the server and not kept; client consent recorded |
| 4 – AI fallback for open questions | Anthropic API key; agreement on what masked text may be kept | Masked question + view descriptions go out, a parameterised `SELECT` comes back, the PC validates and runs it; answers labelled "worked out by AI"; the AI never sees figures |
| Later | – | Encrypted remote dashboard (relay only), Marg and other connectors, office-network (LAN) access |

## Known gaps (fine for now)

**Questions the rule-based Q&A misreads** (tested on the synthetic books; the Phase 4 AI fallback is meant for these;
`docs/DEMO.md` says to avoid them in a live demo):
- `Who owes us more than 1 lakh for over 60 days?` – filters ignored; gives the total owed.
- `kisko paise dene hain` – gives the cash balance instead of the list of suppliers we owe.
- `today's sale and collection` – gives collections only; ask `Sales today` and `Collection today` separately.
- Stock questions (`stock of Plywood 18mm`) – not supported: the books give billed item lines, not stock positions.

**Minor review findings left as they are** (PR #1 review, 6 Dec):
- Under FastAPI a whole POST body is read into memory before the routes' size limits (64 KB / 1 MB) apply. Localhost
  only. Fix: check `Content-Length` before `request.body()`.
- Under FastAPI a route that sends no reply gives a 500; the old server closed the connection.

**Not wired yet:** the app still drives `SyncEngine` directly. The connector contract (`connectors/base.py`) and
`TallyConnector` exist and pass the contract tests; switching the app's sync (`web_core.ENGINE`, `web_sync`) to go
through a connector is a later task, needed before a second source (Marg) can be added.

**Owner name on existing PCs:** after updating from the 29 Nov build, the owner must type their name once on
Owner settings → "Owner's name(s)" (or use the "Master Code" note); until then they are shown by name in the activity
log and the Sheet backup.

## Offered, not started

| Item | Notes |
|---|---|
| Per-client calculation settings | Toggles for how figures are worked out: GST treatment, overdue days, FIFO vs bill-wise ageing, expiry window, financial year, treatment of returns. New code must say "not available" rather than 0 where a source lacks a figure. |
| Marg clarification questions | Drafted earlier (Marg Copilot repo, `docs/marg-api-questions.md`); never sent to Marg's team. |
| Client consent for anything that sends data off the PC | Telegram, WhatsApp, Google Sheet backup: tell clients and record consent before switching them on. |

## Housekeeping

- `requirements.txt` lists the optional `faster-whisper` and `matplotlib` uncommented, so `pip install -r
  requirements.txt` pulls them in even though they are optional. Consider moving them to the `voice` / `charts` extras
  only.
- Locally, a stray empty `app/data/mis_warehouse.db` makes the tests treat it as real books and fail; delete it if
  that happens.
