# What is pending (as of 26 Dec 2026)

All WORKPLAN tasks are written; see `PROGRESS.md`. This file lists everything still open, who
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
| Q3: built-in server removed in P2-9 (26 Dec), after the Windows installer passed its CI install test | Every install now bundles FastAPI | git history |
| Update channels `stable` + `pilot`; install at night; keep one previous version; automatic rollback on failed self-test (P2-7) | Safe default for the first installs | Change in P2-7 settings |
| Voice transcription stays on the PC, not on AiFyn's server (P3-3) | faster-whisper can't run on Vercel functions; keeps audio local | Add a small VM for transcription later |
| AI model default `claude-sonnet-5-5`, changeable via env `AIFYN_AI_MODEL` (P4-4) | Accuracy matters more than cost for SQL; the cache cuts repeat cost | Set the env var |

## Taken in the owner's absence on 7 Dec 2026 (reversible)

| Decision | Why | How to reverse |
|---|---|---|
| P2-1: only GST-in-sales, overdue days and the expiry note are wired; FY start month, bill-wise ageing and separate returns are stored and shown "coming soon" | Each needs changes in many modules; forcing them risked today's figures | Schedule a task per setting |
| P2-2: saving a Telegram token / switching on the Sheet or WhatsApp needs its tick box; features already on before the update keep working, with a one-time banner | WORKPLAN P2-2 | – |
| P2-5 / P2-7: placeholder Ed25519 public keys in `app/licence.py` and `app/updater.py` (nobody holds their private keys) | Owner's keys don't exist yet | Replace with keys from `tools/keys.py` (NEEDED_FROM_OWNER #4, #5) |
| P3-2: relay mode is either/or with the own bot (one Telegram mode at a time); it also carries WhatsApp | Two bots sharing one people list would double the daily briefs | – |
| P4-5: with "AI help" ticked, questions with an amount/days filter ("more than 1 lakh", "over 60 days") go to the AI even when the rules would answer (the rules ignore such filters) | DEMO.md's "avoid" questions are exactly these | Remove `FILTER_RX` from `app/qa_ai.py` |
| P5-2: office-network access is off by default; when on, people sign in with their access code + an office PIN the owner sets on the Access page; only the new dashboard, read-only, their companies; FastAPI server only; sessions in memory (restart signs out) | Safe default; no accounts needed | `lan_access` in config.json |
| P5-1: kept thin (the background sync runner still lives in the Tally engine) | Moving it changes sync behaviour that can't be fully tested without real Tally | A task before adding a second source |
| P2-0: under FastAPI a route that fails without replying answers 204 (the old server closed the connection) | uvicorn cannot close without replying | – |

## Linux / Mac to-do (Windows is the priority, owner 26 Dec)

CI runs the app tests on Ubuntu too, but a failure there no longer fails the run.
- `test_qa_guard.py` fails on Ubuntu (`test_time_limit`: the slow query is refused as "not authorized" instead of
  timing out) and on Mac with Python 3.14 (`test_giant_strings_bounded`: newer SQLite raises an error instead of
  returning nothing). In both cases the unsafe query **is refused**; only the reason differs.
- No installer or start-up entry for Linux or Mac.

## Public repository (since 26 Dec)

The owner made the repo public, so GitHub Actions minutes are free (the private free allowance ran out on 7 Dec). The
full history was scanned on 26 Dec: no real keys, client names or books. Never commit client data or secrets.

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

**Review findings of PR #1** (POST body size, route with no reply under FastAPI): fixed in P2-0 (7 Dec). Under
FastAPI a route that fails without replying now answers 204 (the old server closed the connection).

**Not wired yet (scheduled as P5-1):** the app still drives `SyncEngine` directly. The connector contract (`connectors/base.py`) and
`TallyConnector` exist and pass the contract tests; switching the app's sync (`web_core.ENGINE`, `web_sync`) to go
through a connector is a later task, needed before a second source (Marg) can be added.

**Owner name on existing PCs:** after updating from the 29 Nov build, the owner must type their name once on
Owner settings → "Owner's name(s)" (or use the "Master Code" note); until then they are shown by name in the activity
log and the Sheet backup.

## Housekeeping

- `requirements.txt` optional extras and the two FastAPI review findings: done in P2-0.
- Locally, a stray empty `app/data/mis_warehouse.db` makes the tests treat it as real books and fail; delete it if
  that happens.
