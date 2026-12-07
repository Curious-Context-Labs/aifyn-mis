# -*- coding: utf-8 -*-
"""Office-network access (WORKPLAN P5-2). Off by default: config.json "lan_access": false (or env MIS_LAN_ACCESS=1).

When the owner switches it on (and restarts), the dashboard also listens on the office network. Someone on another
computer signs in with their access code (from the Access page) and an office PIN the owner sets for them there;
they see only the new dashboard (/v2) and only the companies on their access list. Every admin page and every
change (POST) stays on this computer only. Sessions live in memory (12 hours; a restart signs everyone out).
PINs are stored as salted PBKDF2 hashes in data/lan_pins.json."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import access as AC

SESSION_S = 12 * 3600
FAILS_MAX, FAILS_WINDOW_S = 5, 15 * 60
COOKIE = "mis_lan"
LOCAL_PEERS = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
# GET paths someone on the office network may open (after /api/v2/<x> -> /api/<x>); each is limited to the person's
# companies through web_core.cids_from / visible_companies or a check in Routes._lan
GET_PATHS = {"/v2", "/v2/", "/new", "/api/meta", "/api/aging", "/api/attention", "/api/overview", "/api/mgmt",
             "/api/mgmt/is", "/api/mgmt/bs", "/api/mgmt/ratios", "/api/mgmt/forecast", "/api/v2/mgmt/ratios",
             "/api/v2/mgmt/forecast", "/api/mgmt/stock", "/api/ux/brief", "/api/ux/parties", "/api/ux/parties/list",
             "/api/ux/party", "/api/ux/movers", "/api/ux/alerts", "/api/drill", "/api/list", "/api/ledger",
             "/api/bridge", "/api/search", "/api/sample_questions", "/api/ask", "/api/sync/status",
             "/api/voice/status"}


def enabled(cfg):
    v = os.environ.get("MIS_LAN_ACCESS")
    if v is not None:
        return v.strip() in ("1", "true", "yes", "on")
    return bool(cfg.get("lan_access"))


def is_local(peer):
    return (peer or "") in LOCAL_PEERS


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()


class Lan:
    def __init__(self, access, pins_path, clock=time.time):
        self.access, self.path, self.clock = access, pins_path, clock
        self._sessions, self._fails, self._lock = {}, {}, threading.Lock()

    # ------------------------------------------------ PINs (set by the owner on the Access page)
    def _pins(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def set_pin(self, pid, pin):
        pin = (pin or "").strip()
        if not re.fullmatch(r"\d{4,8}", pin):
            raise ValueError("The PIN must be 4 to 8 digits.")
        salt = secrets.token_hex(16)
        with self._lock:
            d = self._pins()
            d[str(int(pid))] = f"{salt}${_hash(pin, salt)}"
            self._save(d)
            self._sessions = {t: s for t, s in self._sessions.items() if s[0] != int(pid)}

    def clear_pin(self, pid):
        with self._lock:
            d = self._pins()
            d.pop(str(int(pid)), None)
            self._save(d)
            self._sessions = {t: s for t, s in self._sessions.items() if s[0] != int(pid)}

    def has_pin(self, pid):
        return str(int(pid)) in self._pins()

    # ------------------------------------------------ people
    def _person(self, pid=None, code=None):
        with self.access.conn() as c:
            p = c.execute("SELECT * FROM people WHERE " + ("id=?" if pid is not None else "code=?"),
                          (pid if pid is not None else code,)).fetchone()
            if not p or p["status"] == "revoked":
                return None
            cos = [r[0] for r in c.execute("SELECT company_id FROM person_companies WHERE person_id=?", (p["id"],))]
        return {"id": p["id"], "name": p["name"], "companies": cos}

    # ------------------------------------------------ sessions
    def login(self, code, pin, ip):
        """A session token, or raises ValueError (the reason shown is the same for a wrong code or PIN)."""
        now = self.clock()
        with self._lock:
            f = [t for t in self._fails.get(ip, []) if now - t < FAILS_WINDOW_S]
            self._fails[ip] = f
            if len(f) >= FAILS_MAX:
                raise PermissionError("Too many tries. Please wait 15 minutes.")
        cc = AC.clean_code(code)
        p = self._person(code=cc) if cc else None
        stored = self._pins().get(str(p["id"])) if p else None
        ok = False
        if stored and "$" in stored:
            salt, h = stored.split("$", 1)
            ok = hmac.compare_digest(_hash((pin or "").strip(), salt), h)
        if not ok or not p["companies"]:
            with self._lock:
                self._fails.setdefault(ip, []).append(now)
            raise ValueError("That access code and PIN don't match.")
        tok = secrets.token_urlsafe(32)
        with self._lock:
            self._fails.pop(ip, None)
            self._sessions = {t: s for t, s in self._sessions.items() if s[1] > now}
            self._sessions[tok] = (p["id"], now + SESSION_S)
        return tok

    def person(self, token):
        """The signed-in person {id, name, companies} for a session token, else None (revoked people are out)."""
        with self._lock:
            s = self._sessions.get(token or "")
            if not s or s[1] <= self.clock():
                self._sessions.pop(token or "", None)
                return None
        return self._person(pid=s[0])

    def logout(self, token):
        with self._lock:
            self._sessions.pop(token or "", None)


def cookie_token(headers):
    for part in (headers.get("Cookie") or headers.get("cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v
    return ""


def set_cookie(token, max_age=SESSION_S):
    return ("Set-Cookie", f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}")


LOGIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>MIS Tool by AiFyn - sign in</title>
<style>body{font:15px system-ui,sans-serif;margin:0;background:#f6f5f1;color:#121417;display:flex;min-height:100vh;
align-items:center;justify-content:center}form{background:#fff;padding:28px;border-radius:12px;width:min(340px,90vw);
box-shadow:0 1px 3px #0002}h1{font-size:19px;margin:0 0 4px}p{color:#626872;margin:0 0 18px}label{display:block;
margin:12px 0 4px}input{width:100%;box-sizing:border-box;padding:9px 10px;font-size:15px}button{margin-top:18px;
width:100%;padding:10px;font-size:15px}#msg{color:#b83a27;min-height:1.2em;margin-top:10px}</style></head>
<body><form id="f"><h1>MIS Tool by AiFyn</h1><p>Sign in with your access code and office PIN.</p>
<label for="code">Access code</label><input id="code" autocomplete="username" required>
<label for="pin">PIN</label><input id="pin" type="password" inputmode="numeric" autocomplete="current-password" required>
<button>Sign in</button><div id="msg"></div></form>
<script>
document.getElementById("f").onsubmit=async e=>{e.preventDefault();const m=document.getElementById("msg");m.textContent="";
 const r=await fetch("/api/lan/login",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({code:document.getElementById("code").value,pin:document.getElementById("pin").value})});
 const d=await r.json().catch(()=>({}));if(r.ok&&d.ok){location.replace("/v2")}else{m.textContent=d.error||"Could not sign in."}};
</script></body></html>"""
TO_LOGIN_HTML = '<!doctype html><meta charset="utf-8"><script>location.replace("/login")</script><a href="/login">Sign in</a>'
