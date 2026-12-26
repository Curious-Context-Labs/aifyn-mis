# -*- coding: utf-8 -*-
"""Telegram through the AiFyn bot relay (WORKPLAN P3-2, P3-3).

RelayApi has the same calls as telegram_bot.Api, so the bot's answer and render pipeline is reused unchanged:
getUpdates becomes a check of the cloud queue, as often as the cloud asks for ("poll_after"), and every 2 s for a few
minutes after a message (items are acked as soon as they arrive, like the bot's own
offset), every send goes to POST /api/relay/send, and getFile / download serve voice notes whose bytes came with the
queued message (transcribed on this PC). "link" events bind a chat to a person's access entry here, using the
person's access code locally (the cloud only ever sees the person's id number).

Needs the owner's "AiFyn bot" tick (consent `relay`) and an activated licence (install id + secret). All calls go
through outbound.py (destination aifyn_relay)."""
import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request

import consent
import outbound
from telegram_bot import TgError

PULL_WAIT = 25
BUSY_POLL, BUSY_FOR = 2, 180      # check every 2 s for 3 minutes after a message


class RelayApi:
    def __init__(self, licence, cloud_url, on_link=None, on_whatsapp=None):
        self.licence, self.cloud_url, self.on_link = licence, cloud_url, on_link or (lambda ev: None)
        self.on_whatsapp = on_whatsapp            # P3-4: WhatsApp messages through the same relay (second channel)
        self._voice = {}
        self._next = self._busy_until = 0.0       # time.monotonic(): when to check next; until when a chat is going on

    def ready(self):
        """(ok, why): consent ticked, licence activated, cloud address known."""
        if not consent.allowed("relay"):
            return False, "AiFyn bot is not ticked in Owner settings (what leaves this PC)"
        if not self.licence.credentials()[0]:
            return False, "the AiFyn licence is not activated (Owner settings)"
        if not (self.cloud_url() or "").strip():
            return False, "the AiFyn cloud address is not set (config.json aifyn_cloud_url)"
        return True, ""

    def _http(self, path, body=None, timeout=40):
        ok, why = self.ready()
        if not ok:
            raise TgError(0, why)
        iid, sec = self.licence.credentials()
        url = self.cloud_url().rstrip("/") + path
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {iid}.{sec}", "Content-Type": "application/json"})
        try:
            with outbound.urlopen("aifyn_relay", req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            try:
                msg = json.loads(ex.read().decode("utf-8")).get("detail") or ""
            except Exception:
                msg = ""
            raise TgError(ex.code, msg or f"relay answered {ex.code}")

    # ------------------------------------------------------------ the telegram_bot.Api interface
    def call(self, method, params=None, files=None, timeout=30, token=None):
        params = dict(params or {})
        if method == "getMe":
            self.ready_or_raise()
            return {"id": 0, "username": "AiFyn bot (relay)", "first_name": "AiFyn"}
        if method in ("deleteWebhook", "setMyCommands"):       # the AiFyn bot's settings live in the cloud
            return True
        if method == "getUpdates":
            return self._pull(min(int(params.get("timeout") or PULL_WAIT), PULL_WAIT))
        if method == "getFile":
            fid = params.get("file_id")
            if fid in self._voice:
                return {"file_id": fid, "file_path": fid, "file_size": len(self._voice[fid])}
            raise TgError(400, "file not available through the relay")
        body = {"channel": "telegram", "method": method, "params": params}
        for field, (fname, data, _ctype) in (files or {}).items():
            body.update(file_field=field, file_name=fname, file_b64=base64.b64encode(data).decode())
        d = self._http("/api/relay/send", body, timeout=max(timeout, 30))
        if not d.get("ok"):
            p = d.get("parameters") or {}
            raise TgError(d.get("error_code") or 0, d.get("description") or "relay send failed", p.get("retry_after"))
        return d.get("result")

    def ready_or_raise(self):
        ok, why = self.ready()
        if not ok:
            raise TgError(0, why)

    def download(self, file_path, timeout=60):
        b = self._voice.pop(file_path, None)
        if b is None:
            raise TgError(400, "file not available through the relay")
        return b

    def _pull(self, wait):
        time.sleep(max(0.0, min(self._next - time.monotonic(), wait)))
        d = self._http(f"/api/relay/pull?max_wait={int(wait)}", timeout=wait + 15)
        items = d.get("items") or []
        now, after = time.monotonic(), min(float(d.get("poll_after") or 0), 60)
        if items:
            self._busy_until = now + BUSY_FOR
        self._next = now + (min(after, BUSY_POLL) if now < self._busy_until else after)
        if items:
            self._http("/api/relay/ack", {"ids": [i["id"] for i in items]})
        ups = []
        for it in items:
            ev = it.get("event") or {}
            if ev.get("type") == "link":
                try:
                    self.on_link(ev)
                except Exception:
                    pass
            elif ev.get("type") == "update" and ev.get("channel") == "whatsapp":
                if self.on_whatsapp:
                    try:
                        self.on_whatsapp(ev)
                    except Exception:
                        pass
            elif ev.get("type") == "update" and ev.get("channel", "telegram") == "telegram":
                u = ev.get("update") or {}
                m = u.get("message") or {}
                v = m.get("voice") or m.get("audio")
                if v and ev.get("voice_b64"):                    # P3-3: the audio came with the message
                    self._voice[v["file_id"]] = base64.b64decode(ev["voice_b64"])
                ups.append(u)
        return ups

    def wa_send(self, phone, reply, proactive=False):
        """One reply of the WhatsApp bot ({type: text|image, body, png, caption}) to a number through the relay."""
        if reply.get("type") == "image" and reply.get("png"):
            body = {"channel": "whatsapp", "method": "image", "params": {"to": phone, "caption": reply.get("caption", "")},
                    "file_field": "photo", "file_name": "chart.png",
                    "file_b64": base64.b64encode(reply["png"]).decode()}
        else:
            body = {"channel": "whatsapp", "method": "brief" if proactive else "text",
                    "params": {"to": phone, "text": reply.get("body", "")}}
        return self._http("/api/relay/send", body)

    # ------------------------------------------------------------ links for the Access page
    def link_code(self, person_id, channel="telegram"):
        return self._http("/api/relay/link-code", {"person_ref": str(int(person_id)), "channel": channel})


def bind_link(bot, access, event):
    """A chat opened the person's link: bind it to that person's access entry (like typing the access code)."""
    pid = int(event.get("person_ref") or 0)
    with access.lock, access.conn() as c:
        row = c.execute("SELECT code FROM people WHERE id=?", (pid,)).fetchone()
    if not row:
        return None
    if event.get("channel") == "whatsapp":            # the number is linked the way typing the code links it
        return access.try_link(str(event["chat_id"]), row[0])[0]
    chat = int(event["chat_id"])
    return bot.link(chat, chat, row[0])


def whatsapp_handler(relay, wa_bot):
    """Answers a WhatsApp message from the relay with the existing WhatsApp bot (access.Bot), replies via the relay."""
    def handle(ev):
        audio = base64.b64decode(ev["voice_b64"]) if ev.get("voice_b64") else None
        reps = wa_bot.handle(str(ev["chat_id"]), ev.get("text") or None, kind="audio" if audio else "text",
                             audio=audio, msg_id=ev.get("message_id"), channel="whatsapp")
        for r in reps or []:
            relay.wa_send(str(ev["chat_id"]), r)
    return handle
