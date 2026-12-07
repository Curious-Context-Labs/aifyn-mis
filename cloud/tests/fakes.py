"""Fake Telegram Bot API (an httpx transport) shared by the relay tests."""
import json

import httpx


class FakeTelegram:
    def __init__(self, files=None):
        self.sent, self.files = [], files or {}
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path = req.url.path
        if "/file/bot" in path:
            name = path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=self.files.get(name, b""))
        method = path.rsplit("/", 1)[-1]
        ctype = req.headers.get("content-type", "")
        if ctype.startswith("application/json"):
            params = json.loads(req.content or b"{}")
        else:
            params = {"_multipart": True, "_len": len(req.content)}
        if method == "getFile":
            fid = params["file_id"]
            return httpx.Response(200, json={"ok": True, "result": {"file_path": f"voice/{fid}.ogg",
                                                                   "file_size": len(self.files.get(f"{fid}.ogg", b""))}})
        self.sent.append((method, params))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})

    def texts(self, chat):
        return [p.get("text") for m, p in self.sent if m == "sendMessage" and str(p.get("chat_id")) == str(chat)]


class FakeAnthropic:
    """Stands in for anthropic.Anthropic(): client.beta.messages.create(**kw) returns a structured-output reply."""

    def __init__(self, answer=None, stop_reason="end_turn"):
        from types import SimpleNamespace
        self.calls, self._ns = [], SimpleNamespace
        self.answer = answer or {"sql": "SELECT SUM(amount) AS sales FROM v_sales WHERE ymd BETWEEN :DATE_1_FROM "
                                        "AND :DATE_1_TO", "params": ["DATE_1_FROM", "DATE_1_TO"],
                                 "explanation": "Adds up sales in the period."}
        self.stop_reason = stop_reason
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        ans = self.answer(kw) if callable(self.answer) else self.answer
        return self._ns(stop_reason=self.stop_reason, content=[self._ns(type="text", text=json.dumps(ans))])
