# -*- coding: utf-8 -*-
"""End-to-end test of the Telegram bot against a local mock of api.telegram.org.

Runs a throw-away copy of the MIS (temp folder, copy of the books DB, fresh access.db) - never
touches the real data folder, never talks to Telegram, never needs a real token.

  python _tests/test_telegram.py                 (uses app/data/mis_warehouse.db)
  MIS_TEST_DB=path\\to\\mis_warehouse.db python _tests/test_telegram.py
  --no-voice   skip the voice-note part (e.g. faster-whisper not installed)

Prints every check as PASS/FAIL and the exact totals at the end."""
import html, json, os, re, shutil, socket, sqlite3, subprocess, sys, tempfile, time, urllib.parse, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import mock_telegram as MT          # noqa: E402
import telegram_bot as TGB          # noqa: E402
import access as AC                 # noqa: E402
import v2api as V2API               # noqa: E402
import books                        # noqa: E402  test books: real ones if present, else the synthetic books

TOKEN = "7012345678:AAFakeTokenForTestsOnly_abcdefghijkl0123"
NO_VOICE = "--no-voice" in sys.argv
# optional packages from requirements.txt (not installed everywhere, e.g. cloud runs): their checks are skipped
import importlib.util               # noqa: E402
if not NO_VOICE and (importlib.util.find_spec("faster_whisper") is None or not os.path.isdir(os.path.join(APP, "models"))):
    print("SKIP voice-note checks (faster-whisper or app/models not installed)")
    NO_VOICE = True
HAS_MPL = importlib.util.find_spec("matplotlib") is not None
RES = {"pass": 0, "fail": 0, "fails": []}
SECTION = {}


def check(name, ok, detail=""):
    sec = name.split(":")[0]
    SECTION.setdefault(sec, [0, 0])
    SECTION[sec][0 if ok else 1] += 1
    if ok:
        RES["pass"] += 1
        print("PASS", name, flush=True)
    else:
        RES["fail"] += 1
        RES["fails"].append(f"{name}  {detail}")
        print("FAIL", name, "|", str(detail)[:300], flush=True)
    return ok


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def plain(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h or ""))


