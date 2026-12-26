# -*- coding: utf-8 -*-
"""Telegram channel for the MIS Tool (demo / day-to-day Q&A on the phone).

How it works
- Runs inside mis.py in a background thread, ONLY when a bot token is configured
  (data/telegram_token.txt, or the MIS_TELEGRAM_TOKEN environment variable).
- Uses Telegram's long polling (getUpdates) over plain HTTPS. Nothing listens for
  inbound connections: no webhook, no public URL, no open port, no tunnel.
- A message comes in -> the answer is worked out on this PC by the same Q&A engine
  as the dashboard's Ask bar -> only the answer text / chart image goes back.
  Tally is never touched; the books never leave the PC.
- Access: the same access codes as the Access page (access.py). A Telegram user is
  linked to a person by sending that person's code once; they can then ask only
  about that person's companies. Unknown users get a polite "send your access code".
- Network drops, Telegram outages and bad updates are retried / skipped; nothing in
  here can stop the MIS itself.
- The token is never printed, logged or shown back (errors are scrubbed).
"""
import datetime as dt
import html
import io
import json
import os
import queue
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import access as AC
import consent
import ops as OPS
import outbound
from mis_engine import inr, inr_full, inr_unit, amount_unit   # one money format: crore / lakh, never Cr / L / K

DEFAULT_API = "https://api.telegram.org"
TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,64}$")
MAX_MSG = 3800                 # Telegram's limit is 4096 characters; leave room for tags
POLL_TIMEOUT = 25
REPEAT_WINDOW = 30          # same question / button from the same person within this many seconds is answered once
BRIEF_SEND_HOURS = 3        # a brief is sent once, any time in the 3 hours after its slot (PC asleep at 9:00 -> 9:40 is fine)
ADMIN_CMDS = ("/admin", "/people", "/add", "/assign", "/unassign", "/remove", "/status", "/licence", "/license",
              "/colist", "/removecompany")
