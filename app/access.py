"""Access codes + WhatsApp Q&A for the Management MIS.

Everything here runs on this PC. WhatsApp (Meta Cloud API) is only the
channel: a message comes in, the answer is worked out from the local data
(the same Q&A engine as the dashboard) and only the answer text / chart image
goes back. Tally is never written to.

Rules
- One shared WhatsApp number. A *person* gets a unique access code that is
  tied to the companies ticked for them (1..N).
- The person sends the code once from their phone; that phone is then linked
  to the person. One code binds one phone. The same code from another phone
  is refused until the code is regenerated (which also unlinks the phone).
- A linked phone can only ever ask about that person's companies.
- Replies never say *why* a code failed (unknown / used / revoked look alike).
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import struct
import threading
import time
import zlib

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L
CODE_LEN = 10
BAD_CODE_LIMIT = 5            # wrong codes per phone ...
BAD_CODE_WINDOW = 3600        # ... per hour, then that phone is ignored for codes for the rest of the hour
Q_LIMIT, Q_WINDOW = 20, 600   # questions per phone per 10 minutes
SERVICE_WINDOW = 24 * 3600    # WhatsApp: free-form replies only within 24h of the user's last message

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, note TEXT DEFAULT '', code TEXT UNIQUE NOT NULL,
  phone TEXT, status TEXT NOT NULL DEFAULT 'waiting', created TEXT, linked_at TEXT, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS person_companies (
  person_id INTEGER NOT NULL, company_id INTEGER NOT NULL, company_name TEXT NOT NULL,
  PRIMARY KEY (person_id, company_id));
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, ts TEXT, person_id INTEGER, person TEXT, phone TEXT, event TEXT,
  question TEXT, companies TEXT, ok INTEGER, ms INTEGER, channel TEXT);
CREATE TABLE IF NOT EXISTS hits (phone TEXT, kind TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS ix_hits ON hits(phone, kind, ts);
CREATE TABLE IF NOT EXISTS seen (msg_id TEXT PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS last_in (phone TEXT PRIMARY KEY, ts REAL);
"""


def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def norm_phone(p):
    return re.sub(r"\D", "", str(p or ""))


def mask_phone(p):
    p = norm_phone(p)
    return ("+" + p[:2] + " ••••• " + p[-4:]) if len(p) >= 8 else ("•••" if p else "")


def mask_code(c):
    return (c[:2] + "•••••" + c[-2:]) if c else ""


def new_code():
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def pretty_code(c):
    return c[:5] + "-" + c[5:] if len(c) == CODE_LEN else c


def clean_code(text):
    """What the user typed -> candidate code (None if it does not look like one)."""
    t = re.sub(r"[\s\-_.]", "", (text or "").upper())
    t = re.sub(r"^(CODE|ACCESSCODE|MYCODEIS)", "", t)
    if len(t) == CODE_LEN and all(ch in ALPHABET for ch in t):
        return t
    return None


def looks_like_code(text):
    t = re.sub(r"[\s\-_.]", "", (text or "").upper())
    return 8 <= len(t) <= 14 and t.isalnum() and any(ch.isdigit() for ch in t) and " " not in (text or "").strip()