# ------------------------------------------------------------------ throw-away MIS copy
WORK = tempfile.mkdtemp(prefix="tgtest_")
COPY = os.path.join(WORK, "app")
shutil.copytree(APP, COPY, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports", "__pycache__", "_tests", "*.log"))
os.makedirs(os.path.join(COPY, "data"))
SRC_DB = books.DB
DB = os.path.join(COPY, "data", "mis_warehouse.db")
shutil.copy2(SRC_DB, DB)
PORT = free_port()
cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
cfg.update({"server_port": PORT, "db_path": DB, "whisper_model_dir": os.path.join(APP, "models"), "auto_sync_minutes": 0}, **books.config_extra())
cfg.pop("telegram_api_base", None)
CFG_PATH = os.path.join(COPY, "config.json")


def write_cfg(**kw):
    c = dict(cfg, **kw)
    json.dump(c, open(CFG_PATH, "w", encoding="utf-8"), indent=1)


write_cfg()
MOCK = MT.Mock(TOKEN)
LOG = os.path.join(WORK, "mis.log")
PROC = {"p": None}


def http(path, data=None, headers=None, timeout=30):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(data).encode() if data is not None else None,
                                 headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def start_mis(token_env):
    env = dict(os.environ, MIS_TELEGRAM_API=MOCK.base)
    env.pop("MIS_TELEGRAM_TOKEN", None)
    if token_env:
        env["MIS_TELEGRAM_TOKEN"] = TOKEN
    PROC["p"] = subprocess.Popen([sys.executable, "mis.py", "--no-sync", "--no-browser"], cwd=COPY, env=env,
                                 stdout=open(LOG, "a"), stderr=subprocess.STDOUT)
    for _ in range(120):
        try:
            if http("/api/telegram/status", timeout=3)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def stop_mis():
    p = PROC["p"]
    if p:
        p.terminate()
        try:
            p.wait(10)
        except Exception:
            p.kill()
    PROC["p"] = None
    time.sleep(0.5)


def status():
    return json.loads(http("/api/telegram/status")[1])


def wait_state(pred, timeout=40):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        try:
            st = status()
            if pred(st):
                return st
        except Exception:
            pass
        time.sleep(0.3)
    return st


def say(uid, text=None, voice=None, chat_type="private", need=1, quiet=1.2, timeout=90):
    t0 = time.time()
    MOCK.msg(uid, text, chat_type=chat_type, voice=voice)
    chat = uid if chat_type == "private" else -100 - uid
    return MOCK.wait_replies(chat, t0, quiet=quiet, timeout=timeout, need=need)


def tap(uid, data, need=1):
    t0 = time.time()
    MOCK.callback(uid, data)
    return MOCK.wait_replies(uid, t0, need=need)


def kb_of(x):
    rm = (x or {}).get("reply_markup") or {}
    if isinstance(rm, str):
        rm = json.loads(rm)
    return rm.get("inline_keyboard") or []


def text_of(out):
    return "\n".join(x.get("text") or x.get("caption") or "" for x in out)


COMPANY_WORDS = re.compile(r"alpha|zeta|client|beta|delta|acme|epsilon|omega", re.I)
MONEY = re.compile(r"₹|\b\d[\d,.]*\s*(lakh|crore)\b")

try:
    # ============================================================ A. no token configured
    print("== A. MIS with no Telegram token", flush=True)
    check("setup:MIS starts with no token", start_mis(False))
    s, body = http("/")
    check("setup:/ is served with no token", s == 200 and "<html" in body.lower(), s)
    s, body = http("/v2")
    check("setup:/v2 is served with no token", s == 200 and "<html" in body.lower(), s)
    st = status()
    check("setup:status says not configured, bot not running", st.get("configured") is False and not st.get("running"), st)
    check("setup:no getUpdates calls without a token", "getUpdates" not in MOCK.calls, MOCK.calls[-5:])
    s, body = http("/telegram-setup")
    check("setup:/telegram-setup page served", s == 200 and "Telegram" in body and 'type="password"' in body, s)
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/telegram-setup", headers={"Host": "example.com"})
    try:
        code = urllib.request.urlopen(req, timeout=10).status
    except urllib.error.HTTPError as e:
        code = e.code
    check("setup:/telegram-setup refused for a non-local Host", code in (403, 400, 421), code)
    s, body = http("/api/telegram/test", {"token": TOKEN})
    check("setup:POST without X-MIS header refused", s == 403, s)
    s, body = http("/api/telegram/test", {"token": "not-a-token"}, {"X-MIS": "1"})
    check("setup:bad token format rejected", '"ok": false' in body.replace('"ok":false', '"ok": false') and TOKEN not in body, body[:200])
    s, body = http("/api/telegram/test", {"token": TOKEN}, {"X-MIS": "1"})
    check("setup:Test button (getMe) shows the bot username", "mis_demo_bot" in body and TOKEN not in body, body[:200])
    s, body = http("/api/telegram/token", {"token": TOKEN, "consent": True}, {"X-MIS": "1"})
    check("setup:token saved from the setup page", s == 200 and '"saved": true' in body.replace('"saved":true', '"saved": true') and TOKEN not in body, body[:200])
    tf = os.path.join(COPY, "data", "telegram_token.txt")
    check("setup:token file written", os.path.isfile(tf) and open(tf).read().strip() == TOKEN)
    if os.name != "nt":
        check("setup:token file readable by owner only", (os.stat(tf).st_mode & 0o077) == 0, oct(os.stat(tf).st_mode))
    st = wait_state(lambda s: s.get("running") and s.get("username") == "mis_demo_bot" and s.get("state") == "running")
    check("setup:bot starts after the token is saved (no restart)", st.get("running") and st.get("username") == "mis_demo_bot", st)
    check("setup:status JSON never contains the token", TOKEN not in json.dumps(st) and TOKEN.split(":")[1] not in json.dumps(st))
    s, body = http("/api/telegram/remove", {}, {"X-MIS": "1"})
    st = wait_state(lambda s: not s.get("configured"))
    check("setup:Remove deletes the token and stops polling", not os.path.isfile(tf) and st.get("configured") is False, st)
    stop_mis()

    # ============================================================ B. people + token from env
    A = AC.Access(os.path.join(COPY, "data", "access.db"))
    _db = sqlite3.connect(DB)
    cos = {r[0]: {"id": r[0], "name": r[1], "short": r[2]} for r in _db.execute("SELECT id, name, short FROM companies")}
    _db.close()
    LABEL = {i: V2API.company_label(c) for i, c in cos.items()}
    # companies by role; real-book ids: 11 = ALPHA, 9 = ZETA, 3 = the Infra company
    A11, Z9, I3 = books.cid("new_fy", 11), books.cid("main", 9), books.cid("stale", 3)

    def co(*ids):
        return [{"id": i, "name": cos[i]["name"]} for i in ids]
    people = {
        "p1": A.add_person("Tester Alpha", co(A11)),
        "p2": A.add_person("Tester Two", co(A11, Z9)),
        "p3": A.add_person("Tester All", co(*sorted(cos))),
        "p4": A.add_person("Tester Infra", co(I3)),
        "p5": A.add_person("Tester Voice", co(A11)),
        "p6": A.add_person("Tester Spare", co(A11)),
    }
    U = {"p1": 5001, "p2": 5002, "p3": 5003, "p4": 5004, "p5": 5005, "stranger": 6001, "guesser": 6002, "thief": 6003}

    print("== B. bot running against the mock Telegram", flush=True)
    check("run:MIS starts with token from env var", start_mis(True))
    st = wait_state(lambda s: s.get("state") == "running" and s.get("username"))
    check("run:bot polling, token source = environment variable", st.get("state") == "running" and "environment" in (st.get("token_source") or ""), st)
    check("run:/ still served with the bot running", http("/")[0] == 200)
    check("run:/v2 still served with the bot running", http("/v2")[0] == 200)

    # ---------------- unauthorised users get no data
    for q in ["Cash and bank balance", "Who owes us the most?", "/company", "/ideas", "/help", "/whoami", "ALPHA sales this year"]:
        out = say(U["stranger"], q)
        t = text_of(out)
        check(f"unauth:'{q}' -> only 'send your access code'", out and "access code" in t and not MONEY.search(plain(t)) and not COMPANY_WORDS.search(t)
              and not any(x["method"] == "sendPhoto" for x in out), t[:200])
    out = tap(U["stranger"], f"co:{A11}")
    check("unauth:company button tap gives no data", "access code" in text_of(out) and not COMPANY_WORDS.search(text_of(out)), text_of(out)[:200])
    out = tap(U["stranger"], "iq:0:0")
    check("unauth:ideas button tap gives no data", "access code" in text_of(out) and not MONEY.search(plain(text_of(out))), text_of(out)[:200])
    if not NO_VOICE:
        vo = open(os.path.join(HERE, "voice", "en_cash.ogg"), "rb").read()
        out = say(U["stranger"], voice=vo)
        check("unauth:voice note gives no data (asks to type the code)", "code" in text_of(out) and not MONEY.search(plain(text_of(out))), text_of(out)[:200])

    # ---------------- linking
    c1, c2, c3, c4, c5, c6 = (people[k][1] for k in ("p1", "p2", "p3", "p4", "p5", "p6"))
    out = say(U["p1"], "/code " + c1)
    check("link:/code XXXX links (Alpha only)", "connected" in text_of(out) and LABEL[A11] in text_of(out), text_of(out)[:200])
    out = say(U["p2"], "/start " + c2.replace("-", ""))
    check("link:/start <code> deep link links (11+9)", "connected" in text_of(out) and LABEL[Z9] in text_of(out) and "/company" in text_of(out), text_of(out)[:200])
    out = say(U["p3"], c3.lower())
    check("link:code typed alone (lower case) links (all companies)", "connected" in text_of(out), text_of(out)[:200])
    out = say(U["p4"], "/link " + c4)
    check("link:/link XXXX links (company 3)", "connected" in text_of(out) and LABEL[I3] in text_of(out), text_of(out)[:200])
    out = say(U["p5"], "/start")
    check("link:/start before linking asks for the code", "access code" in text_of(out))
    out = say(U["p5"], "/code " + c5)
    check("link:voice tester linked", "connected" in text_of(out))
    out = say(U["thief"], "/code " + c1)
    check("link:a code already used by another Telegram account is refused", "didn't work" in text_of(out) and not COMPANY_WORDS.search(text_of(out)), text_of(out)[:200])
    for i in range(5):
        out = say(U["guesser"], f"/code ABCDE-2345{i}")
    check("link:wrong codes refused", "didn't work" in text_of(out))
    out = say(U["guesser"], "/code " + c6)
    check("link:after 5 wrong codes even a right code waits (rate limit)", "Too many tries" in text_of(out), text_of(out)[:200])
    with sqlite3.connect(os.path.join(COPY, "data", "access.db")) as c:
        n = c.execute("SELECT COUNT(*) FROM tg_users").fetchone()[0]
        aud = c.execute("SELECT COUNT(*) FROM audit WHERE channel='telegram' AND event='telegram linked'").fetchone()[0]
    check("link:links stored in access.db (tg_users) and audited", n == 5 and aud == 5, (n, aud))
    out = say(U["p1"], "/help")
    t = text_of(out)
    picks = [l for l in plain(t).splitlines() if l.startswith("• ")]
    cat = json.loads(http(f"/api/v2/sample_questions?c={A11}")[1])
    allq = {q["q"] for g in cat.get("groups", []) for q in g["questions"]}
    check("help:/help lists 8-10 questions from the catalogue", 8 <= len(picks) <= 10 and all(p[2:] in allq for p in picks), (len(picks), picks[:3]))
    check("help:branding MIS Tool / MIS Tool by AiFyn, no personal name", "MIS Tool" in t and "AiFyn" in t and not re.search(r"owner person|tester", t, re.I), t[:300])
    out = say(U["p1"], "/ideas")
    kb = (out[-1].get("reply_markup") or {}).get("inline_keyboard") or [] if out else []
    check("help:/ideas shows a keyboard of topics", len(kb) >= 4, len(kb))
    out = tap(U["p1"], "ic:0")
    kb2 = (out[-1].get("reply_markup") or {}).get("inline_keyboard") or [] if out else []
    check("help:tapping a topic shows its questions", len(kb2) >= 2, len(kb2))
    out = tap(U["p1"], "iq:0:0", need=2)
    check("help:tapping a question answers it in ONE message that starts 'You asked: …'",
          out and out[0]["method"] == "sendMessage" and plain(out[0]["text"]).startswith("You asked") and re.search(r"\d", plain(out[0]["text"])),
          text_of(out)[:300])

    # ---------------- company selection
    out = say(U["p1"], "/company")
    check("company:one company -> says so, no keyboard", LABEL[A11] in text_of(out) and not out[-1].get("reply_markup"), text_of(out)[:200])
    out = say(U["p2"], "/company")
    kb = [b[0]["text"] for b in (out[-1].get("reply_markup") or {}).get("inline_keyboard", [])]
    check("company:/company keyboard = exact Tally names + All", kb[:-1] and sorted(x.replace("✓ ", "") for x in kb[:-1]) == sorted([LABEL[A11], LABEL[Z9]]) and "All my companies" in kb[-1], kb)
    out = tap(U["p2"], f"co:{Z9}")
    check("company:tap ZETA -> 'Now answering for' ZETA", out and out[-1]["method"] == "editMessageText" and LABEL[Z9] in out[-1]["text"] and LABEL[A11] not in out[-1]["text"], text_of(out)[:200])
    out = say(U["p2"], "Sales this year", need=1)
    t = plain(text_of(out))
    check("company:answer is for ZETA only", LABEL[Z9] in t and LABEL[A11] not in t, t[:300])
    out = say(U["p2"], "/company")
    kb = [b[0]["text"] for b in (out[-1].get("reply_markup") or {}).get("inline_keyboard", [])]
    check("company:selection persists (✓ on ZETA)", any(x.startswith("✓") and LABEL[Z9] in x for x in kb), kb)
    out = tap(U["p2"], f"co:{I3}")
    t = text_of(out)
    check("company:a company the person may not see is ignored", not out or LABEL[I3] not in t, t[:200])
    out = tap(U["p2"], "co:all")
    check("company:All -> both companies", LABEL[Z9] in text_of(out) and LABEL[A11] in text_of(out), text_of(out)[:200])

    # ---------------- ~30 text questions, compared with the dashboard's Ask bar
    import datetime as dt
    t_ = books.today()
    fy = dt.date(t_.year if t_.month >= 4 else t_.year - 1, 4, 1)
    QS = [("p1", [A11], q) for q in ["Cash and bank balance", "Who owes us the most?", "Whom do we owe the most?", "Sales in October",
                                    "Top 5 suppliers this year", "Profit this year", "Current ratio", "Cash forecast for the next 8 weeks",
                                    "Expenses this year", "Top items sold this year", "Alpha ka cash kitna hai", "top 5 suppliers is mahine",
                                    "pichle mahine ka kharcha"]]
    QS += [("p3", sorted(cos), q) for q in ["Cash and bank balance", "Who owes us the most?", "Sales vs last year", "Top customers this year",
                                            "Total purchases this year", "Loans taken", "EBITDA this year"]]
    QS += [("p2", [A11, Z9], q) for q in ["Cash and bank balance", "Who owes us the most?", "Profit this year", "Gross margin this year", "Debtor days"]]
    QS += [("p4", [I3], q) for q in ["Cash and bank balance", "Sales this year", "Who owes us the most?", "Whom do we owe?", "Cash forecast for the next 3 months"]]
    for who, ids, q in QS:
        t0 = time.time()
        out = say(U[who], q, need=1, quiet=1.5)
        msgs = [x for x in out if x["method"] == "sendMessage"]
        ref = json.loads(http("/api/v2/ask?" + urllib.parse.urlencode({"q": q, "c": ",".join(map(str, ids)), "from": fy.isoformat(),
                                                                       "to": t_.isoformat(), "period": "fy"}))[1])
        raw = "\n".join(m["text"] for m in msgs).replace("\u00a0", " ")
        t = plain(raw)
        tn = " ".join(t.split())
        lines = raw.split("\n")
        no_pre = "<pre" not in raw and "<code" not in raw
        first_ok = bool(lines) and lines[0].startswith(tuple(TGB.EMOJI.values()) + ("📌",)) and "<b>" in lines[0]
        bolds = re.findall(r"\*([^*\n]+)\*", ref.get("headline") or "")
        fig_ok = not ref.get("fmt") or ref["fmt"] in t or any(b in t for b in bolds if re.search(r"\d", b)) or len(bolds) > 1
        rowl = [l for l in lines if " — " in l and not l.startswith(("💵", "🏦", "💳", "📄", "🏢", "🏛", "<b>"))]
        one_line = all(re.search(r" — <b>[^<]*\d[^<]*</b>", l) for l in rowl)
        refrows = [r for r in (ref.get("rows") or []) if not r.get("heading") and r.get("section") != "ref"
                   and not (ref.get("intent") == "cash_bank" and r.get("section") == "fd")]     # t255: FDs = own capped block, checked below
        refrows = TGB._items_tidy(ref, refrows)
        want = refrows if ref.get("intent") == "cash_bank" else refrows[:3]
        nl = lambda x: re.sub(r"^([=+\-]\s+|Numerator:\s*|Denominator:\s*)", "", TGB.plain_md(str(x)))      # noqa: E731
        missing = [r["label"] for r in want if r.get("label") and TGB.short_name(nl(r["label"]), 80)[:12] not in tn]
        n_rows = len([l for l in rowl if re.match(r"^\d+\. ", l)])
        cap_ok = n_rows <= max(TGB.LIST_MAX, 2 * TGB.GROUP_MAX * max(1, len([r for r in ref.get("rows") or [] if r.get("heading") and r.get("co")])))
        more_ok = ref.get("intent") == "cash_bank" or len(refrows) <= 14 or "more · see dashboard" in t
        one_msg = len(msgs) == 1 or (ref.get("intent") == "cash_bank" and len(msgs) == 2 and len(ids) > 5)    # every account of 13 companies
        fu = [x for x in out if x["method"] in ("sendMessage", "sendPhoto")]
        kb = kb_of(fu[-1]) if fu else []
        kb_ok = len(kb) == min(3, len(ref.get("followups") or [])) and all(b[0]["callback_data"].startswith("fq:") for b in kb)
        ok = (bool(msgs) and ref.get("ok") and no_pre and first_ok and fig_ok and one_line and not missing and cap_ok and more_ok
              and one_msg and kb_ok and "went wrong" not in t and "Ask next" not in t and "For reference" not in t)
        check(f"ask:[{'+'.join(map(str, ids)) if who != 'p3' else 'All'}] {q}  ({time.time() - t0:.1f}s)", ok,
              f"no_pre={no_pre} first={first_ok} fig={fig_ok} one_line={one_line} missing={missing[:3]} cap={cap_ok}/{n_rows} more={more_ok} "
              f"one_msg={one_msg}/{len(msgs)} kb={kb_ok}/{len(kb)} got={raw[:300]!r}")
        if q == "Cash and bank balance" and who in ("p2", "p3"):
            labels = [TGB.plain_md(str(r.get("label") or "")) for r in refrows]
            has_cc = any(r.get("section") == "od" for r in refrows)
            miss = [x for x in labels if TGB.short_name(x, 80)[:12] not in tn]
            check(f"cash:[{who}] every cash/bank/CC row listed separately, one line each ({len(labels)} rows)", not miss and len(rowl) >= len(labels), miss[:5])
            fdt = (ref.get("totals") or {}).get("fds") or 0
            check(f"cash:[{who}] fixed deposits: own block after '= Cash & bank' + '= Cash, bank & FDs' (only when there are FDs)",
                  ("🏛 Fixed deposits —" in t and "= Cash, bank & FDs" in t and t.index("= Cash & bank") < t.index("🏛 Fixed deposits"))
                  if fdt >= 0.5 else ("Fixed deposits" not in t), (fdt, t[-600:]))
            check(f"cash:[{who}] cash in hand / banks / CC-OD in separate sections, CC/OD 'not deducted'",
                  "💵 Cash in hand" in t and "🏦 Banks" in t and (not has_cc or "💳 CC/OD used — not deducted" in t), t[:400])
            tot = next((x["fmt"] for x in ref.get("summary_tiles") or [] if x.get("label") == "Total cash & bank"), None)
            check(f"cash:[{who}] total = cash + bank, never netted with CC/OD", tot and f"Cash & bank {tot}" in t and "net of" not in t and "For reference" not in t, (tot, t[-300:]))
        if q == "Who owes us the most?" and who == "p1":
            if kb:
                fq = tap(U["p1"], kb[0][0]["callback_data"])
                ft = plain(text_of(fq))
                check("buttons:tapping a follow-up button asks that question", fq and ft.startswith("You asked") and ref["followups"][0] in ft and re.search(r"\d", ft), ft[:200])
            else:
                check("buttons:tapping a follow-up button asks that question", False, "no buttons")

    # ---------------- chart
    if not HAS_MPL:
        print("SKIP chart checks (matplotlib not installed)")
    else:
        out = say(U["p1"], "Monthly sales trend this year", need=2, quiet=2)
        ph = [x for x in out if x["method"] == "sendPhoto"]
        check("chart:trend question sends a PNG chart (sendPhoto)", ph and (ph[0].get("photo") or b"")[:8] == b"\x89PNG\r\n\x1a\n", [x["method"] for x in out])
        tx = [x for x in out if x["method"] == "sendMessage"]
        cap = ph[0].get("caption") if ph else ""
        check("chart:short caption, not the headline again", cap and len(cap) <= 40 and tx and plain(cap)[2:] not in plain(tx[0]["text"]).split("\n")[0], (cap, tx[0]["text"][:80] if tx else ""))
        check("chart:one text message + the chart, buttons under the chart", len(tx) == 1 and len(ph) == 1 and kb_of(ph[0]) and not kb_of(tx[0]), [x["method"] for x in out])

    # ---------------- logout / regenerate
    out = say(U["p4"], "/logout")
    check("logout:/logout unlinks", "unlinked" in text_of(out))
    out = say(U["p4"], "Cash and bank balance")
    check("logout:after /logout no data, asks for code", "access code" in text_of(out) and not MONEY.search(plain(text_of(out))), text_of(out)[:200])
    out = say(U["p4"], "/code " + c4)
    check("logout:same code links again after /logout", "connected" in text_of(out))
    A.regenerate(people["p4"][0])
    out = say(U["p4"], "Cash and bank balance")
    check("logout:new code on the Access page unlinks Telegram too", "access code" in text_of(out) and not MONEY.search(plain(text_of(out))), text_of(out)[:200])
    out = say(U["p1"], "Cash and bank balance", chat_type="group")
    check("group:linked person in a group chat gets no figures", "directly" in text_of(out) and not MONEY.search(plain(text_of(out))), text_of(out)[:200])

    # ---------------- voice notes
    if not NO_VOICE:
        idx = json.load(open(os.path.join(HERE, "voice", "index.json"), encoding="utf-8"))
        VRES = []
        for it in idx:
            if not os.path.exists(os.path.join(HERE, "voice", it["file"])):     # samples that spoke real names were removed
                print("SKIP voice:", it["file"], "(sample not in the repo)")
                continue
            audio = open(os.path.join(HERE, "voice", it["file"]), "rb").read()
            t0 = time.time()
            n_before = len([x for x in MOCK.sent if x["method"] == "sendChatAction" and str(x.get("chat_id")) == str(U["p5"])])
            out = say(U["p5"], voice=audio, need=1, quiet=1.5, timeout=180)
            el = time.time() - t0
            typing = len([x for x in MOCK.sent if x["method"] == "sendChatAction" and str(x.get("chat_id")) == str(U["p5"])]) > n_before
            msg1 = plain(out[0]["text"]).split("\n") if out and out[0].get("text") else [""]
            heard = msg1[0].lstrip("🎙 ").strip()
            first = (msg1[1] if len(msg1) > 1 else "").replace(" · ", " ")
            for mname in TGB.MONTHS:          # the phone headline says 'Oct 2026'; the expectations say 'october 2026'
                first = re.sub(rf"\b{mname[:3]}(?= \d{{4}})", mname, first)
            first = first.lower()
            exp_ok = any(e in first for e in it["expect_in_headline"])
            per_ok = not it.get("expect_period") or any(e in first for e in it["expect_period"])
            ok = heard.startswith("You asked:") and exp_ok and per_ok and typing and len([x for x in out if x["method"] == "sendMessage"]) == 1
            VRES.append((it["file"], ok, el, heard))
            tag = "held-out" if it.get("held_out") else "tuned"
            check(f"voice:{it['file']} [{tag}] '{it['text']}' ({el:.1f}s)", ok,
                  f"heard={heard[:120]!r} first_line={first[:160]!r} intent_ok={exp_ok} period_ok={per_ok} typing={typing}")
        print("  voice transcripts:")
        for f, ok, el, h in VRES:
            print(f"   {'ok ' if ok else 'BAD'} {el:5.1f}s {f:22s} {h}")

    # ---------------- network resilience
    print("== resilience", flush=True)
    MOCK.mode = "drop"
    MOCK.kick()
    st = wait_state(lambda s: "offline" in (s.get("state") or "") or "retry" in (s.get("state") or ""), timeout=20)
    check("net:connection drops -> bot shows 'offline - retrying', MIS still up", ("offline" in (st.get("state") or "") or "retry" in (st.get("state") or "")) and http("/v2")[0] == 200, st)
    t0 = time.time()
    MOCK.msg(U["p1"], "Cash and bank balance")
    time.sleep(6)
    MOCK.mode = "502"
    time.sleep(4)
    MOCK.mode = "ok"
    out = MOCK.wait_replies(U["p1"], t0, timeout=60)
    check("net:question sent during the outage is answered after it ends", out and "Cash & bank" in plain(text_of(out)) and re.search(r"\d", plain(text_of(out))), text_of(out)[:200])
    check("net:status shows the last problem without the token", st.get("last_error") and TOKEN not in json.dumps(status()), status().get("last_error"))
    MOCK.mode = "409"
    MOCK.kick()
    t0 = time.time()
    time.sleep(1)
    MOCK.msg(U["p1"], "Current ratio")
    out = MOCK.wait_replies(U["p1"], t0, timeout=60)
    check("net:409 conflict (another copy polling) -> recovers", bool(out) and re.search(r"\d", plain(text_of(out))), text_of(out)[:200])
    MOCK.mode = "429"
    MOCK.kick()
    t0 = time.time()
    time.sleep(1)
    MOCK.msg(U["p1"], "Profit this year")
    out = MOCK.wait_replies(U["p1"], t0, timeout=60)
    check("net:429 rate limit -> waits and recovers", bool(out), text_of(out)[:200])
    for bad in [{"message": {"chat": {"id": 1, "type": "private"}, "text": "x"}}, {"weird": 1},
                {"message": {"from": {"id": "abc"}, "chat": {"id": "abc", "type": "private"}, "text": "hi"}},
                {"callback_query": {"from": {"id": 5001}}}, {"message": {"from": {"id": 5001}, "chat": {"id": 5001, "type": "private"}, "sticker": {}}}]:
        MOCK.push(bad)
    t0 = time.time()
    time.sleep(1)
    MOCK.msg(U["p1"], "Sales this year")
    out = MOCK.wait_replies(U["p1"], t0, need=2, timeout=60)
    check("net:malformed updates are skipped, bot keeps answering", any(re.search(r"\d", plain(x.get("text") or "")) for x in out), text_of(out)[:200])
    check("net:bot thread still running", status().get("running"))

    # ---------------- formatting checks over everything sent
    allmsgs = [x for x in MOCK.sent if x["method"] in ("sendMessage", "editMessageText")]
    check(f"format:all {len(allmsgs)} messages accepted as Telegram HTML (no plain-text fallback)", not MOCK.html_errors, MOCK.html_errors[:3])
    check("format:every message under 4096 characters", all(len(x["text"]) <= 4096 for x in allmsgs), max(len(x["text"]) for x in allmsgs))
    bad = [x["text"][:150] for x in allmsgs if re.search(r"owner\s*person|tester (alpha|two|all|infra|voice|spare)", x["text"], re.I)]
    check("format:no message names the owner or the person linked (only party names from the books)", not bad, bad[:2])
    check("format:no <pre> / <code> blocks anywhere", not any(("<pre" in x["text"] or "<code" in x["text"]) for x in allmsgs),
          [x["text"][:80] for x in allmsgs if "<pre" in x["text"] or "<code" in x["text"]][:2])
    check("format:no 'Ask next:' text lines and no method footnotes", not any(re.search(r"Ask next:|Sales = net of|For reference:", x["text"]) for x in allmsgs))
    ans = [x["text"].replace("\u00a0", " ") for x in allmsgs if x["method"] == "sendMessage"]
    ans = [x for x in ans if " — <b>" in x]
    longest = max((len(plain(l)) for x in ans for l in x.split("\n") if " — " in l), default=0)
    check(f"format:list rows stay short for a phone line (longest {longest} chars)", longest <= 60, longest)
    stop_mis()

    # ============================================================ C. restart: persistence + voice not installed
    print("== C. restart with voice model missing", flush=True)
    write_cfg(whisper_model="not-downloaded")
    check("restart:MIS restarts", start_mis(True))
    wait_state(lambda s: s.get("state") == "running")
    out = say(U["p2"], "/company")
    kb = [b[0]["text"] for b in (out[-1].get("reply_markup") or {}).get("inline_keyboard", [])] if out else []
    check("restart:links and 'All' selection survive a restart", kb and kb[-1].startswith("✓ All"), kb)
    out = say(U["p5"], voice=open(os.path.join(HERE, "voice", "en_cash.ogg"), "rb").read())
    check("restart:voice not set up -> 'please type'", "not set up" in text_of(out) and "type" in text_of(out), text_of(out)[:200])
    st = status()
    check("restart:status shows voice not ready", st.get("voice_ready") is False, st)
    stop_mis()

    # ============================================================ unit: escaping / splitting / chart
    print("== unit", flush=True)
    check("unit:esc", TGB.esc("A&B <Ltd> \"x\"") in ("A&amp;B &lt;Ltd&gt; \"x\"", "A&amp;B &lt;Ltd&gt; &quot;x&quot;"), TGB.esc("A&B <Ltd>"))
    check("unit:scrub removes a token from an error", TOKEN not in TGB.scrub(f"https://api.telegram.org/bot{TOKEN}/getMe failed"))
    body = "\n".join(f"{i}. " + TGB.esc(f"Party <&> no {i}") + f" — <b>₹{i * 1234567:,}</b>" for i in range(300))
    rows = [("p", body), ("p", "<b>" + TGB.esc("Long & <tricky> paragraph ") * 400 + "</b>")]
    ms = TGB.pack([("p", "<b>Head</b>")] + rows)
    errs = [MT.check_html(m) for m in ms]
    check(f"unit:pack splits a 300-row answer + 10k paragraph into {len(ms)} valid messages", len(ms) > 3 and not any(errs), [e for e in errs if e][:2])
    joined = "\n".join(plain(m) for m in ms)
    check("unit:split keeps every row, in order, each on one line", all(re.search(rf"(^|\n){i}\. Party <&> no {i} — ₹", joined) for i in range(300))
          and joined.index("Party <&> no 299") > joined.index("Party <&> no 1 "))
    check("unit:no <pre> in split pieces", not any("<pre" in m for m in ms))
    sn = TGB.short_name("SUPERMAX DRUGS AND PHARMACEUTICALS (P) LTD.")
    check("unit:short_name drops (P) LTD. and cuts to ~30 chars with …", sn.endswith("…") and 26 <= len(sn) <= 30 and "LTD" not in sn, sn)
    check("unit:short_name drops account-number tails, keeps (CC)",
          [TGB.short_name(x) for x in ("SBI FIXED DEPOSIT (A/C NO. 41558405270)", "STATE BANK OF INDIA (CC ACCOUNT)")] == ["SBI FIXED DEPOSIT", "STATE BANK OF INDIA (CC)"])
    check("unit:short_name drops (DR.), PVT. LTD., PRIVATE LIMITED, LLP",
          [TGB.short_name(x) for x in ("ATLAS TRADING CO. (DR.)", "MERIDIAN DRUGS PVT. LTD.", "Beta Infra Private Limited", "Omega Foods LLP")]
          == ["ATLAS TRADING CO", "MERIDIAN DRUGS", "Beta Infra", "Omega Foods"],
          [TGB.short_name(x) for x in ("ATLAS TRADING CO. (DR.)", "MERIDIAN DRUGS PVT. LTD.", "Beta Infra Private Limited", "Omega Foods LLP")])
    fake = {"ok": True, "intent": "cash_bank", "headline": "Cash & bank today: *₹10.00 lakh* – cash ₹4.00 lakh · bank ₹6.00 lakh", "fmt": "₹10.00 lakh",
            "summary_tiles": [{"label": "Cash in hand", "fmt": "₹4.00 lakh"}, {"label": "Bank", "fmt": "₹6.00 lakh"},
                              {"label": "Total cash & bank", "fmt": "₹10.00 lakh"}, {"label": "CC / OD used", "fmt": "₹50.00 lakh"}],
            "rows": [{"heading": True, "label": "Cash in hand", "fmt": "₹4.00 lakh", "section": "cash"}, {"label": "Cash", "fmt": "₹4.00 lakh", "section": "cash"},
                     {"heading": True, "label": "Bank accounts", "fmt": "₹6.00 lakh", "section": "bank"},
                     {"label": "HDFC CURRENT ACCOUNT NO 50200012345678", "fmt": "₹6.00 lakh", "section": "bank"},
                     {"heading": True, "label": "CC / OD used", "fmt": "₹50.00 lakh", "section": "od"},
                     {"label": "SBI CASH CREDIT A/C", "fmt": "-₹50.00 lakh", "section": "od"},
                     {"heading": True, "label": "Loans taken", "fmt": "₹1.00 crore", "section": "loans"},
                     {"label": "For reference: cash & bank net of CC / OD used", "fmt": "-₹40.00 lakh", "section": "ref"}],
            "note": "All 3 cash, bank and CC/OD accounts listed (zero balances left out). Long paragraph.", "followups": ["Cash flow this month"]}
    ct, cfu = TGB.render(fake, ["X LTD"])
    ct = ct.replace("\u00a0", " ")
    cl = ct.split("\n")
    check("unit:cash render - one line per account, sections, total not netted, no reference line / footer",
          any(l.startswith("Cash — <b>₹4.00 lakh") for l in cl) and any(l.startswith("HDFC CURRENT") and "<b>₹6.00 lakh</b>" in l for l in cl)
          and any(l.startswith("SBI CASH CREDIT") and "<b>₹50.00 lakh</b>" in l for l in cl) and "Cash &amp; bank ₹10.00 lakh" in ct
          and "💳 <b>CC/OD used — not deducted" in ct and "📄 <b>Loans taken — ₹1.00 crore" in ct and "-₹40.00 lakh" not in ct
          and "All 3 cash" not in ct and cfu == ["Cash flow this month"], ct)
    png = TGB.chart_png_mpl({"labels": ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"],
                             "series": [{"name": "Sales", "data": [5e6, 0, 3.2e6, 0, 0, 1e5, -2e5, 7e6, 0, 0, 0, 0]}]}, "Sales by month")
    if png is not None:
        open(os.path.join(WORK, "chart_sample.png"), "wb").write(png)
    try:
        import matplotlib  # noqa: F401
        has_mpl = True
    except Exception:
        has_mpl = False
    check(f"unit:chart PNG with zeros and a negative month (matplotlib {'present' if has_mpl else 'missing - chart skipped'})",
          (png is not None and png[:8] == b"\x89PNG\r\n\x1a\n") if has_mpl else png is None)
    log = open(LOG, encoding="utf-8", errors="replace").read()
    check("secret:token never appears in the MIS log", TOKEN not in log and TOKEN.split(":")[1] not in log)
finally:
    stop_mis()
    MOCK.close()

print()
for k, (p, f) in SECTION.items():
    print(f"  {k:10s} {p:3d} passed  {f:3d} failed")
print(f"TOTAL: {RES['pass']} passed, {RES['fail']} failed  (work folder {WORK})")
for f in RES["fails"]:
    print("  FAILED:", f)
sys.exit(1 if RES["fail"] else 0)
