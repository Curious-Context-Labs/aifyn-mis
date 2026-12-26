# -*- coding: utf-8 -*-
"""WhatsApp through the same relay (WORKPLAN P3-4). Ready without an account; switched on by the env values.

- GET /api/whatsapp/webhook: Meta's verify handshake (hub.verify_token = WHATSAPP_VERIFY_TOKEN).
- POST /api/whatsapp/webhook: X-Hub-Signature-256 checked with WHATSAPP_APP_SECRET. "JOIN <code>" links the number
  to the install that made the code; other messages from linked numbers go into the same per-install queue as
  Telegram (voice notes with their bytes); unknown numbers get the "send JOIN code" reply.
- Sending (POST /api/relay/send with channel "whatsapp"): Graph API (WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID),
  only to numbers linked to that install. Meta allows free-form messages only within 24 hours of the person's last
  message; outside it, proactive messages (daily brief, alerts) use the approved template
  WHATSAPP_TEMPLATE_DAILY_BRIEF (language en), else they are refused with "brief not sent: outside 24 h and no
  template" for the PC's log.
- Phone numbers are kept only as sha256 hashes (the PC sends the number with each reply); never logged.
"""
import base64
import hashlib
import hmac
import json
import os
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

GRAPH = "https://graph.facebook.com/v21.0"
WINDOW = 24 * 3600
UNLINKED_REPLY = ("Hello! This is the AiFyn MIS on WhatsApp. To use it, send the JOIN message your office gave you "
                  "(for example: JOIN abcd2345). Ask them for a new one if it has expired.")
LINKED_REPLY = "Linked. You can now ask about your books here, for example: Sales this month."


def phash(phone):
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    return hashlib.sha256(digits.encode()).hexdigest()


class GraphSender:
    def __init__(self, client=None, token=None, phone_id=None, base=GRAPH):
        self.client = client or httpx.Client(timeout=30)
        self._token, self._pid, self.base = token, phone_id, base

    def _cfg(self):
        tok = self._token or os.environ.get("WHATSAPP_TOKEN") or ""
        pid = self._pid or os.environ.get("WHATSAPP_PHONE_NUMBER_ID") or ""
        if not tok or not pid:
            raise HTTPException(503, "whatsapp not configured")
        return tok, pid

    def _post(self, payload):
        tok, pid = self._cfg()
        r = self.client.post(f"{self.base}/{pid}/messages", json=payload, headers={"Authorization": f"Bearer {tok}"})
        try:
            d = r.json()
        except ValueError:
            d = {}
        return r.status_code == 200 and "error" not in d, d

    def text(self, to, body):
        return self._post({"messaging_product": "whatsapp", "to": to, "type": "text",
                           "text": {"preview_url": False, "body": body[:4096]}})

    def image(self, to, png, caption=""):
        tok, pid = self._cfg()
        r = self.client.post(f"{self.base}/{pid}/media", headers={"Authorization": f"Bearer {tok}"},
                             data={"messaging_product": "whatsapp", "type": "image/png"},
                             files={"file": ("chart.png", png, "image/png")})
        mid = (r.json() if r.status_code == 200 else {}).get("id")
        if not mid:
            return False, {"error": "media upload failed"}
        return self._post({"messaging_product": "whatsapp", "to": to, "type": "image",
                           "image": {"id": mid, "caption": caption[:1000]}})

    def template(self, to, name, params):
        comps = [{"type": "body", "parameters": [{"type": "text", "text": str(p)[:1000]} for p in params]}] if params else []
        return self._post({"messaging_product": "whatsapp", "to": to, "type": "template",
                           "template": {"name": name, "language": {"code": "en"}, "components": comps}})

    def media_bytes(self, media_id, limit=20 * 1024 * 1024):
        tok, _ = self._cfg()
        h = {"Authorization": f"Bearer {tok}"}
        r = self.client.get(f"{self.base}/{media_id}", headers=h)
        url = (r.json() if r.status_code == 200 else {}).get("url")
        if not url:
            return None
        r2 = self.client.get(url, headers=h)
        return r2.content if r2.status_code == 200 and len(r2.content) <= limit else None


