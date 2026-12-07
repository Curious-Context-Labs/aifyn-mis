"""WhatsApp Cloud API channel for the MIS: settings, webhook server, sender, tunnel.

The webhook listens on its own port (127.0.0.1:8767 by default) and serves ONLY
/whatsapp/webhook - the dashboard port is never exposed to the internet.
A Cloudflare Tunnel (cloudflared) forwards Meta's HTTPS calls to that port.
Secrets live only in app/data/whatsapp_private.json on this PC.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import consent
import outbound
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import access as AC

GRAPH = "https://graph.facebook.com/v20.0"
SECRET_KEYS = ("token", "app_secret", "verify_token", "tunnel_token")
DEFAULTS = {"enabled": False, "token": "", "phone_number_id": "", "verify_token": "", "app_secret": "",
            "brand": "MIS Tool", "business_number": "", "webhook_port": 8767, "tunnel_token": "", "public_url": "", "auto_tunnel": True}


class Settings:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def load(self):
        d = dict(DEFAULTS)
        try:
            d.update(json.load(open(self.path, encoding="utf-8")))
        except Exception:
            pass
        if not d.get("verify_token"):
            d["verify_token"] = secrets.token_urlsafe(18)
            self.save(d)
        return d

    def save(self, d):
        with self.lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            json.dump({k: d.get(k, v) for k, v in DEFAULTS.items()}, open(tmp, "w", encoding="utf-8"), indent=1)
            os.replace(tmp, self.path)

    def public(self):
        """Safe view for the admin page: secrets masked."""
        d = self.load()
        out = {}
        for k, v in d.items():
            if k in SECRET_KEYS and k != "verify_token":
                out[k] = ("•••• " + v[-4:]) if v else ""
                out[k + "_set"] = bool(v)
            else:
                out[k] = v
        out["connected"] = bool(d["token"] and d["phone_number_id"] and d["app_secret"] and d["enabled"])
        out["ready_fields"] = {k: bool(d[k]) for k in ("token", "phone_number_id", "app_secret", "verify_token")}
        return out

    def update(self, changes):
        d = self.load()
        for k, v in (changes or {}).items():
            if k not in DEFAULTS:
                continue
            if k in SECRET_KEYS and (v is None or str(v).startswith("••••")):
                continue           # untouched masked field
            if isinstance(DEFAULTS[k], bool):
                v = bool(v)
            elif isinstance(DEFAULTS[k], int):
                v = int(v or DEFAULTS[k])
            else:
                v = str(v or "").strip()
            d[k] = v
        self.save(d)
        return self.public()


# ------------------------------------------------------------------ Cloud API calls
def _req(url, token, data=None, headers=None, method=None, timeout=30):
    if not consent.allowed("whatsapp"):            # P2-2: nothing is sent without the owner's consent
        raise RuntimeError("the owner has not ticked WhatsApp in Owner settings")
    h = {"Authorization": f"Bearer {token}"}
    h.update(headers or {})
    r = urllib.request.Request(url, data=data, headers=h, method=method)
    with outbound.urlopen("whatsapp", r, timeout=timeout) as resp:
        return resp.read()


def send_text(cfg, to, body):
    data = json.dumps({"messaging_product": "whatsapp", "to": to, "type": "text",
                       "text": {"preview_url": False, "body": body}}).encode()
    return _req(f"{GRAPH}/{cfg['phone_number_id']}/messages", cfg["token"], data, {"Content-Type": "application/json"})


def send_image(cfg, to, png, caption=""):
    b = "----mis" + uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n'.encode(),
             f'--{b}\r\nContent-Disposition: form-data; name="type"\r\n\r\nimage/png\r\n'.encode(),
             f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="chart.png"\r\nContent-Type: image/png\r\n\r\n'.encode(),
             png, f"\r\n--{b}--\r\n".encode()]
    mid = json.loads(_req(f"{GRAPH}/{cfg['phone_number_id']}/media", cfg["token"], b"".join(parts),
                          {"Content-Type": f"multipart/form-data; boundary={b}"}))["id"]
    data = json.dumps({"messaging_product": "whatsapp", "to": to, "type": "image",
                       "image": {"id": mid, "caption": caption[:1000]}}).encode()
    return _req(f"{GRAPH}/{cfg['phone_number_id']}/messages", cfg["token"], data, {"Content-Type": "application/json"})


def download_media(cfg, media_id, limit=16 * 1024 * 1024):
    meta = json.loads(_req(f"{GRAPH}/{media_id}", cfg["token"]))
    if int(meta.get("file_size") or 0) > limit:
        return None
    return _req(meta["url"], cfg["token"], timeout=60)


# ------------------------------------------------------------------ webhook server
class Channel:
    def __init__(self, settings, bot, log=print):
        self.S, self.bot, self.log = settings, bot, log
        self.httpd = None
        self.port = None
        self.stats = {"received": 0, "sent": 0, "errors": 0, "last_error": "", "last_in": ""}

    def deliver(self, phone, replies):
        cfg = self.S.load()
        if not (cfg["enabled"] and cfg["token"] and cfg["phone_number_id"]):
            return
        if not self.bot.in_window(phone):
            return     # outside the 24h service window: WhatsApp would need a paid template - we never start chats
        for r in replies:
            try:
                if r["type"] == "text":
                    send_text(cfg, phone, r["body"])
                elif r["type"] == "image":
                    send_image(cfg, phone, r["png"], r.get("caption", ""))
                self.stats["sent"] += 1
            except Exception as ex:
                self.stats["errors"] += 1
                self.stats["last_error"] = f"{time.strftime('%d %b %H:%M')}: could not send ({type(ex).__name__})"
                self.log("[whatsapp] send failed:", type(ex).__name__)

    def process(self, payload):
        cfg = self.S.load()
        for m in AC.parse_webhook(payload):
            self.stats["received"] += 1
            self.stats["last_in"] = time.strftime("%d %b %H:%M")
            audio = None
            if m["kind"] == "audio" and m["media_id"] and self.bot.voice:
                try:
                    audio = download_media(cfg, m["media_id"])
                except Exception:
                    audio = None
            replies = self.bot.handle(m["phone"], m["text"], m["kind"], audio=audio, msg_id=m["msg_id"])
            self.deliver(m["phone"], replies)

    def start(self, port):
        ch = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", ctype="text/plain"):
                b = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urlparse(self.path)
                if u.path != "/whatsapp/webhook":
                    return self._send(404, "not found")
                q = parse_qs(u.query)
                cfg = ch.S.load()
                if q.get("hub.mode", [""])[0] == "subscribe" and cfg["verify_token"] and \
                        secrets.compare_digest(q.get("hub.verify_token", [""])[0], cfg["verify_token"]):
                    return self._send(200, q.get("hub.challenge", [""])[0])
                return self._send(403, "forbidden")

            def do_POST(self):
                u = urlparse(self.path)
                if u.path != "/whatsapp/webhook":
                    return self._send(404, "not found")
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 2 * 1024 * 1024:
                    return self._send(400, "bad")
                body = self.rfile.read(n)
                cfg = ch.S.load()
                if not AC.verify_signature(cfg["app_secret"], body, self.headers.get("X-Hub-Signature-256", "")):
                    return self._send(401, "bad signature")
                self._send(200, "ok")          # answer Meta at once; work in the background
                try:
                    payload = json.loads(body)
                except Exception:
                    return
                threading.Thread(target=ch.process, args=(payload,), daemon=True).start()

        for p in range(port, port + 10):
            try:
                self.httpd = ThreadingHTTPServer(("127.0.0.1", p), H)
                self.port = p
                break
            except OSError:
                continue
        if self.httpd:
            threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.port


# ------------------------------------------------------------------ Cloudflare tunnel
class Tunnel:
    def __init__(self, app_dir, log=print):
        self.app_dir, self.log = app_dir, log
        self.proc = None
        self.url = ""
        self.state = "stopped"
        self.msg = ""

    def exe(self):
        cands = [shutil.which("cloudflared"), os.path.join(self.app_dir, "tools", "cloudflared.exe"),
                 r"C:\Program Files (x86)\cloudflared\cloudflared.exe", r"C:\Program Files\cloudflared\cloudflared.exe",
                 os.path.join(self.app_dir, "tools", "cloudflared")]
        return next((c for c in cands if c and os.path.exists(c)), None)

    def status(self):
        alive = self.proc is not None and self.proc.poll() is None
        if self.proc is not None and not alive and self.state == "running":
            self.state, self.msg = "stopped", "The link stopped. Click Start WhatsApp link again."
        return {"installed": bool(self.exe()), "state": self.state if alive or self.state != "running" else "stopped",
                "url": self.url if alive else "", "msg": self.msg}

    def start(self, port, token=""):
        exe = self.exe()
        if not exe:
            self.state, self.msg = "missing", "cloudflared is not installed on this computer."
            return self.status()
        if self.proc and self.proc.poll() is None:
            return self.status()
        if token:   # fixed address (named tunnel set up once in Cloudflare; hostname points to http://127.0.0.1:<port>)
            args = [exe, "tunnel", "--no-autoupdate", "--protocol", "http2", "run", "--token", token]
        else:       # free quick link (address changes each time it starts)
            args = [exe, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", f"http://127.0.0.1:{port}"]
        flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     creationflags=flags)
        self.state, self.url, self.msg = "starting", "", "Starting…"

        def read():
            for line in self.proc.stdout:
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                if m and not self.url:
                    self.url = m.group(0)
                    self.msg = "Address received – connecting…"
                if self.url and not token and ("Registered tunnel connection" in line or "Connection registered" in line):
                    self.state, self.msg = "running", "Link is up."
                if token and ("Registered tunnel connection" in line or "Connection registered" in line):
                    self.state, self.msg = "running", "Fixed link is up."
            self.state = "stopped"
        threading.Thread(target=read, daemon=True).start()
        for _ in range(60):
            if self.state == "running":
                break
            time.sleep(0.5)
        return self.status()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.state, self.url, self.msg = "stopped", "", "Stopped."
        return self.status()