class Access:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.lock = threading.RLock()
        with self.conn() as c:
            c.executescript(SCHEMA)
            self._migrate(c)

    # Columns added after the first release. Added in place on start-up (ALTER TABLE ... ADD COLUMN):
    # nothing is dropped or rewritten, old rows simply get empty values.
    AUDIT_ADD = [("answer", "TEXT"), ("heard", "TEXT"), ("chart", "INTEGER DEFAULT 0"), ("mode", "TEXT"),
                 ("feedback", "TEXT"), ("role", "TEXT"), ("synced", "INTEGER DEFAULT 0")]

    def _migrate(self, c):
        have = {r[1] for r in c.execute("PRAGMA table_info(audit)")}
        for col, typ in self.AUDIT_ADD:
            if col not in have:
                c.execute(f"ALTER TABLE audit ADD COLUMN {col} {typ}")
        c.execute("CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit(ts)")
        c.execute("CREATE INDEX IF NOT EXISTS ix_audit_synced ON audit(synced)")

    def conn(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    # ------------------------------------------------------------ admin
    def people(self, reveal=False):
        with self.conn() as c:
            ps = [dict(r) for r in c.execute("SELECT * FROM people ORDER BY status='revoked', name COLLATE NOCASE")]
            cos = {}
            for r in c.execute("SELECT * FROM person_companies ORDER BY company_name"):
                cos.setdefault(r["person_id"], []).append({"id": r["company_id"], "name": r["company_name"]})
            tg = {}
            try:
                for r in c.execute("SELECT * FROM tg_users"):
                    r = dict(r)
                    tg.setdefault(r["person_id"], []).append(r)
            except sqlite3.OperationalError:          # Telegram never set up on this PC
                pass
        for p in ps:
            p["companies"] = cos.get(p["id"], [])
            p["phone_masked"] = mask_phone(p["phone"])
            # Telegram links: a user linked with this person's CURRENT code (a new code unlinks them)
            links = [u for u in tg.get(p["id"], []) if u.get("code") == p["code"] and p["status"] != "revoked"]
            p["telegram"] = [{"username": u.get("username") or "", "name": u.get("first_name") or "", "tg_id": u["tg_id"],
                              "linked_at": u.get("linked_at"), "last_seen": u.get("last_seen"), "brief": u.get("brief") or ""} for u in links]
            if links and p["status"] == "waiting":
                p["status"] = "connected"
            show = p["status"] == "waiting" or reveal
            p["code_shown"] = pretty_code(p["code"]) if show else mask_code(p["code"])
            p["code"] = pretty_code(p["code"]) if show else None
            if not reveal:
                p.pop("phone", None)
        return ps

    def _set_companies(self, c, pid, companies):
        c.execute("DELETE FROM person_companies WHERE person_id=?", (pid,))
        c.executemany("INSERT INTO person_companies VALUES (?,?,?)", [(pid, int(x["id"]), x["name"]) for x in companies])

    def add_person(self, name, companies, note=""):
        name = (name or "").strip()[:80]
        if not name:
            raise ValueError("Please type a name.")
        if not companies:
            raise ValueError("Tick at least one company.")
        with self.lock, self.conn() as c:
            for _ in range(20):
                code = new_code()
                if not c.execute("SELECT 1 FROM people WHERE code=?", (code,)).fetchone():
                    break
            cur = c.execute("INSERT INTO people(name,note,code,status,created) VALUES (?,?,?,?,?)",
                            (name, (note or "")[:200], code, "waiting", now_iso()))
            pid = cur.lastrowid
            self._set_companies(c, pid, companies)
            self._audit(c, pid, name, "", "person added", "", companies, 1)
        return pid, pretty_code(code)

    def update_person(self, pid, name=None, companies=None, note=None):
        with self.lock, self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
            if not p:
                raise ValueError("Person not found.")
            if name is not None and name.strip():
                c.execute("UPDATE people SET name=? WHERE id=?", (name.strip()[:80], pid))
            if note is not None:
                c.execute("UPDATE people SET note=? WHERE id=?", (note[:200], pid))
            if companies is not None:
                if not companies:
                    raise ValueError("Tick at least one company.")
                self._set_companies(c, pid, companies)
                self._audit(c, pid, p["name"], p["phone"] or "", "companies changed", "", companies, 1)

    def regenerate(self, pid):
        """New code; the old code stops working and any linked phone is unlinked."""
        with self.lock, self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
            if not p:
                raise ValueError("Person not found.")
            code = new_code()
            c.execute("UPDATE people SET code=?, phone=NULL, status='waiting', linked_at=NULL, revoked_at=NULL WHERE id=?", (code, pid))
            self._audit(c, pid, p["name"], p["phone"] or "", "new code (phone unlinked)", "", [], 1)
        return pretty_code(code)

    def revoke(self, pid):
        with self.lock, self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
            if not p:
                raise ValueError("Person not found.")
            c.execute("UPDATE people SET status='revoked', revoked_at=? WHERE id=?", (now_iso(), pid))
            self._audit(c, pid, p["name"], p["phone"] or "", "access stopped", "", [], 1)

    def unlink(self, pid):
        """Phone unlinked; the same code can be used once more (e.g. new phone)."""
        with self.lock, self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
            if not p:
                raise ValueError("Person not found.")
            c.execute("UPDATE people SET phone=NULL, linked_at=NULL, status=CASE WHEN status='revoked' THEN 'revoked' ELSE 'waiting' END WHERE id=?", (pid,))
            self._audit(c, pid, p["name"], p["phone"] or "", "phone unlinked", "", [], 1)

    def delete(self, pid):
        with self.lock, self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
            c.execute("DELETE FROM person_companies WHERE person_id=?", (pid,))
            c.execute("DELETE FROM people WHERE id=?", (pid,))
            if p:
                self._audit(c, pid, p["name"], p["phone"] or "", "person removed", "", [], 1)

    def note(self, event, detail="", companies=(), ok=True, channel="admin", pid=None, person=""):
        """A plain log row for owner actions (remote admin commands, licence, company removal)."""
        with self.lock, self.conn() as c:
            self._audit(c, pid, person, "", event, detail, list(companies), ok, 0, channel=channel)

    def drop_company(self, cid, name=""):
        """A company removed from the MIS: take it off every person's list (people keep their other companies)."""
        with self.lock, self.conn() as c:
            n = c.execute("DELETE FROM person_companies WHERE company_id=?", (int(cid),)).rowcount
            self._audit(c, None, "", "", "company removed from access lists", f"{n} person(s)", [name or str(cid)], 1)
        return n

    def audit_log(self, limit=200, hours=None, before=None):
        """Newest first (list of rows, as before)."""
        return self.audit_page(limit, hours, before)[0]

    def audit_page(self, limit=200, hours=None, before=None):
        """(rows newest first, more_older?). hours = only the last N hours; before = only rows older than this id ("Load older")."""
        q, a = "SELECT * FROM audit WHERE 1=1", []
        with self.conn() as c:
            if hours:
                q += " AND ts>=?"; a.append((dt.datetime.now() - dt.timedelta(hours=float(hours))).isoformat(timespec="seconds"))
            if before:                      # older than that row, by time (then id)
                b = c.execute("SELECT ts, id FROM audit WHERE id=?", (int(before),)).fetchone()
                if b:
                    q += " AND (ts<? OR (ts=? AND id<?))"; a += [b[0], b[0], b[1]]
            q += " ORDER BY ts DESC, id DESC LIMIT ?"; a.append(int(limit))
            rows = [dict(r) for r in c.execute(q, a)]
            if rows:
                l_ = rows[-1]
                more = c.execute("SELECT 1 FROM audit WHERE ts<? OR (ts=? AND id<?) LIMIT 1", (l_["ts"], l_["ts"], l_["id"])).fetchone() is not None
            else:
                cut = (dt.datetime.now() - dt.timedelta(hours=float(hours))).isoformat(timespec="seconds") if hours else None
                more = bool(cut) and c.execute("SELECT 1 FROM audit WHERE ts<? LIMIT 1", (cut,)).fetchone() is not None
        for r in rows:
            r["phone"] = mask_phone(r["phone"])
        return rows, more

    def prune(self, keep_days=90, keep_unsynced=True):
        """Local retention: rows older than keep_days are removed - but never rows that still wait for the
        Google Sheet copy (keep_unsynced) - so the Sheet is the long-term record."""
        keep_days = max(90, int(keep_days or 90))
        cut = (dt.datetime.now() - dt.timedelta(days=keep_days)).isoformat(timespec="seconds")
        with self.lock, self.conn() as c:
            n = c.execute("DELETE FROM audit WHERE ts<?" + (" AND synced=1" if keep_unsynced else ""), (cut,)).rowcount
        return n

    def log_answer(self, person_id, person, who, channel, question, companies, ok, ms, answer="", heard=None, chart=False, mode="text"):
        with self.lock, self.conn() as c:
            self._audit(c, person_id, person, who, "question", question, companies, ok, ms, channel=channel,
                        answer=answer, heard=heard, chart=chart, mode=mode)

    # ------------------------------------------------------------ internals
    def _audit(self, c, pid, person, phone, event, question, companies, ok, ms=0, channel="admin",
               answer=None, heard=None, chart=False, mode=None):
        """One log row. The FULL question, voice transcript and reply text are kept (no cut-off) so a wrong
        answer can be reviewed later; role = the person's note (e.g. CFO) at the time."""
        names = ", ".join(x["name"] if isinstance(x, dict) else str(x) for x in companies)
        if event == "question" and not mode:
            mode = "text"                  # rows from before the 22 Nov update have mode NULL ("answer not recorded")
        role = ""
        if pid:
            r = c.execute("SELECT note FROM people WHERE id=?", (pid,)).fetchone()
            role = (r[0] if r else "") or ""
        c.execute("INSERT INTO audit(ts,person_id,person,phone,event,question,companies,ok,ms,channel,answer,heard,chart,mode,role,synced) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                  (now_iso(), pid, person, norm_phone(phone), event, (question or "")[:20000], names, int(bool(ok)), int(ms), channel,
                   answer, heard, int(bool(chart)), mode, role))

    def _hits(self, c, phone, kind, window):
        t = time.time()
        c.execute("DELETE FROM hits WHERE ts<?", (t - 2 * 86400,))
        return c.execute("SELECT COUNT(*) FROM hits WHERE phone=? AND kind=? AND ts>?", (phone, kind, t - window)).fetchone()[0]

    def person_by_phone(self, phone):
        with self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE phone=? AND status='linked'", (phone,)).fetchone()
            if not p:
                return None
            p = dict(p)
            p["companies"] = [dict(r) for r in c.execute("SELECT company_id AS id, company_name AS name FROM person_companies WHERE person_id=?", (p["id"],))]
            return p

    def try_link(self, phone, code):
        """Returns the person dict on success, None otherwise (reason is never shown to the user)."""
        with self.lock, self.conn() as c:
            p = c.execute("SELECT * FROM people WHERE code=?", (code,)).fetchone()
            if not p or p["status"] == "revoked":
                return None, "unknown or stopped code"
            if p["phone"] and p["phone"] != phone:
                return None, "code already used by another phone"
            other = c.execute("SELECT id, name FROM people WHERE phone=? AND status='linked' AND id<>?", (phone, p["id"])).fetchone()
            if other:   # one phone = one person: the new code replaces the old link
                c.execute("UPDATE people SET phone=NULL, status='waiting', linked_at=NULL WHERE id=?", (other["id"],))
                self._audit(c, other["id"], other["name"], phone, "phone moved to another code", "", [], 1, channel="whatsapp")
            c.execute("UPDATE people SET phone=?, status='linked', linked_at=? WHERE id=?", (phone, now_iso(), p["id"]))
        return self.person_by_phone(phone), "linked"