class WhatsAppRelay:
    def __init__(self, store, sender=None, clock=time.time):
        self.store, self.sender, self.clock = store, sender or GraphSender(), clock
        self.relay = None                        # relay router state (queue, link), set by attach()

    def attach(self, relay_state):
        self.relay = relay_state

    def _owner(self, phone):
        return self.store.get(f"relay:chat:whatsapp:{phash(phone)}")

    def send_for_install(self, iid, body):
        """POST /api/relay/send with channel whatsapp: method text | image | brief (proactive)."""
        p = body.params or {}
        to = str(p.get("to") or "")
        if not to or self._owner(to) != iid:
            raise HTTPException(403, "that number is not linked to this install")
        last = float(self.store.get(f"wa:last_in:{phash(to)}") or 0)
        in_window = self.clock() - last < WINDOW
        if body.method == "text":
            ok, d = self.sender.text(to, str(p.get("text") or ""))
        elif body.method == "image" and body.file_b64:
            ok, d = self.sender.image(to, base64.b64decode(body.file_b64), str(p.get("caption") or ""))
        elif body.method == "brief":
            if in_window:
                ok, d = self.sender.text(to, str(p.get("text") or ""))
            else:
                tpl = os.environ.get("WHATSAPP_TEMPLATE_DAILY_BRIEF") or ""
                if not tpl:
                    return {"ok": False, "description": "brief not sent: outside 24 h and no template"}
                ok, d = self.sender.template(to, tpl, p.get("template_params") or [])
        else:
            raise HTTPException(422, "method not allowed")
        return {"ok": ok, "result": None, "description": None if ok else str((d or {}).get("error"))[:200]}

    def router(self):
        r = APIRouter()

        @r.get("/api/whatsapp/webhook")
        def verify(request: Request):
            q = request.query_params
            want = os.environ.get("WHATSAPP_VERIFY_TOKEN") or ""
            if want and q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", ""), want):
                return PlainTextResponse(q.get("hub.challenge", ""))
            raise HTTPException(403, "verify token mismatch")

        @r.post("/api/whatsapp/webhook")
        async def incoming(request: Request):
            secret = os.environ.get("WHATSAPP_APP_SECRET") or ""
            if not secret:
                raise HTTPException(503, "whatsapp not configured")
            raw = await request.body()
            sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(request.headers.get("x-hub-signature-256", ""), sig):
                raise HTTPException(401, "bad signature")
            try:
                d = json.loads(raw)
            except ValueError:
                raise HTTPException(400, "bad body")
            for e in d.get("entry") or []:
                for ch in e.get("changes") or []:
                    for m in (ch.get("value") or {}).get("messages") or []:
                        self._message(m)
            return {"ok": True}

        return r

    def _message(self, m):
        phone = str(m.get("from") or "")
        if not phone:
            return
        self.store.set(f"wa:last_in:{phash(phone)}", str(int(self.clock())), ex=WINDOW + 3600)
        text = ((m.get("text") or {}).get("body") or "").strip()
        if text.upper().startswith("JOIN "):
            iid = self.relay["link"]("whatsapp", phash(phone), text.split(None, 1)[1].strip().lower())
            if iid:
                # the PC needs the number itself to bind it to the person: sent once in the link event
                q = self.relay["queue"]
                for it in q.peek(iid):
                    ev = it["event"]
                    if ev.get("type") == "link" and ev.get("channel") == "whatsapp" and ev.get("chat_id") == phash(phone):
                        q.ack(iid, [it["id"]])
                        q.push(iid, dict(ev, chat_id=phone))
                self.sender.text(phone, LINKED_REPLY)
                return
        iid = self._owner(phone)
        if not iid:
            self.sender.text(phone, UNLINKED_REPLY)
            return
        ev = {"type": "update", "channel": "whatsapp", "chat_id": phone, "kind": m.get("type") or "text",
              "text": text, "message_id": m.get("id"), "ts": m.get("timestamp")}
        if m.get("type") == "audio" and (m.get("audio") or {}).get("id"):
            b = self.sender.media_bytes(m["audio"]["id"])
            if b is not None:
                ev["voice_b64"] = base64.b64encode(b).decode()
        self.relay["queue"].push(iid, ev)
