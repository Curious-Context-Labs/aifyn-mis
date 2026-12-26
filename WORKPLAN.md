# Work plan – unattended runs (Phase 2 onwards)

Phase 0 (baseline) and Phase 1 (restructure) are **done** and merged to `main` (PR #1, 6 Dec 2026). Their task
text is in git history (`git show 86ee621:WORKPLAN.md`).

Do tasks **in order**, as many per run as you can (see `CLAUDE.md` → Unattended runs). Each task has a done-check;
a task is done only when its check passes and PROGRESS.md says so. Owner decisions behind this plan are at the end.

**Never blocked by a missing account, token, key or certificate.** Write the code against an environment variable
or settings key, use a fake in tests, add a row to `docs/NEEDED_FROM_OWNER.md`, and move on. Real end-to-end tests
happen later, once the owner has the accounts. Never create accounts, deploy, or call a real external service.

**Allowed Python packages** (pin exact versions): fastapi, uvicorn, pydantic, httpx, pytest, cryptography (Ed25519
signatures), anthropic (cloud only). The PC app may also use the optional faster-whisper and matplotlib already listed.
No other packages without writing a question in PROGRESS.md.

**Full test command** (update it here when a task adds tests):
```
cd app && for t in _tests/test_*.py; do python3 -W ignore "$t" > /tmp/t.log 2>&1; echo "$t $?"; done
cd app && python3 -m pytest _tests/test_snapshots.py -q
cd cloud && python3 -m pytest -q          # from P2-4 on
```
Snapshots must stay green after every commit unless a task says a screen or answer changes on purpose.

**Defaults keep today's behaviour.** Every new setting defaults to what the app does now; every new feature that
sends anything off the PC is off until the owner ticks consent (P2-2).

---

## Phase 2 – platform: settings, consent, cloud, licence, heartbeat, updates, installer

**P2-0 Housekeeping.**
(a) `requirements.txt`: move `faster-whisper` and `matplotlib` out of the default list (keep them as the `voice` /
`charts` extras in `pyproject.toml`; comment how to install).
(b) Under FastAPI, reject a POST whose `Content-Length` is over the route's limit (64 KB / 1 MB) **before** reading
the body, and also stop reading once the limit is passed when there is no `Content-Length`. Same status/body as
the built-in server.
(c) Under FastAPI a route that sends no reply must not give a 500. Match the built-in server, or return 204 if
that can't be matched, and record which in PROGRESS.md.
*Done when:* green; new tests for (b) and (c) in `test_server_parity.py` (or a new file).

**P2-1 Per-client calculation settings.** Owner decision: build it. Add `app/calc_settings.py` and
`data/calc_settings.json`, with install-wide defaults that each company can override. Show them under a new
"How figures are worked out" section on Owner settings, saved through the existing owner POST pattern. Settings:
- `gst_in_sales`: sales shown excluding GST (today) or including GST.
- `overdue_after_days`: when a bill counts as overdue (today's rule, whatever the code does now, is the default).
- `ageing_method`: `bill_wise` (today, if that is what the code does) or `fifo` (payments knock off oldest bills first).
- `financial_year_start_month`: default 4 (April).
- `returns_treatment`: credit/debit notes netted off sales/purchases (today) or shown on their own line.
- `expiry_window_days`: default 90. Books without the `stock` capability show "not available: these books have no
  batch/expiry data". Tally books today don't have it.
First read the code to find how each figure is worked out now. Make that the default so snapshots don't change.
Changing a setting must change `data_version` (cache key). If a setting has no clean place to hook in yet, store
it, show it as "coming soon" on the page, and list it in PROGRESS.md. Don't force a risky change.
*Done when:* green with defaults; a new `test_calc_settings.py` flips each wired setting on the synthetic books and
checks the figure moves the right way (e.g. GST-inclusive sales ≥ exclusive; FIFO ageing total = bill-wise total).

**P2-2 First-run setup with consent tick boxes.** Owner decision: a tick box on first setup. On first start (no
`data/consent.json` and no books), `/v2` sends the owner to a short setup page: owner's name(s) (reuse P1-7),
Tally port, and one tick box per feature that sends anything off the PC. Each box says in plain words what leaves
the PC and where it goes. The features are: Telegram (own bot), AiFyn bot relay (Telegram/WhatsApp through AiFyn),
WhatsApp (own number), Google Sheet backup, AI help for unusual questions, health check-in (heartbeat), automatic
updates. Store `{feature: {"granted": bool, "at": iso, "text_version": n}}` in `data/consent.json`. Add
`consent.allowed(feature)` and make every one of those features check it before sending.
**Existing installs:** features already switched on before this update keep working. The owner sees a banner on
`/v2` asking them to confirm the tick boxes once. New switch-ons need the tick. Withdrawing consent stops the
feature at once. Owner settings shows the boxes again so they can be changed later.
*Done when:* green; tests: fresh install → setup page; feature refuses to send without consent; pre-existing
enabled Telegram keeps working and shows the banner; withdrawing stops it.

**P2-3 Outbound registry and transparency page.** `app/outbound.py`: the one place that makes HTTP calls to
outside the PC. It lists every allowed destination (name, host, what is sent, which consent it needs) and logs
metadata only (time, destination name, bytes out/in, ok/fail; never bodies or URLs with tokens) to a ring buffer of
the last 500 calls. Route telegram_bot, whatsapp, sheet backup and every later cloud call through it. Add the
`/transparency` page (linked from Owner settings): the destination list, consent state per feature and the
recent-calls log.
*Done when:* green; a test fails if any module other than `outbound.py` (and the Tally connector, which talks
to localhost) uses urllib/httpx/http.client/socket to connect out; `/transparency` renders.

**P2-4 AiFyn cloud skeleton (Vercel).** Owner decision: Vercel to begin with (Netlify Functions don't run Python).
New top-level `cloud/` folder: a FastAPI app as a Vercel Python function (`cloud/api/index.py`), with `vercel.json`
(region `bom1` = Mumbai) and its own `requirements.txt`. Pieces:
- A storage interface `cloud/store.py` with two backends: Upstash Redis REST via httpx (env `KV_REST_API_URL`,
  `KV_REST_API_TOKEN`, the names Vercel's Upstash integration sets) and an in-memory fake for tests.
- Admin auth with a bearer token (env `AIFYN_ADMIN_TOKEN`).
- Install auth: per-install id + secret, issued in P2-5, sent as a bearer token; the cloud keeps only a hash.
- `GET /api/health`, plus a scrubbing logger that never logs bodies, phone numbers or tokens.
Also: tests with FastAPI's TestClient (httpx); a CI job that runs `cloud` tests; and `docs/CLOUD_SETUP.md` with
the steps to create the Vercel project (root directory `cloud/`), add Upstash, and set each env var. Never deploy.
*Done when:* `cd cloud && pytest` green locally and in CI; nothing under `cloud/` imports from `app/`.

**P2-5 Licence.** Keep the existing local licence switch in `ops.py` (on / off / until; owner's Telegram
`/licence` command) exactly as it is. Add an AiFyn-issued licence on top:
- **Cloud.** The admin creates a licence (client label, seats/companies, expiry). This returns a licence key.
- **Activation.** `POST /api/licence/activate` swaps the key + a machine fingerprint (hash of hostname + OS
  install id; no names) for an install id, an install secret and a **signed licence file**. Signing is Ed25519; the
  private key is env `AIFYN_LICENCE_SIGNING_KEY` and the public key is embedded in the app.
- **App.** Verifies the file offline. It works for 30 days without reaching the cloud, then shows a warning (never
  deletes data, never stops reading the books). The effective state is the stricter of the local switch and the
  issued licence.
- **Owner settings.** Shows the licence state and an "Activate" box.
- **Tools.** `tools/keys.py` generates a key pair for the owner (output to stdout only; never committed).
*Done when:* green; tests with a key pair made inside the test: activate, verify, tampered file rejected, expiry,
30-day offline grace, local switch still wins when stricter.

**P2-6 Heartbeat.** If consented, every 6 hours the app sends `POST /api/heartbeat`: install id, app version, OS,
uptime, books count, per-book last sync time and state, error counts by kind, and update channel. The payload
contains **no names, amounts or phone numbers**; build it from an explicit allow-list of keys and test it against
the synthetic books. The cloud keeps the latest heartbeat per install plus 30 days of history. It also has an admin
JSON endpoint and a minimal admin HTML page (`/admin`, token-protected): installs, version, last seen, sync health.
*Done when:* green; allow-list test; cloud tests for store/list/expiry.

**P2-7 Signed updates with rollback.** Owner-absent decision (reversible): two channels, `stable` and `pilot`.
Updates install at night when idle; one previous version is kept; rollback is automatic if the new version fails
its start-up self-test. The owner can pin a version or roll back from Owner settings.
- `tools/build_release.py` makes a zip of `app/` (no `data/`) plus `manifest.json` (version, sha256, min_from_version,
  channel, notes) signed with Ed25519 (env `AIFYN_UPDATE_SIGNING_KEY`; public key embedded).
- The cloud's `GET /api/update/check?version=&channel=` returns the newest manifest and a download URL. Packages
  live in Vercel Blob (env `BLOB_READ_WRITE_TOKEN`) or any HTTPS URL; admin endpoint to publish a manifest.
- The app updater downloads, checks the signature and sha256, unpacks to `versions/<v>/`, and switches at the next
  quiet window. If the self-test fails (server answers `/v2` and the warehouse opens and migrates), it switches back
  and reports in the heartbeat.
- Needs `data/` outside the version folder: add `AIFYN_DATA_DIR` (default: today's `app/data`, so nothing changes
  for current installs).
*Done when:* green; tests with a local HTTP server and a test key: good update applies; bad signature, bad sha256
and a failing self-test all leave or restore the old version; pin and rollback work.

**P2-8 Windows installer.** Inno Setup script `installer/aifyn-mis.iss`:
- **Bundle.** Python 3.12 embeddable + wheels for fastapi/uvicorn/pydantic (voice and chart extras as optional
  components).
- **Install layout.** App under `%ProgramFiles%\AiFyn\MIS\versions\<v>`, data under
  `%ProgramData%\AiFyn\MIS\data` (via `AIFYN_DATA_DIR`).
- **Start-up.** A Task Scheduler entry starts it at boot, hidden, restarting on failure (a Windows service later,
  if needed).
- **Shortcut.** "MIS Tool by AiFyn" on the desktop, opening the browser.
- **Uninstall.** Keeps data unless the user ticks "remove my data".
- **Migration.** Moves an existing `app/data` from a 29 Nov install when one is found (copy, never delete the
  original).
CI (`windows-latest`) builds the unsigned installer as an artifact. A signing step runs only when secrets
`WINDOWS_CERT_PFX_BASE64` / `WINDOWS_CERT_PASSWORD` exist (placeholder until the owner buys the certificate). CI
smoke test: silent install → `/v2` answers 200 → silent uninstall.
*Done when:* the CI artifact is built and the smoke test passes.

**P2-9 Remove the built-in server (Q3).** Owner: remove it once the new one has everything; git keeps the old code.
After P2-8 every install bundles FastAPI, so: delete the standard-library fallback and `--legacy-server`. Make sure
every route, status, header and size limit is covered by FastAPI tests first (port anything only the parity test
covered), then retire the parity test. Dev setup: `pip install -r requirements.txt` (document in
README_FOR_DEVELOPER.md; `OPEN MIS.bat` prints a clear message if FastAPI is missing).
*Done when:* green on FastAPI only; no code path imports the old handler for serving.

## Phase 3 – messaging through one AiFyn bot (Telegram first, WhatsApp ready)

Owner decision: set up Telegram first; get WhatsApp fully ready and write down what's needed to switch it on. The
existing "own bot" Telegram mode and the existing direct WhatsApp mode keep working unchanged.

**P3-1 Relay in the cloud (Telegram).**
- `POST /api/telegram/webhook` checks Telegram's `X-Telegram-Bot-Api-Secret-Token` (env `TELEGRAM_WEBHOOK_SECRET`).
- **Linking.** The PC registers a one-time link code for a person (`POST /api/relay/link-code`, install auth, 15
  min TTL). The person opens `t.me/<bot>?start=<code>` (env `TELEGRAM_BOT_USERNAME`). The cloud maps `chat_id →
  install id` and tells the PC, which binds that chat to the person's existing access entry.
- **Queue.** Incoming messages go into a per-install queue with a 24-hour TTL and are deleted once the PC acks
  them.
- **PC endpoints.** `GET /api/relay/pull` (answers at once, PC asks again after 10 s; held open 25 s on an always-on server with `AIFYN_PULL_WAIT=25`), `POST /api/relay/ack`,
  `POST /api/relay/send` (text, chart photo, document). The cloud sends with env `TELEGRAM_BOT_TOKEN`.
- **Logging.** Message bodies are never logged or kept after delivery.
- **Setup.** `tools/set_webhook.py` prints the `setWebhook` call for the owner to run.
*Done when:* cloud tests with a fake Telegram API: link, message in → pull → ack → reply out, expiry, wrong secret
rejected, unknown chat gets the "send your link" reply.

**P3-2 PC relay client.** New mode "AiFyn bot (relay)" on the Telegram setup page, next to "own bot". It reuses
`telegram_bot`'s answer and render pipeline unchanged, and needs relay consent (P2-2) and an activated licence
(P2-5). The Access page shows each person's link (and a QR code if one can be made with the standard library;
otherwise just the link). Daily brief and alerts go through the relay too. Calls go through `outbound.py`.
*Done when:* green; an end-to-end test runs the cloud app in-process with a fake Telegram plus the PC client against
the synthetic books: a question from a linked chat gets the same text the own-bot mode would give.

**P3-3 Voice notes via the relay.** The cloud fetches the voice file from Telegram and passes the bytes to the PC
in the pull response (not stored). The PC transcribes with the existing offline faster-whisper (`web_voice.py`).
*Owner-absent decision (reversible):* transcription stays **on the PC**, not on AiFyn's server: faster-whisper
can't run on Vercel functions (model size and time limits), and keeping audio on the PC fits the local-data
promise. Server transcription would need a small VM later. Record this in ARCHITECTURE.md.
*Done when:* green; a test with a short synthetic audio file (or a stubbed transcriber if faster-whisper isn't
installed in CI) goes through end to end.

**P3-4 WhatsApp ready (no account yet).**
- **Webhook.** `GET /api/whatsapp/webhook` (verify token, env `WHATSAPP_VERIFY_TOKEN`) and `POST` checking
  `X-Hub-Signature-256` with env `WHATSAPP_APP_SECRET`.
- **Same relay.** Same queue and pull/ack/send as Telegram; linking by the person sending `JOIN <code>`.
- **Sender.** Graph API sender (env `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`).
- **24-hour window.** Track the 24-hour customer-service window per user. Outside it, proactive messages (daily
  brief, alerts) use a pre-approved template (env `WHATSAPP_TEMPLATE_DAILY_BRIEF`, language `en`). Fall back to
  "brief not sent: outside 24 h and no template" in the PC's log.
- **PC.** The relay client (P3-2) treats WhatsApp as a second channel.
- **Docs.** `docs/WHATSAPP_SETUP.md` covers every step and cost: Meta Business verification, WhatsApp Business
  Account, phone number, permanent system-user token, app secret, webhook URL, template approval, per-conversation
  pricing, and the BSP alternative (Gupshup / Interakt / AiSensy: what changes in code).
*Done when:* cloud tests with a fake Graph API: verify handshake, signature check, link, in/out, template outside
24 h; the setup doc exists; `NEEDED_FROM_OWNER.md` lists each item.

## Phase 4 – AI help for questions the rules can't answer

Owner decision: masked questions **may be kept**. The most-asked ones are turned into rules, and repeats are served
from a cache so tokens aren't spent twice.

**P4-1 Masker (PC).** `app/qa_mask.py` replaces company, party, ledger, item and person names with typed
placeholders (`PARTY_1`, `LEDGER_1`, `ITEM_1`, `COMPANY_1`, `PERSON_1`) by fuzzy-matching the masters. Amounts
become `AMOUNT_1`. Relative dates and period words stay; absolute dates become `DATE_1`. When a name match is
unclear it returns "did you mean X or Y?" instead of guessing. It keeps the placeholder → value map on the PC.
*Done when:* tests: for many generated questions over the synthetic masters, no master name and no digit run that
is an amount survives; ambiguous names produce the clarification.

**P4-2 Business views.** Read-only SQL views over the warehouse (sales, purchases, receipts, payments, journal
lines, ledger balances, outstanding bills with ageing, item lines, expenses by head), each with a plain-English
description of every column and no data. Created by a migration.
*Done when:* green; tests: a few known answers (sales last month, top party owed) from the views equal the
existing engine's figures on the synthetic books.

**P4-3 Query guard (PC).** It runs AI-written SQL only through:
- a separate read-only connection (`mode=ro` URI, `PRAGMA query_only=1`);
- a `sqlite3` authorizer that allows SELECT/READ only on the P4-2 views and an allow-list of functions;
- one statement only;
- row limit 500;
- a 2-second time limit (progress handler);
- parameters bound from the mask map (the AI never sees real values).
*Done when:* a hostile-SQL test suite (writes, PRAGMA, ATTACH, base tables, multiple statements, recursive CTE
bombs, huge LIMIT) is all refused; good queries run.

**P4-4 AI query service (cloud).** `POST /api/ai/query` (install auth, rate limit per install per day). It
normalises the masked question, then:
- **Cache.** Looks it up by (normalised masked question, views version). A hit returns the stored SQL with no AI
  call.
- **AI call.** Otherwise it calls Anthropic (env `ANTHROPIC_API_KEY`; model env `AIFYN_AI_MODEL`, default
  `claude-sonnet-5-5`) with the view descriptions. The output is structured `{sql, params, explanation}`.
- **Storage.** It keeps the masked question, a count and the SQL. Never names or figures: it rejects input that
  still contains digits other than placeholders.
- **Fakes.** Tests use a fake Anthropic client.
*Done when:* cloud tests: cache hit avoids the AI call; counts go up; unmasked input refused; rate limit works.

**P4-5 Wire into Q&A.** When the rules engine can't answer (find how qa3 signals "don't know"), the AI path runs:
- It needs AI consent (P2-2), an activated licence and a reachable cloud.
- Steps: mask → cloud → guard → run locally → phrase the answer. The reply is labelled "worked out by AI" with the
  explanation.
- It works in the dashboard Ask bar and in the bots.
- When anything is missing (no consent, offline, no key in the cloud), the reply is exactly today's.
*Done when:* green; snapshots unchanged with AI off (the default); end-to-end test with the cloud app in-process and
a fake Anthropic answers one of the "avoid in demo" questions from `docs/DEMO.md`.

**P4-6 Most-asked report.** Admin page/endpoint listing the top masked questions with counts and cached SQL.
`tools/promote_questions.py` turns the top N into a checklist of new rules for qa3, with a sample-question test
stub each.
*Done when:* tests for the ranking; the tool runs against a fake store.

## Phase 5 – after the above (do if time is left)

**P5-1 App sync through connectors.** `web_core.ENGINE` / `web_sync` drive `TallyConnector` instead of
`SyncEngine` directly. *Done when:* snapshots and sync tests unchanged.

**P5-2 Office-network access.** Optional setting, off by default: serve on the LAN, with login by access code + PIN
for each person, only the companies they're given, and admin pages still localhost-only.
*Done when:* tests: off by default; on → login required; admin POSTs refused from LAN.

Not scheduled: encrypted remote dashboard (needs a design first), Marg connector (owner: leave out for now).

---

## Owner decisions (6 Dec 2026)

| Question | Decision |
|---|---|
| Order | Go in order and complete everything. |
| Q3 built-in server | Remove it once the new server has everything (P2-9, after the installer bundles FastAPI). Git keeps the old code. |
| Per-client calculation settings | Build them (P2-1). |
| Marg questions | Leave out. |
| Messaging | Telegram first (one AiFyn bot through the relay). WhatsApp fully ready, with placeholders and a setup doc. |
| Consent | Tick box on first setup (P2-2). |
| Masked questions | Keep them; promote the most-asked into rules; cache repeats to save AI tokens. |
| Hosting | Vercel to begin with (Mumbai region `bom1`). |
| Pilot terms / price | Out of scope for now; product only. |
| Missing accounts, tokens, certificates | Never block: placeholders + `docs/NEEDED_FROM_OWNER.md`; end-to-end tests later. |
