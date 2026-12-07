# Architecture (agreed 2 Dec 2026)

Visual version: https://claude.ai/artifact/3fdcWi5nQbQqPxyuor7hNs (private to the team).

## Principle

All client data lives and is processed on the client's PC. AiFyn's cloud ships updates, manages licences,
turns masked questions into SQL, and passes chat messages through; it stores no business data.

## Client PC: the AiFyn MIS agent (one program, a Windows service)

Modules (a modular monolith, not separate services):

| Module | Owns |
|---|---|
| `connectors` | One contract for every data source: discover companies, full copy, copy changes, catch deletions, status, declared capabilities (accounts, documents, items, stock). Shared toolkit: retry, chunking, incremental cursors, deletion check. **Tally now**; Marg, SAP and others later as new modules that pass the same contract tests. |
| `warehouse` | Standard tables (see `v2_api.md`), numbered migrations, encryption at rest (later phase), books with source + capabilities. |
| `domain` | Figures, parties and ageing, ratios, forecast, stock, per-client calculation settings. |
| `qa` | understand → compute → phrase. Rules today; an AI "understand" step later produces the same intent object. Masking + query guard for the AI fallback. |
| `api` | The `/api/v2` contract (`v2_api.md`) that every screen and bot uses. FastAPI. |
| `channels` | Dashboard screens (served locally), relay client for Telegram / WhatsApp. |
| `platform` | Config, secrets, scheduler, logging with a scrubber, updater, licence, heartbeat, transparency page. |

Stack: Python (bundled in a Windows installer), FastAPI, Pydantic, pytest, SQLite with raw SQL (no ORM).
The existing HTML/JS screens stay as built.

## AiFyn cloud (stores no business data)

| Service | Receives | Kept |
|---|---|---|
| Update server | version check; returns signed packages (rollback supported) | version only |
| Control centre | heartbeat: version, sync health, error counts | yes, no business data |
| AI query service | masked question (`PARTY_1`, `AMOUNT_1`) + descriptions of business views; returns a parameterised `SELECT` | masked text (to improve rules) |
| Messaging relay | Telegram + WhatsApp messages, one AiFyn bot, after client consent; queues while the PC is offline | no, pass-through (deleted on delivery, 24 h max) |
| Transcription | voice notes: **on the PC** (offline faster-whisper), passed through the relay as bytes | no |

**Voice notes through the relay (P3-3, decided 7 Dec 2026 in the owner's absence, reversible):** the cloud fetches the
voice file from Telegram and passes the bytes to the PC inside the pulled message (never stored); the PC transcribes
with the existing offline faster-whisper (`web_voice.py`). Server-side transcription would need a small VM
(faster-whisper does not fit Vercel functions' size and time limits).
| Licence | licence key + machine fingerprint hash; returns a signed licence file | licence record, install id |

**Hosting (owner decision, 6 Dec 2026):** Vercel to begin with: one FastAPI app in `cloud/`, region `bom1`
(Mumbai), Upstash Redis for queues, counts and records, and Vercel Blob for update packages. The code stays plain
FastAPI, so it can move to AWS Mumbai later without a rewrite. Server-side transcription was dropped for now:
faster-whisper can't run on Vercel functions, and keeping audio on the PC suits the local-data promise.

## Q&A path

1. Rule-based engine on the PC answers what it can (fully local).
2. Otherwise: mask names/amounts on the PC (typed placeholders; ask "did you mean" when unclear) → send masked
   question + view descriptions → receive `SELECT` with parameters → PC validates (read-only connection, SELECT on
   allowed views only, row/time limits), binds real values, runs it locally → answer labelled "worked out by AI".
3. The AI never sees results and never produces numbers.

## Sync

Background service, not tied to the browser. Full copy month by month (resumable), changes every 15 min (Tally
AlterID), daily deletion check, adaptive chunking, per-book cursor, one-way read-only, health in the heartbeat.

## Order of work

0 Baseline (git, tests, synthetic books, snapshot tests, CI) → 1 Restructure (no behaviour change) →
2 Installer, signed updates, licence, heartbeat, transparency page → 3 Messaging relay + server transcription →
4 AI fallback → later: encrypted remote dashboard, Marg and other connectors, office-network access.
