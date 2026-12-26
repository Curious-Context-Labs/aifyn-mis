# Progress log

Newest entry at the top. Each unattended run adds one entry.

**Everything still open (decisions, accounts, known gaps): see [`docs/PENDING.md`](docs/PENDING.md).**

## 2026-12-26 UTC – Message check fits the free hosting plans (interactive session)

- Owner: Vercel free plan for the pilot, always-on server once a client pays.
- `GET /api/relay/pull` now answers at once with `poll_after` (10 s) instead of being held open 25 s; the PC follows it,
  and checks every 2 s for 3 minutes after a message. First reply after a quiet spell: up to 10 s later.
- `AIFYN_PULL_WAIT=25` brings back the held-open request on an always-on server; the PC app needs no change.

## 2026-12-26 UTC – SQLite 3.45 fix in the query guard (PR-watch session)

- CI re-run of 0dd6011 (attempt 2): cloud ✅, windows installer ✅, **ubuntu ❌**. Ubuntu failure: `test_qa_guard` (`test_company_limit` error, `test_time_limit` failure): the guard refused
  `COUNT(...)` queries on the views. CI's Python 3.12 ships SQLite 3.45.1, whose authorizer reports the "row count
  only" table read with `db=None` instead of `"main"`; the guard only accepted `"main"`. Reproduced here with
  `/usr/bin/python3.12` (SQLite 3.45.1); this container's Python 3.13 has SQLite 3.53.1, which is why local runs
  were green. Fix (`app/qa_guard.py`, one line): accept `db in ("main", None)` in that branch only (still only base
  tables of the views, no column; `check()` still refuses base tables by name). `test_qa_guard` (incl. the
  hostile-SQL suite), `test_qa_ai`, `test_qa_views` pass on SQLite 3.45.1 and 3.53.1.

**Tests** (after rebasing onto b4aca14): full command 37/37 files exit 0; snapshots 87 passed; cloud 45 passed.

## 2026-12-26 UTC – P2-8 proven, P2-9 done, installer fixes (interactive session)

- **P2-8:** the owner made the repo public, so CI runs again. The `windows installer` job passed on 0dd6011: built,
  installed silently, `/v2` answered 200, uninstalled.
- **P2-9 (b)–(d):** built-in server, `--legacy-server`, `MisServer`/`Handler` and `test_server_parity.py` removed
  (its checks are in `test_fastapi_server.py`). Without FastAPI, `mis.py` stops and prints the pip command.
- **Installed-MIS fixes:** the Tally port was saved in the version folder, so an update would have reset it (now in
  the data folder); nothing was logged (now `<data>/logs/mis.log`, digits and tokens masked, 2 MB cap); the voice
  option never downloaded the speech model (now it does, into `<data>/models`). The CI smoke test covers all three.
- Linux results no longer fail CI (owner: Windows is the priority); see docs/PENDING.md, Linux / Mac to-do.
- **Tests (Mac, Python 3.14):** 34/35 files exit 0 (`test_qa_guard.py` fails on Mac only: SQLite wording),
  snapshots 87 passed, cloud 43 passed.
- **Q&A (rules):** amount / days filters on dues ("more than 1 lakh for over 60 days"; matches the ageing report at 30 /
  60 / 90 / 180 days), "kisko paise dene hain" = payables, "kisne dena hai" = receivables, "sale and collection" = both.
  Dues filters no longer go to the AI. New `test_owed_filters.py`. Snapshots changed on purpose (5 `*__ask` files, 2
  questions): `90 din se purana bakaya` now applies the 90 days; `kisko paisa dena hai` now lists suppliers, not cash.
- **AI provider:** the cloud can use any OpenAI-style API (`AIFYN_AI_BASE_URL`, e.g. Grok) instead of Anthropic. Tested
  with a fake only; the SQL cache is now per model.
- `docs/CLIENT_INSTALL.md`: install guide for the client's PC.
- **Never tested with a real Tally.**

## Handoff (end of the 8 Dec 2026 20:37 UTC run; same as the 7 Dec 20:37 and 8 Dec 00:37, 04:37, 08:37, 12:37, 16:37 runs)

- **No change possible:** CI is still blocked by GitHub billing (checked 20:38 UTC on run 48108275748 for 5661eb8:
  all four jobs "not started because recent account payments have failed or your spending limit needs to be
  increased"). Only P2-8 (needs the Windows CI build) and P2-9 (b)–(d) (wait for P2-8: removing the built-in server
  before the installer is proven to bundle FastAPI could leave a PC without a working server) remain. No code changed
  in these runs, so tests were not re-run (last result: 37/37 files exit 0, snapshots 87 passed, cloud 43 passed;
  `test_telegram.py` takes ~5.5 min, so a per-file timeout under 6 min makes it look failed).
- **Next step (unchanged):** owner fixes billing → read the `windows installer` job log of the latest `dev` run and
  fix what fails (P2-8) → P2-9 (b)–(d). PR #2 (dev → main) is open.

## Earlier handoff (end of the 7 Dec 2026 16:37 UTC run)

- **CI still blocked by GitHub billing** (checked 16:37 UTC, run for 0725563: "The job was not started because recent
  account payments have failed or your spending limit needs to be increased"). Every WORKPLAN task is done except
  P2-8 (needs the Windows CI build) and P2-9 (b)–(d) (wait for P2-8).
- **P2-8: two real installer bugs found by review and fixed** (entry below): the installed MIS would have crashed at
  start under `pythonw.exe` (no console → uvicorn log set-up fails), so `/v2` would never have answered and every
  update's self-test would have rolled back; and an upgrade install reset `current.json` (lost the owner's update
  channel, pin and the "previous" version for rollback).
- **Tests (local, Linux):** **37/37 files exit 0**, snapshots **87 passed**, cloud **43 passed** (baseline the same
  once the stray `app/data/mis_warehouse.db` from a manual import was deleted).
- **Next step (unchanged):** owner fixes billing → read the `windows installer` job log of the latest `dev` run and
  fix what fails (P2-8) → P2-9 (b)–(d).

## 2026-12-07 UTC – P2-8 fixes: start without a console; upgrades keep update settings (scheduled run)

