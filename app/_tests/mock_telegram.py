# -*- coding: utf-8 -*-
"""A local stand-in for api.telegram.org, for testing telegram_bot.py without the internet.
Implements the Bot API calls the bot uses, records everything the bot sends, checks every
HTML message the way Telegram would (allowed tags, balanced, escaped, <= 4096 chars) and can
simulate outages (connection drops, 502, 409 conflict, 429 rate limit)."""
import email.parser, email.policy, html.parser, io, json, re, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "a", "code", "pre", "tg-spoiler", "span", "blockquote"}


class _V(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.st, self.err = [], None

    def handle_starttag(self, t, a):
        if t not in ALLOWED:
            self.err = self.err or f"unsupported start tag {t}"
        self.st.append(t)

    def handle_endtag(self, t):
        if not self.st or self.st[-1] != t:
            self.err = self.err or f"unexpected end tag {t}"
        else:
            self.st.pop()


def check_html(text):
    """None if Telegram would accept the message with parse_mode=HTML, else the reason."""
    if len(text) > 4096:
        return f"message too long ({len(text)})"
    if not text.strip():
        return "message text is empty"
    v = _V()
    v.feed(text)
    v.close()
    if v.err:
        return v.err
    if v.st:
        return f"unclosed tags {v.st}"
    bare = re.sub(r"</?[a-z-]+[^>]*>", "", text)
    if "<" in bare or ">" in bare:
        return "unescaped < or >"
    if re.search(r"&(?!(lt|gt|amp|quot|#\d+);)", bare):
        return "unescaped &"
    return None


class Mock:
    def __init__(self, token, port=0, username="mis_demo_bot"):
        self.token, self.username = token, username
        self.lock = threading.Condition()
        self.updates, self.next_id = [], 1000
        self.sent = []          # everything the bot called: dicts with method + params
        self.files = {}         # file_id -> bytes
        self.mode = "ok"        # ok | drop | 502 | 409 | 429
        self.calls = []
        self.epoch = 0
        self.html_errors = []
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                m = re.match(r"^/file/bot([^/]+)/(.+)$", self.path)
                if m and m.group(1) == mock.token:
                    data = mock.files.get(urllib.parse.unquote(m.group(2)).split("/")[-1])
                    if data is None:
                        return self._reply(404, {"ok": False})
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.do_POST()

            def do_POST(self):
                m = re.match(r"^/bot([^/]+)/(\w+)", self.path)
                if not m:
                    return self._reply(404, {"ok": False, "error_code": 404, "description": "Not Found"})
                tok, meth = m.group(1), m.group(2)
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                ct = self.headers.get("Content-Type") or ""
                params, files = {}, {}
                if ct.startswith("multipart/form-data"):
                    msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(b"Content-Type: " + ct.encode() + b"\r\n\r\n" + raw)
                    for part in msg.iter_parts():
                        name = part.get_param("name", header="content-disposition")
                        data = part.get_payload(decode=True)
                        if part.get_filename():
                            files[name] = data
                        else:
                            params[name] = data.decode("utf-8")
                elif raw:
                    params = json.loads(raw.decode("utf-8"))
                mock.calls.append(meth)
                if tok != mock.token:
                    return self._reply(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                mode = mock.mode
                if mode == "drop":
                    self.close_connection = True
                    try:
                        self.connection.shutdown(2)
                    except Exception:
                        pass
                    return
                if mode == "502":
                    self.send_response(502)
                    self.send_header("Content-Length", "11")
                    self.end_headers()
                    self.wfile.write(b"Bad Gateway")
                    return
                if mode == "409" and meth == "getUpdates":
                    mock.mode = "ok"
                    return self._reply(409, {"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates request"})
                if mode == "429" and meth == "getUpdates":
                    mock.mode = "ok"
                    return self._reply(429, {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 2", "parameters": {"retry_after": 2}})
                return self._reply(200, mock.api(meth, params, files))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.httpd.handle_error = lambda req, addr: None     # the bot hanging up mid-outage is expected
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()

    # ---------------------------------------------------------------- API
    def api(self, meth, p, files):
        if meth == "getMe":
            return {"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "MIS Tool", "username": self.username}}
        if meth in ("deleteWebhook", "setMyCommands", "answerCallbackQuery", "sendChatAction"):
            if meth in ("sendChatAction", "answerCallbackQuery"):
                self._rec(meth, p)
            return {"ok": True, "result": True}
        if meth == "getUpdates":
            off = int(p.get("offset") or 0)
            deadline = time.time() + min(float(p.get("timeout") or 0), 25)
            with self.lock:
                ep = self.epoch
                while True:
                    ups = [u for u in self.updates if u["update_id"] >= off]
                    if self.epoch != ep:
                        return {"ok": True, "result": []}
                    if ups or time.time() >= deadline:
                        self.updates = [u for u in self.updates if u["update_id"] >= off]
                        return {"ok": True, "result": ups[:20]}
                    self.lock.wait(max(0.05, deadline - time.time()))
        rm = p.get("reply_markup")
        if isinstance(rm, str):
            try:
                rm = json.loads(rm)
                p = dict(p, reply_markup=rm)
            except Exception:
                return {"ok": False, "error_code": 400, "description": "Bad Request: can't parse reply keyboard markup JSON object"}
        for row in ((rm or {}).get("inline_keyboard") or []) if isinstance(rm, dict) else []:
            for btn in row:
                if len((btn.get("callback_data") or "").encode("utf-8")) > 64 or not btn.get("text"):
                    return {"ok": False, "error_code": 400, "description": "Bad Request: BUTTON_DATA_INVALID"}
        if meth in ("sendMessage", "editMessageText"):
            text = p.get("text") or ""
            if p.get("parse_mode") == "HTML":
                e = check_html(text)
                if e:
                    self.html_errors.append((e, text[:200]))
                    return {"ok": False, "error_code": 400, "description": f"Bad Request: can't parse entities: {e}"}
            elif len(text) > 4096:
                return {"ok": False, "error_code": 400, "description": "Bad Request: message is too long"}
            self._rec(meth, p)
            return {"ok": True, "result": {"message_id": len(self.sent) + 1, "chat": {"id": p.get("chat_id")}, "text": text}}
        if meth == "sendPhoto":
            self._rec(meth, dict(p, photo=files.get("photo")))
            return {"ok": True, "result": {"message_id": len(self.sent) + 1}}
        if meth == "getFile":
            fid = p.get("file_id")
            if fid not in self.files:
                return {"ok": False, "error_code": 400, "description": "Bad Request: invalid file_id"}
            return {"ok": True, "result": {"file_id": fid, "file_size": len(self.files[fid]), "file_path": f"voice/{fid}"}}
        return {"ok": False, "error_code": 404, "description": "Not Found: method " + meth}

    def _rec(self, meth, p):
        with self.lock:
            self.sent.append(dict(p, method=meth, t=time.time()))
            self.lock.notify_all()

    # ---------------------------------------------------------------- helpers for tests
    def kick(self):
        """End any waiting long poll now (so the next poll sees a new outage mode)."""
        with self.lock:
            self.epoch += 1
            self.lock.notify_all()

    def push(self, upd):
        with self.lock:
            upd["update_id"] = self.next_id
            self.next_id += 1
            self.updates.append(upd)
            self.lock.notify_all()
        return upd["update_id"]

    def msg(self, uid, text=None, chat_type="private", voice=None, first="Test", username=None):
        m = {"message_id": self.next_id, "date": int(time.time()), "from": dict({"id": uid, "is_bot": False, "first_name": first}, **({"username": username} if username else {})),
             "chat": {"id": uid if chat_type == "private" else -100 - uid, "type": chat_type}}
        if text is not None:
            m["text"] = text
        if voice is not None:
            fid = f"f{self.next_id}"
            self.files[fid] = voice
            m["voice"] = {"file_id": fid, "file_unique_id": fid, "duration": 3, "mime_type": "audio/ogg", "file_size": len(voice)}
        return self.push({"message": m})

    def callback(self, uid, data, message_id=1):
        return self.push({"callback_query": {"id": str(self.next_id), "from": {"id": uid, "is_bot": False, "first_name": "Test"},
                                             "message": {"message_id": message_id, "chat": {"id": uid, "type": "private"}}, "data": data}})

    def outbox(self, chat_id, since=0.0, kinds=("sendMessage", "sendPhoto", "editMessageText")):
        return [x for x in self.sent if str(x.get("chat_id")) == str(chat_id) and x["t"] >= since and x["method"] in kinds]

    def wait_replies(self, chat_id, since, quiet=1.2, timeout=60, need=1):
        """Wait until the bot has sent >= need messages to the chat and then stayed quiet."""
        end = time.time() + timeout
        while time.time() < end:
            out = self.outbox(chat_id, since)
            if len(out) >= need and time.time() - max(x["t"] for x in out) >= quiet:
                return out
            time.sleep(0.1)
        return self.outbox(chat_id, since)
