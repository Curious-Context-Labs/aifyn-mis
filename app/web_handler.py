# -*- coding: utf-8 -*-
"""HTTP routes: every GET / POST goes to the area modules.
Moved from mis.py unchanged (WORKPLAN P1-2); made server-independent (Routes) for FastAPI in P1-3."""
import datetime as dt
import json
import os
import time
import traceback
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
import outbound
import qa3
import telegram_bot as TGB
import v2api as V2API
import lan
import web_core
from web_core import (AN, APP_ID, CFG, ENGINE, HERE, PTY, UXM, WH, ask_default_period, cids_from, period_from,
    tag_companies, tally_reachable, today, visible_companies)
from web_dashboard import aging_api, attention, drill, listing, meta, overview
from web_mgmt import (STOCK_FETCH, mgmt_api, mgmt_bs, mgmt_forecast, mgmt_forecast_full, mgmt_is, mgmt_ratios,
    mgmt_ratios_v2, mgmt_stock, stock_post)
from web_voice import voice_status, voice_transcribe
from web_people import ACCESS, LAN, _co_list, access_companies, access_post, access_state, answer_text
from web_telegram import OWNER, RELAY, TG, telegram_mode, telegram_post
from web_owner import (FIRST_RUN_REDIRECT, consent_banner, first_run_needed, licence_banner, owner_post,
    owner_public)
from web_sync import companies_remove_post, tally_companies


