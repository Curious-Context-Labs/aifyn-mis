# -*- coding: utf-8 -*-
"""Owner tools that live ONLY on this PC (no outside server, nothing sent anywhere except the
optional Google Sheet copy the owner sets up himself):

  * licence switch      on / off / until YYYY-MM-DD  (data/owner_settings.json)
  * remote-admin owner  Telegram user id(s) allowed to run admin commands
  * activity log        retention (90+ days) and the person label shown on screens / in the Sheet
  * Google Sheet backup each activity row is POSTed to an Apps Script web app the owner deploys
                        (URL + shared secret typed on the setup page, kept in data/owner_settings.json)
  * daily brief         the plain one-line-per-figure summary sent on Telegram
"""
import datetime as dt
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import consent
import outbound

DEFAULTS = {
    "owner_ids": [],
    "licence": {"state": "on", "until": "", "changed_at": ""},
    "sheet": {"url": "", "secret": "", "enabled": False},
    "retention_days": 90,
    "brief": {"default": "morning", "morning": "09:00", "evening": "19:00"},
    "hide_names": False,        # log shows each person as on the People tab ("Name · note"); the owner is always "Owner"
    "owner_names": [],          # the owner's name(s) as typed on the People tab; such people show as "Owner"
}
PAUSED_MSG = ("This service is paused at the moment. Please contact your administrator. "
              "Your data is safe – nothing has been deleted.")
# Sheet columns (Apps Script version 3): Date, Time, Person and Role separate, time taken in seconds. Newest rows on top.
SHEET_COLS = ["Date", "Time", "Person", "Role", "Company", "Channel", "Question", "Heard (voice)", "Answer", "OK", "Time taken (s)", "Feedback"]
SHEET_COLS_V2 = ["Date", "Time", "Person (role)", "Company", "Channel", "Question", "Heard (voice)", "Answer", "OK", "Time taken (s)", "Feedback"]
SHEET_VERSION = 3
SHEET_COLS_V1 = ["Time", "Person (role)", "Company", "Channel", "Question", "Heard (voice)", "Answer", "OK", "ms", "Feedback"]
CELL_MAX = 45000            # Google Sheets allows 50,000 characters in a cell; longer text continues in extra cells


def _secs(ms):
    """ms -> seconds for the Sheet: 1 decimal, 2 decimals under a second (never shows 0 for a real answer)."""
    x = int(ms or 0) / 1000.0
    return round(x, 2 if x < 1 else 1) if not (0 < x < 0.01) else 0.01

def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def split_cell(s, n=CELL_MAX):
    s = "" if s is None else str(s)
    return [s[i:i + n] for i in range(0, len(s), n)] or [""]


