# -*- coding: utf-8 -*-
"""Prints the call that points the AiFyn Telegram bot at the cloud relay (WORKPLAN P3-1). Nothing is sent.

    python tools/set_webhook.py https://<your cloud address>

Uses env TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET if set, otherwise prints placeholders. Run the printed
command yourself once (and again if the address or the secret changes)."""
import os
import sys

if __name__ == "__main__":
    base = (sys.argv[1] if len(sys.argv) > 1 else "https://<cloud address>").rstrip("/")
    tok = os.environ.get("TELEGRAM_BOT_TOKEN") or "<TELEGRAM_BOT_TOKEN>"
    sec = os.environ.get("TELEGRAM_WEBHOOK_SECRET") or "<TELEGRAM_WEBHOOK_SECRET>"
    print(f'curl -s "https://api.telegram.org/bot{tok}/setWebhook" \\')
    print(f'  -d "url={base}/api/telegram/webhook" \\')
    print(f'  -d "secret_token={sec}" \\')
    print('  -d "allowed_updates=[\\"message\\",\\"callback_query\\"]" -d "drop_pending_updates=true"')