def response_headers(ctype, length):
    """The headers every reply carries (both servers)."""
    return [("Content-Type", ctype), ("Content-Length", str(length)), ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff")]


def body_limit(path):
    """The largest POST body (bytes) the route for this path ever reads; a bigger or missing Content-Length
    makes the route skip the body. Lets the FastAPI server refuse to read more than that (WORKPLAN P2-0)."""
    p = urlparse(path).path
    if p == "/api/voice":
        return 15 * 1024 * 1024
    if p.startswith("/api/access/"):
        return 1024 * 1024 - 1
    if p == "/api/lan/login":                    # P5-2: access code + PIN
        return 4095
    if p.startswith(("/api/telegram/", "/api/owner/")) or p in ("/api/companies/remove", "/api/mgmt/stock",
                                                               "/api/mgmt/stock/fetch", "/api/mgmt/stock/fetch/stop"):
        return 64 * 1024 - 1
    return 0


class Routes:
    """Every route of the MIS, independent of the HTTP server (WORKPLAN P1-3).
    One object per request: path = the raw request target ("/api/x?a=1"), headers = any case-insensitive
    mapping with .get(), read(n) = reads n bytes of the request body. The reply is kept in .reply as
    (status, body bytes, content type); web_app.py (FastAPI) and Handler (old server) send it."""

    def __init__(self, path, headers, read, peer="127.0.0.1"):
        self.path, self.headers, self._read, self.reply = path, headers, read, None
        self.peer, self.extra_headers, self._lan_ok = peer, [], False

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.reply = (code, b, ctype)

    def _json(self, obj):
        if getattr(self, "_neutral", False):      # new design (/v2): source-neutral wording
            obj = V2API.relabel(V2API.neutral(obj), V2API.company_names(WH.companies(), CFG.get("company_display_names")))
        self._send(200, json.dumps(obj, default=str))

    def _guard(self):
        if self._lan_ok:          # P5-2: a signed-in person on the office network, already checked by _lan
            return True
        # only this computer may talk to the server (it binds 127.0.0.1 unless office-network access is on)
        host = (self.headers.get("Host") or "").split(":")[0]
        return lan.is_local(self.peer) and host in ("127.0.0.1", "localhost")

    def _lan(self, method):
        """P5-2: a request from another computer. Off unless the owner switched office-network access on; then
        sign-in by access code + PIN, only the new dashboard's read-only pages, only the person's companies."""
        if not lan.enabled(CFG):
            return self._send(403, "forbidden", "text/plain")
        u = urlparse(self.path)
        p = u.path
        if method == "GET" and p in ("/login", "/login/"):
            return self._send(200, lan.LOGIN_HTML, "text/html; charset=utf-8")
        if method == "POST" and p == "/api/lan/login":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self._read(n) or b"{}") if 0 < n < 4096 else {}
                tok = LAN.login(str(d.get("code") or ""), str(d.get("pin") or ""), self.peer)
            except PermissionError as ex:
                return self._send(429, json.dumps({"ok": False, "error": str(ex)}))
            except (ValueError, AttributeError) as ex:
                return self._send(401, json.dumps({"ok": False, "error": str(ex) if isinstance(ex, ValueError) else "bad request"}))
            self.extra_headers.append(lan.set_cookie(tok))
            return self._send(200, json.dumps({"ok": True}))
        tok = lan.cookie_token(self.headers)
        if method == "POST" and p == "/api/lan/logout":
            LAN.logout(tok)
            self.extra_headers.append(lan.set_cookie("", 0))
            return self._send(200, json.dumps({"ok": True}))
        person = LAN.person(tok)
        if not person:
            if method == "GET" and not p.startswith("/api/"):
                return self._send(200, lan.TO_LOGIN_HTML, "text/html; charset=utf-8")
            return self._send(401, json.dumps({"ok": False, "error": "please sign in"}))
        if method != "GET":
            return self._send(403, "This can only be done on the main computer.", "text/plain")
        norm = p
        if p.startswith("/api/v2/") and p not in ("/api/v2/mgmt/ratios", "/api/v2/mgmt/forecast"):
            norm = "/api/" + p[len("/api/v2/"):]
        if norm not in lan.GET_PATHS:
            return self._send(403, "This page is only on the main computer.", "text/plain")
        allowed = frozenset(person["companies"])
        if norm == "/api/ledger":
            try:
                row = WH.q1("SELECT company_id FROM ledgers WHERE id=?", (int(parse_qs(u.query)["id"][0]),))
            except (KeyError, ValueError):
                row = None
            if not row or row[0] not in allowed:
                return self._send(403, "forbidden", "text/plain")
        ctx = web_core.ALLOWED_CIDS.set(allowed)
        try:
            self._lan_ok = True
            return self.do_GET()
        finally:
            web_core.ALLOWED_CIDS.reset(ctx)

    def do_GET(self):
        if not self._lan_ok and not lan.is_local(self.peer):
            return self._lan("GET")
        if not self._guard():
            return self._send(403, "forbidden", "text/plain")
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        # new design: /api/v2/<x> is the same data as /api/<x>, with source-neutral wording (see v2_api.md)
        self._neutral = u.path.startswith("/api/v2/") or u.path.startswith("/api/ux/")
        if u.path.startswith("/api/v2/") and u.path not in ("/api/v2/mgmt/ratios", "/api/v2/mgmt/forecast"):
            u = u._replace(path="/api/" + u.path[len("/api/v2/"):])
        if u.path in ("/api/v2/mgmt", "/api/v2/mgmt/is", "/api/v2/mgmt/bs", "/api/v2/mgmt/ratios") or (self._neutral and u.path in ("/api/mgmt", "/api/mgmt/is", "/api/mgmt/bs")):
            # new design: periods end on the last date in the books (not the calendar date), so every label agrees
            try:
                le = AN.last_entry_date(cids_from(qs), today())
                if le:
                    qs["upto"] = [le.isoformat()]
            except Exception:
                pass
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "mis_dashboard.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path in ("/v2", "/v2/", "/new"):
                if first_run_needed():          # P2-2: a fresh install goes to the first-run setup page
                    return self._send(200, FIRST_RUN_REDIRECT, "text/html; charset=utf-8")
                return self._send(200, consent_banner(licence_banner(open(os.path.join(HERE, "mis_dashboard_v2.html"), encoding="utf-8").read())), "text/html; charset=utf-8")
            if u.path in ("/transparency", "/transparency/"):     # P2-3: what leaves this PC
                return self._send(200, open(os.path.join(HERE, "transparency.html"), encoding="utf-8").read(), "text/html; charset=utf-8")
            if u.path == "/api/transparency":
                return self._json(outbound.public())
            if u.path in ("/first-run", "/first-run/"):
                return self._send(200, open(os.path.join(HERE, "first_run.html"), encoding="utf-8").read(), "text/html; charset=utf-8")
            if u.path == "/api/version":
                return self._json({"app": APP_ID, "folder": HERE, "pid": os.getpid()})
            if u.path in ("/companies", "/companies/"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "companies.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path in ("/telegram-setup", "/telegram-setup/"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "telegram_setup.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path == "/api/telegram/status":
                st = dict(TG.status(), mode=telegram_mode())
                if st["mode"] == "relay":         # P3-2: why the AiFyn bot is not answering yet, if it isn't
                    st["relay_why"] = RELAY.ready()[1]
                return self._json(st)
            if u.path in ("/owner-setup", "/owner-setup/", "/setup"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "owner_setup.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path in ("/sheet-guide", "/sheet-guide/"):
                return self._send(200, open(os.path.join(HERE, "SHEET_BACKUP_GUIDE.md"), encoding="utf-8").read(), "text/plain; charset=utf-8")
            if u.path == "/sheet-guide/script":
                return self._send(200, open(os.path.join(HERE, "sheet_backup_script.gs"), encoding="utf-8").read(), "text/plain; charset=utf-8")
            if u.path == "/api/owner/settings":
                return self._json(owner_public())
            if u.path in ("/access", "/access/"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "access.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path == "/api/access/people":
                ps = ACCESS.people()
                for x in ps:
                    x["lan_pin"] = LAN.has_pin(x["id"])
                return self._json({"people": ps, "companies": access_companies(), "lan_access": lan.enabled(CFG)})
            if u.path == "/api/access/audit":
                hours = qs.get("hours", [""])[0]
                before = qs.get("before", [""])[0]
                log, more = ACCESS.audit_page(min(500, int(qs.get("limit", ["200"])[0])), hours=float(hours) if hours else None,
                                             before=int(before) if before.isdigit() else None)
                names = not OWNER.load().get("hide_names")
                pm = OWNER.people_map()
                for r in log:
                    r["companies"] = ", ".join(qa3.co_short(x) for x in (r["companies"] or "").split(", ") if x)
                    r["who"] = OWNER.who(r, names, people=pm)   # as on the People tab; the owner is always "Owner"
                    r.pop("person", None)                     # raw stored name never sent (owner masking)
                    r.pop("phone", None)
                return self._json({"log": log, "more": more, "retention_days": OWNER.retention_days(),
                                   "sheet": OWNER.sheet_public()})
            if u.path == "/api/access/state":
                return self._json(access_state())
            if u.path == "/api/tally/companies":
                return self._json(tally_companies())
            if u.path in ("/old", "/old/", "/classic"):
                return self._send(200, open(os.path.join(HERE, "mis_dashboard_classic.html"), encoding="utf-8").read(), "text/html; charset=utf-8")
            if u.path == "/api/meta":
                m = meta(); m["display_name"] = CFG.get("display_name") or ""; m["voice"] = voice_status()
                m["licence"] = OWNER.licence()
                if self._neutral:
                    m["source"] = CFG.get("source_name") or "Tally"
                return self._json(m)
            if u.path == "/api/aging":
                return self._json(tag_companies(aging_api(qs), cids_from(qs)))
            if u.path == "/api/attention":
                return self._json(attention(qs))
            if u.path == "/api/voice/status":
                return self._json(voice_status())
            if u.path == "/api/overview":
                return self._json(tag_companies(overview(qs), cids_from(qs)))
            if u.path == "/api/mgmt":
                return self._json(tag_companies(mgmt_api(qs), cids_from(qs)))
            if u.path == "/api/mgmt/is":
                return self._json(tag_companies(mgmt_is(qs), cids_from(qs)))
            if u.path == "/api/mgmt/bs":
                return self._json(tag_companies(mgmt_bs(qs), cids_from(qs)))
            if u.path == "/api/v2/mgmt/ratios":
                return self._json(tag_companies(mgmt_ratios_v2(qs), cids_from(qs)))
            if u.path == "/api/v2/mgmt/forecast":
                return self._json(tag_companies(mgmt_forecast_full(qs), cids_from(qs)))
            if u.path == "/api/mgmt/ratios":
                return self._json(tag_companies(mgmt_ratios(qs), cids_from(qs)))
            if u.path == "/api/mgmt/stock":
                return self._json(mgmt_stock(qs))
            if u.path == "/api/mgmt/stock/fetch":
                return self._json(STOCK_FETCH.status())
            if u.path == "/api/ux/brief":
                cids = cids_from(qs)
                return self._json(UXM.briefing(cids, today()) if cids else {"empty": True})
            if u.path == "/api/ux/parties":
                cids = cids_from(qs)
                side = qs.get("side", ["rec"])[0]
                if side not in ("rec", "pay"):
                    return self._json({"error": "side must be rec or pay"})
                return self._json(PTY.summary_view(cids, today(), side) if cids else {"empty": True})
            if u.path == "/api/ux/parties/list":
                cids = cids_from(qs)
                side = qs.get("side", ["rec"])[0]
                if side not in ("rec", "pay"):
                    return self._json({"error": "side must be rec or pay"})
                g = lambda k, d: (qs.get(k, [d])[0] or d)
                try:
                    off, lim, dr = max(0, int(g("offset", "0"))), min(1000, max(1, int(g("limit", "50")))), (1 if g("dir", "-1") == "1" else -1)
                except ValueError:
                    off, lim, dr = 0, 50, -1
                return self._json(PTY.list(cids, today(), side, g("q", ""), g("sort", "bal"), dr, off, lim, g("tab", "owe")) if cids else {"empty": True})
            if u.path == "/api/ux/party":
                cids = cids_from(qs)
                side = qs.get("side", ["rec"])[0]
                try:
                    lid = int(qs.get("id", ["0"])[0])
                except ValueError:
                    lid = 0
                if side not in ("rec", "pay") or not lid:
                    return self._json({"error": "side and id needed"})
                return self._json(PTY.party(cids, today(), side, lid) if cids else {"empty": True})
            if u.path == "/api/ux/movers":
                cids = cids_from(qs)
                return self._json(UXM.movers(cids, today()) if cids else {"empty": True})
            if u.path == "/api/ux/alerts":
                cids = cids_from(qs)
                sv = (qs.get("since", [""])[0] or "")
                try:
                    since = dt.date.fromisoformat(sv) if sv else None
                except ValueError:
                    since = None
                return self._json(UXM.alerts(cids, since, today()) if cids else {"empty": True})
            if u.path == "/api/mgmt/forecast":
                return self._json(tag_companies(mgmt_forecast(qs), cids_from(qs)))
            if u.path == "/api/drill":
                return self._json(tag_companies(drill(qs), cids_from(qs)))
            if u.path == "/api/list":
                return self._json(tag_companies(listing(qs), cids_from(qs)))
            if u.path == "/api/ledger":
                d1, d2 = period_from(qs)
                return self._json(AN.ledger_statement(int(qs["id"][0]), d1, d2, int(qs.get("limit", ["200"])[0]),
                                                      int(qs.get("offset", ["0"])[0])))
            if u.path == "/api/bridge":
                d1, d2 = period_from(qs)
                return self._json(AN.cash_flow(cids_from(qs), d1, d2))
            if u.path == "/api/search":
                return self._json(tag_companies(AN.search_ledgers(cids_from(qs), qs.get("q", [""])[0]), cids_from(qs)))
            if u.path == "/api/sample_questions":
                return self._json(V2API.sample_questions(qa3, AN, cids_from(qs), today()))
            if u.path == "/api/ask":
                t0 = time.time()
                r = qa3.answer(qs.get("q", [""])[0], AN, cids_from(qs), today(), CFG,
                               default_period=ask_default_period(qs))
                r["ms"] = int((time.time() - t0) * 1000)
                if r.get("dates") and not getattr(self, "_neutral", False):
                    # original dashboard (/): the date lines go in front of the note (no page change needed)
                    r["note"] = " · ".join(r["dates"]) + (". " + r["note"] if r.get("note") else "")
                try:                    # activity log: the full question and reply, also for the dashboard Ask bar
                    ACCESS.log_answer(None, "", "", "dashboard", qs.get("q", [""])[0], _co_list(cids_from(qs)), r.get("ok", False),
                                      r["ms"], answer=answer_text(r), heard=qs.get("heard", [None])[0], chart=bool(r.get("chart")),
                                      mode="voice" if qs.get("heard") or qs.get("voice") else "text")
                except Exception as ex:
                    print("[mis] activity log not written:", ex, flush=True)
                return self._json(tag_companies(r, cids_from(qs)))
            if u.path == "/api/sync/status":
                return self._json({"sync": ENGINE.status, "tally_reachable": tally_reachable(),
                                   "queue": [{"kind": k, "companies": list(c)} for k, c in list(ENGINE.queue)],
                                   "companies": [{"name": c["short"], "last_sync": c["last_sync"]} for c in visible_companies()],
                                   "log": [] if self._lan_ok else
                                   [dict(r) for r in WH.q("SELECT ts, kind, detail, ms, bytes, vouchers FROM sync_log ORDER BY id DESC LIMIT 15")]})
            return self._send(404, "not found", "text/plain")
        except Exception as ex:
            traceback.print_exc()
            return self._json({"error": f"{type(ex).__name__}: {ex}"})

    def do_POST(self):
        self._neutral = False
        if not lan.is_local(self.peer):
            return self._lan("POST")
        if not self._guard():
            return self._send(403, "forbidden", "text/plain")
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path == "/api/sync/start":
            kind = qs.get("kind", ["auto"])[0]
            if kind not in ("auto", "incremental", "backfill", "full", "deep", "items"):
                kind = "auto"
            only = [x for x in qs.get("company", []) if x.strip()] or None
            if not tally_reachable():
                return self._json({"started": False, "reason": f"Tally is not reachable on port {CFG['tally_default_port']}. "
                                   "Open Tally with the company loaded (F1 > Settings > Connectivity: TallyPrime acts as Server/Both, port 9000)."})
            r = ENGINE.run_async(kind, only=only, queue=bool(only) or qs.get("queue", [""])[0] == "1")
            return self._json({"started": r is True, "queued": r == "queued",
                               "reason": "" if r else "A sync is already running - please wait for it to finish."})
        if u.path == "/api/voice":
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 15 * 1024 * 1024:
                return self._json({"ok": False, "error": "no audio"})
            return self._json(voice_transcribe(self._read(n)))
        if u.path.startswith("/api/telegram/"):
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self._read(n) or b"{}") if 0 < n < 64 * 1024 else {}
                return self._json(telegram_post(u.path[len("/api/telegram/"):], d))
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)})
            except Exception as ex:
                return self._json({"ok": False, "error": TGB.scrub(f"{type(ex).__name__}: {ex}")})
        if u.path.startswith("/api/owner/") or u.path == "/api/companies/remove":
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self._read(n) or b"{}") if 0 < n < 64 * 1024 else {}
                if u.path == "/api/companies/remove":
                    return self._json(companies_remove_post(d))
                return self._json(owner_post(u.path[len("/api/owner/"):], d))
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex), "message": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"})
        if u.path.startswith("/api/access/"):
            # custom header = browsers on other sites cannot send this without a CORS pre-flight we never allow
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self._read(n) or b"{}") if 0 < n < 1024 * 1024 else {}
                return self._json(access_post(u.path[len("/api/access/"):], d))
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"})
        if u.path in ("/api/mgmt/stock", "/api/mgmt/stock/fetch", "/api/mgmt/stock/fetch/stop"):
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self._read(n) or b"{}") if 0 < n < 65536 else {}
                if u.path == "/api/mgmt/stock":
                    return self._json(stock_post(d))
                if u.path == "/api/mgmt/stock/fetch/stop":
                    STOCK_FETCH.st["stop"] = True
                    return self._json({"ok": True})
                return self._json({"ok": True, "fetch": STOCK_FETCH.start(int(d.get("company_id") or 0), int(d.get("fy") or 0))})
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"})
        if u.path == "/api/sync/stop":
            ENGINE.stop_flag = True
            return self._json({"stopping": True})
        return self._send(404, "not found", "text/plain")


class Handler(BaseHTTPRequestHandler):
    """The old standard-library server's handler (--legacy-server): same routes via Routes."""
    def log_message(self, *a):
        pass

    def _run(self, method):
        r = Routes(self.path, self.headers, self.rfile.read, peer=self.client_address[0])
        getattr(r, method)()
        if r.reply is None:
            return
        code, b, ctype = r.reply
        self.send_response(code)
        for k, v in response_headers(ctype, len(b)):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._run("do_GET")

    def do_POST(self):
        self._run("do_POST")
