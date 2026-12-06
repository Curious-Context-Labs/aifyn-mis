# What is pending (as of 6 Dec 2026)

Phase 0 (baseline) and Phase 1 (restructure) are done; see `PROGRESS.md`. This file lists everything still open, who
it waits on, and what "done" looks like. Update it when an item moves.

## Before showing the demo

(Pilot terms and price: left out for now, owner's call on 6 Dec.)

| Item | Notes |
|---|---|
| Fill in the deck placeholders | Cover: prospect name and date. Last slide: pilot terms and price, contact name, phone or email. Deck: https://claude.ai/artifact/5h9aJTR9ofFoBpLi7nc5RF (private to the team). |
| Look through the deck once | Its layout was not previewed in a browser. |

## Owner decisions (6 Dec 2026)

Recorded in full at the end of `WORKPLAN.md`. Phase 2 to 5 tasks are written there and scheduled for unattended
runs on 7 and 8 Dec. In short: go in order and finish everything; Telegram first, WhatsApp ready; consent by tick box
on first setup; keep masked AI questions and cache repeats; Vercel hosting; Marg and pilot terms left out.

## Decisions taken in the owner's absence (reversible)

| Decision | Why | How to reverse |
|---|---|---|
| Q3: built-in server kept as fallback **until P2-9**, then removed (owner agreed to removal once the new server has everything) | No client PC has FastAPI until the installer bundles it | – |
| Update channels `stable` + `pilot`; install at night; keep one previous version; automatic rollback on failed self-test (P2-7) | Safe default for the first installs | Change in P2-7 settings |
| Voice transcription stays on the PC, not on AiFyn's server (P3-3) | faster-whisper can't run on Vercel functions; keeps audio local | Add a small VM for transcription later |
| AI model default `claude-sonnet-5-5`, changeable via env `AIFYN_AI_MODEL` (P4-4) | Accuracy matters more than cost for SQL; the cache cuts repeat cost | Set the env var |

## Accounts, keys and certificates

See [`NEEDED_FROM_OWNER.md`](NEEDED_FROM_OWNER.md). None of them blocks the code; they're needed for the real
end-to-end test and go-live.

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

**Not wired yet (scheduled as P5-1):** the app still drives `SyncEngine` directly. The connector contract (`connectors/base.py`) and
`TallyConnector` exist and pass the contract tests; switching the app's sync (`web_core.ENGINE`, `web_sync`) to go
through a connector is a later task, needed before a second source (Marg) can be added.

**Owner name on existing PCs:** after updating from the 29 Nov build, the owner must type their name once on
Owner settings → "Owner's name(s)" (or use the "Master Code" note); until then they are shown by name in the activity
log and the Sheet backup.

## Housekeeping

- `requirements.txt` optional extras and the two FastAPI review findings above: scheduled as P2-0.
- Locally, a stray empty `app/data/mis_warehouse.db` makes the tests treat it as real books and fail; delete it if
  that happens.
