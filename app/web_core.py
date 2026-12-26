# -*- coding: utf-8 -*-
"""Start-up state shared by the routes: config, warehouse, analytics engines, request helpers.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import datetime as dt
import json
import os
import socket
import analytics as A
import calc_settings as CS
import mgmt as MG
import qa3
import ratios as RA
import ux as UXmod
import warehouse as W

HERE = os.path.dirname(os.path.abspath(__file__))
# P2-7: data outside the version folder for installer-managed installs; default = app/data as before
DATA = os.environ.get("AIFYN_DATA_DIR") or os.path.join(HERE, "data")


def data_path(p):
    """A config path: absolute stays; "data/..." goes under DATA; anything else is relative to the app folder."""
    if os.path.isabs(p):
        return p
    q = p.replace("\\", "/")
    return os.path.join(DATA, q[5:]) if q.startswith("data/") else os.path.join(HERE, p)


DEFAULTS = {
    "server_port": 8766, "tally_default_host": "localhost", "tally_default_port": 9000,
    "db_path": "data/mis_warehouse.db", "auto_sync_minutes": 15, "deep_check_every_hours": 24,
    "sync_companies": [], "sync_request_timeout_s": 120, "sync_slow_chunk_s": 20, "sync_big_chunk_mb": 20,
    "sync_pause_s": 0.15, "sync_single_request_below": 50000, "ollama": "off", "today_override": "", "lan_access": False,
    "display_name": "", "voice": "auto", "stop_old_versions": True, "whisper_model": "small", "whisper_model_dir": "models",
}


# Where this PC's own settings are saved. On an installed MIS that is the data folder, so an update (a new version
# folder with a new config.json) keeps them; otherwise app/config.json as before.
USER_CONFIG = os.path.join(DATA if os.environ.get("AIFYN_DATA_DIR") else HERE, "config.json")


def load_config():
    cfg = dict(DEFAULTS)
    for p in dict.fromkeys((os.path.join(HERE, "config.json"), USER_CONFIG)):
        if os.path.exists(p):
            try:
                cfg.update(json.load(open(p, encoding="utf-8")))
            except Exception as e:
                print("[mis] config.json could not be read:", e)
    return cfg


CFG = load_config()
WH = W.Warehouse(data_path(CFG["db_path"]))


def _ledger_fix_once():
    """One-time repair of the local database (Tally itself is only read): merge a ledger stored twice
    after a rename in Tally, and re-run the CC / OD rule (CC kept under Bank Accounts)."""
    if WH.kv_get("ledger_fix") == "cc-dedupe-1":
        return
    for c in WH.companies():
        try:
            n = WH.dedupe_ledgers(c["id"]); WH.reclassify(c["id"])
            if n:
                print(f"[mis] company {c['id']}: merged {n} ledger(s) stored twice after a rename in Tally", flush=True)
        except Exception as e:
            print("[mis] ledger repair skipped: company", c.get("id"), type(e).__name__, flush=True)
    WH.kv_set("ledger_fix", "cc-dedupe-1"); WH.bump_data_version()


_ledger_fix_once()
AN = A.Analytics(WH)
CALC = CS.CalcSettings(os.path.join(DATA, "calc_settings.json"))   # P2-1
AN.calc = CALC
MGM = MG.Mgmt(AN)
RAT = RA.Ratios(MGM)
UXM = UXmod.UX(AN, MGM, RAT, WH); UXM.names = CFG.get("company_display_names")
import parties as PTmod
PTY = PTmod.Parties(AN, MGM, UXM)
# P5-1: the app syncs through the connector contract (connectors/base.py). ENGINE is the Tally connector's own
# engine (same object), so its status, queue, background runner and client stay exactly as before.
from connectors.tally import TallyConnector  # noqa: E402
CONNECTOR = TallyConnector(WH, CFG, log=lambda m: print("[sync]", m, flush=True))
ENGINE = CONNECTOR.engine


def today():
    t = CFG.get("today_override")
    return dt.date.fromisoformat(t) if t else dt.date.today()


def tally_reachable():
    try:
        with socket.create_connection((CFG["tally_default_host"], int(CFG["tally_default_port"])), timeout=1.5):
            return True
    except OSError:
        return False


APP_ID = "aifyn-mis-v3"      # internal id only (never shown); keeps the single-instance check working


# ---------------------------------------------------------------- helpers
def tag_companies(obj, cids):
    """When 2+ companies are selected, add "co" (company short name) to every
    row in an API answer that refers to a ledger/party (by ledger id), so the
    dashboard can show which company each account belongs to. Rows are never
    merged across companies (ledger ids are unique per company)."""
    if len(cids) < 2:
        return obj
    cm = {c["id"]: qa3.co_short(c.get("short") or c["name"]) for c in WH.companies()}
    L = AN.ledgers(cids)

    def walk(o):
        if isinstance(o, dict):
            lid = o.get("id")
            if isinstance(lid, int) and lid in L and ("name" in o or "label" in o) and "co" not in o:
                o["co"] = cm.get(L[lid]["company_id"], "")
            elif isinstance(o.get("company_id"), int) and ("name" in o or "label" in o) and "co" not in o:
                o["co"] = cm.get(o["company_id"], "")
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return obj


def co_suffix(cids, company_id):
    if len(cids) < 2:
        return ""
    for c in WH.companies():
        if c["id"] == company_id:
            return f" ({qa3.co_short(c.get('short') or c['name'])})"
    return ""


# P5-2: a person signed in from the office network sees only their companies (None = this computer: all)
import contextvars  # noqa: E402
ALLOWED_CIDS = contextvars.ContextVar("allowed_cids", default=None)


def visible_companies():
    lim = ALLOWED_CIDS.get()
    cos = WH.companies()
    return cos if lim is None else [c for c in cos if c["id"] in lim]


def cids_from(qs):
    v = (qs.get("c", [""])[0] or "").strip()
    allc = [c["id"] for c in visible_companies()]
    if not v or v == "all":
        return allc
    ids = [int(x) for x in v.split(",") if x.strip().isdigit()]
    return [i for i in ids if i in allc] or allc[:1]


def period_from(qs):
    t = today()
    f = qs.get("from", [""])[0]
    to = qs.get("to", [""])[0]
    d1 = dt.date.fromisoformat(f) if f else A.fy_start(t)
    d2 = dt.date.fromisoformat(to) if to else t
    return d1, d2


def ask_default_period(qs):
    """Dashboard period for /api/ask. Used only when the question names no date.
    WhatsApp and other callers omit from/to, so this returns None and Q&A
    keeps its usual defaults (today for balances, this FY for sales, etc.)."""
    f = (qs.get("from", [""])[0] or "").strip()
    to = (qs.get("to", [""])[0] or "").strip()
    if not f or not to:
        return None
    try:
        d1 = dt.date.fromisoformat(f)
        d2 = dt.date.fromisoformat(to)
    except ValueError:
        return None
    if d2 < d1:
        return None
    d2 = min(d2, today())
    key = (qs.get("period", [""])[0] or "").strip()
    t = today()
    if key in ("fy", "mtd", "qtd") and d2 < dt.date(t.year if t.month >= 4 else t.year - 1, 4, 1):
        # The dashboard moved "This FY / month / quarter" back to where the selected companies' books end.
        if key == "fy":
            label, kind = f"{qa3.fy_label(d1)} (books till {qa3.nice_date(d2)})", "fy"
        elif key == "mtd":
            label, kind = d1.strftime("%B %Y"), "month"
        else:
            label, kind = f"{qa3.nice_date(d1)} to {qa3.nice_date(d2)}", "range"
        return qa3.Period(d1, d2, label, kind)
    # Every label names its dates ("FY 2025-26", not "last FY") so an answer read later still says which year.
    if key == "lfy":
        label, kind = qa3.fy_label(d1), "fy"
    elif key == "fy":
        label, kind = f"{qa3.fy_label(d1)} (till {qa3.nice_date(d2)})", "fy"
    elif key == "mtd":
        label, kind = f"{d1:%B %Y} (till {qa3.nice_date(d2)})", "month"
    elif key == "lm":
        label, kind = f"{d1:%B %Y}", "month"
    elif key == "qtd":
        label, kind = f"Q{(d1.month - 4) % 12 // 3 + 1} {qa3.fy_label(d1)} ({qa3.nice_date(d1)} to {qa3.nice_date(d2)})", "range"
    elif d1.month == 4 and d1.day == 1 and d2.month == 3 and d2.day == 31:
        label, kind = qa3.fy_label(d1), "fy"
    elif d1.day == 1 and d2 == A.month_end(d1):
        label, kind = d1.strftime("%B %Y"), "month"
    elif d1 == d2:
        label, kind = ("today" if d1 == today() else qa3.nice_date(d1)), "day"
    else:
        label, kind = f"{qa3.nice_date(d1)} to {qa3.nice_date(d2)}", "range"
    return qa3.Period(d1, d2, label, kind)