MAX_VOICE_BYTES = 10 * 1024 * 1024
BRAND = "MIS Tool"
BRAND_LONG = "MIS Tool by AiFyn"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tg_users (
  tg_id INTEGER PRIMARY KEY, chat_id INTEGER, person_id INTEGER NOT NULL, code TEXT NOT NULL,
  selected TEXT, linked_at TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS tg_state (k TEXT PRIMARY KEY, v TEXT);
"""


def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=False)


def bold_md(s):
    """Engine headlines mark the key figure as *this* (WhatsApp style) -> HTML bold, everything else escaped."""
    return re.sub(r"\*([^*\n]{1,200})\*", r"<b>\1</b>", esc(s))


def plain_md(s):
    return re.sub(r"\*([^*\n]{1,200})\*", r"\1", str(s or ""))


def scrub(text, token=None):
    """Never let a token reach a log line, a status line or a reply."""
    t = str(text or "")
    if token:
        t = t.replace(token, "***")
    return re.sub(r"\d{5,15}:[A-Za-z0-9_-]{30,64}", "***", t)


# ======================================================================= token
class TokenStore:
    def __init__(self, path):
        self.path = path

    def source(self):
        if (os.environ.get("MIS_TELEGRAM_TOKEN") or "").strip():
            return "environment variable"
        return "file" if self._file() else None

    def _file(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def get(self):
        return (os.environ.get("MIS_TELEGRAM_TOKEN") or "").strip() or self._file()

    def save(self, token):
        token = (token or "").strip()
        if not TOKEN_RE.match(token):
            raise ValueError("That does not look like a Telegram bot token (it looks like 123456789:AA… from @BotFather).")
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(token)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def clear(self):
        try:
            os.remove(self.path)
        except OSError:
            pass


class TgError(Exception):
    def __init__(self, code, desc, retry_after=None):
        super().__init__(f"{code}: {desc}")
        self.code, self.desc, self.retry_after = code, desc, retry_after


# ======================================================================= HTTP
class Api:
    """Tiny Bot API client on urllib (standard library only)."""

    def __init__(self, token_fn, base_fn):
        self.token_fn, self.base_fn = token_fn, base_fn

    def _url(self, method, token=None):
        return f"{self.base_fn().rstrip('/')}/bot{token or self.token_fn()}/{method}"

    def call(self, method, params=None, files=None, timeout=30, token=None):
        tok = token or self.token_fn()
        if not tok:
            raise TgError(0, "no token")
        # P2-2: nothing is sent without the owner's consent (getMe only checks a token and sends no business data)
        if method != "getMe" and not consent.allowed("telegram"):
            raise TgError(0, "the owner has not ticked Telegram in Owner settings")
        if files:
            body, ctype = _multipart(params or {}, files)
        else:
            body, ctype = json.dumps(params or {}).encode("utf-8"), "application/json"
        req = urllib.request.Request(self._url(method, tok), data=body, headers={"Content-Type": ctype})
        try:
            with outbound.urlopen("telegram", req, timeout=timeout, check_consent=method != "getMe") as r:
                d = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            try:
                d = json.loads(ex.read().decode("utf-8"))
            except Exception:
                raise TgError(ex.code, scrub(ex.reason, tok))
        if not d.get("ok"):
            p = d.get("parameters") or {}
            raise TgError(d.get("error_code") or 0, scrub(d.get("description") or "error", tok), p.get("retry_after"))
        return d.get("result")

    def download(self, file_path, timeout=60):
        tok = self.token_fn()
        if not consent.allowed("telegram"):
            raise TgError(0, "the owner has not ticked Telegram in Owner settings")
        url = f"{self.base_fn().rstrip('/')}/file/bot{tok}/{urllib.parse.quote(file_path)}"
        with outbound.urlopen("telegram", url, timeout=timeout) as r:
            return r.read(MAX_VOICE_BYTES + 1)


def _multipart(fields, files):
    b = "----mis" + uuid.uuid4().hex
    out = io.BytesIO()
    for k, v in fields.items():
        if v is None:
            continue
        if not isinstance(v, str):
            v = json.dumps(v)
        out.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    for k, (fname, data, ctype) in files.items():
        out.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\nContent-Type: {ctype}\r\n\r\n'.encode("utf-8"))
        out.write(data)
        out.write(b"\r\n")
    out.write(f"--{b}--\r\n".encode("utf-8"))
    return out.getvalue(), "multipart/form-data; boundary=" + b


# ======================================================================= formatting (phone chat look)
# One answer = ONE message: bold headline with the figure, a short change line, the company in italics,
# then plain one-line rows "name — amount" (no monospace tables, no footnotes), and the follow-up
# questions as buttons under the message. Charts follow as a photo with a short caption.
NAME_W = 30                    # a party / item name longer than this is shortened with …
LIST_MAX = 8                   # rows shown in a list; the rest -> "+N more · see dashboard"
GROUP_MAX = 5                  # rows per company when several companies are listed
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
EMOJI = {"sales": "💰", "purchases": "🛒", "cash_bank": "💰", "receivables": "📥", "overdue": "⏰", "payables": "📤",
         "profit": "📈", "pl": "📈", "expenses": "💸", "ratio": "📐", "ratios": "📐", "compare": "⚖️", "items_top": "📦",
         "items": "📦", "party": "📒", "ledger": "📒", "summary": "📊", "collections": "📥", "payments": "📤",
         "forecast": "🔮", "loans": "📄", "advances": "🤝", "gst": "🧾", "trend": "📊", "fds": "🏛"}
NOT_RANKED = {"cashflow", "profit", "pl", "compare", "ratio", "ratios", "summary", "cash_bank", "forecast", "party", "ledger", "help"}
# notes that only explain the method (kept on the dashboard, left out on the phone)
NOTE_DROP = re.compile(r"^(sales|purchases) = net of|^from the item lines|^ageing is fifo|^indicative|^all \d+ cash|^data up to|"
                       r"÷|^cash & bank = |^figures? (are|is) |^as billed|^net of ", re.I)
_SUFFIX = re.compile(r"\s*(\((P|PVT|I)\)\s*LTD\.?|\bPVT\.?\s*LTD\.?|\bPRIVATE\s+LIMITED\b|\bPVT\.?\s+LIMITED\b|\bLIMITED\b|\bLTD\.?|"
                     r"\bL\.?L\.?P\.?(?=\s|$|\))|\((DR|CR)\.?\)|\(I\)|\bPVT\.?(?=\s*$))", re.I)


def _cut(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1].rstrip(" ,.-(") + "…"


_ACCT = re.compile(r"\s*\(?\s*\b(A/?C|ACCOUNT|ACCT)\.?\s*(NO|NUMBER)?\.?\s*[:#-]?\s*(\d[\d\s-]{5,})\)?\s*$", re.I)


def acct_digits(s):
    m = _ACCT.search(" ".join(str(s or "").split()))
    return re.sub(r"\D", "", m.group(3))[-4:] if m else ""


def short_name(s, n=NAME_W, keep_acct=False):
    """'SUPERMAX DRUGS AND PHARMACEUTICALS (P) LTD.' -> 'SUPERMAX DRUGS AND…' (legal suffixes, (DR.) and long
    account-number tails dropped; '(CC ACCOUNT)' -> '(CC)'; cut at a word boundary)."""
    s0 = " ".join(plain_md(str(s or "")).split())
    tail = acct_digits(s0)
    s1 = _ACCT.sub("", s0) or s0
    s1 = re.sub(r"\((CC|OD|C\.C\.|O\.D\.)\s*(ACCOUNT|A/C|ACCT)\.?\)", r"(\1)", s1, flags=re.I)
    s1 = _SUFFIX.sub("", s1)
    s1 = re.sub(r"\(\s*\)", "", s1)
    s1 = " ".join(s1.split()).strip(" ,.-&") or s0
    if keep_acct and tail:
        s1 += f" ·{tail}"
    return _cut_word(s1, n)


def _cut_word(s, n):
    """Cut to n characters, at the last word boundary when that keeps most of the name."""
    if len(s) <= n:
        return s
    c = s[: n - 1]
    sp = c.rfind(" ")
    if sp >= n - 7:                       # a word boundary close to the limit: cut there
        c = c[:sp]
    c = re.sub(r"\s+(AND|OF|&|THE|-)$", "", c.rstrip(" ,.-(&/"), flags=re.I)
    return c.rstrip(" ,.-(&/") + "…"


def short_co(name, n=34):
    """Company line: the name as in Tally without the ' - (from 1-Apr-24)' style period tags."""
    s = re.sub(r"\s*-\s*\((from [^)]*|\d{4}-\d{2,4})\)", "", str(name or "")).strip()
    return _cut(s or str(name or ""), n)


def co_tag(name):
    """Very short company tag for a row of a multi-company list: first word, e.g. 'Epsilon'."""
    w = re.split(r"[\s(]+", short_co(name))[0] if name else ""
    return _cut(w.capitalize() if w.isupper() else w, 10)


def short_period(s):
    s = str(s or "")
    # keep the year in every period name ("FY 26-27 to 20 Nov"), only shorter
    s = re.sub(r"\bthis FY \(FY \d{2}(\d{2})-(\d{2}),? till (\d{1,2} \w{3}) \d{4}\)", r"FY \1-\2 to \3", s)
    s = re.sub(r"\bFY \d{2}(\d{2})-(\d{2}),? \(?till (\d{1,2} \w{3}) \d{4}\)?", r"FY \1-\2 to \3", s)
    s = re.sub(r"\bFY (\d{2})(\d{2})-(\d{2}) \(books till (\d{1,2} \w{3}) (\d{2})?(\d{2})\)", r"FY \2-\3 (books till \4 \6)", s)
    s = re.sub(r"\b(in )?(the )?same period last year \(FY \d{2}(\d{2})-(\d{2})\)", r"\1same period FY \3-\4", s)
    s = re.sub(r"\bthis month \((\w{3}) (\d{4})\)", r"\1 \2", s)
    for i, m in enumerate(MONTHS):
        s = re.sub(rf"\b{m} (\d{{4}})\b", rf"{m[:3]} \1", s)
    return s


LINE_PX = 315                  # text width of a Telegram bubble on a ~390 px phone at the default font


def _vw(t):
    """Rough on-screen width (px) of text in Telegram's default 16 px font."""
    w = 0.0
    for ch in str(t or ""):
        w += (10.6 if ch.isupper() else 9.0 if ch.isdigit() else 8.0 if ch.islower() else 4.2 if ch in " .,:;'|()/-·" else
              16.0 if ch in "—…%" else 10.0)
    return w


NAME_MIN = 26                  # never shorter than this many characters (a readable name beats a perfect line)


def fit_name(name, room, keep_acct=False):
    """Shorten a (suffix-stripped) name to fit `room` px, but keep at least NAME_MIN characters;
    cuts at a word boundary."""
    s = short_name(name, 80, keep_acct=keep_acct)
    if _vw(s) <= room or len(s) <= NAME_MIN:
        return s
    n = len(s)
    while n > NAME_MIN and _vw(s[:n] + "…") > room:
        n -= 1
    return _cut_word(s, max(n, NAME_MIN) + 1)


def _amount_only(fmt, section=None):
    f = str(fmt or "").strip()
    return f[1:] if section == "od" and f.startswith("-") else f


def line(label, fmt, n=None, tag=None, section=None, keep=False, keep_acct=False):
    """One row on ONE line: '1. name — <b>₹33.14 L</b>' (the name is shortened to fit a phone line).
    keep=True: a statement line (P&L, ratio parts) – the label is kept, only very long ones are cut."""
    amt = _amount_only(fmt, section)
    pre = f"{n}. " if n else ""
    t = f" · {tag}" if tag else ""
    label = str(label or "")
    total = False
    if keep:
        total = label.startswith("= ")
        label = re.sub(r"^[=+\-]\s+", "", label)
        lab = _cut(plain_md(label), 40)
    else:
        lab = fit_name(label, max(110, LINE_PX - _vw(pre) - _vw(" — ") - _vw(amt) * 1.07 - _vw(t)), keep_acct=keep_acct)
    t = f" · <i>{esc(tag)}</i>" if tag else ""
    # non-breaking spaces glue the last word of the name, the dash and the amount together, so on a
    # narrow phone the line may wrap inside the name but the amount never lands alone on the next line
    nb, amt_nb = "\u00a0", esc(amt).replace(" ", "\u00a0")
    if total:
        return f"<b>{esc(lab)}{nb}—{nb}{amt_nb}</b>"
    return f"{pre}{esc(lab)}{nb}—{nb}<b>{amt_nb}</b>{t}"


def _bold_parts(h):
    return [(m.start(), m.end(), m.group(1)) for m in re.finditer(r"\*([^*\n]{1,200})\*", h or "")]


def headline_lines(r):
    """Engine headline -> (bold first line with the figure, short second line or '')."""
    h = str(r.get("headline") or r.get("title") or "").strip()
    intent = r.get("intent") or ""
    em = EMOJI.get(intent, "📌")
    bp = _bold_parts(h)
    title = str(r.get("title") or "")
    per = (r.get("period") or {}).get("label") or ""
    if intent == "cash_bank" and bp:
        pre = h[:bp[0][0]].rstrip(" :")
        return f"{em} <b>{esc(short_period(pre))}: {esc(bp[0][2])}</b>", ""
    if intent == "fds" and bp:              # 'Fixed deposits today: ₹X' + cash & bank / lien on the second line
        pre = h[:bp[0][0]].rstrip(" :")
        t = r.get("totals") or {}
        sub = f"Cash &amp; bank {esc(inr(t.get('cash_bank') or 0))}"
        if (t.get("fd_lien") or 0) >= 0.5:
            sub += f" · lien-marked 🔒 {esc(inr(t['fd_lien']))}"
        return f"{em} <b>{esc(short_period(pre))}: {esc(bp[0][2])}</b>", sub
    if len(bp) > 1 or (bp and not re.search(r"\d", bp[0][2])):
        # several figures (compare, snapshot, items) or a name in bold (ledger): the title as the headline
        top = title or plain_md(h[:bp[0][0]])
        top = re.sub(r"\s+-\s+", " · ", short_period(top), count=1)
        rest = ""
        if intent == "compare":
            rest = h[bp[-1][1]:].strip(" -–:")
        elif not re.search(r"\d", bp[0][2]) and len(bp) == 1:       # ledger: '*NAME*: ₹0 - holds our advance ...'
            top = title or bp[0][2]
            rest = h[bp[0][1]:].strip(" -–:")
        elif intent not in ("summary", "items_top", "items") and len(bp) == 1:
            rest = plain_md(h)
        return f"{em} <b>{esc(top)}</b>", bold_md(short_period(rest))
    if not bp:
        return f"{em} <b>{esc(short_period(plain_md(h)))}</b>", ""
    s, e, fig = bp[0]
    pre = h[:s].rstrip(" :")
    metric = None
    if per and pre.endswith(per):
        metric = pre[: -len(per)].strip(" :")
    elif per and per.replace(",", "") in pre.replace(",", ""):
        metric = pre.replace(",", "")[: pre.replace(",", "").index(per.replace(",", ""))].strip(" :")
    first = f"{metric} · {short_period(per)}" if metric else short_period(pre)
    rest = h[e:].strip()
    rest = re.sub(r"^[-–:]\s*", "", rest)
    if rest.startswith("(") and rest.endswith(")"):
        rest = rest[1:-1]
    rest = re.sub(r"\s*\(bank comfort:[^()]*(\([^()]*\)[^()]*)*\)", "", rest)       # the comfort band is in the note line
    rest = re.sub(r";\s*", " · ", rest)
    return f"{em} <b>{esc(first)}: {esc(fig)}</b>", bold_md(short_period(rest))


def _note(r):
    n = plain_md(str(r.get("note") or "")).strip()
    if not n or NOTE_DROP.search(n):
        return ""
    if r.get("intent") in ("receivables", "payables"):
        n = re.sub(r"\s*Ageing \(FIFO\):.*$", "", n).strip()
    n = re.split(r"(?<=[.!])\s(?=[A-Z])", n)[0]
    n = re.sub(r"^Separately,\s*", "", n)
    n = n.replace("(not netted above)", "(not netted)")
    n = re.sub(r"^1 (customer|supplier)s (have|hold)", lambda m: f"1 {m.group(1)} " + ("has" if m.group(2) == "have" else "holds"), n)
    n = n[:1].upper() + n[1:]
    return _cut(n, 150)


def _ageing(r):
    m = re.search(r"Ageing \(FIFO\):\s*0-30 d (₹[\d.,]+(?: crore| lakh)?), 31-90 d (₹[\d.,]+(?: crore| lakh)?), over 90 d (₹[\d.,]+(?: crore| lakh)?)",
                  str(r.get("note") or ""))
    return (f"⏳ Over 90 days: <b>{esc(m.group(3))}</b>\n0–30 d {esc(m.group(1))} · 31–90 d {esc(m.group(2))}") if m else ""


def _ranked(r, rows):
    if (r.get("intent") or "") in NOT_RANKED or len(rows) < 3:
        return False
    vals = [abs(float(x.get("value") or 0)) for x in rows if isinstance(x.get("value"), (int, float))]
    return len(vals) == len(rows) and all(a >= b - 0.5 for a, b in zip(vals, vals[1:]))


FD_MAX = 8      # FD lines shown in a cash answer (the rest are summed in the FD total)


def _cash_lines(r, multi):
    """Cash & bank: every account on its own line, under cash / banks / CC-OD / loans; totals in bold, never netted."""
    rows = [x for x in (r.get("rows") or []) if isinstance(x, dict)]
    tiles = {t.get("label"): t for t in (r.get("summary_tiles") or [])}
    by = {"cash": [], "bank": [], "od": [], "fd": []}
    cbfd = None
    loans = None
    for x in rows:
        s = x.get("section")
        if x.get("heading"):
            if s == "loans":
                loans = x
            elif s == "cbfd":
                cbfd = x
            continue
        if s in by:
            by[s].append(x)
    head = {"cash": ("💵", "Cash in hand", (tiles.get("Cash in hand") or {}).get("fmt")),
            "bank": ("🏦", "Banks", (tiles.get("Bank") or {}).get("fmt")),
            "od": ("💳", "CC/OD used — not deducted", (tiles.get("CC / OD used") or {}).get("fmt"))}
    seen = {}
    for x in rows:
        if not x.get("heading"):
            k = (short_name(x.get("label"), 80), x.get("co"))
            seen[k] = seen.get(k, 0) + 1
    dup = lambda x: seen.get((short_name(x.get("label"), 80), x.get("co")), 0) > 1       # noqa: E731
    out = []
    for s in ("cash", "bank"):
        if by[s]:
            em, cap, tot = head[s]
            out += ["", f"{em} <b>{cap}" + (f" — {esc(tot)}" if tot else "") + "</b>"]
            out += [line(x.get("label"), x.get("fmt"), tag=co_tag(x.get("co")) if multi and x.get("co") else None, keep_acct=dup(x)) for x in by[s]]
    tot = (tiles.get("Total cash & bank") or {}).get("fmt") or r.get("fmt")
    if tot:
        out += ["", f"<b>= Cash &amp; bank {esc(tot)}</b>"]
    fdt = (tiles.get("Fixed deposits") or {}).get("fmt")
    if by["fd"] and fdt:                       # beside cash & bank, never inside it
        out += ["", f"🏛 <b>Fixed deposits — {esc(fdt)}</b> <i>(separate)</i>"]
        shown = by["fd"][:FD_MAX]
        out += [line(x.get("label"), x.get("fmt") + (" 🔒" if x.get("lien") else ""), tag=co_tag(x.get("co")) if multi and x.get("co") else None, keep_acct=True)
                for x in shown]
        if len(by["fd"]) > len(shown):
            out.append(f"<i>… +{len(by['fd']) - len(shown)} more FDs</i>")
        if cbfd:
            tl = (r.get("totals") or {}).get("fd_lien") or 0
            out += ["", f"<b>= Cash, bank &amp; FDs {esc(cbfd.get('fmt'))}</b>"]
            if tl >= 0.5:
                out.append(f"<i>of which lien-marked 🔒 {esc(inr(tl))}</i>")
    if by["od"]:
        em, cap, t = head["od"]
        out += ["", f"{em} <b>{cap}" + (f" — {esc(t)}" if t else "") + "</b>"]
        out += [line(x.get("label"), x.get("fmt"), tag=co_tag(x.get("co")) if multi and x.get("co") else None, section="od", keep_acct=dup(x))
                for x in by["od"]]
    if loans:
        out += ["", f"📄 <b>Loans taken — {esc(loans.get('fmt'))}</b> <i>(separate)</i>"]
    return out


def _items_tidy(r, rows):
    """Item lists: amount only on the line (quantity is on the dashboard) and a brand word that every
    item starts with ('EPSILON+ …') left out, so the item names fit."""
    if (r.get("intent") or "") not in ("items_top", "items") or not rows:
        return rows
    out = [dict(x, fmt=str(x.get("fmt") or "").split(" · ")[0]) for x in rows]
    first = [str(x.get("label") or "").split(" ", 1) for x in out]
    w0 = first[0][0] if first and len(first[0]) > 1 else None
    if w0 and len(out) >= 3 and sum(1 for f in first if len(f) > 1 and f[0] == w0) >= 0.8 * len(out):
        out = [dict(x, label=(f[1] if len(f) > 1 and f[0] == w0 else x.get("label"))) for x, f in zip(out, first)]
    return out


def _list_lines(r, multi, gmax=None):
    gmax = gmax or GROUP_MAX
    rows = [x for x in (r.get("rows") or []) if isinstance(x, dict)]
    if not rows or r.get("intent") == "help":
        return []
    out = []
    grouped = any(x.get("heading") for x in rows)
    if grouped:
        groups, cur = [], None
        for x in rows:
            if x.get("heading"):
                cur = [x, []]
                groups.append(cur)
            elif cur is None:
                cur = [None, [x]]
                groups.append(cur)
            else:
                cur[1].append(x)
        for h, items in groups:
            if h is not None and h.get("section") == "cbfd":       # combined total line (cash & bank + FDs)
                out += ["", f"<b>= Cash, bank &amp; FDs {esc(h.get('fmt'))}</b>"]
                tl = (r.get("totals") or {}).get("fd_lien") or 0
                if tl >= 0.5:
                    out.append(f"<i>of which lien-marked 🔒 {esc(inr(tl))}</i>")
                continue
            if h is not None:
                lab = short_co(h.get("label"), 30) if h.get("co") else short_name(h.get("label"), 30)
                out += ["", f"🏢 <b>{esc(lab)}" + (f" — {esc(h.get('fmt'))}" if h.get("fmt") else "") + "</b>"]
            rk = _ranked(r, items)
            items = _items_tidy(r, items)
            for i, x in enumerate(items[:gmax]):
                out.append(line(x.get("label"), str(x.get("fmt") or "") + (" 🔒" if x.get("lien") else ""), n=i + 1 if rk else None,
                                **({"keep_acct": True} if r.get("intent") == "fds" else {})))     # FDs: the account number is the name
            if len(items) > gmax:
                out.append(f"<i>+{len(items) - gmax} more · see dashboard</i>")
        return out
    rt = r.get("rows_title")
    if rt and r.get("intent") not in ("ratio", "ratios"):
        out += ["", f"<b>{esc(short_period(str(rt)))}</b>"]
    else:
        out.append("")
    rk = _ranked(r, rows)
    stmt = (r.get("intent") or "") in NOT_RANKED
    rows = _items_tidy(r, rows)
    cap = 14 if stmt else LIST_MAX
    for i, x in enumerate(rows[:cap]):
        lab = str(x.get("label") or "")
        if r.get("intent") == "cashflow":       # "Operating expenses (salary, rent, etc.)" -> "Operating expenses"
            lab = re.sub(r"\s*\((?!not deducted).*\)\s*$", "", lab)
            m = re.match(r"on (\d{1,2} \w{3})", str(x.get("sub") or ""))
            if x.get("section") in ("open", "close") and m:
                lab += f" ({m.group(1)})"
        if r.get("intent") in ("ratio", "ratios"):
            lab = re.sub(r"^(Numerator|Denominator):\s*", "", lab)
        out.append(line(lab, x.get("fmt"), n=i + 1 if rk else None, tag=co_tag(x.get("co")) if multi and x.get("co") else None, keep=stmt))
    if len(rows) > cap:
        out.append(f"<i>+{len(rows) - cap} more · see dashboard</i>")
    return out


def render(r, scope_names, heard=None, asked=None):
    """Engine answer -> (message HTML, follow-up questions for buttons)."""
    L = []
    if heard:
        L.append(f"🎙 <i>You asked: “{esc(_cut(heard, 120))}”</i>")
    elif asked:
        L.append(f"<i>You asked: “{esc(_cut(asked, 120))}”</i>")
    if not r.get("ok"):
        L.append("🤔 <b>" + esc(_cut(plain_md(r.get("headline") or "Sorry, I could not answer that."), 160)).rstrip(":") + "</b>")
        L.append("Tap a question below, or send /ideas.")
        return "\n".join(L), [str(s) for s in (r.get("suggestions") or [])[:3]]
    h1, h2 = headline_lines(r)
    L.append(h1)
    if h2:
        L.append(_cut(h2, 300) if "<" not in h2 else h2)
    multi = len(scope_names) > 1
    if scope_names:
        L.append("<i>" + esc(f"{len(scope_names)} companies" if multi else short_co(scope_names[0], 60)) + "</i>")
    for i, dl in enumerate(r.get("dates_short") or r.get("dates") or []):      # "As on <date>" / "Period: ..", "Last entry in Tally: ..", stale note
        L.append(("🗓 " if i == 0 else "") + "<i>" + esc(_cut(str(dl), 900)) + "</i>")
    if r.get("intent") == "cash_bank":
        L += _cash_lines(r, multi)
    else:
        ll = _list_lines(r, multi)
        g = GROUP_MAX                # many companies: fewer rows per company so the reply stays ONE message
        while g > 2 and len("\n".join(L + ll)) > MAX_MSG - 400:
            g -= 1
            ll = _list_lines(r, multi, gmax=g)
        L += ll
        ag = _ageing(r)
        if ag:
            L += ["", ag]
    n = _note(r)
    if n:
        L += ["", "<i>" + esc(n) + "</i>"]
    while L and L[-1] == "":
        L.pop()
    return "\n".join(L), [str(f) for f in (r.get("followups") or [])[:3]]


def answer_blocks(r, scope_names, all_selected=None):
    """Kept for callers of the old API: the new single message as one block."""
    return [("p", render(r, scope_names)[0])]


def pack(blocks, limit=MAX_MSG):
    """Blocks -> messages under Telegram's limit. A long answer is split between lines (never inside a
    tag or entity); a piece cut inside <b>/<i> closes and reopens the tag so each message is valid HTML."""
    msgs, cur = [], ""

    def push(piece):
        nonlocal cur
        if cur and len(cur) + 2 + len(piece) > limit:
            msgs.append(cur)
            cur = ""
        cur = (cur + "\n\n" + piece) if cur else piece

    for kind, body in blocks:
        text = "\n".join(esc(x) for x in body) if isinstance(body, list) else ("\n".join(esc(x) for x in body.split("\n")) if kind == "pre" else body)
        while len(text) > limit:          # cut between lines (else at a space), never inside a tag
            cut = text.rfind("\n", 0, limit)
            if cut <= limit // 2:
                cut = text.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            while text.rfind("<", 0, cut) > text.rfind(">", 0, cut):
                cut = text.rfind("<", 0, cut)
            amp = text.rfind("&", 0, cut)          # never cut inside an entity like &amp;
            if amp > text.rfind(";", 0, cut) and cut - amp < 10:
                cut = amp
            push(_close_tags(text[:cut]))
            text = _reopen_tags(text[:cut]) + text[cut:].lstrip()
        push(text)
    if cur:
        msgs.append(cur)
    return msgs


def _open_tags(s):
    st = []
    for m in re.finditer(r"<(/?)(b|i|code)>", s):
        if m.group(1):
            if st and st[-1] == m.group(2):
                st.pop()
        else:
            st.append(m.group(2))
    return st


def _close_tags(s):
    return s + "".join(f"</{t}>" for t in reversed(_open_tags(s)))


def _reopen_tags(s):
    return "".join(f"<{t}>" for t in _open_tags(s))


# ======================================================================= chart
_CHART_LOCK = threading.Lock()


def _amt(v, compact=False, unit=None):
    """Chart figure. Words, never 'Cr' / 'L' / 'K': '2.50 crore', '3.8 lakh', '45,000'.
    unit=(divisor, word): narrow bars show plain numbers in one common unit ("₹ in lakh" is written on the chart)."""
    a = abs(v)
    if unit:
        d, w = unit
        x = a / d
        s = (f"{x:.2f}" if 0 < x < 0.1 else f"{x:.1f}" if x < 100 else f"{x:,.0f}") if d > 1 else inr_full(a)
    else:
        s = inr_unit(a, 2, 1)
    return ("-" if v < 0 else "") + s


def chart_caption(ch, r=None):
    """Short photo caption ('📊 Sales by month') – the figures are already in the message above."""
    ss = [s for s in (ch.get("series") or []) if s.get("data") is not None]
    labels = [str(x) for x in ch.get("labels") or []]
    monthly = sum(bool(re.match(r"^[A-Z][a-z]{2}\b", x)) for x in labels) >= max(1, len(labels) // 2)
    name = " vs ".join(str(s.get("name") or "") for s in ss[:3] if s.get("name")) or "Trend"
    return "📊 " + _cut(name + (" by month" if monthly else ""), 60)


def chart_png_mpl(ch, title=""):
    """Phone-friendly bar chart (matplotlib): light style, big fonts, every month labelled (two-line
    'Apr\n26' labels, no slanting), a value on every bar, zero months shown as 0.
    Returns PNG bytes, or None if matplotlib is not installed."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None
    labels = [str(x) for x in ch.get("labels") or []]
    series = [s for s in (ch.get("series") or []) if s.get("data") is not None]
    if not labels or not series:
        return None
    hl = set(ch.get("highlight") or [])
    GRN, PALE, RED, GREY, INK, MUT = "#0E7C5A", "#9ACDB7", "#C0392B", "#AFA99E", "#1A1A1A", "#5F6670"
    if ch.get("type") == "waterfall" and len(series) == 1:
        return _waterfall_png(plt, labels, [float(v or 0) for v in series[0]["data"]], title)
    with _CHART_LOCK:
        n, k = len(labels), len(series)
        fig, ax = plt.subplots(figsize=(4.4, 3.3), dpi=250)      # small inches + high dpi = big text on a phone
        try:
            fig.patch.set_facecolor("white")
            bw = 0.8 / k
            compact = n * k > 6
            vmax = max([abs(float(v or 0)) for s in series for v in s["data"]] + [1])
            unit = amount_unit(vmax)            # one unit per chart: plain numbers on the bars + "₹ in lakh" written once
            if unit and unit[1]:
                ax.text(0.0, 1.02, f"₹ in {unit[1]}", transform=ax.transAxes, fontsize=8.5, color=MUT, ha="left", va="bottom")
            for j, s in enumerate(series):
                vals = [float(v or 0) for v in s["data"]][:n] + [0.0] * max(0, n - len(s["data"]))
                xs = [i + (j - (k - 1) / 2) * bw for i in range(n)]
                if k == 1:
                    cols = [RED if v < 0 else (GRN if (not hl or len(hl) == n or labels[i] in hl) else PALE) for i, v in enumerate(vals)]
                else:
                    cols = [RED if v < 0 else ([GRN, GREY, "#E5702A", "#5B7FA3"][j % 4]) for v in vals]
                ax.bar(xs, vals, width=bw * 0.86, color=cols, label=str(s.get("name") or ""), zorder=2)
                fs = 9.5 if n * k <= 6 else 8.5 if n * k <= 9 else 7.5
                for x, v in zip(xs, vals):
                    ax.annotate(_amt(v, compact, unit) if v else "0", (x, v), xytext=(0, 3 if v >= 0 else -13), textcoords="offset points",
                                ha="center", fontsize=fs, color=RED if v < 0 else INK, fontweight="bold" if k == 1 else "normal")
            ax.set_xticks(range(n))
            two = [re.sub(r"^([A-Za-z]{3})[ '-]?(\d{2,4})$", lambda m: m.group(1) + "\n" + m.group(2)[-2:], x) for x in labels]
            ax.set_xticklabels(two, fontsize=9.5 if n <= 8 else 8.5, color=MUT)
            ax.axhline(0, color="#CFCAC0", lw=1.2, zorder=1)
            ax.set_yticks([])
            ax.tick_params(axis="x", length=0, pad=4)
            for sp in ax.spines.values():
                sp.set_visible(False)
            lo, hi = ax.get_ylim()
            neg = any(float(v or 0) < 0 for s_ in series for v in s_["data"])
            ax.set_ylim(min(0, lo * 1.12, -vmax * 0.13 if neg else 0), max(vmax * 0.05, hi * 1.14))   # room for "-65K" above the month labels
            if title:
                ax.set_title(_cut(plain_md(title), 40), loc="left", fontsize=14, color=INK, pad=10, fontweight="bold")
            if k > 1:
                ax.legend(frameon=False, fontsize=8.5, loc="upper left", ncol=k)
            fig.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor="white", bbox_inches="tight", pad_inches=0.12)   # never clip 'Apr\n26'
            return buf.getvalue()
        finally:
            plt.close(fig)


def _waterfall_png(plt, labels, vals, title=""):
    """Cash bridge as a HORIZONTAL waterfall: one row per line with its own readable label on the left and
    its value at the bar end, so nothing overlaps however small or big the steps are. First and last rows
    are balances (bars from zero); rows in between are movements (floating bars, green in / red out)."""
    GRN, RED, BAL, BALN, INK, MUT = "#0E7C5A", "#C0392B", "#8A8F98", "#C0392B", "#1A1A1A", "#5F6670"
    n = len(vals)
    with _CHART_LOCK:
        fig, ax = plt.subplots(figsize=(4.4, 0.62 + 0.42 * n), dpi=250)
        try:
            fig.patch.set_facecolor("white")
            run, lefts, widths, cols = 0.0, [], [], []
            for i, v in enumerate(vals):
                if i == 0 or i == n - 1:
                    lefts.append(0.0); widths.append(v); cols.append(BAL if v >= 0 else BALN); run = v
                else:
                    lefts.append(run); widths.append(v); cols.append(GRN if v >= 0 else RED); run += v
            ys = list(range(n))[::-1]
            ax.barh(ys, widths, left=lefts, color=cols, height=0.62, zorder=2)
            lo = min([0.0] + [l + min(0, w) for l, w in zip(lefts, widths)])
            hi = max([0.0] + [l + max(0, w) for l, w in zip(lefts, widths)])
            span = (hi - lo) or 1.0
            unit = amount_unit(max([abs(v) for v in vals] + [1]))    # one unit for the whole chart, written once
            if unit[1]:
                ax.text(0.0, 1.0, f"₹ in {unit[1]}", transform=ax.transAxes, fontsize=8, color=MUT, ha="left", va="bottom")
            for y, l, w, v, i in zip(ys, lefts, widths, vals, range(n)):
                end = l + w
                txt = ("+" if (0 < i < n - 1 and v > 0) else "") + _amt(v, unit=unit)
                right = end >= l
                x = max(l, end) + span * 0.02 if right else min(l, end) - span * 0.02
                ax.text(x, y, txt, va="center", ha="left" if right else "right", fontsize=8.5,
                        color=(RED if v < 0 else INK), fontweight="bold" if i in (0, n - 1) else "normal", zorder=3)
            ax.set_yticks(ys)
            ax.set_yticklabels([_cut(str(x), 22) for x in labels], fontsize=9, color=MUT)
            ax.axvline(0, color="#CFCAC0", lw=1.1, zorder=1)
            ax.set_xticks([])
            ax.tick_params(axis="y", length=0, pad=4)
            for sp in ax.spines.values():
                sp.set_visible(False)
            ax.set_xlim(lo - span * 0.30, hi + span * 0.30)      # room for the value text on both sides
            if title:
                ax.set_title(_cut(plain_md(title), 40), loc="left", fontsize=13, color=INK, pad=8, fontweight="bold")
            fig.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor="white", bbox_inches="tight", pad_inches=0.12)
            return buf.getvalue()
        finally:
            plt.close(fig)


# ======================================================================= the bot
class TelegramBot:
    """ask(question, company_ids) -> engine answer dict (same as the v2 Ask bar).
    companies() -> [{id, name}] (names exactly as in Tally).
    samples(company_ids) -> {"groups": [{category, questions:[{q}]}]} (the Ask bar 'Ideas' catalogue).
    voice(audio_bytes, prompt) -> {"ok", "text"} ; voice_ready() -> bool.
    chart(chart_dict, title) -> PNG bytes or None."""

    def __init__(self, access, tokens, ask, companies, samples=None, voice=None, voice_ready=None,
                 chart=None, api_base=None, log=None, short=None, ops=None, admin=None, brief=None):
        self.A, self.tokens, self.ask, self.companies = access, tokens, ask, companies
        self.samples, self.voice, self.voice_ready = samples, voice, voice_ready or (lambda: False)
        self.chart = chart if chart is not None else chart_png_mpl
        self.api_base = api_base or (lambda: (os.environ.get("MIS_TELEGRAM_API") or DEFAULT_API))
        self.api = Api(self.tokens.get, self.api_base)
        self.consent_feature = "telegram"          # P3-2: "relay" when the AiFyn bot (relay) mode is on
        self._log = log or (lambda *a: None)
        self.short = short or AC.Bot.short
        self._scoper = AC.Bot(access, None, None)
        self._scoper.short = self.short
        self.thread, self.stop_ev, self.wake = None, threading.Event(), threading.Event()
        self.st = {"state": "stopped", "username": "", "last_error": "", "last_error_at": "", "last_ok": "",
                   "handled": 0, "started": "", "repeats_ignored": 0, "briefs_sent": 0}
        self.ops, self.admin, self.brief = ops, admin or {}, brief      # owner tools (ops.Ops), admin actions, brief(cos, when) -> blocks
        self._recent, self._inflight, self._dlock = {}, set(), threading.Lock()
        self._tl = threading.local()               # per-update start time: log "ms" = message received -> reply sent
        self.brief_thread = None
        with self.A.lock, self.A.conn() as c:
            c.executescript(SCHEMA)
            have = {r[1] for r in c.execute("PRAGMA table_info(tg_users)")}
            for col in ("username", "first_name", "brief"):          # added in place; nothing dropped
                if col not in have:
                    c.execute(f"ALTER TABLE tg_users ADD COLUMN {col} TEXT")

    def log(self, *a):
        try:
            self._log("[telegram]", *[scrub(x, self.tokens.get()) for x in a])
        except Exception:
            pass

    # ------------------------------------------------------------ lifecycle
    def configured(self):
        return bool(self.tokens.get())

    def start(self):
        """Idempotent. Starts the polling thread (it waits quietly if there is no token)."""
        if self.thread and self.thread.is_alive():
            self.wake.set()
            return
        self.stop_ev.clear()
        self.thread = threading.Thread(target=self._run, name="telegram", daemon=True)
        self.thread.start()
        if self.brief and not (self.brief_thread and self.brief_thread.is_alive()):
            self.brief_thread = threading.Thread(target=self._brief_loop, name="telegram-brief", daemon=True)
            self.brief_thread.start()

    def stop(self):
        self.stop_ev.set()
        self.wake.set()

    def restart(self):
        """Token changed: re-initialise on the next loop turn."""
        self._tok_seen = None
        self.start()
        self.wake.set()

    def status(self):
        s = dict(self.st)
        s["configured"] = self.configured()
        s["token_source"] = self.tokens.source()
        s["running"] = bool(self.thread and self.thread.is_alive())
        s["voice_ready"] = bool(self._safe(self.voice_ready, False))
        with self.A.conn() as c:
            s["linked_users"] = c.execute("SELECT COUNT(*) FROM tg_users").fetchone()[0]
        return s

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    def _err(self, msg):
        self.st["last_error"] = scrub(msg, self.tokens.get())[:300]
        self.st["last_error_at"] = now_iso()

    def _sleep(self, s):
        self.wake.wait(s)
        self.wake.clear()

    def test_token(self, token=None):
        """getMe with the given (or saved) token -> {"ok", "username"} ; never returns the token."""
        tok = (token or "").strip() or self.tokens.get()
        if not tok:
            return {"ok": False, "error": "No token saved yet."}
        if not TOKEN_RE.match(tok):
            return {"ok": False, "error": "That does not look like a bot token from @BotFather."}
        try:
            me = self.api.call("getMe", token=tok, timeout=15)
            return {"ok": True, "username": me.get("username", ""), "name": me.get("first_name", "")}
        except TgError as ex:
            return {"ok": False, "error": "Telegram refused this token (check it in @BotFather)." if ex.code in (401, 404) else scrub(str(ex), tok)}
        except Exception as ex:
            return {"ok": False, "error": "Could not reach Telegram: " + scrub(f"{type(ex).__name__}: {ex}", tok)}

    def _offset(self, v=None):
        with self.A.lock, self.A.conn() as c:
            if v is None:
                r = c.execute("SELECT v FROM tg_state WHERE k='offset'").fetchone()
                return int(r[0]) if r else 0
            c.execute("INSERT OR REPLACE INTO tg_state VALUES ('offset', ?)", (str(v),))

    def _work(self):
        """Answers updates one at a time, in the order they came. Runs beside the polling loop so a
        slow answer never leaves later button taps un-ticked (people then tap again)."""
        while not self.stop_ev.is_set():
            try:
                u = self._q.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.handle_update(u)
                self.st["handled"] += 1
            except Exception as ex:
                self._err(f"update skipped: {type(ex).__name__}: {ex}")
                self.log("update skipped:", type(ex).__name__)

    def _run(self):
        self.st["started"] = now_iso()
        self._q = queue.Queue()
        threading.Thread(target=self._work, name="telegram-answers", daemon=True).start()
        backoff, self._tok_seen = 1, None
        while not self.stop_ev.is_set():
            try:
                tok = self.tokens.get()
                if not tok:
                    self.st["state"] = "no token"
                    self._sleep(5)
                    continue
                if not consent.allowed(self.consent_feature):   # P2-2: waits (sends nothing) until the box is ticked
                    self.st["state"] = "waiting for the owner's consent (Owner settings)"
                    self._tok_seen = None
                    self._sleep(5)
                    continue
                if tok != self._tok_seen:
                    self.st.update(state="starting", username="")
                    me = self.api.call("getMe", timeout=20)
                    self.st["username"] = me.get("username", "")
                    self.api.call("deleteWebhook", {"drop_pending_updates": False}, timeout=20)
                    try:
                        self.api.call("setMyCommands", {"commands": [
                            {"command": "help", "description": "How to use the MIS Tool bot"},
                            {"command": "ideas", "description": "Questions you can tap to ask"},
                            {"command": "company", "description": "Choose the company"},
                            {"command": "brief", "description": "Daily brief: on, off, morning, evening, both"},
                            {"command": "code", "description": "Link with your access code"},
                            {"command": "logout", "description": "Unlink this Telegram account"}]}, timeout=20)
                    except Exception:
                        pass
                    self._tok_seen = tok
                    self.log("connected as @" + self.st["username"])
                ups = self.api.call("getUpdates", {"offset": self._offset() or None, "timeout": POLL_TIMEOUT,
                                                   "allowed_updates": ["message", "callback_query"]}, timeout=POLL_TIMEOUT + 15)
                self.st.update(state="running", last_ok=now_iso())
                backoff = 1
                for u in ups or []:                # tick every button tap in this batch NOW, so the spinner stops at once
                    cq = u.get("callback_query")      # (an unanswered tap keeps spinning while an earlier question is
                    if cq:                            #  worked out, and people tap again - see PENDING_FIXES item 5)
                        self._ack(cq)
                for u in ups or []:
                    self._offset(int(u["update_id"]) + 1)      # saved first: a bad update is never retried forever
                    self._q.put(u)                             # answered by the worker; polling (and ticking taps) goes on
            except TgError as ex:
                self._err(f"Telegram: {ex.desc} ({ex.code})")
                if ex.code in (401, 404):
                    self.st["state"] = "token rejected - check it on the Telegram setup page"
                    self._tok_seen = None
                    self._sleep(60)
                elif ex.code == 409:              # a webhook or another copy is polling
                    self.st["state"] = "conflict - another program uses this bot token"
                    self._tok_seen = None
                    self._sleep(10)
                elif ex.code == 429:
                    self.st["state"] = "rate limited - waiting"
                    self._sleep(min(int(ex.retry_after or 5), 60))
                else:
                    self.st["state"] = "retrying"
                    self._sleep(backoff)
                    backoff = min(backoff * 2, 30)
            except Exception as ex:              # network down, DNS, timeouts, proxies ...
                self._err(f"network: {type(ex).__name__}: {ex}")
                self.st["state"] = "offline - retrying"
                self._sleep(backoff)
                backoff = min(backoff * 2, 30)
        self.st["state"] = "stopped"

    # ------------------------------------------------------------ people
    def person(self, tg_id):
        """Linked person for a Telegram user, or None. A code that was regenerated or
        stopped on the Access page unlinks the Telegram user automatically."""
        with self.A.lock, self.A.conn() as c:
            u = c.execute("SELECT * FROM tg_users WHERE tg_id=?", (tg_id,)).fetchone()
            if not u:
                return None
            p = c.execute("SELECT * FROM people WHERE id=?", (u["person_id"],)).fetchone()
            if not p or p["status"] == "revoked" or p["code"] != u["code"]:
                c.execute("DELETE FROM tg_users WHERE tg_id=?", (tg_id,))
                return None
            cos = [dict(r) for r in c.execute("SELECT company_id AS id, company_name AS name FROM person_companies WHERE person_id=?", (p["id"],))]
            c.execute("UPDATE tg_users SET last_seen=? WHERE tg_id=?", (now_iso(), tg_id))
        live = {int(x["id"]): x["name"] for x in self._safe(self.companies, [])}
        mine = [{"id": int(x["id"]), "name": live.get(int(x["id"]), x["name"])} for x in cos if not live or int(x["id"]) in live]
        try:
            sel = [int(i) for i in json.loads(u["selected"] or "null") or []]
        except Exception:
            sel = []
        chosen = [x for x in mine if x["id"] in sel] or mine
        return {"id": p["id"], "name": p["name"], "companies": mine, "selected": chosen, "all": len(chosen) == len(mine)}

    def link(self, tg_id, chat_id, code):
        with self.A.lock, self.A.conn() as c:
            p = c.execute("SELECT * FROM people WHERE code=?", (code,)).fetchone()
            if not p or p["status"] == "revoked":
                return None
            other = c.execute("SELECT tg_id FROM tg_users WHERE person_id=? AND code=? AND tg_id<>?", (p["id"], code, tg_id)).fetchone()
            if other:                       # one code = one Telegram account (like one phone on WhatsApp)
                return None
            c.execute("INSERT OR REPLACE INTO tg_users(tg_id,chat_id,person_id,code,selected,linked_at,last_seen) VALUES (?,?,?,?,?,?,?)",
                      (tg_id, chat_id, p["id"], code, None, now_iso(), now_iso()))
            self.A._audit(c, p["id"], p["name"], str(tg_id), "telegram linked", "", [], 1, channel="telegram")
        return self.person(tg_id)

    def _touch(self, frm):
        """Keep the Telegram @username / first name of a linked user (shown on the Access page)."""
        try:
            with self.A.lock, self.A.conn() as c:
                c.execute("UPDATE tg_users SET username=?, first_name=? WHERE tg_id=?",
                          ((frm.get("username") or "")[:64], (frm.get("first_name") or "")[:64], int(frm.get("id") or 0)))
        except Exception:
            pass

    def unlink(self, tg_id):
        with self.A.lock, self.A.conn() as c:
            u = c.execute("SELECT person_id FROM tg_users WHERE tg_id=?", (tg_id,)).fetchone()
            c.execute("DELETE FROM tg_users WHERE tg_id=?", (tg_id,))
            if u:
                self.A._audit(c, u[0], "", str(tg_id), "telegram unlinked", "", [], 1, channel="telegram")
        return bool(u)

    def select(self, tg_id, ids):
        with self.A.lock, self.A.conn() as c:
            c.execute("UPDATE tg_users SET selected=? WHERE tg_id=?", (json.dumps([int(i) for i in ids]) if ids else None, tg_id))

    # ------------------------------------------------------------ sending
    def send(self, chat_id, text, kb=None):
        p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if kb:
            p["reply_markup"] = {"inline_keyboard": kb}
        try:
            return self.api.call("sendMessage", p)
        except TgError as ex:
            if ex.code == 400 and "parse" in (ex.desc or "").lower():      # never lose an answer to a formatting slip
                p.pop("parse_mode")
                p["text"] = re.sub(r"</?(b|i|pre|code)>", "", text).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
                return self.api.call("sendMessage", p)
            raise

    def send_blocks(self, chat_id, blocks, kb=None):
        ms = pack(blocks)
        for i, m in enumerate(ms):
            self.send(chat_id, m, kb=kb if i == len(ms) - 1 else None)

    def fq_kb(self, questions):
        """Follow-up questions -> inline buttons. The question is kept in tg_state under a short key
        (callback data is limited to 64 bytes), so a tap works even after a restart."""
        kb = []
        for q in questions:
            q = str(q or "").strip()[:200]
            if not q:
                continue
            k = "fq:" + uuid.uuid5(uuid.NAMESPACE_URL, q).hex[:12]
            try:
                with self.A.lock, self.A.conn() as c:
                    c.execute("INSERT OR REPLACE INTO tg_state(k, v) VALUES (?,?)", (k, q))
            except Exception:
                continue
            kb.append([{"text": "↪ " + _cut(q, 40), "callback_data": k}])
        return kb or None

    def typing(self, chat_id):
        """Keeps 'typing…' on screen until the returned event is set."""
        ev = threading.Event()

        def loop():
            while not ev.is_set():
                try:
                    self.api.call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
                except Exception:
                    pass
                ev.wait(4.5)
        threading.Thread(target=loop, daemon=True).start()
        return ev

    # ------------------------------------------------------------ texts
    def _names(self, cos):
        return [x["name"] for x in cos]

    def welcome_unknown(self):
        return (f"Hello! This is <b>{esc(BRAND)}</b>.\n\nTo get started, please send the access code you were given "
                "(it looks like ABCDE-23456), for example:\n<b>/code ABCDE-23456</b>")

    def picks(self, person, n=10):
        try:
            cat = self.samples([x["id"] for x in person["selected"]]) or {}
        except Exception:
            cat = {}
        gs = cat.get("groups") or []
        out, i = [], 0
        while len(out) < n and any(len(g["questions"]) > i for g in gs):
            for g in gs:
                if len(g["questions"]) > i and len(out) < n:
                    out.append(g["questions"][i]["q"])
            i += 1
        return out or ["Cash and bank balance", "Who owes us the most?", "Sales this month", "Profit this year", "Top suppliers this year"]

    def help_text(self, person):
        names = self._names(person["selected"])
        lines = [f"<b>{esc(BRAND)}</b> – ask about your books in plain words (English or Hinglish). Voice notes work too.",
                 "", "<b>Now answering for:</b> " + esc(", ".join(names)) + ("  (all your companies)" if person["all"] and len(person["companies"]) > 1 else ""),
                 "", "<b>Try:</b>"] + ["• " + esc(q) for q in self.picks(person, 9)] + [
                 "", "/ideas – tap a question to ask it", "/company – choose the company", "/brief – daily brief (on, off, morning, evening, both)", "/logout – unlink this Telegram account",
                 "", f"<i>{esc(BRAND_LONG)} · figures come from the books on the office computer.</i>"]
        return "\n".join(lines)

    def company_kb(self, person):
        sel = {x["id"] for x in person["selected"]}
        kb = [[{"text": ("✓ " if (x["id"] in sel and not person["all"]) else "") + _cut(x["name"], 60), "callback_data": f"co:{x['id']}"}]
              for x in person["companies"]]
        if len(person["companies"]) > 1:
            kb.append([{"text": ("✓ " if person["all"] else "") + "All my companies", "callback_data": "co:all"}])
        return kb

    def ideas_kb(self, person):
        try:
            gs = (self.samples([x["id"] for x in person["selected"]]) or {}).get("groups") or []
        except Exception:
            gs = []
        return [[{"text": g["category"], "callback_data": f"ic:{i}"}] for i, g in enumerate(gs)]

    # ------------------------------------------------------------ updates
    def handle_update(self, u):
        self._tl.t0 = time.time()
        try:
            return self._handle_update(u)
        finally:
            self._tl.t0 = None

    def _handle_update(self, u):
        if "callback_query" in u:
            return self.on_callback(u["callback_query"])
        m = u.get("message")
        if not m:
            return
        chat, frm = m.get("chat") or {}, m.get("from") or {}
        if not frm.get("id") or frm.get("is_bot"):
            return
        if chat.get("type") != "private":         # never answer with figures in a group
            try:
                self.send(chat["id"], f"Please message {esc(BRAND)} directly (private chat) – figures are never shared in groups.")
            except Exception:
                pass
            return
        tg_id, chat_id = int(frm["id"]), int(chat["id"])
        self._touch(frm)
        try:
            if m.get("voice") or m.get("audio"):
                return self.on_voice(tg_id, chat_id, m.get("voice") or m.get("audio"))
            text = (m.get("text") or "").strip()
            if not text:
                return self.send(chat_id, "Please send your question as text or a voice note, e.g. “Who owes us the most?”.")
            return self.on_text(tg_id, chat_id, text[:500])
        finally:
            self._touch(frm)                      # also right after a /code link

    def _try_code(self, tg_id, chat_id, raw):
        key = f"tg{tg_id}"
        A = self.A
        with A.lock, A.conn() as c:
            if A._hits(c, key, "badcode", AC.BAD_CODE_WINDOW) >= AC.BAD_CODE_LIMIT:
                return self.send(chat_id, "Too many tries. Please wait an hour and try again, or ask for a new code.")
        code = AC.clean_code(raw)
        p = self.link(tg_id, chat_id, code) if code else None
        if not p:
            with A.lock, A.conn() as c:
                c.execute("INSERT INTO hits VALUES (?,?,?)", (key, "badcode", time.time()))
                A._audit(c, None, "", str(tg_id), "telegram code refused", "", [], 0, channel="telegram")
            return self.send(chat_id, "Sorry, that code didn't work. Please check it with the person who gave it to you and send it again.")
        names = self._names(p["companies"])
        txt = (f"You're connected to <b>{esc(BRAND)}</b>. ✅\nYou can ask about: " + esc(", ".join(names)) + ".\n\n"
               "Try: “Cash and bank balance” – or send /ideas to tap a question.")
        if len(names) > 1:
            txt += "\nUse /company to pick one company (now: all of them)."
        return self.send(chat_id, txt)

    def on_text(self, tg_id, chat_id, text):
        cmd, arg = "", text
        if text.startswith("/"):
            parts = text.split(None, 1)
            cmd = parts[0].split("@")[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd in ADMIN_CMDS:
            return self.on_admin(tg_id, chat_id, cmd, arg)
        if self.ops and not self.ops.licence()["active"]:
            return self.send(chat_id, esc(OPS.PAUSED_MSG))
        person = self.person(tg_id)
        if cmd in ("/code", "/link") or (cmd == "/start" and arg):
            return self._try_code(tg_id, chat_id, arg) if arg else self.send(chat_id, "Send it like this: <b>/code ABCDE-23456</b>")
        if not person:
            if not cmd and (AC.clean_code(text) or AC.looks_like_code(text)):
                return self._try_code(tg_id, chat_id, text)
            return self.send(chat_id, self.welcome_unknown())
        if cmd == "/logout":
            self.unlink(tg_id)
            return self.send(chat_id, "This Telegram account is unlinked. Send your access code again any time to reconnect.")
        if cmd in ("/start", "/help", "/menu") or (not cmd and re.fullmatch(r"(?i)\s*(help|hi|hello|hey|menu|start|\?|namaste)\s*[!.]*\s*", text)):
            return self.send(chat_id, self.help_text(person))
        if cmd in ("/company", "/companies"):
            if len(person["companies"]) == 1:
                return self.send(chat_id, "You have one company: <b>" + esc(person["companies"][0]["name"]) + "</b>.")
            return self.send(chat_id, "Which company should I answer for?", kb=self.company_kb(person))
        if cmd == "/ideas":
            kb = self.ideas_kb(person)
            if not kb:
                return self.send(chat_id, self.help_text(person))
            return self.send(chat_id, "Pick a topic, then tap a question to ask it:", kb=kb)
        if cmd == "/brief":
            return self.on_brief_cmd(tg_id, chat_id, person, arg)
        if cmd == "/whoami":
            return self.send(chat_id, "Linked. Answering for: " + esc(", ".join(self._names(person["selected"]))))
        if cmd:
            return self.send(chat_id, "I don't know that command. " + "Send /help for how to use me, or just type your question.")
        return self.answer(tg_id, chat_id, person, text)

    @staticmethod
    def _qkey(q):
        return re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).strip()

    def _is_repeat(self, tg_id, q, voice=False):
        """Same question / button from the same person while it is still being answered, or within
        REPEAT_WINDOW seconds of the last answer -> ignored (one answer is enough)."""
        k = (int(tg_id), self._qkey(q))
        now = time.time()
        with self._dlock:
            for kk in [x for x, t in self._recent.items() if now - t > REPEAT_WINDOW]:
                self._recent.pop(kk, None)
            # voice notes: only while the same question is still being answered (recording one takes a while,
            # so a second identical voice note is meant); taps and typed text: also within REPEAT_WINDOW
            if k in self._inflight or (not voice and k in self._recent and now - self._recent[k] <= REPEAT_WINDOW):
                return True
            self._inflight.add(k)
            return False

    def _done(self, tg_id, q, answered=True):
        k = (int(tg_id), self._qkey(q))
        with self._dlock:
            self._inflight.discard(k)
            if answered:                   # a refused (rate-limited) question may be asked again at once later
                self._recent[k] = time.time()

    def answer(self, tg_id, chat_id, person, q, heard=None, asked=None, heard_full=None):
        A = self.A
        key = f"tg{tg_id}"
        if self._is_repeat(tg_id, q, voice=bool(heard or heard_full)):
            self.st["repeats_ignored"] += 1
            self.log("repeat ignored")
            return None
        answered = True
        try:
            with A.lock, A.conn() as c:
                if A._hits(c, key, "q", AC.Q_WINDOW) >= AC.Q_LIMIT:
                    told = A._hits(c, key, "qlimit_msg", AC.Q_WINDOW)     # say it once per window, then stay quiet
                    if not told:
                        c.execute("INSERT INTO hits VALUES (?,?,?)", (key, "qlimit_msg", time.time()))
                        A._audit(c, person["id"], person["name"], str(tg_id), "rate limited", q, [], 0, channel="telegram")
                    tell = not told
                else:
                    tell = None
                    c.execute("INSERT INTO hits VALUES (?,?,?)", (key, "q", time.time()))
            if tell is not None:
                answered = False
                if tell:
                    self.send(chat_id, "You've asked a lot of questions in a short time. Please wait about 10 minutes and try again.")
                return None
            return self._answer(tg_id, chat_id, person, q, heard, asked, heard_full)
        finally:
            self._done(tg_id, q, answered=answered)

    def _answer(self, tg_id, chat_id, person, q, heard=None, asked=None, heard_full=None):
        A = self.A
        ev = self.typing(chat_id)
        try:
            scope, q2, _ = self._scoper._scope({"companies": person["selected"]}, q)
            ids = [x["id"] for x in scope]
            t0 = time.time()
            try:
                r = self.ask(q2, ids)
            except Exception:
                r = {"ok": False, "headline": "Sorry, something went wrong while working that out. Please try again in a minute."}
            ms = int((time.time() - t0) * 1000)
            text, fu = render(r, self._names(scope), heard=heard, asked=asked)
            kb = self.fq_kb(fu)
            png = None
            ch = r.get("chart")
            if r.get("ok") and ch and ch.get("series") and ch.get("labels") and self.chart:
                try:
                    png = self.chart(ch, "")
                except Exception as ex:
                    self.log("chart not drawn:", type(ex).__name__)
            self.send_blocks(chat_id, [("p", text)], kb=None if png else kb)
            if png:                                   # chart last, short caption, follow-up buttons under it
                try:
                    p = {"chat_id": str(chat_id), "caption": chart_caption(ch, r)}
                    if kb:
                        p["reply_markup"] = json.dumps({"inline_keyboard": kb})
                    self.api.call("sendPhoto", p, files={"photo": ("chart.png", png, "image/png")}, timeout=60)
                except Exception as ex:
                    self.log("chart not sent:", type(ex).__name__)
                    if kb:
                        self.send(chat_id, "More:", kb=kb)
            # time the person waited: from the moment the update was taken up (incl. voice download and
            # transcription) until the reply and chart were sent - not just the (often cached) calculation
            ms = int((time.time() - (getattr(self._tl, "t0", None) or t0)) * 1000)
            try:                                       # full question, what was heard, full reply text
                with A.lock, A.conn() as c:
                    A._audit(c, person["id"], person["name"], str(tg_id), "question", q, scope, r.get("ok", False), ms,
                             channel="telegram", answer=html.unescape(re.sub(r"<[^>]+>", "", text)),
                             heard=heard_full or heard, chart=bool(png), mode="voice" if (heard or heard_full) else "text")
            except Exception as ex:
                self.log("log not written:", type(ex).__name__)
            return r
        finally:
            if ev:
                ev.set()

    def voice_prompt(self, person):
        names = ", ".join(x["name"] for x in person["selected"])
        return (f"Questions about the books of {names}: cash and bank balance, who owes us the most, whom do we owe, "
                "top suppliers, top customers, sales, purchases, expenses, profit, current ratio, cash forecast.")

    def on_voice(self, tg_id, chat_id, v):
        if self.ops and not self.ops.licence()["active"]:
            return self.send(chat_id, esc(OPS.PAUSED_MSG))
        person = self.person(tg_id)
        if not person:
            return self.send(chat_id, f"Hello! This is {esc(BRAND)}. Please <b>type</b> the access code you were given, e.g. <b>/code ABCDE-23456</b>")
        if not self.voice or not self._safe(self.voice_ready, False):
            return self.send(chat_id, "Voice notes are not set up on this computer yet – please type your question, e.g. “Cash and bank balance”.")
        if int(v.get("file_size") or 0) > MAX_VOICE_BYTES or int(v.get("duration") or 0) > 120:
            return self.send(chat_id, "That voice note is too long. Please keep it under a minute.")
        ev = self.typing(chat_id)
        try:
            f = self.api.call("getFile", {"file_id": v["file_id"]})
            audio = self.api.download(f["file_path"])
            if len(audio) > MAX_VOICE_BYTES:
                return self.send(chat_id, "That voice note is too long. Please keep it under a minute.")
            res = self.voice(audio, self.voice_prompt(person)) or {}
            text = (res.get("text") or "").strip()
            if not res.get("ok"):
                return self.send(chat_id, "Sorry, I couldn't listen to that voice note here. Please type your question.")
            if not text:
                return self.send(chat_id, "Sorry, I couldn't hear a question in that voice note. Please try again or type it.")
        finally:
            ev.set()
        return self.answer(tg_id, chat_id, person, text[:500], heard=text[:300], heard_full=text)

    def _ack(self, cq, text=None):
        if cq.get("_acked"):
            return
        cq["_acked"] = True
        p = {"callback_query_id": cq.get("id")}
        if text:
            p["text"] = text
        try:
            self.api.call("answerCallbackQuery", p, timeout=10)
        except Exception:
            pass

    def on_callback(self, cq):
        frm, msg, data = cq.get("from") or {}, cq.get("message") or {}, cq.get("data") or ""
        tg_id = int(frm.get("id") or 0)
        chat_id = int((msg.get("chat") or {}).get("id") or tg_id)
        self._ack(cq)
        self._touch(frm)
        if self.ops and not self.ops.licence()["active"]:
            return self.send(chat_id, esc(OPS.PAUSED_MSG))
        person = self.person(tg_id)
        if not person:
            return self.send(chat_id, self.welcome_unknown())
        if data.startswith("co:"):
            v = data[3:]
            ids = [] if v == "all" else [int(v)] if v.isdigit() and int(v) in {x["id"] for x in person["companies"]} else None
            if ids is None:
                return
            self.select(tg_id, ids)
            p2 = self.person(tg_id)
            txt = "Now answering for: <b>" + esc(", ".join(self._names(p2["selected"]))) + "</b>"
            try:
                self.api.call("editMessageText", {"chat_id": chat_id, "message_id": msg.get("message_id"), "text": txt, "parse_mode": "HTML"}, timeout=15)
            except Exception:
                self.send(chat_id, txt)
            return
        if data.startswith("fq:"):
            try:
                with self.A.lock, self.A.conn() as c:
                    row = c.execute("SELECT v FROM tg_state WHERE k=?", (data,)).fetchone()
            except Exception:
                row = None
            if not row:
                return self.send(chat_id, "That button has expired – please type the question or send /ideas.")
            return self.answer(tg_id, chat_id, person, row[0], asked=row[0])
        if data.startswith("ic:") or data.startswith("iq:"):
            try:
                gs = (self.samples([x["id"] for x in person["selected"]]) or {}).get("groups") or []
                parts = [int(x) for x in data[3:].split(":")]
                g = gs[parts[0]]
            except Exception:
                return self.send(chat_id, "That list has changed – send /ideas again.")
            if data.startswith("ic:"):
                kb = [[{"text": _cut(x["q"], 60), "callback_data": f"iq:{parts[0]}:{i}"}] for i, x in enumerate(g["questions"])]
                return self.send(chat_id, "<b>" + esc(g["category"]) + "</b> – tap a question:", kb=kb)
            try:
                q = g["questions"][parts[1]]["q"]
            except Exception:
                return self.send(chat_id, "That list has changed – send /ideas again.")
            return self.answer(tg_id, chat_id, person, q, asked=q)

    # ------------------------------------------------------------ daily brief
    def brief_pref(self, u):
        v = (u.get("brief") if isinstance(u, dict) else None) or ""
        if v:
            return v
        return ((self.ops.load().get("brief") or {}).get("default") if self.ops else None) or "morning"

    def on_brief_cmd(self, tg_id, chat_id, person, arg):
        a = (arg or "").strip().lower()
        with self.A.conn() as c:
            u = dict(c.execute("SELECT * FROM tg_users WHERE tg_id=?", (tg_id,)).fetchone() or {})
        if a in ("on", "morning", "evening", "both", "off"):
            val = "morning" if a == "on" else a
            if a == "on" and (u.get("brief") or "") in ("evening", "both"):
                val = u["brief"]
            with self.A.lock, self.A.conn() as c:
                c.execute("UPDATE tg_users SET brief=? WHERE tg_id=?", (val, tg_id))
            sl = (self.ops.load().get("brief") if self.ops else None) or OPS.DEFAULTS["brief"]
            txt = {"off": "Daily brief is <b>off</b>. Send /brief on to start it again.",
                   "morning": f"Daily brief: <b>every morning</b> at about {sl['morning']} with yesterday's figures.",
                   "evening": f"Daily brief: <b>every evening</b> at about {sl['evening']} with today's figures.",
                   "both": f"Daily brief: <b>morning</b> (about {sl['morning']}, yesterday) and <b>evening</b> (about {sl['evening']}, today)."}[val]
            return self.send(chat_id, txt)
        if a in ("", "now", "today"):
            if not self.brief:
                return self.send(chat_id, "The daily brief is not set up on this computer.")
            cur = self.brief_pref(u)
            self.send_blocks(chat_id, [("p", b) for b in self.brief(person["selected"] if not person["all"] else person["companies"],
                                                                   "evening" if a else "morning")])
            return self.send(chat_id, f"Your daily brief setting: <b>{esc(cur)}</b>. Change with /brief off, /brief morning, /brief evening or /brief both.")
        return self.send(chat_id, "Use /brief on, /brief off, /brief morning, /brief evening or /brief both.")

    def brief_tick(self, now=None):
        """Send due briefs. Each person gets each slot at most once a day (remembered in tg_state)."""
        if not self.brief or not self.configured():
            return 0
        if self.ops and not self.ops.licence()["active"]:
            return 0
        now = now or dt.datetime.now()
        sl = (self.ops.load().get("brief") if self.ops else None) or OPS.DEFAULTS["brief"]
        due = []
        for slot in ("morning", "evening"):
            try:
                hh, mm = [int(x) for x in str(sl.get(slot) or OPS.DEFAULTS["brief"][slot]).split(":")[:2]]
            except Exception:
                continue
            t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if t <= now < t + dt.timedelta(hours=BRIEF_SEND_HOURS):
                due.append(slot)
        if not due:
            return 0
        sent = 0
        with self.A.conn() as c:
            users = [dict(r) for r in c.execute("SELECT * FROM tg_users")]
        for u in users:
            pref = self.brief_pref(u)
            for slot in due:
                if pref not in (slot, "both"):
                    continue
                k = f"brief:{u['tg_id']}:{now.date().isoformat()}:{slot}"
                with self.A.lock, self.A.conn() as c:
                    if c.execute("SELECT 1 FROM tg_state WHERE k=?", (k,)).fetchone():
                        continue
                    c.execute("INSERT OR REPLACE INTO tg_state VALUES (?,?)", (k, now_iso()))
                person = self.person(u["tg_id"])
                if not person or not person["companies"]:
                    continue
                try:
                    blocks = self.brief(person["companies"], slot)
                    self.send_blocks(u["chat_id"] or u["tg_id"], [("p", b) for b in blocks])
                    sent += 1
                    self.st["briefs_sent"] += 1
                    self.A.note("daily brief sent", slot, person["companies"], True, channel="telegram", pid=person["id"])
                except Exception as ex:
                    self.log("brief not sent:", type(ex).__name__)
        return sent

    def _brief_loop(self):
        while not self.stop_ev.is_set():
            try:
                self.brief_tick()
            except Exception as ex:
                self.log("brief loop:", type(ex).__name__)
            self.stop_ev.wait(60)

    # ------------------------------------------------------------ remote admin (owner only)
    def on_admin(self, tg_id, chat_id, cmd, arg):
        if not (self.ops and self.ops.is_owner(tg_id)):
            self.A.note("admin command refused", cmd, (), False, channel="telegram-admin")
            if self.ops and not self.ops.licence()["active"]:
                return self.send(chat_id, esc(OPS.PAUSED_MSG))
            return self.send(chat_id, "I don't know that command. Send /help for how to use me, or just type your question.")
        try:
            out = self._admin(cmd, arg)
            ok = True
        except ValueError as ex:
            out, ok = "⚠ " + esc(str(ex)), False
        except Exception as ex:
            out, ok = f"⚠ That didn't work ({esc(type(ex).__name__)}).", False
        self.A.note("admin: " + cmd, (cmd + " " + arg).strip()[:300], (), ok, channel="telegram-admin")
        return self.send_blocks(chat_id, [("p", out)])

    def _exact_cos(self):
        """Owner commands use the company names exactly as in Tally."""
        return self._safe(self.admin.get("companies") or self.companies, [])

    def _co_ids(self, txt):
        live = {int(x["id"]): x["name"] for x in self._exact_cos()}
        ids = [int(x) for x in re.findall(r"\d+", txt or "")]
        bad = [i for i in ids if i not in live]
        if not ids or bad:
            raise ValueError("Unknown company number(s): " + (", ".join(map(str, bad)) or "none given") + ". Send /colist for the numbers.")
        return [{"id": i, "name": live[i]} for i in ids]

    def _person_row(self, pid):
        for p in self.A.people():
            if p["id"] == pid:
                return p
        raise ValueError(f"No person #{pid}. Send /people for the list.")

    def _admin(self, cmd, arg):
        A = self.A
        if cmd == "/admin":
            return "\n".join(["<b>Owner commands</b>",
                              "/people – list people and their access", "/colist – company numbers",
                              "/add Name | Role | 1,6 – add a person (role and company numbers)",
                              "/assign 3 1,6 – give person #3 companies 1 and 6", "/unassign 3 6 – take company 6 away",
                              "/remove 3 – stop person #3's access", "/status – Tally sync, bot, licence",
                              "/licence on | off | until YYYY-MM-DD", "/removecompany 6 – remove a company from the MIS (asks to confirm)"])
        if cmd == "/colist":
            cos = self._exact_cos()
            return "<b>Companies</b>\n" + "\n".join(f"{x['id']}. {esc(x['name'])}" for x in cos)
        if cmd == "/people":
            ps = A.people()
            if not ps:
                return "No people yet. Add one with /add Name | Role | 1,6"
            L = ["<b>People</b>"]
            for p in ps:
                tg = p.get("telegram") or []
                st = ("connected on Telegram" + (f" (@{tg[0]['username']})" if tg and tg[0].get("username") else "")) if tg else p["status"]
                L.append(f"#{p['id']} {esc(p['name'])}" + (f" – {esc(p['note'])}" if p.get("note") else "") + f" · {esc(st)}\n"
                         f"   {esc(', '.join(c['name'] for c in p['companies']) or 'no companies')}")
            return "\n".join(L)
        if cmd == "/add":
            parts = [x.strip() for x in (arg or "").split("|")]
            if len(parts) < 3 or not parts[0]:
                raise ValueError("Send it like this: /add Name | Role | 1,6")
            pid, code = A.add_person(parts[0], self._co_ids(parts[2]), note=parts[1])
            bot = self.st.get("username") or ""
            return (f"Added person #{pid}. Their access code: <b>{esc(code)}</b>\n"
                    f"Send them: open {esc('https://t.me/' + bot if bot else 'the company bot on Telegram')}, press Start, then send /code {esc(code)}")
        if cmd in ("/assign", "/unassign"):
            m = re.match(r"\s*#?(\d+)\s+(.+)", arg or "")
            if not m:
                raise ValueError(f"Send it like this: {cmd} 3 1,6")
            p = self._person_row(int(m.group(1)))
            want = self._co_ids(m.group(2))
            have = {c["id"]: c["name"] for c in p["companies"]}
            if cmd == "/assign":
                have.update({c["id"]: c["name"] for c in want})
            else:
                for c in want:
                    have.pop(c["id"], None)
            if not have:
                raise ValueError("A person needs at least one company – use /remove to stop their access instead.")
            A.update_person(p["id"], companies=[{"id": k, "name": v} for k, v in have.items()])
            return f"Person #{p['id']} now has: " + esc(", ".join(have.values()))
        if cmd == "/remove":
            m = re.match(r"\s*#?(\d+)\s*$", arg or "")
            if not m:
                raise ValueError("Send it like this: /remove 3")
            p = self._person_row(int(m.group(1)))
            A.revoke(p["id"])
            return f"Access stopped for person #{p['id']}. Their Telegram link no longer works. (Nothing else is deleted.)"
        if cmd == "/status":
            st = self.admin.get("status")
            info = st() if st else {}
            lic = self.ops.licence()
            L = ["<b>Status</b>", f"Version: {esc(info.get('version', '?'))}",
                 f"Tally last sync: {esc(info.get('last_sync') or 'never')}",
                 f"Bot last poll: {esc(self.st.get('last_ok') or '–')} · handled {self.st.get('handled', 0)}",
                 f"Licence: {esc(lic['text'])}", f"Companies: {info.get('companies', '?')} · People: {len(A.people())}"]
            return "\n".join(L)
        if cmd in ("/licence", "/license"):
            if not arg:
                return "Licence: " + esc(self.ops.licence()["text"]) + "\nUse /licence on, /licence off or /licence until YYYY-MM-DD"
            ok, msg = self.ops.set_licence(arg)
            if not ok:
                raise ValueError(msg)
            return esc(msg)
        if cmd == "/removecompany":
            m = re.match(r"\s*(\d+)(?:\s+(stop|data)\s+(.+))?\s*$", arg or "", re.S)
            if not m:
                raise ValueError("Send it like this: /removecompany 6")
            cid = int(m.group(1))
            live = {int(x["id"]): x["name"] for x in self._exact_cos()}
            if cid not in live:
                raise ValueError("Unknown company number. Send /colist.")
            name = live[cid]
            if not m.group(2):
                return (f"This removes <b>{esc(name)}</b> from the MIS only (Tally is not touched). A backup of the MIS database is made first.\n\n"
                        f"To remove it and stop syncing it, send:\n/removecompany {cid} stop {esc(name)}\n\n"
                        f"To remove the data only (it comes back at the next sync), send:\n/removecompany {cid} data {esc(name)}")
            if m.group(3).strip() != name:
                raise ValueError("The name must be typed exactly as in Tally: " + name)
            fn = self.admin.get("remove_company")
            if not fn:
                raise ValueError("Not available on this computer.")
            r = fn(cid, m.group(2) == "stop", "telegram-admin")
            return (f"Removed <b>{esc(name)}</b> from the MIS ({sum(r['rows'].values())} rows)." +
                    (" It will not be synced again." if m.group(2) == "stop" else " It will come back at the next sync.") +
                    "\nBackup: " + esc(os.path.basename(r["backup"])))
        raise ValueError("Unknown command.")