class Ops:
    def __init__(self, data_dir, access=None, log=None):
        self.dir = data_dir
        self.path = os.path.join(data_dir, "owner_settings.json")
        self.A = access
        self.lock = threading.RLock()
        self._log = log or (lambda *a: None)
        self.sheet_st = {"state": "not set up", "last_ok": "", "last_error": "", "last_error_at": "", "sent": 0, "pending": 0}
        self.wake, self.stop_ev, self.thread = threading.Event(), threading.Event(), None
        self._fail = 0
        self._sync_lock = threading.Lock()      # the regular sync and "Rebuild Sheet" never run at the same time
        self.script_version = None              # Apps Script version (1 = old, 2 = Date/Time + newest on top, 3 = Person/Role)

    # ------------------------------------------------------------ settings file
    def load(self):
        with self.lock:
            try:
                s = json.load(open(self.path, encoding="utf-8"))
            except Exception:
                s = {}
        out = json.loads(json.dumps(DEFAULTS))
        for k, v in s.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k].update(v)
            else:
                out[k] = v
        return out

    def save(self, s):
        with self.lock:
            os.makedirs(self.dir, exist_ok=True)
            tmp = self.path + ".tmp"
            json.dump(s, open(tmp, "w", encoding="utf-8"), indent=1)
            os.replace(tmp, self.path)
            self._owner_mtime = "unset"         # owner_names() reads the new file next time

    def update(self, fn):
        with self.lock:
            s = self.load()
            fn(s)
            self.save(s)
            return s

    # ------------------------------------------------------------ licence (local switch)
    issued = None          # licence.IssuedLicence (WORKPLAN P2-5), set by the app; None = local switch only

    def licence(self, today=None):
        today = today or dt.date.today()
        if self.issued is not None:
            import licence as LIC
            return LIC.combine(self._local_licence(today), self.issued.status(today))
        return self._local_licence(today)

    def _local_licence(self, today):
        L = self.load()["licence"]
        st, until = (L.get("state") or "on"), (L.get("until") or "")
        active = st == "on" or (st == "until" and bool(until) and today.isoformat() <= until)
        if st == "until":
            text = f"active until {until}" if active else f"ended on {until}"
        else:
            text = "active" if active else "paused"
        return {"state": st, "until": until, "active": active, "text": text, "changed_at": L.get("changed_at", "")}

    def set_licence(self, arg):
        """'on' | 'off' | 'until YYYY-MM-DD' -> (ok, message)."""
        a = (arg or "").strip().lower()
        m = re.fullmatch(r"until\s+(\d{4}-\d{2}-\d{2})", a)
        if a in ("on", "off"):
            val = {"state": a, "until": ""}
        elif m:
            try:
                dt.date.fromisoformat(m.group(1))
            except ValueError:
                return False, "That date is not valid. Use /licence until YYYY-MM-DD"
            val = {"state": "until", "until": m.group(1)}
        else:
            return False, "Use /licence on, /licence off or /licence until YYYY-MM-DD"
        val["changed_at"] = now_iso()
        self.update(lambda s: s.__setitem__("licence", val))
        return True, "Licence is now " + self.licence()["text"] + "."

    # ------------------------------------------------------------ remote admin owner
    def owner_ids(self):
        out = []
        for x in self.load().get("owner_ids") or []:
            try:
                out.append(int(x))
            except (TypeError, ValueError):
                pass
        return out

    def is_owner(self, tg_id):
        try:
            return int(tg_id) in self.owner_ids()
        except (TypeError, ValueError):
            return False

    def set_owner_ids(self, text, current=""):
        """Owner Telegram user id(s), typed on the setup page of THIS PC. Changing an id that is already set
        needs one of the current ids typed again (a simple guard against a slip of the hand)."""
        ids = [int(x) for x in re.findall(r"\d{5,15}", str(text or ""))]
        have = self.owner_ids()
        if have and not any(str(h) == re.sub(r"\D", "", str(current or "")) for h in have):
            return False, "To change the owner id, type the current owner id as well."
        self.update(lambda s: s.__setitem__("owner_ids", ids))
        return True, ("Owner Telegram id saved." if ids else "Owner id cleared – remote admin is off.")

    # ------------------------------------------------------------ activity log helpers
    def retention_days(self):
        try:
            return max(90, int(self.load().get("retention_days") or 90))
        except (TypeError, ValueError):
            return 90

    OWNER_NOTES = ("master code",)

    def owner_names(self):
        """The owner's name(s), lower case, from "owner_names" in data/owner_settings.json (default: none).
        Read again only when the file changes, because the log asks once per row."""
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            m = None
        if getattr(self, "_owner_mtime", "unset") != m:
            raw = self.load().get("owner_names") or []
            self._owner_names = {re.sub(r"\s+", " ", str(x)).strip().lower() for x in raw if str(x).strip()}
            self._owner_mtime = m
        return self._owner_names

    def people_map(self):
        """{person id: (name, note)} exactly as on the Access page's People tab (current values)."""
        if not self.A:
            return {}
        try:
            with self.A.conn() as c:
                return {int(i): (n or "", t or "") for i, n, t in c.execute("SELECT id, name, note FROM people")}
        except Exception:
            return {}

    def is_owner_person(self, name, note):
        n = re.sub(r"\s+", " ", (name or "")).strip().lower()
        t = re.sub(r"\s+", " ", (note or "")).strip().lower()
        return n in self.owner_names() or t in self.OWNER_NOTES

    def who(self, r, names=None, people=None):
        """Label for a log row on screens and in the Sheet: the person as listed on the People tab,
        "Name · note" (e.g. "Asha Rao · CFO"). The owner (a name in owner_names, or note "Master Code") is
        always shown as "Owner" - never by name. With "hide names" on, only the note is shown."""
        hide = self.load().get("hide_names") if names is None else (not names)
        ch, pid = r.get("channel") or "", r.get("person_id")
        if ch == "dashboard":
            return "Dashboard (this PC)"
        if ch in ("admin", "") and not pid:
            return "Owner (this PC)"
        if ch == "telegram-admin":
            return "Owner (Telegram)"
        if not pid:
            return "Unknown sender"
        if people is None:
            people = self.people_map()
        name, note = people.get(int(pid), (r.get("person") or "", r.get("role") or ""))
        name, note = (name or "").strip(), (note or "").strip()
        if self.is_owner_person(name, note):
            return "Owner"
        if hide:
            return note or "Person"
        return " · ".join(x for x in (name, note) if x) or "Person"

    def who_parts(self, r, people=None):
        """(Person, Role) for the Sheet's two columns. Owner -> ('Owner', 'Owner'); dashboard -> ('Dashboard (this PC)', '');
        no person -> ('Unknown sender', ''). With "hide names" on the name is not sent: ('(name hidden)', note)."""
        ch, pid = r.get("channel") or "", r.get("person_id")
        if ch == "dashboard":
            return "Dashboard (this PC)", ""
        if (ch in ("admin", "") and not pid) or ch == "telegram-admin":
            return "Owner", "Owner"
        if not pid:
            return "Unknown sender", ""
        if people is None:
            people = self.people_map()
        name, note = people.get(int(pid), (r.get("person") or "", r.get("role") or ""))
        name, note = (name or "").strip(), (note or "").strip()
        if self.is_owner_person(name, note):
            return "Owner", "Owner"
        if self.load().get("hide_names"):
            return "(name hidden)", note
        return name or "Person", note

    def prune(self):
        if not self.A:
            return 0
        # rows not yet copied to the Google Sheet are never removed (without a Sheet nothing is deleted)
        n = self.A.prune(self.retention_days(), keep_unsynced=True)
        if n:                                   # remembered: "Rebuild Sheet" would no longer have these rows to re-send
            self.update(lambda s: s.__setitem__("pruned_total", int(s.get("pruned_total") or 0) + int(n)))
        return n

    # ------------------------------------------------------------ Google Sheet backup
    @staticmethod
    def _url_ok(u):
        if re.match(r"^https://script\.google\.com/macros/s/[\w-]+/exec$", u or ""):
            return True
        return bool(os.environ.get("MIS_SHEET_ALLOW_LOCAL")) and re.match(r"^http://127\.0\.0\.1:\d+/", u or "")

    def sheet_public(self):
        s = self.load()["sheet"]
        u = s.get("url") or ""
        st = dict(self.sheet_st)
        st["last_ok"] = st.get("last_ok") or s.get("last_ok") or ""
        if self.A:
            try:
                with self.A.conn() as c:
                    st["pending"] = c.execute("SELECT COUNT(*) FROM audit WHERE COALESCE(synced,0)=0").fetchone()[0]
            except Exception:
                pass
        return {"enabled": bool(s.get("enabled")), "url_set": bool(u), "secret_set": bool(s.get("secret")),
                "url_hint": (re.sub(r"^(https?://[^/]+).*$", r"\1", u) + "/…" + u[-9:]) if u else "", **st}

    def set_sheet(self, url=None, secret=None, enabled=None, clear=False):
        def f(s):
            sh = s["sheet"]
            if clear:
                sh.update(url="", secret="", enabled=False)
                return
            if url:
                sh["url"] = url.strip()
            if secret:
                sh["secret"] = secret.strip()
            if enabled is not None:
                sh["enabled"] = bool(enabled)
        if url and not self._url_ok(url.strip()):
            return False, "That doesn't look like an Apps Script web app address (it ends with /exec)."
        if secret is not None and secret and len(secret.strip()) < 8:
            return False, "Please use a secret of at least 8 characters."
        self.update(f)
        s = self.load()["sheet"]
        if s.get("enabled") and not (s.get("url") and s.get("secret")):
            self.update(lambda x: x["sheet"].__setitem__("enabled", False))
            return False, "Saved, but the backup stays off until both the web app address and the secret are filled in."
        self.wake.set()
        return True, "Saved."

    @staticmethod
    def _date_time(ts):
        """'2026-11-22T08:06:41' -> ('22-Nov-2026', '08:06:41') (times are this computer's clock = IST)."""
        try:
            t = dt.datetime.fromisoformat(str(ts)[:19])
            return t.strftime("%d-%b-%Y"), t.strftime("%H:%M:%S")
        except Exception:
            return str(ts or ""), ""

    def sheet_row(self, r, people=None, version=SHEET_VERSION):
        who = self.who(r, people=people)
        q = (r.get("question") or "") if r.get("event") == "question" else (r.get("event") or "")
        ans = (r.get("answer") or "") + (" [chart sent]" if r.get("chart") else "")
        ok = "yes" if r.get("ok") else "no"
        if version == 1:                      # old Apps Script: one Time column and ms
            cells = [r.get("ts") or "", who, r.get("companies") or "", r.get("channel") or "", q, r.get("heard") or "",
                     ans, ok, int(r.get("ms") or 0), r.get("feedback") or ""]
            cols = SHEET_COLS_V1
        elif version == 2:                    # Apps Script v2: one "Person (role)" column
            d, t = self._date_time(r.get("ts"))
            cells = [d, t, who, r.get("companies") or "", r.get("channel") or "", q, r.get("heard") or "",
                     ans, ok, _secs(r.get("ms")), r.get("feedback") or ""]
            cols = SHEET_COLS_V2
        else:
            d, t = self._date_time(r.get("ts"))
            pn, rl = self.who_parts(r, people=people)
            cells = [d, t, pn, rl, r.get("companies") or "", r.get("channel") or "", q, r.get("heard") or "",
                     ans, ok, _secs(r.get("ms")), r.get("feedback") or ""]
            cols = SHEET_COLS
        out, extra = [], []
        for i, v in enumerate(cells):
            if isinstance(v, str) and len(v) > CELL_MAX:
                parts = split_cell(v)
                out.append(parts[0])
                extra += [f"[{cols[i]} continued] " + p for p in parts[1:]]
            else:
                out.append(v)
        return out + extra

    def post(self, rows, timeout=30, action="add", part=None, version=None):
        s = self.load()["sheet"]
        if not (s.get("url") and s.get("secret")):
            return False, "not set up"
        if not consent.allowed("sheet"):          # P2-2: nothing is sent without the owner's consent
            return False, "not ticked in Owner settings (what is sent off this PC)"
        v = version or self.script_version or SHEET_VERSION
        hdr = SHEET_COLS_V1 if v == 1 else SHEET_COLS_V2 if v == 2 else SHEET_COLS
        payload = {"secret": s["secret"], "header": hdr, "rows": rows, "version": min(v, SHEET_VERSION), "action": action}
        if part is not None:
            payload["part"] = part
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(s["url"], data=body, headers={"Content-Type": "application/json"})
        try:
            with outbound.urlopen("sheet", req, timeout=timeout) as resp:     # Apps Script answers via a redirect; urllib follows it
                txt = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return False, f"HTTP {e.code}"
        except Exception as e:
            return False, f"{type(e).__name__}: {str(e)[:120]}"
        try:
            j = json.loads(txt)
        except Exception:
            return False, "the web app did not answer with OK (check it is deployed for 'Anyone')"
        if not j.get("ok"):
            return False, str(j.get("error") or "refused")[:160]
        self.script_version = int(j.get("version") or 1)       # old scripts do not say their version
        self.sheet_st["script_version"] = self.script_version
        return True, f"{j.get('added', len(rows))} row(s) added"

    def check_script(self):
        """Ask the web app which script version it runs (an old script just answers OK without a version)."""
        if self.script_version is None:
            # header of the OLD layout: an old script writes it into an empty sheet; the new script ignores it
            ok, msg = self.post([], action="ping", version=1)
            if not ok:
                return False, msg
        return True, self.script_version

    def test_row(self):
        self.script_version = None                # re-check: the script may just have been updated
        ok, msg = self.check_script()
        if not ok:
            self.sheet_st.update(last_error=msg, last_error_at=now_iso())
            return ok, msg
        if self.script_version == 1:
            row = [now_iso(), "Test row", "", "setup page", "Test row from the MIS Tool – you can delete this line", "", "", "yes", 0, ""]
        elif self.script_version == 2:
            d, t = self._date_time(now_iso())
            row = [d, t, "Test row", "", "setup page", "Test row from the MIS Tool – you can delete this line", "", "", "yes", 0, ""]
        else:
            d, t = self._date_time(now_iso())
            row = [d, t, "Test row", "", "", "setup page", "Test row from the MIS Tool – you can delete this line", "", "", "yes", 0, ""]
        ok, msg = self.post([row])
        if ok:
            self._synced_ok()
        else:
            self.sheet_st.update(last_error=msg, last_error_at=now_iso())
        return ok, msg

    def sync_once(self, limit=200):
        with self._sync_lock:
            return self._sync_once(limit)

    def _sync_once(self, limit=200):
        """Send rows not yet in the Sheet, oldest first; mark them synced only when the web app said OK."""
        s = self.load()["sheet"]
        if not (self.A and s.get("enabled") and s.get("url") and s.get("secret")):
            self.sheet_st["state"] = "off" if s.get("url") else "not set up"
            return 0
        with self.A.conn() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM audit WHERE COALESCE(synced,0)=0 ORDER BY id LIMIT ?", (limit,))]
        if not rows:
            self.sheet_st.update(state="up to date")
            return 0
        pm = self.people_map()
        ok, msg = self.check_script()
        if ok:
            ok, msg = self.post([self.sheet_row(r, people=pm, version=self.script_version) for r in rows])
        if not ok:
            self._fail += 1
            self.sheet_st.update(state="waiting to retry", last_error=msg, last_error_at=now_iso())
            raise RuntimeError(msg)
        self._fail = 0
        with self.A.lock, self.A.conn() as c:
            c.executemany("UPDATE audit SET synced=1 WHERE id=?", [(r["id"],) for r in rows])
        self.sheet_st["sent"] += len(rows)
        self.sheet_st.update(state="up to date")
        self._synced_ok()
        return len(rows)

    def _synced_ok(self):
        t = now_iso()
        self.sheet_st.update(last_ok=t, last_error="", last_error_at="")
        try:                                   # kept across restarts for the "last synced" line on the Access page
            self.update(lambda s: s["sheet"].__setitem__("last_ok", t))
        except Exception:
            pass

    def rebuild(self, force=False, batch=200):
        """'Rebuild Sheet from MIS log': the web app empties its data rows, then every row in this computer's
        log is sent again with today's labels (Name · note / Owner, answers, time taken). Needs Apps Script v2."""
        s = self.load()
        sh = s["sheet"]
        if not (self.A and sh.get("url") and sh.get("secret")):
            return {"ok": False, "error": "The Google Sheet backup is not set up yet."}
        if int(s.get("pruned_total") or 0) and not force:
            return {"ok": False, "need_force": True,
                    "error": f"{s['pruned_total']} old row(s) were already removed from this computer after being backed up; "
                             "a rebuild would remove them from the Sheet too."}
        with self._sync_lock:
            self.script_version = None
            ok, v = self.check_script()
            if not ok:
                return {"ok": False, "error": f"Could not reach the web app: {v}"}
            if v < 2:
                return {"ok": False, "error": "Your Apps Script is the old version. Replace it with the new script "
                                              "(see the guide, 'Update the script'), then try again."}
            with self.A.conn() as c:
                top = c.execute("SELECT COALESCE(MAX(id),0) FROM audit").fetchone()[0]
            # oldest first by time (ids are not always in time order); each batch is inserted on top,
            # so the newest row ends up just under the header
            with self.A.conn() as c:
                ids = [r[0] for r in c.execute("SELECT id FROM audit WHERE id<=? ORDER BY ts, id", (top,))]
            pm, part, sent = self.people_map(), 0, 0
            for i in range(0, max(len(ids), 1), batch):
                chunk = ids[i:i + batch]
                with self.A.conn() as c:
                    rows = [dict(r) for r in c.execute(
                        "SELECT * FROM audit WHERE id IN (%s)" % ",".join("?" * len(chunk)), chunk)] if chunk else []
                order = {k: n for n, k in enumerate(chunk)}
                rows.sort(key=lambda r: order[r["id"]])
                part += 1
                ok, msg = self.post([self.sheet_row(r, people=pm, version=self.script_version) for r in rows], action="rebuild", part=part)
                if not ok:
                    self.sheet_st.update(last_error=msg, last_error_at=now_iso())
                    return {"ok": False, "error": f"Stopped after {sent} row(s): {msg}. Run the rebuild again.", "sent": sent}
                if rows:
                    with self.A.lock, self.A.conn() as c:
                        c.executemany("UPDATE audit SET synced=1 WHERE id=?", [(r["id"],) for r in rows])
                    sent += len(rows)
            self._synced_ok()
        self.wake.set()                          # rows that arrived meanwhile go with the next regular sync
        return {"ok": True, "sent": sent, "message": f"Sheet rebuilt: {sent} row(s), newest on top."}

    def start(self, every=60):
        if self.thread and self.thread.is_alive():
            return
        self.every = every

        def loop():
            last_prune = 0
            while not self.stop_ev.is_set():
                wait = self.every
                try:
                    while self.sync_once() >= 200:          # catch up in batches
                        pass
                except Exception:
                    wait = min(15 * 60, 30 * (2 ** min(self._fail, 5)))   # retry queue: 1, 2, 4 ... 15 min
                if time.time() - last_prune > 6 * 3600:
                    try:
                        self.prune()
                    except Exception:
                        pass
                    last_prune = time.time()
                self.wake.wait(wait)
                self.wake.clear()
        self.thread = threading.Thread(target=loop, name="sheet-backup", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_ev.set()
        self.wake.set()


# ---------------------------------------------------------------- daily brief
def brief_block(an, co, day, today, fmt, last_sync=None):
    """One company, one line per figure. CC / OD and loans are their own lines - never netted into cash."""
    cid = [int(co["id"])]
    pl = an.pl(cid, day, day)
    col = an.collections(cid, day, day)[0]
    pay = an.supplier_payments(cid, day, day)[0]
    p = an.positions(cid, day)
    L = [f"<b>{co['name']}</b>",
         f"Sales: {fmt(pl['sales'])}",
         f"Purchases: {fmt(pl['purchases'])}",
         f"Collected from customers: {fmt(col)}",
         f"Paid to suppliers: {fmt(pay)}",
         f"Debtors (total): {fmt(p['receivables']['total'])}",
         f"Creditors (total): {fmt(p['payables']['total'])}",
         f"Cash in hand: {fmt(p['cash_bank']['cash_in_hand'])}",
         f"Bank balance: {fmt(p['cash_bank']['bank'])}",
         *([f"Fixed deposits: {fmt(p['fixed_deposits']['total'])} (separate)",
            f"Cash, bank &amp; FDs: {fmt(p['cash_bank_fd']['total'])}"
            + (f" (of which lien-marked {fmt(p['fixed_deposits']['lien_total'])})" if p['fixed_deposits']['lien_total'] >= 0.5 else "")]
           if p.get("fixed_deposits") and p["fixed_deposits"]["total"] >= 0.5 else []),
         f"Loans: {fmt(p['loans_taken']['total'])}",
         f"CC / OD used: {fmt(p['od']['total'])} (separate, not deducted from cash)"]
    ls = None
    try:
        ls = dt.datetime.fromisoformat(last_sync).date() if last_sync else None
    except ValueError:
        ls = None
    if ls is None or ls < today:
        L.append(f"⚠ Tally last updated {ls.strftime('%d %b %Y') if ls else 'never'} – later entries are not included.")
    return "\n".join(L)


def brief_text(an, companies, when, today, fmt, last_sync=None, esc=lambda s: s):
    """when = 'morning' (yesterday's figures) or 'evening' (today's)."""
    day = today - dt.timedelta(days=1) if when == "morning" else today
    head = f"<b>Daily brief – {day.strftime('%a %d %b %Y')}</b>" + (" (yesterday)" if when == "morning" else " (today so far)")
    blocks = [head]
    for co in companies:
        try:
            blocks.append(brief_block(an, {"id": co["id"], "name": esc(co["name"])}, day, today, fmt, (last_sync or {}).get(int(co["id"]))))
        except Exception as ex:
            blocks.append(f"<b>{esc(co['name'])}</b>\nCould not work this out ({type(ex).__name__}).")
    blocks.append("<i>Send /brief off to stop these, /brief morning, /brief evening or /brief both to choose.</i>")
    return blocks