**Found by reading the installer path end to end** (CI can't run). The start-up task runs `pythonw.exe launcher.py`,
and the launcher starts the app with the same `pythonw.exe`, where `sys.stdout`/`sys.stderr` are `None`. uvicorn's
default log formatter calls `sys.stdout.isatty()`, so `FastServer` raised `ValueError: Unable to configure formatter
'default'` (reproduced locally). Result: `/v2` never answered after install, and `mis.py --self-test` failed, so every
update would have rolled back.
- `app/mis.py`: when `sys.stdout`/`sys.stderr` are `None`, point them at `os.devnull` (no change when a console exists).
- `app/launcher.py`: new `launcher.py --installed <version> [<data folder>]`. It makes the version current; on an
  upgrade the replaced version becomes `previous` and `channel`/`pinned` are kept; it writes `install.json`.
- `installer/aifyn-mis.iss`: runs that as the first `[Run]` step (before the task starts the MIS) instead of the
  Pascal `ssPostInstall` code, which overwrote `current.json` (losing channel, pin and previous) and hand-built JSON.
- `app/_tests/test_installer.py`: +2 tests (self-test passes with `sys.stdout = sys.stderr = None`; `--installed`
  fresh/upgrade/reinstall), +2 script checks. No snapshot changed; behaviour with a console is unchanged.

**Tests:** 37/37 files exit 0, snapshots 87 passed, cloud 43 passed. CI not run (billing).

## Earlier handoff (end of the 7 Dec 2026 12:37 UTC run)

- **Nothing new could be finished:** CI is still blocked by GitHub billing (checked 12:37 UTC on the run for
  6a35136: "The job was not started because recent account payments have failed or your spending limit needs to be
  increased"). Every WORKPLAN task is done except P2-8 (needs the Windows CI build) and P2-9 (b)–(d) (wait for P2-8).
- **Small P2-8 hardening:** `installer/build.ps1` now stops with a clear message when pip, the app packing step or
  the version read fails (PowerShell's `$ErrorActionPreference = "Stop"` does not catch a native command's exit
  code, so a failed wheel download would have gone on to build a broken installer). No app code changed.
- **Tests (local, Linux):** baseline and after both **37/37 files exit 0**, snapshots **87 passed**, cloud
  **43 passed**. CI not run (billing). The PowerShell change can't be run here; it only adds exit-code checks.
- **Next step (unchanged):** owner fixes billing → read the `windows installer` job log of the latest `dev` run and
  fix what fails (P2-8) → P2-9 (b)–(d) as listed in the previous handoff.

## Earlier handoff (end of the 7 Dec 2026 08:37–09:xx UTC run)

- **Done this run:** P2-9 part (a) only: `app/_tests/test_fastapi_server.py` pins, on the FastAPI server alone,
  everything that only `test_server_parity.py` checked (pages, headers, 403/404 bodies, localhost guard, admin POSTs
  without X-MIS, body limits, chunked / oversized / bad Content-Length, 204 instead of 500, 501 for other methods,
  no /docs). Nothing removed yet.
- **Still waiting:** P2-8 – GitHub Actions still refuses to start jobs (billing; checked 08:4x UTC: "recent account
  payments have failed or your spending limit needs to be increased"). P2-9 parts (b)–(d) wait for P2-8.
- **Next step:** once CI runs: read the `windows installer` job log of the latest `dev` run and fix what fails
  (P2-8). Then P2-9 (b) delete the standard-library fallback, `MisServer`/`Handler` serving and `--legacy-server`,
  and the `MIS_SNAPSHOT_SERVER=legacy` switch; (c) delete `test_server_parity.py` (its checks now live in
  `test_fastapi_server.py`); (d) make `OPEN MIS.bat` print a clear message when FastAPI is missing (README already
  documents the pip pins).
- **No other WORKPLAN task is open.**

## Earlier handoff (end of the 7 Dec 2026 04:37–05:5x UTC run)

- **Done this run:** P4-2, P4-3, P4-4, P4-5, P4-6, P5-1, P5-2 (entries below). Every WORKPLAN task is now done
  except the two that depend on CI.
- **Partial / waiting (unchanged):** P2-8 Windows installer: written, never built in CI because GitHub Actions still
  refuses to start jobs (billing; checked again at 05:24 UTC: "recent account payments have failed or your spending
  limit needs to be increased"). P2-9 (remove the built-in server) waits for P2-8.
- **Next step:** once the owner fixes billing, read the `windows installer` job log of the latest `dev` run and fix
  what fails (P2-8); then P2-9: port what only `test_server_parity.py` covers into FastAPI-only tests, delete the
  standard-library fallback and `--legacy-server`, retire the parity test, document `pip install -r
  requirements.txt` in README_FOR_DEVELOPER.md and make `OPEN MIS.bat` say clearly when FastAPI is missing.
- **Uncertain / worth a look:** the real Anthropic call (P4-4) has never run (no key) – check SQL quality on the
  DEMO.md "avoid" questions first; with AI ticked, amount/days-filter questions go to the AI first (P4-5, PENDING);
  P5-1 is deliberately thin (runner still in the Tally engine); P5-2 office access needs Windows Firewall permission
  and a restart when switched on.
- **Environment note:** this container started without FastAPI/uvicorn/httpx installed; the first baseline had
  87 snapshot errors until `pip install -r requirements.txt -r cloud/requirements-dev.txt` (allowed packages).

## Earlier handoff (end of the 7 Dec 2026 00:31–03:xx UTC run)

- **Done this run:** P2-0, P2-1, P2-2, P2-3, P2-4, P2-5, P2-6, P2-7, P3-1, P3-2, P3-3, P3-4, P4-1 (entries below).
- **Partial:** P2-8 Windows installer – written, portable parts tested; the Windows CI build and smoke test have
  never run because GitHub Actions is not starting jobs ("recent account payments have failed or your spending limit
  needs to be increased"). Next step: once CI runs, read the `windows installer` job log and fix what fails.
- **Waiting:** P2-9 (remove the built-in server) needs P2-8 verified first.
- **Next task:** P4-2 Business views (migration `0003_…sql` with read-only views + column descriptions; test known
  answers against the engine), then P4-3 query guard, P4-4 cloud AI service (fake Anthropic client), P4-5 wiring,
  P4-6 report, P5-1, P5-2.
- **Uncertain / worth a look:** P2-1 wires only 3 of 6 settings (others "coming soon"); P3-4's PC-side WhatsApp
  handler has no end-to-end PC test yet; the placeholder Ed25519 public keys (licence, updates) must be replaced
  with the owner's; `cryptography==50.0.1` is pinned to what this environment had.
- **Local pitfall:** importing `web_telegram`/`web_core` by hand from `app/` creates an empty
  `app/data/mis_warehouse.db`, which breaks the suite; delete it.

## Status

| Task | State |
|---|---|
| P0-1 Baseline report | done (2 Dec 2026) |
| P0-2 Mock Tally item lines | done (3 Dec 2026) |
| P0-3 Synthetic books | done (3 Dec 2026) |
| P0-4 DB-backed tests on synthetic books | done (3 Dec 2026) |
| P0-5 Snapshot tests | done (4 Dec 2026) |
| P0-6 CI | done (5 Dec 2026) |
| P1-1 Package and config | done (5 Dec 2026) |
| P1-2 Split `mis.py` | done (6 Dec 2026) |
| P1-3 FastAPI server | done (6 Dec 2026): FastAPI default; built-in server kept as automatic fallback (Q3 option (a)) |
| P1-4 Migrations | done (6 Dec 2026) |
| P1-5 Book source and capabilities | done (6 Dec 2026) |
| P1-6 Connector contract | done (6 Dec 2026) |
| P1-7 Owner name to settings | done (6 Dec 2026) |
| PR #1 (Phase 0–1) | merged to `main` 6 Dec 2026 (86ee621) |
| P2-0 Housekeeping | done (7 Dec 2026) |
| P2-1 Calculation settings | done (7 Dec 2026): 3 wired, 3 stored as "coming soon" |
| P2-2 First-run setup and consent | done (7 Dec 2026) |
| P2-3 Outbound registry and transparency page | done (7 Dec 2026) |
| P2-4 AiFyn cloud skeleton | done (7 Dec 2026); not deployed |
| P2-5 Licence | done (7 Dec 2026); placeholder public key |
| P2-6 Heartbeat | done (7 Dec 2026) |
| P2-7 Signed updates with rollback | done (7 Dec 2026); placeholder public key |
| P2-8 Windows installer | done (26 Dec 2026) |
| P2-9 Remove the built-in server | done (26 Dec 2026) |
| P3-1 Relay in the cloud (Telegram) | done (7 Dec 2026) |
| P3-2 PC relay client | done (7 Dec 2026) |
| P3-3 Voice notes via the relay | done (7 Dec 2026): transcription on the PC |
| P3-4 WhatsApp ready | done (7 Dec 2026); no account yet |
| P4-1 Masker | done (7 Dec 2026) |
| P4-2 Business views | done (7 Dec 2026) |
| P4-3 Query guard | done (7 Dec 2026) |
| P4-4 AI query service (cloud) | done (7 Dec 2026); no Anthropic key yet (fake client in tests) |
| P4-5 Wire AI into Q&A | done (7 Dec 2026); off unless ticked + licence + cloud |
| P4-6 Most-asked report | done (7 Dec 2026) |
| P5-1 App sync through connectors | done (7 Dec 2026): thin (engine reached through the connector; runner still in the Tally engine) |
| P5-2 Office-network access | done (7 Dec 2026); off by default; FastAPI server only |

## Blocked / questions

- **GitHub Actions billing (owner):** jobs for pushes after 01:2x UTC on 7 Dec were not started ("recent account
  payments have failed or your spending limit needs to be increased"). Fix in GitHub → Settings → Billing; until
  then only local test results exist, and P2-8's Windows build can't be verified.

**Q3 (P1-3) – decided 6 Dec 2026 in the owner's absence, option (a)**: the built-in standard-library server stays as an
automatic fallback (FastAPI when installed, otherwise the old server; `--legacy-server` forces it) until the Phase 2
installer bundles FastAPI. Recorded in WORKPLAN P1-3. The owner can reverse this.

(Q1 and Q2 of P0-6 were answered by the owner on 5 Dec 2026: see the entry below and WORKPLAN P0-6.)

## 2026-12-07 UTC – P2-9 part (a): FastAPI-only server tests (scheduled run)

**Why only part (a):** P2-9 removes the old server, which is only safe once the installer bundles FastAPI (P2-8),
and P2-8 can't be verified while GitHub Actions is blocked by billing. Part (a) (port everything only the parity
test covered into FastAPI-only tests) does not depend on that, so it is done now; nothing is removed.

**What changed:** new `app/_tests/test_fastapi_server.py` (12 tests). It starts only `web_app.FastServer` on the
synthetic books and asserts fixed values that both servers answered today: every page (200, content type,
`no-store`, `nosniff`, exact Content-Length, no `Server` header, alias pages identical), API reads (200 JSON, the two
validation errors, a raising route → 200 error JSON), 404 `not found` bodies (incl. `/v2/../companies`), no
`/docs`/`/redoc`/`/openapi.json`, localhost guard (foreign Host → 403 for GET and POST), admin POSTs without `X-MIS`
→ 403 and the unknown-action replies, `body_limit` per route, oversized and chunked bodies answered at once,
non-numeric Content-Length → 4xx, route raising / sending nothing → 204, PUT/DELETE/OPTIONS/PATCH → 501 with no CORS
header. No app code changed; no snapshot changed. The full test command's glob picks the file up.

**Tests (local, Linux):** baseline 36/36 files exit 0, snapshots 87 passed, cloud 43 passed.
After: **37/37 files exit 0** (36 + the new file), snapshots **87 passed**, cloud **43 passed**. CI not run (billing).

## 2026-12-07 UTC – P5-2 Office-network access (scheduled run)

- New `app/lan.py`: setting `lan_access` (config.json, default false; env `MIS_LAN_ACCESS=1` overrides). When on,
  `mis.py` binds the FastAPI server to 0.0.0.0 (127.0.0.1 otherwise, exactly as before; the built-in server never
  serves the network). Office PINs (4–8 digits) stored as salted PBKDF2 hashes in `data/lan_pins.json`; sessions in
  memory (12 h, HttpOnly SameSite=Strict cookie `mis_lan`; a restart signs everyone out); 5 wrong tries per IP in
  15 min → 429; revoking a person or changing their PIN ends their sessions.
- `web_handler.Routes` now knows the peer address (`peer=`; FastAPI passes `request.client.host`, the old server its
  client address). Requests from another computer go through `Routes._lan`: 403 unless switched on; `/login` page and
  `POST /api/lan/login|logout`; otherwise a valid session; only GETs; only the new dashboard and its read-only APIs
  (`lan.GET_PATHS`); `/api/ledger?id=` checked against the person's companies. The person's companies are applied
  through a new context variable `web_core.ALLOWED_CIDS` read by `cids_from` and `visible_companies()` (used by
  `/api/meta` and `/api/sync/status`, which also drops the sync log for them). This computer: unchanged (`_guard`
  additionally requires a loopback peer). New `body_limit` for `/api/lan/login` (4 KB).
- Access page: "Set / Change office PIN" button per person, shown only when office-network access is on
  (`/api/access/people` adds `lan_pin` per person and `lan_access`); `POST /api/access/lan-pin {id, pin}` (empty pin
  removes it).
- New `_tests/test_lan.py` (FastAPI TestClient with local and office peer addresses, temp data folder): off by
  default (403 from the network, this computer as before, Host check kept); on → sign-in required; only own company
  in meta / sync status / ledger / search / ask; admin pages and 7 admin POSTs refused from the network; sign-out;
  PIN change and revoke end sessions; too many tries; PINs hashed.
- **Owner may want to know:** switching it on needs a restart and Windows Firewall permission for port 8766; it
  works only with the FastAPI server (the installer bundles it). Recorded in docs/PENDING.md.

**Tests:** full command 36/36 files exit 0; snapshots 87 passed; cloud 43 passed.

## 2026-12-07 UTC – P5-1 App sync through connectors (scheduled run)

- `web_core`: `CONNECTOR = TallyConnector(WH, CFG, log=...)` and `ENGINE = CONNECTOR.engine` (the same SyncEngine
  object, so status, queue, `run_async`, `start_auto`, `client`, `stop_flag` are untouched). The Companies page
  (`web_sync.tally_companies`) now lists books through `CONNECTOR.discover()`. Dropped the now-unused
  `import tally_sync as S` from web_core (the module is still loaded through the connector).
- New `_tests/test_app_connector.py` (temp data folder via AIFYN_DATA_DIR): ENGINE is the connector's engine;
  the Companies page goes through discover.
- **Kept deliberately thin:** the background runner (`run_async` kinds auto/items/backfill/full/deep, `start_auto`)
  still lives in the Tally engine and calls Tally-specific steps (`backfill(new_only=True)`, `refill_items`). A
  second source (e.g. Marg) will need that runner moved into a generic one driving `full/incremental/reconcile`;
  not done now because it would change sync behaviour the snapshot/sync tests can't fully cover without real Tally.

**Tests:** full command 35/35 files exit 0; snapshots 87 passed; cloud 43 passed.

## 2026-12-07 UTC – P4-6 Most-asked report (scheduled run)

- Cloud: `GET /api/admin/ai/questions?n=` (admin token; added in P4-4) ranks the masked questions by count, then
  most recent, then text, with cached SQL, params, explanation; new `/admin/ai` page (holds no data; asks for the
  admin token like `/admin`).
- New `tools/promote_questions.py --top N (--url <cloud> with env AIFYN_ADMIN_TOKEN | --json <saved response>)`:
  prints a Markdown checklist per question (count, masked text, what the rule should work out, cached SQL) and a
  sample-question test stub with placeholder names from the synthetic books filled in. Questions the AI couldn't
  answer stay in the list (rules wanted). `main(store=...)` reads a cloud store directly (tests).
- New `cloud/tests/test_promote.py`: ranking, admin endpoint + page, the tool on a fake store (top-N cut, stub
  compiles, filled sample question, --json input).

**Tests:** full command 34/34 files exit 0; snapshots 87 passed; cloud 43 passed.

## 2026-12-07 UTC – P4-5 AI help wired into Q&A (scheduled run)

- New `app/qa_ai.py` (`Fallback`, `wants_ai`, `phrase`). `qa3.answer()` calls `qa3.AI_FALLBACK` (None by default =
  rules only, exactly as before) after the rules; `web_telegram` installs it at start-up, so the dashboard Ask bar,
  Telegram (own bot and relay) and WhatsApp all get it. It runs only when the rules return "could not understand"
  (`ok` False, no intent) **or** the question has an amount/days filter the rules ignore ("more than 1 lakh",
  "over 60 days", "1 lakh se zyada"), and only with consent `ai`, an activated and active licence and a cloud
  address. Steps: mask (names of the asker's companies + Access people) → `POST /api/ai/query` through
  `outbound` (new destination `aifyn_ai`, consent `ai`; shown on /transparency) → `qa_guard.run` limited to the
  asker's companies → phrased answer (`intent: "ai"`, title/note "Worked out by AI: <explanation>"; one value →
  "Label: ₹…"; rows → "N results" with names · amounts). An unclear name → "Did you mean X or Y?". Any failure
  (offline, no key in the cloud, AI can't answer, guard refusal) → the rules' reply unchanged; `Fallback.last` keeps
  the reason (no data).
- **Guard change (P4-3):** base-table names are now refused only where they'd be a table (after FROM / JOIN / a
  comma / an opening bracket), not as column names — the AI legitimately writes `COUNT(*) AS vouchers`.
- New `_tests/test_qa_ai.py`: cloud app in-process (uvicorn, fake Anthropic) + qa3 on the synthetic books:
  "Who owes us more than 1 lakh for over 60 days?" (DEMO.md "avoid") answered by the AI path with exactly the
  customers worked out independently from the bills; the cloud saw only "who owes us more than AMOUNT_1 for over
  sixty days"; second ask served from the cache; rules' reply unchanged with no tick / no licence / cloud down / no
  address; a not-understood question goes to the AI; company limit holds. Snapshots unchanged (AI off by default).
- **Owner may want to know:** with AI ticked, questions with "more than / over / above … <number>" now go to the AI
  first even when the rules would have given an answer (the rules ignore such filters today).

**Tests:** full command 34/34 files exit 0; snapshots 87 passed; cloud 40 passed.

## 2026-12-07 UTC – P4-4 AI query service, cloud (scheduled run)

- New `cloud/aifyn_cloud/ai.py`, mounted in `create_app` (new `ai_client=` for tests): `POST /api/ai/query`
  (install auth) with `{question, views}` (`views` = `qa_views.describe()` from the PC). Refuses a question with
  digits outside placeholders (400). Normalises it (spaces, case outside placeholders, trailing `?!.`), caches by
  (normalised question, views version) under `ai:q:<sha256>`: a hit returns the stored SQL with no AI call; every ask
  increments `count`. A miss calls Anthropic through `client.beta.messages.create` with model env `AIFYN_AI_MODEL`
  (default `claude-sonnet-5-5`), the view descriptions in the system prompt, structured output (JSON schema
  `{sql, params, explanation}`; forced tool use is not accepted by this model) and the server-side refusal fallback
  (`fallbacks="default"`, beta `server-side-fallback-2026-07-01`). Refusal or non-SELECT → `sql: ""` ("can't
  answer", also cached). Kept per question: masked text, views version, SQL, params, explanation, count, first/last
  time. Daily limit per install: env `AIFYN_AI_DAILY_LIMIT` (default 200) → 429. No key → 503. Admin
  `GET /api/admin/ai/questions` lists the most-asked (start of P4-6).
- `cloud/requirements.txt`: `anthropic==2.16.0` (allowed package; imported only when `ANTHROPIC_API_KEY` is set);
  checked that this SDK's `beta.messages.create` takes `fallbacks`, `output_config`, `betas`, `system`.
- `cloud/tests/fakes.py`: `FakeAnthropic`. New `cloud/tests/test_ai.py` (8 tests): auth, cache hit avoids the call
  and counts, views version in the key, unmasked refused and nothing kept, stored fields, rate limit per install,
  not configured / bad answers / refusal, normalise.
- **Uncertain:** the real Anthropic call has never run (no key; NEEDED_FROM_OWNER #10). First real test should check
  the SQL quality on the `docs/DEMO.md` "avoid" questions.

**Tests:** full command 33/33 files exit 0; snapshots 87 passed; cloud 40 passed.

## 2026-12-07 UTC – P4-3 Query guard (scheduled run)

- New `app/qa_guard.py`: `run(db_path, sql, mask_map, cids=None, today=None)` → `{columns, rows, truncated}` or
  raises `Refused(why)`. Separate read-only connection (`file:…?mode=ro`, `PRAGMA query_only=1`, max string length
  1 MB), a `sqlite3` authorizer (SELECT; READ only of the P4-2 views or of tables read inside a view's own definition;
  function allow-list; recursive CTEs, PRAGMA, ATTACH and everything else denied), text checks (one statement, no
  comments, no quoted names, no `main.`/`temp.`/`sqlite_`, no base-table names, WITH names may not be view/table
  names, `LIMIT` only a plain number ≤ 500), 500-row cap (`truncated`), 2-second limit (progress handler).
  Parameters: the SQL uses `:PARTY_1`, `:AMOUNT_1` (number from "1 lakh", "Rs 5,000" …), `:DATE_1` / `:DATE_1_FROM`
  / `:DATE_1_TO` (YYYYMMDD from "Oct 2026", "FY 2025-26", "20/11/2026" …) and `:TODAY`, all bound on the PC from the
  mask map; any other parameter is refused. `cids` limits to the asker's companies by shadowing each view with a
  CTE filtered on company_id (added beyond the task text: the bots serve people who see only some companies).
- Found while building it: SQLite reports a CTE like a view to the authorizer, so a CTE named `v_sales` could have
  read base tables; hence the WITH-name and base-table-name checks. When SQLite flattens a view for `COUNT(*)` it
  reports a no-column read of a base table without the view name; that one case is allowed (no data is read).
- New `_tests/test_qa_guard.py`: 51 hostile queries refused and the database file byte-identical afterwards; slow
  triple join stopped at 2 s; giant `printf` gives NULL; good queries (sales last month = engine, parties over
  :AMOUNT_1, CTE by month, bills over 60 days, joins, LIKE); 500-row cap; dates/amounts parsing; company limit.

**Tests:** full command 33/33 files exit 0; snapshots 87 passed; cloud 32 passed.

## 2026-12-07 UTC – P4-2 Business views (scheduled run)

- New migration `app/migrations/0003_business_views.sql`: read-only views `v_companies`, `v_ledgers`,
  `v_journal_lines`, `v_sales`, `v_purchases`, `v_receipts`, `v_payments`, `v_ledger_balances`, `v_party_balances`,
  `v_outstanding_bills` (from the bill-wise pending bills, with `age_days` to today), `v_item_lines`, `v_expenses`.
  Dates come as `date` ('YYYY-MM-DD') and `ymd` (YYYYMMDD integer). Sales/purchases exclude GST (as the app does
  today) with a separate `gst_amount`; receipts/payments follow the cash-flow rule (non-cash lines of vouchers that
  touch cash/bank).
- New `app/qa_views.py`: a plain-English description of every view and column (`VIEWS`, `VIEWS_VERSION`,
  `describe()` = what will go to the cloud with a masked question). No data in either.
- New `_tests/test_qa_views.py`: descriptions match the views column for column; no names in the view SQL or the
  descriptions; on the synthetic books the views give the engine's figures: sales, purchases, expenses, collections,
  supplier payments, total cash in/out for last month (one company and all), GST column, every ledger balance,
  top customer owed and receivables/payables totals, item lines, bills.
- This container had no FastAPI installed at the start (snapshots errored in the first baseline run); installed the
  pinned `requirements.txt` + cloud requirements (allowed packages), after which the baseline is as recorded.

**Tests:** full command 32/32 files exit 0; snapshots 87 passed; cloud 32 passed.

## 2026-12-07 UTC – P4-1 Masker (scheduled run)

- New `app/qa_mask.py`: `Masker(masters).mask(question)` → `{"masked", "map", "clarify"}`. Names first (longest
  span; exact core match, a distinctive word ≥ 4 letters that is not a generic accounting/business word, or a
  same-length typo with the same first letter and similarity ≥ 0.88) → COMPANY / PARTY / LEDGER / ITEM / PERSON
  placeholders (same value = same placeholder). Generic ledgers ("Cash", "Rent", "Sales") are not masked. Two or
  more different masters for one span → `clarify` ("Did you mean X or Y?") and no masked text. Then absolute dates
  → DATE_n (ISO, d/m/y, "20 Nov 2026", "Nov 2026", "5th March", FY "2025-26", bare years), amounts → AMOUNT_n
  (₹/Rs/INR, lakh/crore/k, Indian commas, decimals, 3+ digits), small counts → words ("last three months", "top
  ten", "sixty days"); any other digit → AMOUNT. No digits remain outside placeholders. `masters_from(wh, cids,
  people)` reads companies, ledgers (debtors/creditors = PARTY), items (`inv_lines`) and Access names.
- New `_tests/test_qa_mask.py`: 975 generated English/Hinglish questions over the synthetic masters (no full name
  or distinctive word survives, no digit outside placeholders, every placeholder maps back), exact examples, generic
  words untouched, ambiguity ("plywood" → Plywood 12mm / 18mm / Alpha Plywood; "Alpha" → two parties), typo.

**Tests:** full command 31/31 files exit 0; snapshots 87 passed; cloud 32 passed.

## 2026-12-07 UTC – P3-4 WhatsApp ready, no account yet (scheduled run)

- `cloud/aifyn_cloud/whatsapp.py`: `GET /api/whatsapp/webhook` (verify handshake with `WHATSAPP_VERIFY_TOKEN`),
  `POST` (checks `X-Hub-Signature-256` with `WHATSAPP_APP_SECRET`; 503 unset). `JOIN <code>` links the number via
  the same link codes (`POST /api/relay/link-code` with `channel: whatsapp` returns `JOIN <code>` and a wa.me link
  with `WHATSAPP_BUSINESS_NUMBER`); linked numbers' messages (text; audio with its bytes) go into the same
  per-install queue; unknown numbers get the "send JOIN code" reply. Sending through `POST /api/relay/send` with
  `channel: whatsapp`, methods text / image / brief, only to numbers linked to that install; Graph API sender
  (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`). 24-hour window tracked per number: a proactive `brief` outside it
  uses the template `WHATSAPP_TEMPLATE_DAILY_BRIEF` (language en) or answers "brief not sent: outside 24 h and no
  template". Numbers are stored only as sha256 hashes (the plain number exists only in queued messages until the PC
  acks them).
- PC: `RelayApi` passes WhatsApp events to `whatsapp_handler` (the existing WhatsApp bot `web_people.BOT`, replies
  via `wa_send`); link events bind the number with `access.try_link` (as typing the code). Covered by imports and the
  full suite, **not** by an end-to-end PC test yet (cloud side is fully tested).
- `docs/WHATSAPP_SETUP.md`: every step and cost (Meta business verification, WABA, number, system-user token, phone
  number ID, app secret, webhook, template approval, per-conversation pricing) and the BSP alternative (what changes
  in code). NEEDED_FROM_OWNER #9 lists each env value.
- `cloud/tests/test_whatsapp.py` (fake Graph API): verify handshake, signature check, JOIN link, in/out incl.
  voice, other install refused, only hashes after delivery, unknown number reply, template outside 24 h.

**Tests:** full command 30/30 files exit 0; snapshots 87 passed; cloud 32 passed.

## 2026-12-07 UTC – P3-2 PC relay client and P3-3 voice notes via the relay (scheduled run)

- `app/relay_client.py`: `RelayApi` has the same calls as `telegram_bot.Api`, so the bot's answer and render
  pipeline is unchanged: `getUpdates` = long poll of `GET /api/relay/pull` (acked at once, like the bot's offset),
  sends = `POST /api/relay/send` (photos/documents base64), `getMe`/`deleteWebhook`/`setMyCommands` answered locally,
  `getFile`/`download` serve voice bytes that came with the message. `link` events bind the chat to the person
  (`bind_link` uses the person's access code locally; the cloud only sees the person's id). Needs consent `relay`
  and an activated licence; calls go through `outbound` (new destination `aifyn_relay`).
- `telegram_bot.TelegramBot.consent_feature` ("telegram" / "relay") is what the polling loop checks; nothing else in
  the bot changed. `web_telegram`: mode file `data/telegram_mode.json` ("own" default = as before, or "relay");
  `apply_telegram_mode()` swaps the bot's api/token source; `POST /api/telegram/mode` {mode, consent},
  `POST /api/telegram/relay-link` {id}; `/api/telegram/status` adds `mode` (+ `relay_why` in relay mode). Daily
  briefs and alerts use the same bot object, so they go through the relay in relay mode.
- Telegram setup page: "Which bot" card (own bot / AiFyn bot (relay) with its consent tick). Access page: "AiFyn bot
  links" card in relay mode (pick a person → one-time 15-minute link). No QR code (the standard library can't make
  one simply); the link is shown.
- **P3-3:** the cloud webhook fetches the voice file and passes the bytes in the queued message (not stored); the PC
  transcribes with the existing offline faster-whisper. Recorded in `docs/ARCHITECTURE.md`.
- New `app/_tests/test_relay_client.py`: cloud app in-process (uvicorn, in-memory store, fake Telegram via
  httpx MockTransport) + PC bot with `RelayApi` on the synthetic books: link made on the PC and opened in the chat →
  the question gets **the same text as the own-bot mode**; not delivered twice; a voice note goes end to end with a
  stubbed transcriber; nothing moves without the tick; withdrawing stops it. Pages checked in a browser.
- Local pitfall hit and cleaned: importing `web_telegram` from `app/` by hand creates `app/data/mis_warehouse.db`
  (empty) and breaks the suite; removed it before the run.

**Tests:** full command 30/30 files exit 0; snapshots 87 passed; cloud 27 passed (then a 3-line error-message
tidy in `/api/telegram/relay-link`, re-checked with test_relay_client, test_server_parity, test_outbound,
test_package).

## 2026-12-07 UTC – P3-1 Relay in the cloud, Telegram (scheduled run)

- **P2-9 skipped for now:** it removes the built-in server "after P2-8 every install bundles FastAPI"; P2-8's
  Windows build is not verified yet (CI not running), so the fallback stays. P2-9 is next once P2-8 is green.
- `cloud/aifyn_cloud/relay.py`: `POST /api/telegram/webhook` (header `X-Telegram-Bot-Api-Secret-Token` =
  `TELEGRAM_WEBHOOK_SECRET`; 401 wrong, 503 unset). `POST /api/relay/link-code` (install auth, `person_ref` = the PC's
  person id, never a name; 15-min one-time code; link `https://t.me/<TELEGRAM_BOT_USERNAME>?start=<code>`).
  `/start <code>` maps the chat to the install (`relay:chat:telegram:<chat>`), queues a `link` event and replies
  "Linked". Other messages from linked chats are queued as the raw Telegram update (so the PC can reuse
  `telegram_bot`'s pipeline); unknown chats get the "send your link" reply. Queue per install (hash + order list,
  24 h TTL, expired items dropped on pull, deleted on ack). `GET /api/relay/pull` (long poll up to 25 s),
  `POST /api/relay/ack`, `POST /api/relay/send` (allowed Bot API methods only; only to chats linked to the calling
  install, except answerCallbackQuery; photo/document as base64 → multipart). Sender `TelegramSender` uses
  `TELEGRAM_BOT_TOKEN`. Bodies never logged or kept after delivery. Voice: the webhook fetches the file and puts the
  bytes in the queued event (for P3-3).
- `tools/set_webhook.py` prints the `setWebhook` call (nothing sent).
- `cloud/tests/test_relay.py` with a fake Telegram (`tests/fakes.py`, httpx MockTransport): link → message in →
  pull → ack → reply out; code one-time and 15-min expiry; queue 24 h expiry; wrong/missing secret; unknown chat
  reply; replies only to own chats and allowed methods; photo upload; bodies not logged.

**Tests:** cloud 27 passed. App code unchanged since the last full run (29/29, 87 snapshots), so the app suite was
not re-run for this cloud-only commit; it runs again with P3-2.

## 2026-12-07 UTC – P2-8 Windows installer (scheduled run; partial)

- `installer/aifyn-mis.iss` (Inno Setup 6): admin install to `%ProgramFiles%\AiFyn\MIS` (python\, launcher.py,
  versions\<version>\), data folder `%ProgramData%\AiFyn\MIS\data` written to `install.json` (the launcher now
  reads it for `AIFYN_DATA_DIR`), `current.json` set to the installed version; desktop shortcut "MIS Tool by AiFyn"
  → http://127.0.0.1:8766/v2; optional components voice / charts (pip during install); before an upgrade it stops
  only the Python processes started from the install folder; uninstall asks "Also remove your data?" (default No,
  silent = keep).
- `installer/build.ps1`: embeddable Python 3.12.10 (`._pth` opened for site-packages), win_amd64 wheels for the
  pinned fastapi/uvicorn/pydantic/cryptography + pip, the app via `build_release.build_zip()` (same exclusions as
  update packages), then ISCC. `installer/register-task.ps1`: scheduled task "AiFyn MIS" at boot, hidden, SYSTEM,
  restart every minute on failure; `-Stop` / `-Remove`.
- `installer/migrate_old.py`: finds a 29 Nov install's `app\data\mis_warehouse.db` (Desktop, Documents,
  Downloads, OneDrive, user folder, top of each drive; 3 levels), copies the newest into the new data folder only if
  it has no books; never changes the old folder; prints no paths.
- CI: new job **windows installer** (Inno Setup via choco, build, sign only when `WINDOWS_CERT_PFX_BASE64` exists,
  silent install → `/v2` 200 → silent uninstall → task gone, data kept; uploads the .exe as an artifact).
- `docs/INSTALLER.md`. New `app/_tests/test_installer.py`: migration (newest, old untouched, never overwrites,
  depth limit, command line), launcher takes the data folder from install.json, script essentials.
- **Not verified:** the Windows build and smoke test (no Windows here; GitHub Actions is not starting jobs because
  of the account's billing). The task's done-check (CI artifact + smoke test) is still open. Next run: once CI runs,
  read the job log and fix what fails.

**Tests:** full command 29/29 files exit 0; snapshots 87 passed; cloud 21 passed.

## 2026-12-07 UTC – P2-7 Signed updates with rollback (scheduled run)

- **Data folder:** `AIFYN_DATA_DIR` (default `app/data`, so current installs are unchanged): `web_core.DATA` and
  `data_path()` (config `db_path` "data/…" resolves under it), access.db, WhatsApp settings, Telegram token,
  owner settings, licence, calc settings, consent; company-removal backups go to `DATA/_backup` only when the env
  var is set. Checked: `AIFYN_DATA_DIR=<tmp> python mis.py --self-test` writes only there.
- **Layout** (installer-managed installs only, env `AIFYN_INSTALL_ROOT`): `versions/<v>/` + `current.json`
  {current, previous, pending, pinned, channel, last_failure}. Without the env var updates are off ("not installed
  with the AiFyn installer" on Owner settings).
- `app/version.py` (`VERSION = "0.1.0"`). `app/updater.py`: check (needs consent `updates`; skipped when pinned) →
  cloud `GET /api/update/check` → manifest verified with `UPDATE_PUBLIC_KEY` (**placeholder**, private key never
  kept; NEEDED_FROM_OWNER #5) → download (outbound destination `aifyn_updates`, max 200 MB) → sha256 → safe unzip
  (no absolute paths, `..`, or `data/`; must contain `mis.py`) into `versions/<v>/` → `pending`. Owner actions: set
  channel (stable / pilot), pin an installed version, roll back (pending + pinned = previous), check now.
- `app/launcher.py` (the installer puts it at the install root and starts it): switches to `pending`, runs the new
  version's `mis.py --self-test` (warehouse opens and migrates, server answers `/v2`), keeps one previous version,
  and on failure switches straight back and records `last_failure` (heartbeat sends `errors.update_failed`). The app
  (`mis.update_loop`) checks every 6 h and exits with code 75 at a quiet time (01:00–04:59, no sync) when a version
  is pending; the launcher loops.
- `tools/build_release.py`: zip of `app/` (no data, tests, caches, models, backups; fixed timestamps) + signed
  manifest {kind aifyn-update, version, sha256, min_from_version, channel, notes} with `AIFYN_UPDATE_SIGNING_KEY`.
- Owner settings: **Updates** card (running / previous / waiting / pinned / last problem, channel, check now, roll
  back, pin) via `POST /api/owner/update`.
- Tests `app/_tests/test_updater.py` (key pair + local HTTP server): good update applies and only one previous
  version is kept; bad signature (nothing downloaded), bad sha256 and failing self-test leave / restore the old
  version; pin and roll back; no consent → no request; unsafe zip refused; a **real release of this app** staged and
  self-tested with data in `AIFYN_DATA_DIR`. Checked by hand that a corrupt warehouse makes `--self-test` exit 1.
- Also fixed (CI, Windows, from P2-1): `calc_settings` cache now keys on (mtime_ns, size); Windows file times are
  coarse and a quick rewrite was missed (`test_calc_settings` failed on windows-latest at e170130).

**Tests:** full command 28/28 files exit 0; snapshots 87 passed; cloud 21 passed.
**CI note:** GitHub Actions runs for 4e5c93b did not start: "recent account payments have failed or your spending
limit needs to be increased" (owner: GitHub → Settings → Billing). Local results above are the evidence for now.

## 2026-12-07 UTC – P2-6 Heartbeat (scheduled run)

- **App** `app/heartbeat.py`: `build()` makes the body from an explicit allow-list (`ALLOWED`, `BOOK_ALLOWED`):
  install id, app version, OS, uptime, books count, per book only its position, source, last sync time and state
  (ok / stale after 2 days / never / disabled), error counts by kind (failed outbound calls per destination from the
  outbound log, `sync` when the last sync errored), update channel (config `update_channel`, default stable).
  Odd values are dropped (non-time `last_sync` → null, odd source → "other"). `Heartbeat.send_once()` sends only if
  consent `heartbeat` is ticked **and** the licence is activated (install id + secret); goes through `outbound`
  (new destination `aifyn_heartbeat`, consent heartbeat). Thread started in `mis.main` (first after 2 min, then
  every 6 hours).
- **Cloud** `cloud/aifyn_cloud/heartbeat.py`: `POST /api/heartbeat` (install auth; pydantic models with
  `extra="forbid"`, patterns on every string, install id must match the token); keeps `hb:latest:<id>` and a history
  list trimmed to 30 days; `GET /api/admin/installs` (version, channel, OS, books, last seen, hours since, sync
  health, errors), `/api/admin/installs/{id}/history`, and `/admin` (static page that asks for the admin token and
  calls the JSON endpoint; holds no data itself).
- Tests: `app/_tests/test_heartbeat.py` (allow-list on the synthetic books: no company-name word, no number ≥ 10^7
  outside timestamps; refuses without tick / without licence; with both it arrives at the in-process cloud and is
  listed; withdrawing stops it); `cloud/tests/test_heartbeat.py` (store + list, allow-list refusals, 30-day history).
- Also committed here (tested, part of P2-7): cloud `updates.py` (`POST /api/admin/update/publish`, `GET
  /api/update/check`) and `cloud/tests/test_updates.py`.

**Tests:** full command 27/27 files exit 0; snapshots 87 passed; cloud 21 passed.

## 2026-12-07 UTC – P2-5 Licence (scheduled run)

- **Cloud** (`cloud/aifyn_cloud/licence.py`, `signing.py`): `POST /api/admin/licences` (client label, seats = PCs,
  companies, expiry) returns a key `AIFYN-XXXX-XXXX-XXXX-XXXX` once (only its sha256 is stored); `GET` lists them;
  `POST /api/admin/licences/{id}/revoke`. `POST /api/licence/activate` {key, fingerprint (sha256 hex), app_version}
  checks key / revoked / expiry / seats (same PC may re-activate) and returns install id + secret (hash kept) and a
  **signed licence file** `{"v":1,"payload":b64url(json),"sig":b64url(Ed25519)}` (env `AIFYN_LICENCE_SIGNING_KEY`;
  missing → 503 and nothing is created). `POST /api/licence/refresh` (install auth) re-signs with today's date.
- **App** (`app/licence.py`): `IssuedLicence` (file `data/licence.json`), verifies offline with the embedded
  `LICENCE_PUBLIC_KEY` (**placeholder**: generated here, private key never kept; owner replaces it, see
  NEEDED_FROM_OWNER #4). States: none (no file = old behaviour, `Ops.licence()` output identical, so the meta snapshot
  is unchanged), valid, expired (paused), invalid (tampered / other key / other PC's fingerprint / wrong kind →
  paused), cannot_check (no `cryptography` → works, with a note). More than 30 days since the file was issued →
  warning only (banner on every page + Owner settings), never stops reading or deletes data. `ops.Ops.licence()`
  returns the stricter of the local switch and the issued licence (`licence.combine`). Fingerprint = sha256(host name
  + OS install id). Activation and the daily renewal (`mis.licence_refresh_loop`) go through `outbound` (new
  destination `aifyn_licence`, no consent needed: only the key and the hash are sent). Cloud address: config
  `aifyn_cloud_url` or env `AIFYN_CLOUD_URL` (NEEDED_FROM_OWNER #12).
- Owner settings → Licence: AiFyn licence line, note, and an **Activate** box (`POST /api/owner/licence-activate`).
- `tools/keys.py` prints an Ed25519 key pair (stdout only).
- Packages: `cryptography==50.0.1` added to `requirements.txt`, pyproject `server`/`dev`, `requirements-dev.txt`
  (+ `httpx==0.28.1` for the in-process cloud in app tests) and `cloud/requirements.txt`.
- Tests: `cloud/tests/test_licence.py` (admin auth, activate + verify signature, refresh, seats, expiry, revoke, bad
  keys, no signing key); `app/_tests/test_licence.py` (key pair made in the test: valid, tampered, other key, other
  PC, wrong kind, expired, 30/31-day grace, local switch wins / issued wins, no file = old output, and activation +
  refresh against the cloud app run in-process with uvicorn).

## 2026-12-07 UTC – P2-4 AiFyn cloud skeleton (scheduled run; nothing deployed)

- New `cloud/`: `api/index.py` (Vercel entry), `vercel.json` (region `bom1`, all paths → the function),
  `requirements.txt` (fastapi, pydantic, httpx; cryptography from P2-5), `aifyn_cloud/` package: `main.create_app()`
  (docs/openapi off, `GET /api/health`, access log with route template only), `store.py` (`MemoryStore` and
  `UpstashStore` over the Upstash REST API with env `KV_REST_API_URL` / `KV_REST_API_TOKEN`; same methods: strings
  with expiry, counters, lists, sets, hashes, scan), `auth.py` (admin bearer `AIFYN_ADMIN_TOKEN`, refused with 503
  when unset; install bearer `<install id>.<secret>`, only sha256 of the secret stored), `logs.py` (scrubber masks
  bearer tokens, `token=`/`secret=` values, Telegram bot tokens, e-mails, digit runs of 7+).
- Tests (`cd cloud && python3 -m pytest -q`): both store backends (Upstash through an `httpx.MockTransport` fake),
  health, admin/install auth, scrubber, request log without body/query, cloud imports nothing from `app/`,
  vercel.json region. CI: new job `cloud` in `.github/workflows/tests.yml`. `docs/CLOUD_SETUP.md`: Vercel project
  (root `cloud/`), Upstash, env vars, how to check `/api/health`.
- Without the Upstash variables the cloud uses the in-memory store (logged warning; `/api/health` says `"store":
  "memory"`), which is fine for tests but forgets everything on Vercel cold starts.

## 2026-12-07 UTC – P2-3 Outbound registry and transparency page (scheduled run)

- New `app/outbound.py`: `DESTINATIONS` (telegram → api.telegram.org, whatsapp → graph.facebook.com, sheet →
  script.google.com, ollama → this PC; name, host, what is sent, consent needed) and `outbound.urlopen(dest, req,
  timeout, check_consent=True)`: unknown destination or unticked consent → `NotAllowed` before anything is sent.
  Each call is logged as metadata only (time, destination, bytes out/in, ok or the error's class name) in a ring
  buffer of 500; never URLs (Telegram URLs carry the token), bodies, names, amounts or numbers.
- Routed through it: `telegram_bot.Api.call` / `download`, `whatsapp._req`, `ops.Ops.post` (Sheet), the optional
  local Ollama calls in `mis_qa.py`. Telegram `getMe` (token check, no business data) skips the consent check.
- New `/transparency` page + `/api/transparency` (destinations with allowed yes/no, consent state, recent calls),
  linked from Owner settings → What leaves this PC.
- New `_tests/test_outbound.py`: static scan fails if any app module other than `outbound.py` opens a connection
  (allow-list with reasons: Tally connector modules, `connector_panel.py`, `mis.py` / `web_core.py` localhost/Tally
  checks, `web_app.py` listening socket); refusals; metadata-only log (token, chat id, amount, party, URL absent);
  ring buffer 500; failures logged; page renders.

**Tests:** full command 25/25 files exit 0; snapshots 87 passed.

## 2026-12-07 UTC – P2-2 First-run setup with consent tick boxes (scheduled run)

- New `app/consent.py`: `data/consent.json` = `{"features": {f: {"granted", "at", "text_version"}}, "confirmed"}`;
  7 features (telegram, relay, whatsapp, sheet, ai, heartbeat, updates), each with a plain-words text of what leaves
  the PC and where. `consent.allowed(f)` is checked right before sending: `telegram_bot.Api.call` (every method
  except `getMe`, which only checks a token) and `Api.download`, the bot's polling loop (waits with state "waiting for
  the owner's consent" instead of polling), `whatsapp._req`, `ops.Ops.post` (Sheet). Relay/AI/heartbeat/updates
  don't exist yet; their tasks will call `allowed()`.
- **Fresh install** (no consent file, no books): `/v2` answers a tiny page that redirects to **`/first-run`**:
  owner's name(s), Tally port (saved to `config.json` and the running sync client), one tick box per feature
  (`POST /api/owner/first-run`).
- **Existing installs**: on first start (`mis.main` → `web_owner.consent_startup`) features already on (Telegram
  token, WhatsApp enabled, Sheet enabled with an address) are written as granted with `text_version` 0 and
  `confirmed: false`; `/v2` shows a banner linking to Owner settings → **What leaves this PC** (new card with all
  boxes; "Save choices" confirms and removes the banner). Unticking stops a feature at once.
- **New switch-ons need the tick**: Telegram setup page, the Sheet card and the WhatsApp form have an "I agree: …"
  box; the POSTs take `consent: true` (`/api/telegram/token`, `/api/owner/sheet`, `/api/access/settings`).
- **Behaviour change (on purpose, this task):** saving a Telegram token / switching on the Sheet without the tick no
  longer sends anything. Tests adjusted accordingly, nothing weakened: `test_telegram` saves the token with
  `consent: true`; `test_night` switches the Sheet on with `consent: true` and gives its in-process brief bot a
  consent file. New `_tests/test_consent.py` (unit: refuse without consent for Telegram/WhatsApp/Sheet, grant then
  withdraw, existing install adopted once; app: fresh copy → `/first-run` → saved; copy with books + env token →
  bot polls, banner, withdrawing stops polling, Sheet without tick sends nothing). Checked pages in a browser.

**Tests:** full command 24/24 files exit 0; snapshots 87 passed.

## 2026-12-07 UTC – P2-1 Per-client calculation settings (scheduled run)

- New `app/calc_settings.py` (`CalcSettings`, file `data/calc_settings.json`: install-wide `defaults` + per-company
  overrides; bad values refused on save, ignored when hand-edited). `web_core.CALC` is attached to `AN.calc`;
  `Analytics.version()` appends a fingerprint of the settings (empty when there are none, so today's cache key is
  unchanged), so a change shows at once.
- Owner settings: new card **How figures are worked out** ("Settings for" all companies or one company; "as before"
  marks today's rule; `POST /api/owner/calc` `{company_id, values}`; `/api/owner/settings` has `calc` and
  `calc_companies`).
- What the code did before (now the defaults): sales from the sales ledgers = **excluding GST**; ageing is **FIFO**
  everywhere (no bill-wise data is synced); the Customers/Suppliers screens call **over 90 days** overdue (Q&A uses
  30/60/90 from the question); the FY starts in **April** (hard-coded in ~15 places); credit/debit notes are
  **netted**; no expiry data.
- **Wired:** `gst_in_sales` = including → `Analytics.pl` sales add the GST credited in vouchers that have a sales line
  (profit still worked out without GST; only P&L `sales`, not the monthly table or item views).
  `overdue_after_days` (30/60/90/180, bucket edges) → the overdue figure on the Customers/Suppliers screens; when not
  90 the summary carries `overdue_days` and the v2 labels read "Over N days" (3 labels in `mis_dashboard_v2.html`;
  the party table column still says 90 because the per-party figure is still 90+). `expiry_window_days` → books
  without the `stock` capability show "not available: these books have no batch/expiry data" (all Tally books).
- **Stored, shown "coming soon":** `ageing_method` bill_wise (needs bill allocations from Tally), 
  `financial_year_start_month` (April is hard-coded in many modules; changing it safely is its own task),
  `returns_treatment` separate (needs a split of credit/debit notes in the summaries).
- New `_tests/test_calc_settings.py` (6 tests): no settings = identical figures and cache key; GST-inclusive sales >
  exclusive with profit unchanged, per company; overdue grows as the period shortens, total unchanged; company
  override vs combined view; bad values; expiry note. Checked the page in a browser (save works, no JS errors on /v2).

**Tests:** full command 23/23 files exit 0; snapshots 87 passed.

## 2026-12-07 UTC – P2-0 Housekeeping (scheduled run)

- (a) `requirements.txt`: faster-whisper and matplotlib are now comments with the install commands (`pip install
  ".[voice]"` / `".[charts]"`); pyproject extras unchanged.
- (b) FastAPI (`web_app._read_body`): the body is read only when `Content-Length` is between 1 and the route's limit
  (`web_handler.body_limit`: voice 15 MB, access 1 MB, owner/telegram/companies-remove/stock 64 KB, others 0), and
  reading stops at `Content-Length`. No `Content-Length` (e.g. chunked) → nothing is read; the routes then see no
  body, exactly as on the built-in server. Same status/body as the built-in server.
- (c) A route that raises or sends nothing: the built-in server closes the connection without a reply; uvicorn
  cannot do that (it would send 500), so FastAPI now answers **204 No Content** (with the usual no-store/nosniff
  headers) and prints the traceback. (A non-numeric `Content-Length` is refused by uvicorn itself with 400.)
- New tests in `test_server_parity.py`: oversized `Content-Length` with a short body answered at once on both
  servers (and same body); unfinished chunked body answered at once; raising / silent route → 204. Checked they fail
  on the old `web_app.py` (6 errors, 1 failure).

**Tests (cloud, Linux, Python 3.13, pinned fastapi/uvicorn/pydantic/pytest):** full command 22/22 files exit 0;
snapshots 87 passed (baseline at start of run: the same).

## 2026-12-06 UTC – plan for Phase 2–5 written (interactive session)

- PR #1 merged to `main` (owner asked; CI green on both jobs). New work continues on `dev`; runs open a new PR.
- Owner answered the open questions; decisions are recorded at the end of WORKPLAN.md and in docs/PENDING.md.
- WORKPLAN.md now has P2-0 … P5-2. CLAUDE.md's unattended-run rules changed: keep going task after task in each
  run, push after every task, and never stop for a missing account or key (use a placeholder and add it to
  `docs/NEEDED_FROM_OWNER.md`).
- No code changed; tests not re-run (docs only).
- Next: P2-0.

## 2026-12-06 UTC – review fixes, AiFyn page titles, demo kit (interactive session)

- **Code review of PR #1** (Phase 0-1). Fixed (`f266bb6`):
  - after an update, the owner was shown by name because no settings file had `owner_names`; the owner setup page now
    has an "Owner's name(s)" field (`POST /api/owner/owner-names`) and `/api/owner/settings` returns `owner_names`;
  - `migrate()` crashed a second copy of the app started at the same moment (duplicate column); it now treats a
    migration that another copy just applied as done;
  - a migration file with a bad name is now an error instead of being skipped;
  - `Ops.save()` resets the owner-name cache.
  Left as is (minor, noted): FastAPI reads a whole POST body before the routes' size caps; a route that sends no reply
  gives 500 under FastAPI where the old server closed the connection.
- **Branding:** every page `<title>` (and the v2 `document.title`) now reads "… MIS Tool by AiFyn". Snapshots unchanged.
- **Demo kit:** `tools/demo.py` / `DEMO.bat` run the tool on the synthetic books in a throw-away copy (`demo/`,
  git-ignored), "today" 20 Nov 2026, Tally never contacted, port 8790; works with plain Python (built-in server
  fallback). `docs/DEMO.md`: a 10-minute walk-through, tested questions (English and Hinglish), questions to avoid
  (known rule-engine gaps: filtered receivables, `kisko paise dene hain`, combined "sale and collection", stock), and
  talking points. `docs/demo/*.jpg`: 12 screens captured from the demo (synthetic data only).

**Tests (local, macOS, Python 3.14):** full command 22/22 files exit 0; snapshots 87 passed.

## 2026-12-06 UTC – Phase 1 finished: P1-3 closed, P1-4 … P1-7 done (interactive session, not a scheduled run)

The owner asked for the project to be finished in one go while away; the scheduled cloud runs were paused for this
session so they would not push at the same time (re-enable on the routine page if wanted; nothing is left for them up
to P1-7).

- **P1-3** closed with Q3 option (a) (see Blocked / questions). No code change.
- **P1-4** (`980a546`): `app/migrations/0001_initial.sql` = the 29 Nov schema text exactly (moved out of
  `warehouse.SCHEMA`); `warehouse.migrate()` applies `NNNN_name.sql` files in order, once each, recorded in
  `schema_version`; a failing migration rolls back. `Warehouse()` calls it on open. New `_tests/test_migrations.py`
  (numbering, fresh DB, a DB built the 29 Nov way upgrades in place with data intact and ends with the same schema as
  a fresh one, rollback). **Checked by hand:** a fixture built by the pre-change code (git worktree at commit `078bbf7`, the
  commit before P1-4) opened by the new code, migrated, and passed all 87 snapshots. Fixture digest unchanged
  (`26ff83afaa94cfc2`).
- **P1-5** (`fbe213a`): migration `0002_book_source.sql` adds `source` ('tally'), `source_ref` (Tally company name),
  `capabilities` ('accounts,documents,items'), `enabled` (1) to `companies`; new books get `source_ref` = name.
  Snapshots unchanged.
- **P1-6** (`963d2a1`): `connectors/base.py` (contract: discover, full, incremental, reconcile, status,
  capabilities, with the rules written in its docstring); `connectors/tally/__init__.py` `TallyConnector` wraps the
  sync engine; `tally_sync.py` moved with `git mv` to `connectors/tally/sync.py` and the old name is an alias of the
  same module object (every `import tally_sync` keeps working, monkey-patching too). `_tests/connector_contract.py`
  (reusable suite: identity, discover, full stamps source/capabilities, repeat is a no-op, new voucher arrives with
  incremental, deleted voucher goes with reconcile, summaries == entries, no write request to the source) runs in
  `_tests/test_connectors.py` against Tally (mock Tally, synthetic Alpha Plywood) and a fake dict-backed source that
  writes the warehouse tables directly. Checked that the suite fails for a broken fake (reconcile does nothing) and
  for an unknown capability. The app itself still drives `SyncEngine` directly (unchanged); switching the app to call
  connectors is a later task.
- **P1-7** (`5cdfef5`): `ops.Ops.is_owner_person` reads `owner_names` from `data/owner_settings.json` (default `[]`,
  re-read when the file changes); `OWNER_NAMES` removed; "Master Code" rule unchanged. Example settings file shows the
  key. `test_night` writes the setting for its app copy and its unit `Ops`; new `_tests/test_owner_settings.py`.
  **Behaviour note:** on a PC whose settings file has no `owner_names`, a person named like the owner is now shown by
  name until the owner adds their name there (or uses the "Master Code" note).
- `pyproject.toml`: ships `app.connectors`, `app.connectors.tally` and `migrations/*.sql`; `test_package` now checks
  `app` is the first package.

**Tests (local, macOS, Python 3.14, venv with the pinned packages):** full command **22/22 files exit 0** (19 +
`test_migrations`, `test_connectors`, `test_owner_settings`); snapshots **87 passed**. Fixture digest unchanged.
Local pitfall seen once: a stray empty `app/data/mis_warehouse.db` makes `books.py` treat it as real books and many
tests fail; delete it if that happens.

**Phase 1 summary:** the app is a package with FastAPI serving the exact same routes, a migration-managed warehouse
whose books know their source and capabilities, a connector contract proven on two different sources, and no client
name left in code. Behaviour is unchanged (87 snapshots, server parity test). Next phases (installer and updates,
relay and transcription, AI fallback) need the owner's decisions and accounts; see docs/ARCHITECTURE.md.

## 2026-12-06 (3rd run) UTC – P1-3 FastAPI server (still partial; no change, waiting on owner for Q3)

**Owner answer?** None. WORKPLAN.md is unchanged since 5 Dec (`7af53fd`); PR #1 has no reviews, no review comments
and no issue comment newer than 4 Dec 07:38 UTC. So nothing was changed and P1-4 was not started (P1-3 is still the
first task that isn't done).

**What changed:** PROGRESS.md only (this entry and the Status row).

**Tests:** not re-run locally (no code change since `fc7c8dd`; last local result 19/19 files exit 0, snapshots 87
passed on FastAPI and on the old server). **CI on `b4c1089`** (runs 47619904834 push, 47619908386 PR): **success**,
Ubuntu and Windows, Python 3.12, so the FastAPI server also passes on Windows.

**Next:** the owner answers Q3 (recommended: (a) keep the old server as an automatic fallback until the Phase 2
installer bundles FastAPI) in WORKPLAN P1-3 or on PR #1. The next run then finishes P1-3 and goes on to P1-4.

## 2026-12-06 (later run) UTC – P1-3 FastAPI server (partial; blocked on Q3)

**What changed** (commit `fc7c8dd`):
- `web_handler.py`: the route code is now a server-independent `Routes` class (one object per request: raw path,
  headers, a body reader; the reply is kept as status/body/content type). The route bodies are unchanged except
  `self.rfile.read(n)` → `self._read(n)`. `Handler` (old server) is a thin adapter that sends `Routes`' reply with
  the same 4 headers as before (`response_headers`).
- New `web_app.py`: FastAPI app with docs / redoc / openapi turned off. One catch-all GET/POST route passes the raw
  request target, headers and body to `Routes` in a worker thread (the routes are blocking, as in the threaded old
  server). Other methods (PUT, DELETE, OPTIONS, …) get 501 as before, so no CORS pre-flight succeeds.
  `FastServer` binds 127.0.0.1 itself (exclusive bind on Windows, as `MisServer`) and runs uvicorn on that socket
  (log level warning, no access log, no `Server` header), with the same calls as http.server.
- `mis.py`: FastAPI by default; `--legacy-server`, or fastapi/uvicorn not importable, uses the old server
  (prints "FastAPI / uvicorn not installed - using the built-in server"). Port fallback and the "already running"
  check work as before.
- Snapshot test now starts `web_app.FastServer` (`MIS_SNAPSHOT_SERVER=legacy` runs it against the old server).
  No snapshot changed.
- New `_tests/test_server_parity.py`: both servers in one process on the synthetic books; ~40 GETs (every page,
  v1/v2 API reads, ask, unknown paths), foreign `Host` header, 12 POSTs (admin POSTs with and without `X-MIS`,
  bad bodies, unknown actions): status, Content-Type/Length, Cache-Control, nosniff and body must be identical
  (only the `"ms"` timing of /api/ask is masked). Checked that it fails (59 failures) when FastAPI drops the headers.
- Pins: fastapi 0.163.2, uvicorn 0.54.0, pydantic 2.14.3 (all released 2+ weeks ago) in `requirements-dev.txt`
  (so CI installs them), `requirements.txt`, and pyproject extras `server` / `dev`. `dependencies = []` kept
  (test_package checks it; the app still runs stdlib-only through the fallback). README_FOR_DEVELOPER: one line.

**Tests (local, Linux, Python 3.13):** full command **19/19 files exit 0** (18 + `test_server_parity.py`;
`test_night`, `test_telegram`, `test_stock_sync` start `mis.py` as a process, so they ran on FastAPI);
snapshots **87 passed on FastAPI** and **87 passed on the old server**.
**Manual smoke** (copy of app/ on the synthetic books), for FastAPI, `--legacy-server` and FastAPI-missing:
`/`, `/v2`, `/companies`, `/access`, `/owner-setup`, `/telegram-setup`, `/api/meta`, `/api/v2/overview`,
`/api/telegram/status`, `/api/sync/status` all 200; unknown path 404; admin POST without `X-MIS` 403; foreign
`Host` 403; warm-up ran; Ctrl+C stops cleanly. Port taken → next port; second start → "already running".

**Known differences (not in bodies or the MIS's headers):** FastAPI speaks HTTP/1.1 with keep-alive (old: 1.0,
one request per connection) and sends no `Server` header (old: `BaseHTTP/0.6 Python/…`); the 501 body for unknown
methods is plain text (old: an HTML error page); a request that crashes outside the routes' own try (e.g. a
non-number Content-Length) now gets 500 instead of a dropped connection. fastapi 0.163 pulls in
`opentelemetry-api` (API only, does nothing without an SDK; no network).

**Not done:** removing the old server (Q3). Not run on Windows locally; CI will show it.

**Next:** owner answers Q3; then finish P1-3 (remove or keep the fallback as decided), then P1-4 Migrations.

## 2026-12-06 UTC – P1-2 Split `mis.py` (done)

**What changed** (commit `4939a32`): pure moves, no logic edits.
- `app/mis.py` is now start-up only: `warm_up_loop`, `MisServer`, `who_is_on`, `stop_old_versions`, `main`
  (1577 → **214 lines**). It still exposes `MisServer` and `Handler` (the snapshot test uses them).
- New flat modules in `app/` (flat, like the other modules, so the plain-name imports and `pyproject.toml` need no change):
  `web_core` (config, warehouse, analytics/mgmt/ratios/ux/parties objects, sync engine, `today`, request helpers,
  `APP_ID`), `web_dashboard` (overview, ageing, meta, drill, list, attention), `web_mgmt` (management dashboard,
  statements, ratios incl. v2, forecast, closing stock store), `web_voice`, `web_people` (access codes, WhatsApp
  bot/channel/tunnel, activity-log answer text), `web_telegram` (Telegram bot, token store, `OWNER` object, admin
  helpers), `web_owner` (owner settings, licence banner), `web_sync` (Companies page: Tally companies, remove company),
  `web_handler` (the `Handler` class with every route).
- Done by a script that copied line ranges of the old file; a second script checked that **all 94 top-level
  statements are AST-identical** to the original and each lives in exactly one module (only `HERE` is defined in both
  `mis.py` and `web_core.py`, same folder so same value). Objects are still created in the same order at start-up.
  No module imports `mis` (so running `mis.py` as a script cannot build the objects twice).
- `_tests/stress_endpoints.py` (manual timing script, not in the test command) now swaps the warehouse in
  `web_core` / `web_dashboard` instead of `mis`.

**Tests (local, Linux, Python 3.13):** baseline before the change 18/18 files exit 0, snapshots 87 passed. After:
full command **18/18 files exit 0**; snapshots **87 passed, twice**. Manual smoke on the synthetic books:
`/`, `/v2`, `/companies`, `/access`, `/owner-setup`, `/telegram-setup`, `/api/meta`, `/api/v2/overview`,
`/api/telegram/status`, `/api/sync/status` all 200; unknown path 404; admin POST without `X-MIS` 403; foreign
`Host` header 403; warm-up ran ("dashboard ready").

**Uncertain:** module names (`web_*`) are my choice; P1-3 (FastAPI) will likely reshape `web_handler` anyway.
Not run on Windows locally; CI will show it.

**Next:** P1-3 FastAPI server.

## 2026-12-05 (evening run) UTC – P1-1 Package and config (done)

**What changed** (commit `59cec04`):
- `pyproject.toml`: name `aifyn-mis`, version 0.1.0, Python >= 3.10, `dependencies = []` (core app is standard
  library only). Optional extras `voice` / `charts` copy `requirements.txt`; `dev` copies the exact pin in
  `requirements-dev.txt` (`pytest==8.3.4`). setuptools package `app` with its html/json/csv/gs/txt/md/bat files.
  No `[tool.pytest]` section on purpose (it would move pytest's rootdir for `python -m pytest` run from `app/`).
- `app/__init__.py`: puts `app/` on `sys.path` (same as `mis.py` already does) so the modules' plain-name imports
  (`import warehouse`) work under `import app.mis`. Nothing else runs; importing starts no threads.
- New test `app/_tests/test_package.py` (unittest): pyproject metadata, and `import app, app.qa3, app.warehouse,
  app.mis` in a throw-away copy of `app/` (importing `mis` opens the files in `data/`).
- Entry points unchanged: `OPEN MIS.bat`, `OPEN MIS NEW.bat`, `app/*.bat` and `py mis.py` all still `cd` into `app/`
  and run `mis.py` as a script. No app code was edited.

**Tests (local, Linux, Python 3.13):** full command **18/18 files exit 0** (17 before + `test_package.py`);
snapshots **87 passed**. Manual: `python3 mis.py --no-browser --no-sync` serves `/` (200) and `/v2` (200).
The full test command in WORKPLAN.md is a glob, so it picks up the new file without a change.

**Uncertain:** "pinned requirements": `requirements-dev.txt` was already exact. `requirements.txt` has only the
optional extras faster-whisper / matplotlib (not in WORKPLAN's allowed list, and `install_voice.py` installs them
unpinned with `--upgrade`), so I left them as minimum versions rather than guess pins that might not have wheels for
the owner's Python 3.14. FastAPI / uvicorn / pydantic get exact pins in P1-3, when they are first used.

**Next:** P1-2 Split `mis.py`.

## 2026-12-05 (owner answer) UTC – P0-6 CI (done)

**Owner answer:** in the session the owner said "go with your recommendations on both". Recorded in WORKPLAN P0-6.

**What changed:**
- Q2: `warehouse.py` new `Warehouse.bump_data_version()`. It uses the time as before, and when the time repeats
  (Windows clock ~15 ms steps) it adds `#1`, `#2`, …, so the cache version changes on every write. It replaces the
  5 `kv_set("data_version", repr(time.time()))` calls in `warehouse.py` and 1 in `mis.py`. The version is only
  a cache key (`analytics.Analytics.version`), so no figure changes. New test
  `test_ratios.TestDataVersion` fakes a frozen clock and checks 3 writes give 3 versions.
- Q1: snapshots re-recorded with Python 3.12 (`MIS_SNAPSHOT_UPDATE=1`). Checked value by value: exactly the
  14 values in 3 files listed in Q1 (`all__overview` taxes `neg_total`; `c2__forecast`, `c2__ux_parties`
  weeks / `next4` / `later_3m` 1–2 paisa). `c1__mgmt_ratios` and `c1-2__mgmt_ratios` are rewritten too, but only
  `-0.0` → `0.0` in one comparison value (equal numbers; the test passed either way).
- Local runs on Python 3.11 will now show the 3 files as different (expected, option a).

**Tests (local, Linux, Python 3.13):** full command **17/17 files exit 0**; snapshots **87 passed**.

**CI on `8bfdad4`:** run 47516504241 (push) and 47516509041 (PR): **all 4 jobs green**, Ubuntu and Windows,
Python 3.12 (Windows ~16–22 min, Ubuntu ~7 min). Done-check "workflow green on `dev`" met.

**Next:** P1-1 Package and config.

## 2026-12-05 (3rd run) UTC – P0-6 CI (still partial; no change, waiting on owner for Q1 and Q2)

**Owner answer?** None. WORKPLAN.md is unchanged since 2 Dec (`e3996f6`); PR #1 has no reviews, no review comments, and no
issue comment newer than 4 Dec 07:38 UTC. Nothing else was changed, and P1-1 was not started.

**What changed:** PROGRESS.md only (this entry and the Status row).

**Tests:** not re-run (no code change since `4bc8687`; last local result 17/17 files exit 0 and 87 snapshots passed on Python 3.11).

**Next:** the owner answers Q1 and Q2 in WORKPLAN P0-6. The next run then applies the answer, finishes P0-6 and goes on to P1-1.

## 2026-12-05 (later run) UTC – P0-6 CI (still partial; no change, waiting on owner for Q1 and Q2)

**Owner answer?** None. WORKPLAN.md is unchanged since 2 Dec (`e3996f6`), and PR #1 has no reviews and no comments newer than 4 Dec 07:38 UTC.
Nothing else was changed, and P1-1 was not started.

**What changed:** PROGRESS.md only (this entry and the Status row).

**Tests:** not re-run (no code change since `4bc8687`; last local result 17/17 files exit 0 and 87 snapshots passed on Python 3.11).

**Next:** the owner answers Q1 and Q2 in WORKPLAN P0-6. The next run then applies the answer, finishes P0-6 and goes on to P1-1.

## 2026-12-05 UTC – P0-6 CI (still partial; no change, waiting on owner for Q1 and Q2)

**Owner answer?** None. WORKPLAN.md is unchanged since 2 Dec. PR #1's newest comment is from 4 Dec 07:38 UTC and there are
no reviews. So nothing was changed, and P1-1 was not started (P0-6 is still the first task that isn't done).

**What changed:** PROGRESS.md only (this entry and the Status row).

**Tests:** not re-run (no code changed since `4bc8687`; last local result 17/17 files exit 0 and 87 snapshots passed on
Python 3.11). Latest CI on `069d816` (runs 47378121662 / 47378114138): failure, the same Q1 snapshot cases on both OSes
and the Q2 `test_ratios` cache flake on Windows.

**Next:** the owner answers Q1 and Q2 in WORKPLAN P0-6 (see "Blocked / questions"). The next run then applies the answer,
finishes P0-6 and moves on to P1-1.

## 2026-12-04 ~18:00 UTC – P0-6 CI (still partial; no change, waiting on owner for Q1 and Q2)

**Owner answer?** None. WORKPLAN.md is unchanged since 2 Dec (P0-6 text the same), and PR #1 has no new comment
or review since 07:38 UTC. So per the rules nothing was changed: no snapshot re-record, no app change, P1-1 not started.

**What changed:** PROGRESS.md only (this entry). No code or test changes.

**Tests:** not re-run locally (no code changed since the last entry: 17/17 files exit 0 and 87 snapshots passed on
Python 3.11). CI on `4bc8687` (runs 47330533927 and 47330542680, push + PR):
- Ubuntu: 16/17 in both runs; only the 3 Python 3.12 snapshot cases (Q1).
- Windows: 15/17 in both runs; `test_ratios.test_fetch_stub_with_fake_tally` (43000.0 != 1.0) failed in **both**
  runs, plus the 3 snapshot cases. So the Q2 `data_version` clock collision now shows on every Windows run lately,
  not just once in a while; `test_night` passed in both.

**Next:** unchanged. The owner decides Q1 (recommended: re-record the snapshots on Python 3.12) and Q2 (a WORKPLAN task
to make `data_version` change on every write, e.g. a counter added to it, or make Windows CI advisory). Say it
in WORKPLAN P0-6 and the next run will do it and then finish P0-6.

## 2026-12-04 ~12:00 UTC – P0-6 CI (still partial; blocked on Q1 and the test_ratios half of Q2)

**Owner answer?** None yet. WORKPLAN P0-6 is unchanged, and PR #1 has no reply to Q1 or Q2, so the snapshots and
app code are left alone. P1-1 not started, because P0-6 is the first task that isn't done.

**What changed (test only):** `app/_tests/test_night.py` item8 now sleeps 50 ms after `/brief off` before it takes
`t1`. On Windows the clock moves in ~15 ms steps, so the bot's own reply ("Daily brief is off…") could carry the same
timestamp as `t1` and be counted as a brief. The assertion is unchanged.

**Tests:**
- Local (Linux, Python 3.11): full command **17/17 files exit 0**; snapshots **87 passed** (same as baseline).
  (`pytest` had to be installed from `requirements-dev.txt` first; without it the plain-script run of
  `test_snapshots.py` exits 1.)
- CI run 47327988771 (`ac16649`): **Ubuntu 16/17** (only the 3 Python 3.12 snapshot cases, Q1). **Windows 15/17**:
  `test_night` now passes (0, 105 s); `test_ratios.test_fetch_stub_with_fake_tally` failed again (43000 != 1,
  data_version clock collision, Q2), plus the same 3 snapshot cases. Before this run Windows was 14/17.

**Next:** waiting on the owner for Q1 (how to handle snapshot float drift) and Q2 (a WORKPLAN task to fix
`data_version`, or make Windows advisory). Then finish P0-6 and go on to P1-1.

## 2026-12-04 UTC – P0-6 CI (partial; blocked on Q1, Q2)

**What changed:**
- New `.github/workflows/tests.yml`: on push to `dev`, on PRs, and by hand (workflow_dispatch). Matrix Ubuntu + Windows,
  Python 3.12. Installs `requirements-dev.txt` and builds the synthetic books (`tools/make_fixture_db.py`). Runs the full
  test command, which reports every file's exit code, prints the end of each failing file's output and fails the job
  if any file fails. Then runs `pytest _tests/test_snapshots.py -q`. Logs are uploaded on failure.
  `PYTHONIOENCODING=utf-8` (logs are redirected to files, and Windows would otherwise use cp1252 and fail on "₹").
  `core.autocrlf false` so Windows checks out the same bytes. No secrets used. `.gitignore`: `_ci_logs/`.
- `app/_tests/test_night.py`: two `open()` calls on the Sheet mock's state file now pass `encoding="utf-8"`
  (failed on Windows: cp1252 default). Test-only fix; no assertion changed.

**Tests:**
- Local (Linux, Python 3.11): full command **17/17 files exit 0**; snapshots **87 passed** (same as baseline).
- CI run 47288015917 (last): **Ubuntu 16/17** (only `test_snapshots` fails: 3 of 87, see Q1). **Windows 14/17**
  (`test_snapshots` 3 of 87 as on Ubuntu; `test_ratios` 1 failure and `test_night` 225/226, both intermittent, see Q2).
  Run 47285549365 before it: Windows `test_ratios` passed; `test_night` failed on the encoding bug (fixed since).
- Done-check "workflow green on dev" **not met**, so the task is not done.

**Next:** after the owner answers Q1 (and Q2), finish P0-6: apply the chosen snapshot option and re-check CI.
Then P1-1.

**Uncertain / notes:**
- `test_telegram` takes ~330 s on Linux and Windows (it sits waiting most of the time), and `test_night` ~85 s.
  On Windows, several HTTP tests take 40–150 s. The job timeout is 40 min, and a whole run takes ~15 min.
- The full test command runs `test_snapshots.py` as a plain script as well as through pytest (as before), so a
  snapshot failure shows twice.

## 2026-12-04 UTC – P0-5 Snapshot tests (done)

**What changed (tests only; no app code touched):**
- New `app/_tests/test_snapshots.py` (pytest; also runs as a plain script like the other test files). It builds the
  synthetic books fresh (`tools/make_fixture_db.py`, ~2 s) into a throw-away copy of `app/`, config: `today_override`
  2026-11-20, `ollama` off, `voice` off, no auto-sync, Tally port = an unused port. Imports that copy's `mis.py`
  in-process and serves it with `mis.MisServer` on a free port in a thread.
- Calls, for company sets all / 1 (Acme) / 2 (Alpha Plywood) / 3 (Beta Infra) / 1,2 and periods mtd, lm, qtd, fy, lfy
  (Performance/Statements/Ratios: mom, mom Oct, qtd, ytd, ytd Mar = last FY, ttm; cmp prev and ly), both `/api/*` and
  `/api/v2/*`: overview, bridge, drill (10 metrics), list (13 kinds), aging, attention, mgmt, mgmt/is, mgmt/bs,
  mgmt/ratios, mgmt/stock (default + FY 24/25/26), mgmt/forecast, sample_questions, search; `/api/ux/` brief, movers,
  alerts (± since), parties (rec/pay), parties/list (tabs, sorts, search, paging), party (3 largest per side);
  meta; ledger (largest receivable, payable, bank and expense account of each company, every period).
- Asks 168 distinct questions (asserted ≥ 150) per company set via `/api/ask` and `/api/v2/ask`: `qa3.HELP`, the
  Ideas catalogue of every set (what `test_sample_questions.py` asks), voice `index.json` texts, 54 Hinglish and 20
  English variants; plus 10 period-dependent questions × 5 dashboard periods. 3,700+ replies in all.
- Snapshots: `app/_tests/snapshots/*.json`, 87 files (one per company set × endpoint group, plus meta, ledger), one
  reply per line, sorted keys. Removed before storing/comparing: `ms`, `pid`, `folder`, `last_sync`,
  `last_full_sync`, `last_deep_sync`, `sync`, `tally_reachable`, `voice`, `db_mb`, `fetch`; date-times with a time of
  day inside text (sync / fetch times) become `<time>`. To rewrite them: `MIS_SNAPSHOT_UPDATE=1` (only when a task
  changes behaviour on purpose).
- `requirements-dev.txt`: `pytest==8.3.4`.

**Tests:** full command from WORKPLAN.md: **17 of 17 files exit 0** (16 + the new snapshot file; baseline 16/16).
`python3 -m pytest _tests/test_snapshots.py -q`: **87 passed** (~21 s), twice in a row. Done-check: changing the
"kab tak" rule in `qa3.LAST_ENTRY_RE` made 5 tests fail (the `__ask` file of every company set); reverted.

**Next:** P0-6 – CI (GitHub Actions, Python 3.12, Ubuntu + Windows).

**Uncertain / notes:**
- The snapshots are 23 MB on disk (~2.6 MB compressed; most is the ratio sheets, ~90 KB per reply). Kept full coverage
  as the task asks; if repo size matters, fewer ratio/statement combinations could be snapshotted.
- Snapshots were made with Python 3.11 on Linux. Windows / Python 3.12 in CI (P0-6) might differ in float rounding or
  ordering; if so P0-6 will record it rather than edit snapshots.
- 12 of the questions currently get the generic help reply (e.g. "Closing stock", "Working capital", some Devanagari
  voice texts, "<party name> balance" from HELP). The snapshot records today's behaviour; not changed.
- Running the test from the plain-script loop runs it a second time next to the separate pytest command (~20 s).

## 2026-12-03 UTC – P0-4 DB-backed tests on synthetic books (part 2 of 2; task done)

**What changed (test code only; no app code touched):**
- `test_sync.py`: without arguments it syncs the main synthetic company (`tools/make_fixture_db.py`, Acme) through the
  mock Tally into a temp DB: backfill → incremental → alter/delete/add → incremental → deep check → DB == book.
  It used to only print; now it exits non-zero when one of its printed checks is False. With `<folder> <db>` it
  runs as before (mock Tally now on a free port instead of 9901).
- `test_stock_sync.py`: books via `books.DB`, `today_override` on the synthetic books; real ids 11 / 10 → roles
  main (Acme) / new_fy (Alpha Plywood). On the synthetic books the fetched month-end stock is deleted **in the
  throw-away copy** first, so the test starts from books without stock values (as the real books do) and adds its own.
  (Alpha Plywood as company "11" failed "inventory days in October": its October purchases are smaller than the
  test's ₹20 L stock increase, so cost of goods sold went negative; Acme fits the test's values.)
- `test_telegram.py`: books via `books.DB`, roles ALPHA 11 → new_fy (Alpha Plywood), ZETA 9 → main (Acme),
  Infra 3 → stale (Beta Infra); `books.today()` for the ask comparison dates.
- `test_night.py`: books via `books.DB`, `books.today()`; company under test = main (Acme) with its fetched stock
  cleared in the copy (EPSILON on the PC has no closing stock entered; item 2 checks that message).

**Skips on the synthetic books / this environment (added this run):**
- `test_telegram` voice-note checks – need `faster-whisper` and `app/models` (in requirements.txt, not on WORKPLAN's
  allowed list, not installed here). Also: `voice/index.json` lists `hien_cash_alpha.ogg` and other samples removed
  from the repo (they spoke real names); those entries are skipped by name when the voice checks run.
- `test_telegram` chart checks (3) and `test_night` chart-render checks (4) – need `matplotlib` (same reason).
- `test_stock_sync` "stale company" block – needs a company whose books end on 31 Mar before this FY; the synthetic
  stale company ends 14 Aug 2026 (existing graceful skip). Playwright page checks – Python `playwright` not installed.
- `test_night` item 2 "offer the latest FY with stock" – existing graceful path: no synthetic company has stock at two
  FY ends without stock this FY.
- From part 1 (unchanged): `test_ratios.test_stock_store_priority_and_effect`, `test_ratios.test_migration_on_old_db`,
  `test_v2_consistency.Screen`.

**Tests (full command from WORKPLAN.md, no dashboard running, no real books):** **16 of 16 files exit 0**
(previous run 12 / 4; baseline table A 10 / 6). access 26/26, ask_period 6, cash_bank 8, cash_cc 6, item_sales 24,
mgmt 12, month_year 16, night 226/226, ratio_panels 3, ratios 13 (2 skipped), sample_questions 1, stock_sync 54/54,
sync OK (3,511 vouchers book = DB), telegram 123/123, ux 8, v2_consistency 4 (1 skipped).
Snapshot tests do not exist yet (P0-5).

**Done-check:** every test file runs on the fixture with no errors; skips listed above and in part 1.

**Next:** P0-5 – snapshot tests (`_tests/test_snapshots.py`).

**Uncertain / notes:**
- The skip-when-not-installed guards for faster-whisper / matplotlib also apply on the owner's PC if those packages
  are missing there (before, the checks would fail). With them installed nothing changes.
- CI (P0-6) will not have matplotlib / faster-whisper unless the owner wants them installed there; adding
  `matplotlib` to WORKPLAN's allowed packages would let the chart checks run in CI.
- `test_sync.py` with a real folder still uses the old ledger names for the added voucher; untested here (no folder).

## 2026-12-03 UTC – P0-4 DB-backed tests on synthetic books (part 1 of 2)

**Split:** part 1 (this run) = shared helper + the nine test files that read the books in-process or talk to the
dashboard. **Part 2 (next run)** = `test_night.py`, `test_stock_sync.py`, `test_telegram.py` (each copies the app and
the books itself and hard-codes real company ids such as 10 / 11; ~54 id references) and `test_sync.py` (needs a
folder argument). These four still fail at import exactly as in the baseline.

**What changed (test code only; no app code touched):**
- New `app/_tests/books.py`:
  - Test books: `MIS_TEST_DB` if set → else `app/data/mis_warehouse.db` (real books on the owner's PC) → else the
    synthetic `app/data/fixture_books.db`, built on demand with `tools/make_fixture_db.py`. Synthetic books are
    recognised by their three company names.
  - Roles instead of real ids: `books.cid("main", real=5)` (Acme Trading: full books, CC/OD, 2 banks, FD, loans),
    `"new_fy"` (Alpha Plywood, books from 1 Apr 2026), `"stale"` (Beta Infra, last entry 14 Aug 2026).
    `books.pick(real, fixture)` for facts of the real books. On real books every call returns the old value.
  - `books.url()`: `MIS_URL`, else the dashboard on 127.0.0.1:8766 if running (old behaviour), else a throw-away copy
    of the app on a free port with a copy of the test books (`today_override` 2026-11-20 on the synthetic books),
    stopped and deleted at exit. So the HTTP tests no longer need a dashboard started by hand.
- Adapted tests (intent kept):
  - `test_cash_bank`: company 5 → role main; company 2 → new_fy; "≥ 3 bank accounts" → `pick(3, 2)` (synthetic
    books have two banks).
  - `test_mgmt` balance-sheet check: the remaining difference may equal the ledger openings (as before) **or** the
    ledger openings + the books-opening stock (Tally's real opening difference; the synthetic books balance this way:
    openings sum to −opening stock, difference 0).
  - `test_ratio_panels`: "WC gap − NWC = CC/OD" is not compared when the ratio itself says "Excludes <company>"
    (same exception the file already uses for its other component checks). Found on "All companies": Alpha Plywood
    has no books for FY 24-25 / 25-26, the ratio excludes it but the raw figures include its opening balances.
  - `test_ratios`: hand check uses main + stale on the synthetic books (was "Delta" + "Beverages"); MPBF/Nayak
    loop skips a company whose books start after FY 25-26 (Nayak is blank with a reason there); HTTP test uses
    `books.url()` and role main instead of company 5.
  - `test_sample_questions`: companies 11 / 11,9 / 3 → main / main,new_fy / stale; "today" = `books.today()`
    (2026-11-20 on the synthetic books, wall clock on real books).
  - `test_cash_cc`, `test_ux`, `test_v2_consistency`, `test_month_year`: only the books / URL lookup.
- Skips on the synthetic books (listed as the task asks):
  - `test_ratios.test_stock_store_priority_and_effect` – needs a company with a Stock-in-Hand **ledger** (opening
    stock from the ledger, e.g. the real "Delta"); the synthetic companies keep stock with inventory only.
  - `test_ratios.test_migration_on_old_db` – needs `_backup/.../mis_warehouse_small_orig.db` (unchanged skip).
  - `test_v2_consistency.Screen` – needs the Python `playwright` package (not on WORKPLAN's allowed list).

**Tests (full command from WORKPLAN.md, no dashboard running, no real books):** **12 files exit 0, 4 non-zero**
(previous run: 11 / 5). Now passing on the synthetic books: access 26/26, ask_period 6, cash_bank 8, cash_cc 6,
item_sales 24, mgmt 12, month_year 16, ratio_panels 3 (352 ratio panels audited), ratios 13 (2 skipped),
sample_questions 1 (624 asks, all answered), ux 8, v2_consistency 4 (1 skipped). Non-zero, unchanged from
baseline: night, stock_sync, telegram (need books: part 2), sync (needs arguments: part 2). Whole run ~11 s.

**Next:** P0-4 part 2 – `test_night`, `test_stock_sync`, `test_telegram` onto `books.DB` / roles / `books.config_extra()`
(on a first trial run against the fixture: night 224 pass / 5 fail – "till 3 Dec" shows the copy runs without
today_override, plus chart-render checks; stock_sync and telegram stop on hard-coded ids 10/11), and make
`test_sync.py` run on mock data without arguments (or skip with a reason when no folder is given).

**Uncertain / notes:**
- The fixture has no company with a Stock-in-Hand ledger, so the ledger-sourced opening-stock path is only tested on
  real books. Adding such a company to `tools/make_fixture_db.py` would cover it (changes the fixture digest);
  left for the owner to decide, not blocking.
- `test_mgmt`'s widened balance-sheet check (accepts openings + opening stock) cannot be confirmed on real books here;
  the old condition is still accepted, so real-book results cannot get worse.

## 2026-12-03 UTC – P0-3 Synthetic books (done)

**What changed:**
- New `tools/make_fixture_db.py [out.db]` (default `app/data/fixture_books.db`, git-ignored). Generates three
  companies with a fixed seed and runs them through the **real** `tally_sync.SyncEngine` against the mock Tally:
  `backfill` → edits in "Tally" (2 vouchers altered, 3 deleted, 1 added; Acme only) → `incremental` → `deep_check`
  (re-pulls Sep 2026) → `fetch_closing_stock` for every month-end up to today. Prints row counts / sums per table and
  a digest. Build takes ~2 s.
  - **Acme Trading Private Limited**: books from 1 Apr 2024, entries to 20 Nov 2026 (32 months, ~3,500 vouchers).
  - **Alpha Plywood**: books start this FY (1 Apr 2026), last entry 19 Nov 2026.
  - **Beta Infra**: stale, last entry 14 Aug 2026 (brief shows "stale_days" 98).
  - Each has: 12 customers (one sub-group "Sundry Debtors - Retail") with pay lags from 8 days to never → bills in
    every bucket 0-30 … 180+; 6 suppliers; a customer advance (Nu Projects) and a supplier advance (Omicron
    Machinery); cash; two banks; a CC account (Bank OD A/c); an FD with quarterly interest; a mutual fund
    (investments); term loan with EMIs; unsecured loan from "Owner Person"; CGST/SGST/IGST in/out with monthly set-off
    and payment; direct and indirect expenses (one deliberate Oct 2026 repairs spike); depreciation each 31 Mar;
    sales / GST sales / purchases with item lines; credit and debit notes with item lines; a cancelled invoice;
    opening balances incl. opening stock (P&L opening balances the trial balance); bills master with credit periods;
    month-end closing stock values served as the Stock-in-Hand group balance.
  - "Today" is fixed at 2026-11-20 (`TODAY` in the script; use `today_override: "2026-11-20"` in config).
- `app/_tests/mock_tally.py` (test helper): `MultiBook` (several companies in one mock Tally; company list shows all,
  other requests routed by `SVCURRENTCOMPANY`) and replies to the closing-stock request (`MisStkRpt`) from
  `Book.stock`. Single-book behaviour is unchanged (`company_xml` now built from `company_elem`).

**Done-check:**
- Two runs print byte-identical counts and sums (digest `26ff83afaa94cfc2`, checked with `diff`; also identical
  for a different output path). Totals: 3 companies, 192 ledgers, 6,571 vouchers, 19,870 entries,
  6,980 item lines, 365 bills, 72 closing-stock values.
- Started a copy of the app (`--no-browser --no-sync`, `db_path` = fixture, `today_override` 2026-11-20) and called
  every endpoint the `/v2` page uses (overview, brief, alerts, movers, parties rec/pay + lists + advances tabs,
  party panel, ledger, mgmt, IS, BS, stock, ratios, forecast, aging, attention, list for each position, bridge,
  drill, sample questions, ask) for `c=all,1,2,3`: all return data; every `positions` entry (cash_bank, od,
  receivables, customer/supplier advances, payables, loans, taxes, fixed assets, investments, capital, FDs) is
  non-empty. Remaining empty lists are genuine (e.g. no depreciation yet in the current FY, no income-tax ledger,
  no negative forecast weeks).
- For information: `test_sample_questions.py` pointed at that server (ids 1 / all / 1,2 / 3 / 2, today 2026-11-20)
  → **780/780 asks answered**. (Not committed; adapting tests is P0-4.)

**Tests (full command from WORKPLAN.md):** 11 files exit 0, 5 non-zero — identical to the P0-2 result per file
(night, stock_sync, telegram need real books; sample_questions, ux need the running dashboard; sync needs CLI args).

**Next:** P0-4 – make `MIS_TEST_DB` default to the fixture and adapt tests that hard-code real company ids
(e.g. `test_sample_questions` uses ids 11 / 9; on the fixture: 1 = Acme, 2 = Alpha Plywood (new FY), 3 = Beta Infra
(stale)).

**Uncertain / notes:**
- WORKPLAN says "about 24 months"; Acme and Beta Infra start 1 Apr 2024 (32 months) so that last FY and this FY are
  both complete comparisons. Easy to shorten (`COMPANIES` in the script) if the owner prefers.
- The fixture's `last_sync` timestamps are real wall-clock times (set by the sync engine), so they differ per build;
  they are not part of the printed sums. Snapshot tests (P0-5) must drop them as volatile fields.
- `test_sync.py` still needs a folder of captured responses; the fixture does not change that.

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
