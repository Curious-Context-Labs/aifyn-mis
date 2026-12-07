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
