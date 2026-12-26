# -*- coding: utf-8 -*-
"""Message relay: one AiFyn Telegram bot for every client PC (WORKPLAN P3-1); WhatsApp joins in P3-4.

- Telegram calls POST /api/telegram/webhook (checked with X-Telegram-Bot-Api-Secret-Token = TELEGRAM_WEBHOOK_SECRET).
- Linking: the PC asks for a one-time code for a person (POST /api/relay/link-code, 15 minutes); the person opens
  t.me/<TELEGRAM_BOT_USERNAME>?start=<code>; the cloud maps the chat to that install and queues a "link" event so
  the PC binds the chat to the person's access entry.
- Queue: messages from linked chats go into the install's queue (24 hours at most) and are deleted when the PC acks
  them (GET /api/relay/pull, POST /api/relay/ack). The server sets the pace: by default it answers at once and tells
  the PC to ask again after 10 s (Vercel and Upstash count every second a request is held open). On an always-on
  server set env AIFYN_PULL_WAIT=25: requests are then held until a message comes. The PC app needs no change. Replies go out through POST /api/relay/send,
  only to chats linked to that install. The cloud sends with TELEGRAM_BOT_TOKEN.
- Message bodies are never logged and never kept after delivery.
"""
import base64
import json
import os
import secrets
import time
import uuid
from typing import Dict, List, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

QUEUE_TTL = 24 * 3600
CODE_TTL = 15 * 60
PULL_WAIT = int(os.environ.get("AIFYN_PULL_WAIT") or 0)    # seconds a pull is held open
POLL_AFTER = 10            # a PC whose pull is not held asks again after this many seconds
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
SEND_METHODS = {"sendMessage", "sendPhoto", "sendDocument", "sendChatAction", "editMessageText",
                "editMessageReplyMarkup", "answerCallbackQuery", "deleteMessage"}
UNLINKED_REPLY = ("Hello! This is the AiFyn MIS bot. To use it, open the link your office sent you "
                  "(it looks like t.me/…?start=…). Ask them for a new one if it has expired.")
LINKED_REPLY = "Linked. You can now ask about your books here, for example: Sales this month."


class TelegramSender:
    """Bot API calls with TELEGRAM_BOT_TOKEN (httpx; tests pass a client with a fake transport)."""

    def __init__(self, client=None, token=None, base="https://api.telegram.org"):
        self.client = client or httpx.Client(timeout=30)
        self._token, self.base = token, base

    def token(self):
        t = self._token or os.environ.get("TELEGRAM_BOT_TOKEN") or ""
        if not t:
            raise HTTPException(503, "telegram bot token not configured")
        return t

    def call(self, method, params=None, files=None):
        url = f"{self.base}/bot{self.token()}/{method}"
        if files:
            data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else str(v)) for k, v in (params or {}).items()}
            r = self.client.post(url, data=data, files=files)
        else:
            r = self.client.post(url, json=params or {})
        try:
            d = r.json()
        except ValueError:
            d = {"ok": False, "description": f"HTTP {r.status_code}"}
        return d

    def get_file(self, file_id, limit=20 * 1024 * 1024):
        """Bytes of a file people sent (voice notes, P3-3); None if missing or too large."""
        d = self.call("getFile", {"file_id": file_id})
        p = (d.get("result") or {}).get("file_path")
        if not d.get("ok") or not p or (d["result"].get("file_size") or 0) > limit:
            return None
        r = self.client.get(f"{self.base}/file/bot{self.token()}/{p}")
        return r.content if r.status_code == 200 and len(r.content) <= limit else None


# ------------------------------------------------------------------ queue (per install)
class Queue:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock

    def push(self, iid, event):
        mid = uuid.uuid4().hex[:16]
        self.store.hset(f"relay:qh:{iid}", {mid: json.dumps({"id": mid, "at": int(self.clock()), "event": event})})
        self.store.rpush(f"relay:q:{iid}", mid)
        self.store.expire(f"relay:qh:{iid}", QUEUE_TTL)
        self.store.expire(f"relay:q:{iid}", QUEUE_TTL)
        return mid

    def peek(self, iid, limit=50):
        out, cut = [], self.clock() - QUEUE_TTL
        for mid in self.store.lrange(f"relay:q:{iid}", 0, limit - 1):
            raw = self.store.hget(f"relay:qh:{iid}", mid)
            item = json.loads(raw) if raw else None
            if not item or item["at"] < cut:                 # expired or gone: drop it
                self.ack(iid, [mid])
                continue
            out.append(item)
        return out

    def ack(self, iid, ids):
        for mid in ids:
            self.store.lrem(f"relay:q:{iid}", 0, mid)
            self.store.hdel(f"relay:qh:{iid}", mid)


class LinkCode(BaseModel):
    person_ref: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_\-]+$")   # the PC's person id, no name
    channel: str = Field(default="telegram", pattern=r"^(telegram|whatsapp)$")


class Ack(BaseModel):
    ids: List[str] = Field(max_length=200)


class Send(BaseModel):
    channel: str = Field(default="telegram", pattern=r"^(telegram|whatsapp)$")
    method: str = Field(max_length=40)
    params: Dict = Field(default_factory=dict)
    file_field: Optional[str] = Field(default=None, pattern=r"^(photo|document)$")
    file_name: Optional[str] = Field(default=None, max_length=80)
    file_b64: Optional[str] = Field(default=None, max_length=14_000_000)


