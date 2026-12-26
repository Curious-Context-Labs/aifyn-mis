# AiFyn cloud – setup (Vercel)

The AiFyn cloud is one FastAPI app in `cloud/` (entry `cloud/api/index.py`, config `cloud/vercel.json`, region
`bom1` = Mumbai). It stores **no business data**: install records, licence records, heartbeats (no names or
amounts), message queues that are deleted on delivery, and masked AI questions. Nothing here has been deployed;
these are the steps for the owner. Code and tests run without any of it (an in-memory store is used when the
Upstash variables are missing – fine for tests, **not** for production: it forgets everything on each cold start).

## 1. Vercel project

1. Vercel account on the **Pro** plan (Hobby is for non-commercial use only).
2. *Add New → Project →* import the GitHub repository `Curious-Context-Labs/aifyn-mis`.
3. **Root Directory: `cloud`**. Framework preset: *Other*. No build command. Vercel installs
   `cloud/requirements.txt` and serves `api/index.py` (every path is rewritten to it by `vercel.json`).
4. *Settings → Functions → Region*: `vercel.json` already asks for `bom1` (Mumbai); check it shows there.
5. Production branch: `main` (only merged, reviewed code goes live). Preview deployments for `dev` are fine.

## 2. Storage: Upstash Redis

*Project → Storage → Create → Upstash (Redis)* from the Vercel Marketplace, region Mumbai (`ap-south-1`) if
offered, connect it to the project. The integration sets `KV_REST_API_URL` and `KV_REST_API_TOKEN`, which is what
the code reads (`cloud/aifyn_cloud/store.py`).

## 3. Environment variables

*Project → Settings → Environment Variables* (Production, and Preview if wanted). Never put values in the repo.

| Variable | Needed from | Value |
|---|---|---|
| `KV_REST_API_URL`, `KV_REST_API_TOKEN` | P2-4 | set by the Upstash integration |
| `AIFYN_ADMIN_TOKEN` | P2-4 | a long random string: `python -c "import secrets;print(secrets.token_urlsafe(32))"` |
| `AIFYN_LICENCE_SIGNING_KEY` | P2-5 | private key from `python tools/keys.py` |
| `BLOB_READ_WRITE_TOKEN` | P2-7 | set by Vercel Blob (*Storage → Blob*) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET` | P3-1 | see `NEEDED_FROM_OWNER.md` |
| `AIFYN_PULL_WAIT` | – | leave unset on Vercel (PCs check every 10 s when idle, 2 s during a chat). `25` only on an always-on server |
| `WHATSAPP_*` | P3-4 | see `docs/WHATSAPP_SETUP.md` |
| `ANTHROPIC_API_KEY`, optional `AIFYN_AI_MODEL` | P4-4 | console.anthropic.com |
| or `AIFYN_AI_BASE_URL`, `AIFYN_AI_KEY`, `AIFYN_AI_MODEL` | P4-4 | another provider with an OpenAI-style API (e.g. Grok: `https://api.grok.com/v1`); used instead of Anthropic while the base URL is set |

## 4. Check it

After a deployment, open `https://<project>.vercel.app/api/health`. It must answer
`{"ok": true, "service": "aifyn-cloud", ..., "store": "upstash"}`. `"store": "memory"` means the Upstash variables
are missing.

`/api/admin/ping` with `Authorization: Bearer <AIFYN_ADMIN_TOKEN>` answers `{"ok": true}`; without the variable set
every admin call answers 503.

## Running it locally

```
cd cloud
pip install -r requirements-dev.txt
python -m pytest -q                                   # tests use fakes only
pip install uvicorn==0.54.0 && uvicorn api.index:app --port 8800   # optional local server (in-memory store)
```

## Logging

Logs carry only method, route, status and time. `aifyn_cloud/logs.py` also masks tokens, long digit runs (phone
numbers, ids, amounts) and e-mail addresses in every message. Request bodies and query strings are never logged.