# ======================================================================= replies
class Bot:
    """Turns one incoming WhatsApp message into reply messages.
    ask(question, company_ids) -> the local Q&A answer dict (same as /api/ask).
    companies() -> [{id, name, short}] of companies in the MIS (only used to match names inside the person's own list)."""

    def __init__(self, access, ask, companies, voice=None, brand="MIS Tool", chart_png=None):
        self.A, self.ask, self.companies, self.voice, self.brand = access, ask, companies, voice, brand
        self.chart_png = chart_png

    # ---- helpers
    @staticmethod
    def short(name):
        n = re.sub(r"\s*-\s*\(from.*$", "", name or "").strip()
        n = re.sub(r"\b(PRIVATE|PVT\.?)\s+(LIMITED|LTD\.?)\b|\bLIMITED\b|\bLTD\.?\b", "", n, flags=re.I).strip(" -.,")
        return " ".join(w.capitalize() if w.isupper() and len(w) > 3 else w for w in n.split())

    def _scope(self, person, q):
        """Which of the person's companies the question is about. Only the person's own
        companies are ever considered, so other company names cannot widen the scope."""
        mine = person["companies"]
        if len(mine) == 1:
            return mine, q, False
        words = lambda s: set(re.findall(r"[a-z0-9]{3,}", s.lower()))
        common = set.intersection(*[words(self.short(c["name"])) for c in mine]) if mine else set()
        stop = {"and", "the", "pvt", "ltd", "limited", "private", "company", "infra"}
        ql = q.lower()
        picked, used = [], set()
        for c in mine:
            ws = [w for w in words(self.short(c["name"])) - common - stop if len(w) >= 4]
            hit = [w for w in ws if re.search(r"\b" + re.escape(w) + r"\b", ql)]
            if hit:
                picked.append(c); used |= set(hit)
        if picked and len(picked) < len(mine):
            q2 = q
            for w in used:
                q2 = re.sub(r"(?i)\b" + re.escape(w) + r"\b", " ", q2)
            q2 = re.sub(r"(?i)\b(for|of|in|at)\s*[:,-]?\s*$", "", re.sub(r"\s+", " ", q2)).strip(" :,-") or q
            return picked, q2, False
        return mine, q, True

    def help_text(self, person):
        names = [self.short(c["name"]) for c in person["companies"]]
        one = len(names) == 1
        lines = [f"*{self.brand}* – ask about {'your company' if one else 'your companies'}: " + ", ".join(names) + ".",
                 "", "Examples:", "• Cash and bank balance", "• Who owes us the most?", "• October expenses",
                 "• Profit till December", "• Sales vs last year"]
        if not one:
            lines += ["", f"Add a company name to ask about just one, e.g. “{names[0]} sales this month”. "
                          "Otherwise I answer for all of them together."]
        lines += ["", "Figures come from the books on the office computer."]
        return "\n".join(lines)

    def format_answer(self, r, person, scope, all_of_mine):
        if not r.get("ok"):
            sug = (r.get("suggestions") or [])[:3]
            return (r.get("headline") or "Sorry, I could not answer that.") + \
                   ("\n\nYou could try:\n" + "\n".join("• " + s for s in sug) if sug else "") + "\n\nSend *help* for examples."
        out = [r.get("headline") or r.get("title") or ""]
        names = [self.short(c["name"]) for c in scope]
        if len(person["companies"]) > 1:
            out.append(("_All your companies: " if all_of_mine else "_Company: ") + ", ".join(names) + "_")
        rows = r.get("rows") or []
        if rows and r.get("intent") != "help":
            out.append("")
            shown = 0
            for x in rows:
                if shown >= 14:
                    out.append(f"…and {len([y for y in rows if not y.get('heading')]) - shown} more")
                    break
                if x.get("heading"):
                    out.append(f"*{x.get('label','')}* – {x.get('fmt','')}")
                    continue
                lab = x.get("label", "")
                sub = x.get("sub") or ""
                tag = f" ({x['co']})" if x.get("co") and not x.get("grouped") and len(scope) > 1 else ""
                out.append(f"• {lab}{tag}: {x.get('fmt','')}" + (f" – {sub}" if sub and len(sub) < 40 else ""))
                shown += 1
        if r.get("note"):
            out += ["", "_" + str(r["note"])[:600].replace("_", " ") + "_"]
        fu = (r.get("followups") or [])[:3]
        if fu:
            out += ["", "Ask next: " + " · ".join(fu)]
        txt = "\n".join(out).strip()
        return txt[:3900]

    # ---- main entry
    def handle(self, phone, text=None, kind="text", audio=None, msg_id=None, ts=None, channel="whatsapp"):
        """Returns a list of replies: {"type":"text","body":...} or {"type":"image","png":bytes,"caption":...}."""
        A = self.A
        phone = norm_phone(phone)
        if not phone:
            return []
        with A.lock, A.conn() as c:
            if msg_id:
                if c.execute("SELECT 1 FROM seen WHERE msg_id=?", (msg_id,)).fetchone():
                    return []          # WhatsApp re-delivered the same message
                c.execute("INSERT INTO seen VALUES (?,?)", (msg_id, time.time()))
                c.execute("DELETE FROM seen WHERE ts<?", (time.time() - 7 * 86400,))
            c.execute("INSERT OR REPLACE INTO last_in VALUES (?,?)", (phone, time.time()))
        person = A.person_by_phone(phone)

        if kind == "audio":
            if not person:
                return [{"type": "text", "body": f"Hello! This is {self.brand}. Please *type* the access code you were given."}]
            t = None
            if self.voice and audio:
                try:
                    t = self.voice(audio)
                except Exception:
                    t = None
            if not t:
                return [{"type": "text", "body": "Sorry, I can't listen to voice notes yet. Please type your question, e.g. “October expenses”."}]
            text = t
        elif kind != "text":
            return [{"type": "text", "body": "Please send your question as a text message, e.g. “Who owes us the most?”."}]
        text = (text or "").strip()[:500]

        # ---- a code?
        code = clean_code(text)
        if code or (not person and looks_like_code(text)):
            with A.lock, A.conn() as c:
                if A._hits(c, phone, "badcode", BAD_CODE_WINDOW) >= BAD_CODE_LIMIT:
                    return [{"type": "text", "body": "Too many tries. Please wait an hour and try again, or ask for a new code."}]
            p, why = A.try_link(phone, code) if code else (None, "malformed")
            with A.lock, A.conn() as c:
                if not p:
                    c.execute("INSERT INTO hits VALUES (?,?,?)", (phone, "badcode", time.time()))
                    A._audit(c, None, "", phone, "code refused", "", [], 0, channel=channel)
                    return [{"type": "text", "body": "Sorry, that code didn't work. Please check it with the person who gave it to you and send it again."}]
                A._audit(c, p["id"], p["name"], phone, "phone linked", "", p["companies"], 1, channel=channel)
            names = [self.short(x["name"]) for x in p["companies"]]
            return [{"type": "text", "body": f"You're connected to *{self.brand}*. ✅\nYou can ask about: " + ", ".join(names) +
                     ".\n\nTry: “Cash and bank balance” or send *help* for more examples."}]

        if not person:
            return [{"type": "text", "body": f"Hello! This is *{self.brand}*.\nTo get started, please send the access code you were given (it looks like ABCDE-23456)."}]

        if re.fullmatch(r"(?i)\s*(help|hi|hello|hey|menu|start|\?|namaste)\s*[!.]*\s*", text):
            return [{"type": "text", "body": self.help_text(person)}]

        with A.lock, A.conn() as c:
            if A._hits(c, phone, "q", Q_WINDOW) >= Q_LIMIT:
                return [{"type": "text", "body": "You've asked a lot of questions in a short time. Please wait a few minutes and try again."}]
            c.execute("INSERT INTO hits VALUES (?,?,?)", (phone, "q", time.time()))

        scope, q, all_of_mine = self._scope(person, text)
        ids = [int(x["id"]) for x in scope]
        t0 = time.time()
        try:
            r = self.ask(q, ids)
        except Exception as ex:
            r = {"ok": False, "headline": "Sorry, something went wrong while working that out. Please try again in a minute."}
        ms = int((time.time() - t0) * 1000)
        body = self.format_answer(r, person, scope, all_of_mine)
        with A.lock, A.conn() as c:
            A._audit(c, person["id"], person["name"], phone, "question", text, scope, r.get("ok", False), ms, channel=channel,
                     answer=re.sub(r"[*_]", "", body), mode="text")
        out = [{"type": "text", "body": body}]
        ch = r.get("chart")
        if r.get("ok") and ch and ch.get("series") and self.chart_png and any(float(v or 0) for v in (ch["series"][0].get("data") or [])):
            try:
                png = self.chart_png(ch, r.get("title") or "")
                if png:
                    out.append({"type": "image", "png": png, "caption": (r.get("title") or "Chart")[:200]})
            except Exception:
                pass
        return out

    def in_window(self, phone):
        with self.A.conn() as c:
            r = c.execute("SELECT ts FROM last_in WHERE phone=?", (norm_phone(phone),)).fetchone()
        return bool(r and time.time() - r[0] < SERVICE_WINDOW)