def new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(10))


def router(store, require_install, telegram=None, clock=time.time, wait=PULL_WAIT, sleep=time.sleep, whatsapp=None):
    r = APIRouter()
    q = Queue(store, clock)
    tg = telegram or TelegramSender()

    def chat_owner(channel, chat):
        return store.get(f"relay:chat:{channel}:{chat}")

    def link(channel, chat, code, sender_name=""):
        """Binds a chat to the install that issued the code. Returns the install id or None."""
        raw = store.get(f"relay:code:{code}")
        if not raw:
            return None
        rec = json.loads(raw)
        if rec.get("channel", "telegram") != channel:
            return None
        store.delete(f"relay:code:{code}")                    # one-time
        store.set(f"relay:chat:{channel}:{chat}", rec["iid"])
        q.push(rec["iid"], {"type": "link", "channel": channel, "chat_id": chat, "person_ref": rec["person_ref"],
                            "name": sender_name[:60]})
        return rec["iid"]

    r.state = {"queue": q, "link": link, "chat_owner": chat_owner}

    @r.post("/api/relay/link-code")
    def link_code(body: LinkCode, iid=Depends(require_install)):
        code = new_code()
        store.set(f"relay:code:{code}", json.dumps({"iid": iid, "person_ref": body.person_ref,
                                                    "channel": body.channel}), ex=CODE_TTL)
        out = {"ok": True, "code": code, "expires_in": CODE_TTL}
        if body.channel == "telegram":
            user = os.environ.get("TELEGRAM_BOT_USERNAME") or ""
            out["link"] = f"https://t.me/{user}?start={code}" if user else ""
        else:
            num = os.environ.get("WHATSAPP_BUSINESS_NUMBER") or ""
            out["text"] = f"JOIN {code}"
            out["link"] = f"https://wa.me/{num}?text=JOIN%20{code}" if num else ""
        return out

    @r.post("/api/telegram/webhook")
    async def telegram_webhook(request: Request):
        want = os.environ.get("TELEGRAM_WEBHOOK_SECRET") or ""
        if not want:
            raise HTTPException(503, "webhook secret not configured")
        if not secrets.compare_digest(request.headers.get("x-telegram-bot-api-secret-token", ""), want):
            raise HTTPException(401, "wrong secret")
        try:
            u = json.loads(await request.body())
        except ValueError:
            raise HTTPException(400, "bad update")
        msg = u.get("message") or u.get("edited_message") or {}
        cq = u.get("callback_query") or {}
        chat = (msg.get("chat") or {}).get("id") or ((cq.get("message") or {}).get("chat") or {}).get("id")
        if chat is None:
            return {"ok": True}
        chat = str(chat)
        text = (msg.get("text") or "").strip()
        if text.startswith("/start "):
            iid = link("telegram", chat, text.split(" ", 1)[1].strip(), (msg.get("from") or {}).get("first_name") or "")
            if iid:
                tg.call("sendMessage", {"chat_id": chat, "text": LINKED_REPLY})
                return {"ok": True}
        iid = chat_owner("telegram", chat)
        if not iid:
            if msg:
                tg.call("sendMessage", {"chat_id": chat, "text": UNLINKED_REPLY})
            return {"ok": True}
        voice = msg.get("voice") or msg.get("audio")
        event = {"type": "update", "channel": "telegram", "chat_id": chat, "update": u}
        if voice and voice.get("file_id"):                   # P3-3: the PC gets the audio bytes (never stored here)
            b = tg.get_file(voice["file_id"])
            if b is not None:
                event["voice_b64"] = base64.b64encode(b).decode()
        q.push(iid, event)
        return {"ok": True}

    @r.get("/api/relay/pull")
    def pull(iid=Depends(require_install), max_wait: int = wait):
        deadline = clock() + max(0, min(max_wait, wait))
        while True:
            items = q.peek(iid)
            if items or clock() >= deadline:
                return {"ok": True, "items": items, "poll_after": 0 if wait else POLL_AFTER}
            sleep(1)

    @r.post("/api/relay/ack")
    def ack(body: Ack, iid=Depends(require_install)):
        q.ack(iid, body.ids)
        return {"ok": True}

    @r.post("/api/relay/send")
    def send(body: Send, iid=Depends(require_install)):
        if body.channel == "whatsapp":
            if whatsapp is None:
                raise HTTPException(503, "whatsapp not configured")
            return whatsapp.send_for_install(iid, body)
        if body.method not in SEND_METHODS:
            raise HTTPException(422, "method not allowed")
        if body.method != "answerCallbackQuery":
            chat = str(body.params.get("chat_id", ""))
            if not chat or chat_owner("telegram", chat) != iid:
                raise HTTPException(403, "that chat is not linked to this install")
        files = None
        if body.file_b64 and body.file_field:
            files = {body.file_field: (body.file_name or "file", base64.b64decode(body.file_b64))}
        d = tg.call(body.method, body.params, files)
        return {"ok": bool(d.get("ok")), "result": d.get("result"), "description": d.get("description"),
                "error_code": d.get("error_code"), "parameters": d.get("parameters")}

    return r
