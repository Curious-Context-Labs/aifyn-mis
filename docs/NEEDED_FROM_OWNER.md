# Needed from the owner (accounts, keys, certificates)

The code is written against these placeholders and tested with fakes. Nothing here blocks development; each item
is needed only for the real end-to-end test and go-live. Unattended runs add a row whenever new code needs one.
Never put the values in the repo: Vercel env vars for the cloud, GitHub Actions secrets for CI, and settings files
under `data/` on the client PC.

| # | What | Why (task) | Where it goes | How to get it |
|---|---|---|---|---|
| 1 | Vercel account on the **Pro** plan | Hosts the AiFyn cloud (P2-4). The free Hobby plan is for non-commercial use only. | – | vercel.com; create a project with root directory `cloud/`, region `bom1`. See `docs/CLOUD_SETUP.md`. |
| 2 | Upstash Redis via the Vercel Marketplace | Queues, licence records, heartbeats, AI cache (P2-4 on) | Vercel env `KV_REST_API_URL`, `KV_REST_API_TOKEN` (set by the integration) | Vercel project → Storage → Upstash Redis |
| 3 | Admin token | Protects admin pages and endpoints (P2-4) | Vercel env `AIFYN_ADMIN_TOKEN` | Any long random string (`python -c "import secrets;print(secrets.token_urlsafe(32))"`) |
| 4 | Licence signing key pair | Signed licence files (P2-5) | Private key: Vercel env `AIFYN_LICENCE_SIGNING_KEY`. Public key: `LICENCE_PUBLIC_KEY` in `app/licence.py` (replace the placeholder; nobody holds its private key). | `python tools/keys.py` |
| 5 | Update signing key pair | Signed updates (P2-7) | Private key: GitHub secret / release machine `AIFYN_UPDATE_SIGNING_KEY`. Public key: committed in the app. | `python tools/keys.py` (P2-7) |
| 6 | Vercel Blob store | Update packages (P2-7) | Vercel env `BLOB_READ_WRITE_TOKEN` | Vercel project → Storage → Blob |
| 7 | Windows code-signing certificate (OV or EV) | Installer and app aren't flagged by Windows SmartScreen (P2-8) | GitHub secrets `WINDOWS_CERT_PFX_BASE64`, `WINDOWS_CERT_PASSWORD` | A certificate authority (Sectigo, DigiCert, etc.). EV clears SmartScreen at once; OV builds reputation over time. Needs company documents. |
| 8 | Telegram bot for AiFyn | One AiFyn bot through the relay (P3-1) | Vercel env `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET` (random string) | @BotFather in Telegram → /newbot. Then run `tools/set_webhook.py` (P3-1). |
| 9 | WhatsApp Business (Meta Cloud API) | WhatsApp through the relay (P3-4) | Vercel env `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_NUMBER`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_TEMPLATE_DAILY_BRIEF` | Full steps in `docs/WHATSAPP_SETUP.md`: Meta business verification, WABA + phone number, permanent system-user token, phone number ID, app secret, webhook + verify token, daily-brief template approval, payment method |
| 10 | Anthropic API key | AI help for unusual questions (P4-4) | Vercel env `ANTHROPIC_API_KEY` (optional `AIFYN_AI_MODEL`). Or another provider with an OpenAI-style API: `AIFYN_AI_BASE_URL` (e.g. `https://api.grok.com/v1`), `AIFYN_AI_KEY`, `AIFYN_AI_MODEL` (the model name from that provider's console); it is used instead of Anthropic while the base URL is set | console.anthropic.com → API keys; set a monthly spend limit |
| 11 | A Windows PC with TallyPrime and sample (non-client) books | Real end-to-end test of installer, sync, relay | – | Any spare PC or a Windows VM |
| 12 | AiFyn cloud address (after the Vercel project exists, ideally a custom domain) | The PC app calls it for licence activation (P2-5), heartbeat, updates, relay, AI | `aifyn_cloud_url` in `app/config.json` (or env `AIFYN_CLOUD_URL`) | The Vercel project's URL, e.g. `https://<project>.vercel.app` or `https://cloud.<your domain>` |