# ======================================================================= webhook helpers
def verify_signature(app_secret, body, header):
    """Meta signs every webhook POST with X-Hub-Signature-256 = sha256=HMAC(app_secret, body)."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    mac = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, header[7:])


def parse_webhook(payload):
    """Meta webhook JSON -> list of {phone, kind, text, media_id, msg_id, ts}. Groups and statuses are ignored."""
    out = []
    for e in payload.get("entry", []) or []:
        for ch in e.get("changes", []) or []:
            v = ch.get("value", {}) or {}
            for m in v.get("messages", []) or []:
                if m.get("group_id") or (m.get("context") or {}).get("group_id"):
                    continue
                k = m.get("type")
                item = {"phone": m.get("from"), "msg_id": m.get("id"), "ts": m.get("timestamp"), "kind": k,
                        "text": None, "media_id": None}
                if k == "text":
                    item["text"] = (m.get("text") or {}).get("body", "")
                elif k == "button":
                    item["kind"], item["text"] = "text", (m.get("button") or {}).get("text", "")
                elif k == "interactive":
                    it = m.get("interactive") or {}
                    item["kind"] = "text"
                    item["text"] = (it.get("button_reply") or it.get("list_reply") or {}).get("title", "")
                elif k == "audio":
                    item["media_id"] = (m.get("audio") or {}).get("id")
                out.append(item)
    return out


# ======================================================================= chart -> PNG (no extra libraries)
FONT = {  # 5x7 bitmap font, rows top->bottom, 5 bits each
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    ".": "00000 00000 00000 00000 00000 01100 01100", "-": "00000 00000 00000 01110 00000 00000 00000",
    "'": "00100 00100 01000 00000 00000 00000 00000", " ": "00000 00000 00000 00000 00000 00000 00000",
    ",": "00000 00000 00000 00000 01100 00100 01000", "%": "11001 11010 00010 00100 01000 01011 10011",
    "A": "01110 10001 10001 11111 10001 10001 10001", "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01110 10001 10000 10000 10000 10001 01110", "D": "11110 10001 10001 10001 10001 10001 11110",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01111", "H": "10001 10001 10001 11111 10001 10001 10001",
    "I": "01110 00100 00100 00100 00100 00100 01110", "J": "00111 00010 00010 00010 00010 10010 01100",
    "K": "10001 10010 10100 11000 10100 10010 10001", "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001", "N": "10001 10001 11001 10101 10011 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 10001 10001 01010 00100",
    "W": "10001 10001 10001 10101 10101 10101 01010", "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100", "Z": "11111 00001 00010 00100 01000 10000 11111",
}


def _amt(v):
    a = abs(v)
    # words, never CR / L / K (read as credit / unclear): "2.5 CRORE", "3.8 LAKH", "45,000"
    s = f"{a / 1e7:.1f} CRORE" if a >= 1e7 else f"{a / 1e5:.1f} LAKH" if a >= 1e5 else f"{a:,.0f}"
    return ("-" if v < 0 else "") + s


def chart_png(ch, title="", W=900, H=520):
    """Simple bar chart PNG in the dashboard's colours (green, red for negatives, grey for others)."""
    labels = [str(x) for x in ch.get("labels", [])]
    vals = [float(v or 0) for v in (ch.get("series") or [{}])[0].get("data", [])]
    n = len(vals)
    if not n:
        return None
    hl = set(ch.get("highlight") or [])
    px = bytearray(b"\xff\xff\xff" * W * H)

    def rect(x0, y0, x1, y1, col):
        x0, x1 = max(0, int(min(x0, x1))), min(W, int(max(x0, x1)))
        y0, y1 = max(0, int(min(y0, y1))), min(H, int(max(y0, y1)))
        row = bytes(col) * (x1 - x0)
        for y in range(y0, y1):
            i = (y * W + x0) * 3
            px[i:i + len(row)] = row

    def text(s, cx, y, col, sc=2):
        s = s.upper()
        w = len(s) * 6 * sc - sc
        x = int(cx - w / 2)
        x = max(4, min(W - w - 4, x))
        for ch_ in s:
            g = FONT.get(ch_, FONT[" "]).split()
            for r_, bits in enumerate(g):
                for c_, b in enumerate(bits):
                    if b == "1":
                        rect(x + c_ * sc, y + r_ * sc, x + (c_ + 1) * sc, y + (r_ + 1) * sc, col)
            x += 6 * sc

    INK, MUT, GRN, PALE, RED, AX = (18, 20, 23), (98, 104, 114), (14, 124, 90), (205, 226, 216), (184, 58, 39), (218, 214, 205)
    top, bot, lab_h = 70, 60, 22
    mx, mn = max(vals + [0]), min(vals + [0])
    rng = (mx - mn) or 1
    plot_t, plot_b = top + lab_h, H - bot - (lab_h if mn < 0 else 0)
    Y = lambda v: plot_t + (mx - v) / rng * (plot_b - plot_t)
    if title:
        t = re.sub(r"[^A-Za-z0-9 .,'%-]", "", title)[:60]
        text(t, W / 2, 22, INK, 2)
    gw = (W - 40) / n
    bw = min(gw * 0.6, 90)
    rect(20, Y(0), W - 20, Y(0) + 2, AX)
    for i, v in enumerate(vals):
        x = 20 + i * gw + (gw - bw) / 2
        on = (labels[i] in hl) if hl else True
        col = RED if v < 0 else (GRN if on else PALE)
        y0, y1 = sorted((Y(0), Y(v)))
        rect(x, y0, x + bw, max(y1, y0 + 2), col)
        if v:
            ly = int(y0 - 22) if v >= 0 else int(y1 + 8)
            text(_amt(v), x + bw / 2, ly, RED if v < 0 else INK, 2)
        text(labels[i].replace("’", "'")[:7], x + bw / 2, H - bot + 18, MUT, 2)
    raw = b"".join(b"\x00" + bytes(px[y * W * 3:(y + 1) * W * 3]) for y in range(H))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
