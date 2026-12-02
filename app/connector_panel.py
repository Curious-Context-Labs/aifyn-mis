#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tally Connector Panel
=====================
A small local web page that lets you:
  1. See which companies are currently open in Tally
  2. Select a company and period
  3. Click Fetch to pull data into the dashboard

Run:  python connector_panel.py
  or  double-click  Run-Connector-Panel.bat
"""
import os, sys, json, threading, webbrowser, datetime as dt, subprocess
import urllib.request, urllib.error, socket, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mis_legacy as mis   # reuse group/ledger parsing + bucket classification (same folder)

HERE          = os.path.dirname(os.path.abspath(__file__))
HOST_T        = "localhost"
PORTS         = list(range(9000, 9011))
EXPORT_DIR    = os.path.join(HERE, "tally_exports")
COMPANIES_DIR = os.path.join(EXPORT_DIR, "companies")
GROUPS_FILE   = os.path.join(EXPORT_DIR, "_groups.xml")
LEDGERS_FILE  = os.path.join(EXPORT_DIR, "_ledgers.xml")
BILLS_FILE    = os.path.join(EXPORT_DIR, "_bills.xml")
CASHFLOW_FILE = os.path.join(EXPORT_DIR, "_cashflow.json")
META_FILE     = os.path.join(EXPORT_DIR, "_meta.json")
STATUS_FILE   = os.path.join(EXPORT_DIR, "_status.json")
SERVER_PORT   = 8765
MIS_PORT      = 8766
_fetch_lock  = threading.Lock()
_fetch_log   = []          # live log lines sent to browser


# ── Tally HTTP helpers ────────────────────────────────────────────────────────

def _xml_coll(name, ctype, fetch, frm="", to=""):
    df  = f"<SVFROMDATE>{frm}</SVFROMDATE>" if frm else ""
    dtt = f"<SVTODATE>{to}</SVTODATE>"      if to  else ""
    return (
        f"<ENVELOPE><HEADER><VERSION>1</VERSION>"
        f"<TALLYREQUEST>Export</TALLYREQUEST>"
        f"<TYPE>Collection</TYPE><ID>{name}</ID></HEADER>"
        f"<BODY><DESC><STATICVARIABLES>"
        f"<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{df}{dtt}"
        f"</STATICVARIABLES><TDL><TDLMESSAGE>"
        f"<COLLECTION NAME=\"{name}\" ISMODIFY=\"No\">"
        f"<TYPE>{ctype}</TYPE><FETCH>{fetch}</FETCH>"
        f"</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )

def _xesc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def _ledger_vouchers_xml(ledger_name, frm, to, company=""):
    """Tally's native 'Ledger Vouchers' report — the same thing Tally shows
    you when you drill into a ledger's account statement (Display > Account
    Books > Ledger). Scoped server-side to just this one ledger's own
    transactions, so it's fast and safe even for a full year — unlike
    pulling the whole company's Day Book, which is what the rest of this
    file deliberately avoids doing.

    SVCURRENTCOMPANY is included explicitly: report-based EXPORTDATA
    requests (unlike TYPE=Collection requests) do not always default to
    whichever company is open in Tally, and silently return an empty
    result (no error, no vouchers) if it's omitted."""
    ln = _xesc(ledger_name)
    cvars = (
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        f"<SVFROMDATE>{frm}</SVFROMDATE><SVTODATE>{to}</SVTODATE>"
        f"<LEDGERNAME>{ln}</LEDGERNAME>"
    )
    if company:
        cvars += f"<SVCURRENTCOMPANY>{_xesc(company)}</SVCURRENTCOMPANY>"
    return (
        "<ENVELOPE><HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER>"
        "<BODY><EXPORTDATA><REQUESTDESC>"
        "<REPORTNAME>Ledger Vouchers</REPORTNAME>"
        f"<STATICVARIABLES>{cvars}</STATICVARIABLES>"
        "</REQUESTDESC></EXPORTDATA></BODY></ENVELOPE>"
    )


_MONTH3 = {"jan":"01","feb":"02","mar":"03","apr":"04","may":"05","jun":"06",
           "jul":"07","aug":"08","sep":"09","oct":"10","nov":"11","dec":"12"}

def _tally_date_to_iso(s):
    """'21-Mar-26' -> '20260321'. Returns '' if it doesn't match."""
    s = (s or "").strip()
    m = re.match(r'^(\d{1,2})-([A-Za-z]{3})-(\d{2,4})$', s)
    if not m:
        return ""
    dd, mon, yy = m.groups()
    mm = _MONTH3.get(mon.lower())
    if not mm:
        return ""
    if len(yy) == 2:
        yy = "20" + yy
    try:
        return f"{yy}{mm}{int(dd):02d}"
    except ValueError:
        return ""

_VTYPE_ABBR = {
    "rcpt": "Receipt", "pymt": "Payment", "cntra": "Contra", "contra": "Contra",
    "jrnl": "Journal", "sales": "Sales", "purc": "Purchase", "purch": "Purchase",
    "cr note": "Credit Note", "dr note": "Debit Note",
}

def _parse_ledger_vouchers(xml_text):
    """Parse a 'Ledger Vouchers' XML response into a list of flow records,
    each with the counter-party ledger for that transaction (which lets us
    classify by debtor / creditor / loan account / etc.).

    TallyPrime returns TWO different shapes depending on version/report:

    1. Nested — <VOUCHER> with <ALLLEDGERENTRIES.LIST> child lines (what the
       official Tally XML docs show for Day-Book-style collection exports).

    2. Flat — a plain, repeating run of <DSPVCHDATE>/<DSPVCHLEDACCOUNT>/
       <DSPVCHTYPE>/<DSPVCHDRAMT>/<DSPVCHCRAMT> siblings with NO per-row
       wrapper element (what this specific 'Ledger Vouchers' report-based
       EXPORTDATA request actually returns on TallyPrime in practice — the
       DSPVCHLEDACCOUNT field IS already the counter-party, viewed from the
       queried ledger's own account-statement perspective, and the DR/CR
       column that's populated tells us the direction: a debit to a bank/
       cash/FD ledger is money coming IN (receipt), a credit is money going
       OUT (payment) — same as reading a bank ledger's own statement).

    We try the nested shape first and fall back to the flat shape."""
    root = mis._root(xml_text)
    out = []

    vouchers = list(root.iter("VOUCHER"))
    if vouchers:
        for v in vouchers:
            date = mis.clean(v.findtext("DATE"))
            vtype = mis.clean(v.findtext("VOUCHERTYPENAME"))
            vno = mis.clean(v.findtext("VOUCHERNUMBER"))
            narr = mis.clean(v.findtext("NARRATION"))
            guid = mis.clean(v.findtext("GUID") or v.findtext("ALTERID") or "")
            entries = []
            seen_lists = list(v.findall("ALLLEDGERENTRIES.LIST")) or list(v.findall("LEDGERENTRIES.LIST"))
            for le in seen_lists:
                lname = mis.clean(le.findtext("LEDGERNAME"))
                amt = mis._num(le.findtext("AMOUNT"))
                if lname:
                    entries.append({"ledger": lname, "amount": amt})
            if not date or not entries:
                continue
            if not guid:
                guid = f"{date}|{vtype}|{vno}|{round(sum(e['amount'] for e in entries) * 100)}"
            out.append({"date": date, "vtype": vtype, "vno": vno, "narration": narr,
                         "guid": guid, "entries": entries})
        if out:
            return out

    # ── flat DSPVCH* fallback ──────────────────────────────────────────
    records = []
    cur = None
    for el in root.iter():
        tag = el.tag
        if tag == "DSPVCHDATE":
            if cur is not None:
                records.append(cur)
            cur = {}
        if cur is not None and tag.startswith("DSPVCH"):
            cur.setdefault(tag, (el.text or "").strip())
    if cur is not None:
        records.append(cur)

    for r in records:
        date = _tally_date_to_iso(r.get("DSPVCHDATE", ""))
        party = mis.clean(r.get("DSPVCHLEDACCOUNT", ""))
        if not date or not party:
            continue
        vtype_raw = mis.clean(r.get("DSPVCHTYPE", ""))
        vtype = _VTYPE_ABBR.get(vtype_raw.lower(), vtype_raw)
        vno = mis.clean(r.get("DSPVCHVCHNO", ""))
        narr = mis.clean(r.get("DSPVCHNARRATION", ""))
        dr = mis._num(r.get("DSPVCHDRAMT", ""))
        cr = mis._num(r.get("DSPVCHCRAMT", ""))
        if dr:
            amt = abs(dr)     # debit to the queried ledger = money in = receipt
        elif cr:
            amt = -abs(cr)    # credit to the queried ledger = money out = payment
        else:
            continue
        guid = f"{date}|{vtype}|{party}|{vno}|{round(amt * 100)}"
        out.append({"date": date, "vtype": vtype, "vno": vno, "narration": narr,
                     "guid": guid, "entries": [{"ledger": party, "amount": amt}]})
    return out


def _post(port, payload, timeout=10):
    req = urllib.request.Request(
        f"http://{HOST_T}:{port}",
        data=payload.encode("utf-8"),
        headers={"Content-Type": "text/xml"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")

def _company_name_xml():
    """Several XML formats to try — TallyPrime responds differently across versions."""
    # Method A: Collection of Company objects
    yield (
        "<ENVELOPE><HEADER><VERSION>1</VERSION>"
        "<TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>CmpList</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        "</STATICVARIABLES><TDL><TDLMESSAGE>"
        "<COLLECTION NAME=\"CmpList\" ISMODIFY=\"No\">"
        "<TYPE>Company</TYPE><FETCH>NAME, STARTINGFROM</FETCH>"
        "</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )
    # Method B: Function call $$CurrentCompany
    yield (
        "<ENVELOPE><HEADER><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Function</TYPE><ID>$$CurrentCompany</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        "</STATICVARIABLES></DESC></BODY></ENVELOPE>"
    )
    # Method C: Request just ledger NAME — company appears in SVCURRENTCOMPANY
    yield (
        "<ENVELOPE><HEADER><VERSION>1</VERSION>"
        "<TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>CmpProbe</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        "</STATICVARIABLES><TDL><TDLMESSAGE>"
        "<COLLECTION NAME=\"CmpProbe\" ISMODIFY=\"No\">"
        "<TYPE>Ledger</TYPE><FETCH>NAME</FETCH>"
        "</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )

# These strings appear in Tally XML as tag values but are NOT company names
_NOT_NAMES = {
    "", "1", "0", "yes", "no", "xml", "name", "parent", "ledger",
    "company", "group", "voucher", "tallymessage", "envelope",
    "collection", "data", "body", "header", "desc",
}

def _extract_names(xml_text):
    """Extract likely company names from a Tally XML response."""
    candidates = []
    # Pattern 1: NAME attribute on any tag  e.g. <COMPANY NAME="Acme Ltd">
    for m in re.finditer(r'\bNAME="([^"]{3,})"', xml_text):
        candidates.append(m.group(1))
    # Pattern 2: <NAME> tag content
    for m in re.finditer(r'<NAME>([^<]{3,})</NAME>', xml_text):
        candidates.append(m.group(1))
    # Pattern 3: <SVCURRENTCOMPANY> tag (TallyPrime often includes this)
    for m in re.finditer(r'<SVCURRENTCOMPANY>([^<]{3,})</SVCURRENTCOMPANY>', xml_text):
        candidates.append(m.group(1))

    seen, out = set(), []
    for n in candidates:
        n = n.replace("&amp;", "&").replace("&#4;", "").strip()
        nl = n.lower()
        if nl in _NOT_NAMES:
            continue
        # Skip if it looks like a Tally field name (all caps, short, no spaces)
        if re.match(r'^[A-Z_]{2,20}$', n):
            continue
        # Skip numbers
        if re.match(r'^[\d\.\-]+$', n):
            continue
        if nl not in seen:
            seen.add(nl)
            out.append(n)
    return out

def _companies_on(port):
    """Try several XML requests to get the open company name from Tally."""
    for xml in _company_name_xml():
        try:
            x = _post(port, xml, timeout=6)
            names = _extract_names(x)
            if names:
                return names
        except Exception:
            continue
    return []

def _auto_port(company_hint=""):
    """Find a live Tally port without the caller having to run /api/detect
    first — used by the MIS dashboard's period-change control, which only
    knows the company name, not the port. Prefers a port whose open company
    matches company_hint; falls back to the first port with any company open."""
    results = detect_tally()
    live = [r for r in results if r.get("companies")]
    if not live:
        return None
    if company_hint:
        hint = company_hint.strip().lower()
        for r in live:
            for c in r["companies"]:
                if c.strip().lower() == hint:
                    return r["port"]
    return live[0]["port"]


def detect_tally():
    """Scan ports 9000-9010. Return list of {port, companies, raw_snippet}."""
    results = []
    for p in PORTS:
        try:
            x = _post(p, _xml_coll("Probe", "Ledger", "NAME"), timeout=5)
            reachable = ("<LEDGER" in x or "<ENVELOPE" in x or "<STATUS>" in x)
            if not reachable:
                continue
            comps = _companies_on(p)
            # raw snippet for debug — first 300 chars stripped of whitespace
            snippet = re.sub(r'\s+', ' ', x[:300]).strip()
            results.append({"port": p, "companies": comps, "snippet": snippet})
        except (socket.timeout, TimeoutError,
                urllib.error.URLError, ConnectionRefusedError):
            continue
        except Exception:
            continue
    return results


# ── current-FY helper ─────────────────────────────────────────────────────────

def _fy_dates():
    t = dt.date.today()
    if t.month >= 4:
        return f"{t.year}0401", f"{t.year + 1}0331"
    return f"{t.year - 1}0401", f"{t.year}0331"


# ── fetch data ────────────────────────────────────────────────────────────────

def _log(msg):
    _fetch_log.append(msg)
    print(msg, flush=True)

def fetch_data(port, company, frm, to):
    """Pull groups + ledgers from Tally for the given period. Returns status dict."""
    global _fetch_log
    _fetch_log = []
    os.makedirs(EXPORT_DIR, exist_ok=True)

    _log(f"Connecting to Tally on port {port}...")
    _log(f"Selected : {company or '(open company)'}")
    _log(f"Period   : {frm} → {to}")

    try:
        # ── Step 0: verify which company Tally ACTUALLY has open ─────────
        _log("Checking which company is open in Tally right now...")
        actual_names = _companies_on(port)
        actual = actual_names[0] if actual_names else ""
        if actual and company and actual.strip().lower() != company.strip().lower():
            _log(f"⚠  MISMATCH DETECTED!")
            _log(f"   You selected : '{company}'")
            _log(f"   Tally has open: '{actual}'")
            _log(f"   Tally serves whichever company it has open — not what you click.")
            _log(f"   To fetch '{company}', open it in Tally first, then Scan & Fetch again.")
            _log(f"   Proceeding — saving data as '{actual}' (what is actually open).")
            company = actual
        elif actual:
            _log(f"✓  Confirmed: '{actual}' is open in Tally")
            if not company:
                company = actual
        else:
            _log(f"   (Could not confirm company name — continuing with selected)")
        # ─────────────────────────────────────────────────────────────────

        _log("Pulling groups...")
        g = _post(port, _xml_coll("CGroups", "Group", "NAME, PARENT"), timeout=15)
        open(GROUPS_FILE, "w", encoding="utf-8").write(g)
        _log(f"  Groups: {g.count('<GROUP ')} found")

        _log("Pulling ledger opening + closing balances (do NOT click anything in Tally)...")
        # No date filter — Tally caches current closing balances.
        # A date range forces full recomputation = very slow = crash.
        # OPENINGBALANCE is required so the MIS/fund-flow view can show real
        # period movement (closing - opening) instead of treating the whole
        # closing balance as "new" money, which was inflating Sources hugely.
        l = _post(port, _xml_coll("CLedgers", "Ledger",
                  "NAME, PARENT, OPENINGBALANCE, CLOSINGBALANCE"), timeout=300)
        open(LEDGERS_FILE, "w", encoding="utf-8").write(l)
        n_led = l.count("<LEDGER ")
        _log(f"  Ledgers: {n_led} found")

        if n_led == 0:
            return {"ok": False, "message": "No ledgers returned. Check that the company is open and the date range is correct."}

        # ── real transaction-level cash flow ────────────────────────────
        # The old "Fund flow" view only compared ledger closing vs opening
        # balances — that's a net balance-sheet movement, not actual cash
        # flow. To build a real one we walk every bank/cash/FD ledger's own
        # voucher history for the period (a native, ledger-scoped Tally
        # report — safe even for a full year) and classify each transaction
        # by whichever ledger is on the other side (debtor, creditor, loan
        # account, etc.). Any failure here is non-fatal — the core
        # groups/ledgers fetch above has already succeeded and is saved
        # regardless of what happens next.
        cashflow_entries = []
        try:
            gmap = mis.parse_groups(g)
            ledger_objs = mis.parse_ledgers(l)
            ledger_parent = {x["name"]: x["parent"] for x in ledger_objs}
            spine_names = sorted({x["name"] for x in ledger_objs
                                   if mis.bucket_of_ledger(x, gmap) in ("bank", "cash", "deposits")})
            _log(f"Pulling transaction detail for {len(spine_names)} bank/cash/FD ledger(s) "
                 f"(do NOT click anything in Tally)...")
            raw_vouchers = {}   # guid -> voucher — naturally dedups a voucher seen from >1 spine ledger
            n_errors = 0
            n_empty = 0
            first_empty_snippet = None
            for nm in spine_names:
                try:
                    vx = _post(port, _ledger_vouchers_xml(nm, frm, to, company), timeout=180)
                    vs = _parse_ledger_vouchers(vx)
                    if vs:
                        for v in vs:
                            raw_vouchers[v["guid"]] = v
                    else:
                        n_empty += 1
                        if first_empty_snippet is None:
                            # Capture what Tally actually sent back for the FIRST
                            # ledger that produced no vouchers, so a genuine data
                            # issue (ledger has no activity) can be told apart
                            # from a request/format issue (Tally returned an
                            # error or an unrecognised-report message instead of
                            # voucher data). Look for common Tally error markers.
                            low = vx.lower()
                            if "lineerror" in low or "could not" in low or "unable to" in low or ("<voucher" not in low and "dspvch" not in low):
                                snippet = re.sub(r'\s+', ' ', vx)[:600]
                                first_empty_snippet = snippet
                except Exception as ex:
                    n_errors += 1
                    _log(f"  ⚠ Could not pull transactions for '{nm}': {ex}")

            if n_empty and not raw_vouchers:
                _log(f"  ⚠ {n_empty} ledger(s) returned zero vouchers and none had any transactions found.")
                if first_empty_snippet:
                    _log(f"  ⚠ Tally response sample (first empty ledger): {first_empty_snippet}")

            spine_set = set(spine_names)
            for v in raw_vouchers.values():
                nonspine = [e for e in v["entries"] if e["ledger"] not in spine_set]
                if not nonspine:
                    continue   # every line is a bank/cash/FD ledger — internal transfer, not real in/outflow
                for e in nonspine:
                    b = mis.bucket_of(ledger_parent.get(e["ledger"], ""), gmap)
                    amt = round(e["amount"])
                    if amt == 0:
                        continue
                    cashflow_entries.append({
                        "date": v["date"], "vtype": v["vtype"], "vno": v["vno"],
                        "party": e["ledger"], "narration": v["narration"],
                        "bucket": b, "amount": amt,
                    })
            _log(f"  Cash flow: {len(cashflow_entries)} transaction line(s) "
                 f"across {len(raw_vouchers)} voucher(s)  "
                 f"({n_errors} ledger error(s), {n_empty} empty ledger(s))")
        except Exception as ex:
            _log(f"  ⚠ Transaction-level cash flow unavailable this fetch: {ex}")
            cashflow_entries = []
        # ─────────────────────────────────────────────────────────────────

        # ── v2: date-wise detail for P&L and customer ledgers ───────────
        # Same safe, ledger-scoped 'Ledger Vouchers' report as above, run on
        # the Sales / Purchase / Expense / Income ledgers (gives month-wise
        # sales & expenses) and on customer ledgers (gives invoice dates for
        # aging). Non-fatal: if anything fails the balances above are kept.
        ledger_txns = []
        try:
            cfg = mis.load_config()
            want = ["sales", "purchases", "expenses", "other_income"]
            if cfg.get("pull_debtor_txns", True):
                want.append("receivables")
            if cfg.get("pull_creditor_txns", False):
                want.append("payables")
            if cfg.get("pull_ledger_txns", True):
                gmap = mis.parse_groups(g)
                ledger_objs = mis.parse_ledgers(l)
                spine_set2 = {x["name"] for x in ledger_objs
                              if mis.bucket_of_ledger(x, gmap) in ("bank", "cash", "deposits")}
                targets = [x["name"] for x in ledger_objs
                           if mis.bucket_of_ledger(x, gmap) in want
                           and (abs(x["closing"] - x["opening"]) >= 1 or abs(x["closing"]) >= 1)]
                targets = targets[: int(cfg.get("max_ledger_txn_pulls", 150))]
                _log(f"Pulling date-wise detail for {len(targets)} sales/expense/customer ledger(s)...")
                n_err = 0
                for nm in targets:
                    try:
                        vx = _post(port, _ledger_vouchers_xml(nm, frm, to, company), timeout=120)
                        for v in _parse_ledger_vouchers(vx):
                            ents = v["entries"]
                            own = [e for e in ents if e["ledger"] == nm]
                            if own:   # nested shape: full voucher, Tally sign already
                                amt = sum(e["amount"] for e in own)
                                opp = [e for e in ents if e["ledger"] != nm and (e["amount"] > 0) != (amt > 0)]
                                party = max(opp, key=lambda e: abs(e["amount"]))["ledger"] if opp else ""
                            else:     # flat shape: +dr / -cr on the queried ledger
                                amt = -sum(e["amount"] for e in ents)
                                party = ents[0]["ledger"] if ents else ""
                            if round(amt) == 0:
                                continue
                            ledger_txns.append({"date": v["date"], "vtype": v["vtype"], "vno": v["vno"],
                                                "ledger": nm, "party": party, "amount": round(amt, 2),
                                                "narration": v["narration"]})
                    except Exception as ex:
                        n_err += 1
                        if n_err <= 3:
                            _log(f"  ⚠ Could not pull detail for '{nm}': {ex}")
                _log(f"  Date-wise detail: {len(ledger_txns)} line(s) ({n_err} error(s))")
        except Exception as ex:
            _log(f"  ⚠ Date-wise detail unavailable this fetch: {ex}")
            ledger_txns = []
        open(os.path.join(EXPORT_DIR, "_ledger_txns.json"), "w", encoding="utf-8").write(json.dumps(ledger_txns))
        # ─────────────────────────────────────────────────────────────────

        # Clear old bills file so dashboard does not show stale data
        open(BILLS_FILE, "w", encoding="utf-8").write("<ENVELOPE></ENVELOPE>")
        open(CASHFLOW_FILE, "w", encoding="utf-8").write(json.dumps(cashflow_entries))

        pulled = dt.datetime.now().strftime("%d-%b-%Y %H:%M")
        meta = {"from": frm, "to": to, "port": port, "company": company, "pulled": pulled}
        json.dump(meta, open(META_FILE, "w"))
        status = {
            "ok": True, "port": port, "company": company,
            "companies": [company], "ledgers": n_led,
            "pulled": pulled, "message": ""
        }
        json.dump(status, open(STATUS_FILE, "w"))

        # ── save per-company snapshot (one file per company+FY) ──────────
        os.makedirs(COMPANIES_DIR, exist_ok=True)
        safe = re.sub(r'[\\/:*?"<>|]', '_', company).strip()[:60] or "unknown"
        try:
            fy = f"FY{frm[:4][2:]}{to[:4][2:]}"   # e.g. FY2526
        except Exception:
            fy = "snap"
        snap_name = f"{safe}_{fy}.json"
        json.dump({
            "company": company, "pulled": pulled,
            "from": frm, "to": to, "port": port,
            "groups_xml": g, "ledgers_xml": l,
            "cashflow_entries": cashflow_entries,
            "ledger_txns": ledger_txns,
        }, open(os.path.join(COMPANIES_DIR, snap_name), "w", encoding="utf-8"))
        _log(f"Saved snapshot → {snap_name}")

        # Remove legacy snapshot (old format without FY suffix) if present
        for old_name in (f"{safe}.json",):
            old_path = os.path.join(COMPANIES_DIR, old_name)
            if os.path.exists(old_path):
                os.remove(old_path)
                _log(f"Removed old snapshot → {old_name}")
        # ─────────────────────────────────────────────────────────────────

        _log(f"Done at {pulled}. Ledgers saved: {n_led}")
        return {"ok": True, "company": company, "ledgers": n_led, "pulled": pulled,
                "mis_port": MIS_PORT}

    except Exception as ex:
        msg = str(ex)
        _log(f"ERROR: {msg}")
        return {"ok": False, "message": msg}


# ── HTML ──────────────────────────────────────────────────────────────────────

HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Tally Connector Panel</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Segoe UI', sans-serif; background: #f0f2f5; color: #1a1a2e; }

  .topbar {
    background: #1a1a2e; color: #fff; padding: 14px 28px;
    display: flex; align-items: center; gap: 14px;
  }
  .topbar h1 { font-size: 18px; font-weight: 600; }
  .topbar span { font-size: 12px; opacity: 0.6; margin-left: auto; }

  .container { max-width: 760px; margin: 32px auto; padding: 0 16px; }

  .card {
    background: #fff; border-radius: 12px; padding: 24px;
    margin-bottom: 20px; box-shadow: 0 2px 8px rgba(0,0,0,.06);
  }
  .card h2 { font-size: 14px; font-weight: 600; color: #666;
              text-transform: uppercase; letter-spacing: .06em; margin-bottom: 18px; }

  /* detect section */
  .detect-row { display: flex; gap: 12px; align-items: center; }
  .btn {
    padding: 10px 22px; border: none; border-radius: 8px; cursor: pointer;
    font-size: 14px; font-weight: 600; transition: .15s;
  }
  .btn-primary { background: #4f46e5; color: #fff; }
  .btn-primary:hover { background: #4338ca; }
  .btn-primary:disabled { background: #a5b4fc; cursor: not-allowed; }
  .btn-success { background: #059669; color: #fff; font-size: 15px;
                 padding: 12px 32px; width: 100%; margin-top: 8px; }
  .btn-success:hover { background: #047857; }
  .btn-success:disabled { background: #6ee7b7; cursor: not-allowed; }

  .detect-status { font-size: 13px; color: #666; }

  /* company list */
  .company-list { display: flex; flex-direction: column; gap: 10px; }
  .company-option {
    display: flex; align-items: center; gap: 12px;
    padding: 14px 16px; border: 2px solid #e5e7eb; border-radius: 10px;
    cursor: pointer; transition: .15s;
  }
  .company-option:hover { border-color: #818cf8; background: #f5f3ff; }
  .company-option.selected { border-color: #4f46e5; background: #eef2ff; }
  .company-option input[type=radio] { width: 18px; height: 18px; accent-color: #4f46e5; }
  .company-name { font-weight: 600; font-size: 15px; }
  .company-port { font-size: 12px; color: #9ca3af; margin-top: 2px; }
  .no-tally { color: #dc2626; font-size: 14px; padding: 12px 0; }

  /* period */
  .period-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  .field label { font-size: 12px; color: #666; font-weight: 600;
                 display: block; margin-bottom: 6px; text-transform: uppercase; }
  .field input[type=date] {
    width: 100%; padding: 10px 12px; border: 2px solid #e5e7eb;
    border-radius: 8px; font-size: 14px; outline: none;
  }
  .field input[type=date]:focus { border-color: #4f46e5; }
  .fy-btns { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
  .fy-btn {
    padding: 6px 14px; border: 2px solid #e5e7eb; border-radius: 6px;
    font-size: 12px; font-weight: 600; cursor: pointer; background: #fff;
    transition: .15s;
  }
  .fy-btn:hover { border-color: #4f46e5; color: #4f46e5; }

  /* log */
  #log {
    background: #0f172a; color: #86efac; font-family: monospace; font-size: 13px;
    padding: 16px; border-radius: 8px; min-height: 80px; max-height: 220px;
    overflow-y: auto; white-space: pre-wrap; display: none;
  }
  .success-banner {
    background: #d1fae5; border: 2px solid #059669; border-radius: 10px;
    padding: 16px 20px; display: none; margin-top: 16px;
  }
  .success-banner h3 { color: #065f46; font-size: 15px; margin-bottom: 4px; }
  .success-banner p  { color: #047857; font-size: 13px; }
  .open-dash {
    display: inline-block; margin-top: 10px; padding: 8px 18px;
    background: #059669; color: #fff; border-radius: 8px;
    font-size: 13px; font-weight: 600; text-decoration: none;
  }
</style>
</head>
<body>

<div class="topbar">
  <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2">
    <rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>
  </svg>
  <h1>Tally Connector Panel</h1>
  <span>Connects to your local TallyPrime</span>
</div>

<div class="container">

  <!-- Step 1: Detect -->
  <div class="card">
    <h2>Step 1 — Detect Open Companies in Tally</h2>
    <div class="detect-row">
      <button class="btn btn-primary" id="detectBtn" onclick="detectTally()">
        🔍 Scan Tally Now
      </button>
      <span class="detect-status" id="detectStatus">Click to scan ports 9000–9010</span>
    </div>
    <div style="margin-top:20px;" id="companySection" style="display:none">
      <div class="company-list" id="companyList"></div>
    </div>
  </div>

  <!-- Step 2: Period -->
  <div class="card">
    <h2>Step 2 — Select Period</h2>
    <div class="period-grid">
      <div class="field">
        <label>From Date</label>
        <input type="date" id="fromDate">
      </div>
      <div class="field">
        <label>To Date</label>
        <input type="date" id="toDate">
      </div>
    </div>
    <div class="fy-btns" id="fyBtns"></div>
  </div>

  <!-- Saved Companies -->
  <div class="card">
    <h2>Saved Company Snapshots</h2>
    <div id="savedList"><p style="color:#9ca3af;font-size:13px;">Loading...</p></div>
  </div>

  <!-- Step 3: Fetch -->
  <div class="card">
    <h2>Step 3 — Fetch Data</h2>
    <button class="btn btn-success" id="fetchBtn" onclick="fetchData()" disabled>
      ⬇ Fetch from Tally
    </button>
    <button id="resetBtn" onclick="resetFetchUI()"
      style="display:none;margin-left:10px;padding:10px 18px;background:#fff;color:#dc2626;
             border:2px solid #dc2626;border-radius:8px;font-size:13px;font-weight:600;cursor:pointer">
      ✕ Cancel / Reset
    </button>
    <div id="warningBanner" style="display:none;background:#fef3c7;border:2px solid #f59e0b;border-radius:10px;padding:14px 18px;margin-top:14px;">
      <strong style="color:#92400e;">⚠ Tally is busy — do NOT click anything in Tally right now.</strong><br>
      <span style="color:#b45309;font-size:13px;">It will freeze for 30–90 seconds while computing balances. This is normal. Just wait.</span>
    </div>
    <div id="log" style="margin-top:12px;"></div>
    <div class="success-banner" id="successBanner">
      <h3>✓ Data fetched successfully!</h3>
      <p id="successMsg"></p>
      <button onclick="openDashboard()" class="open-dash" style="border:none;cursor:pointer;">Open MIS Dashboard →</button>
    </div>
  </div>

</div>

<script>
let selectedPort = null;
let selectedCompany = null;
let pollInterval = null;

// ── Date helpers ──────────────────────────────────────────────────────────────
const pad2 = n => String(n).padStart(2,'0');

function currentFYStart() {
  const t = new Date();
  const y = t.getMonth() >= 3 ? t.getFullYear() : t.getFullYear() - 1;
  return y; // e.g. 2025 means FY 2025-26
}

function setFY(startYear) {
  document.getElementById('fromDate').value = `${startYear}-04-01`;
  document.getElementById('toDate').value   = `${startYear+1}-03-31`;
  highlightBtn(`fy-${startYear}`);
}

function setQ() {
  const t = new Date();
  const m = t.getMonth(), y = t.getFullYear();
  // Indian quarters: Q1=Apr-Jun, Q2=Jul-Sep, Q3=Oct-Dec, Q4=Jan-Mar
  let qs, qe, ys, ye;
  if (m >= 3 && m <= 5)      { qs=4; qe=6;  ys=y;   ye=y;   }
  else if (m >= 6 && m <= 8) { qs=7; qe=9;  ys=y;   ye=y;   }
  else if (m >= 9 && m <= 11){ qs=10;qe=12; ys=y;   ye=y;   }
  else                        { qs=1; qe=3;  ys=y;   ye=y;   }
  const lastDay = new Date(ye, qe, 0).getDate();
  document.getElementById('fromDate').value = `${ys}-${pad2(qs)}-01`;
  document.getElementById('toDate').value   = `${ye}-${pad2(qe)}-${pad2(lastDay)}`;
  highlightBtn('q');
}

function setMonth() {
  const t = new Date();
  const y = t.getFullYear(), m = t.getMonth();
  const lastDay = new Date(y, m+1, 0).getDate();
  document.getElementById('fromDate').value = `${y}-${pad2(m+1)}-01`;
  document.getElementById('toDate').value   = `${y}-${pad2(m+1)}-${pad2(lastDay)}`;
  highlightBtn('month');
}

function highlightBtn(id) {
  document.querySelectorAll('.fy-btn').forEach(b => b.style.borderColor = '#e5e7eb');
  const el = document.getElementById('btn-' + id);
  if (el) el.style.borderColor = '#4f46e5';
}

// Build FY buttons dynamically based on current year
(function() {
  const fyStart = currentFYStart();
  const container = document.getElementById('fyBtns');
  const btns = [
    { id: `fy-${fyStart}`,   label: `FY ${fyStart}-${String(fyStart+1).slice(-2)}`,   fn: `setFY(${fyStart})` },
    { id: `fy-${fyStart-1}`, label: `FY ${fyStart-1}-${String(fyStart).slice(-2)}`,   fn: `setFY(${fyStart-1})` },
    { id: `fy-${fyStart-2}`, label: `FY ${fyStart-2}-${String(fyStart-1).slice(-2)}`, fn: `setFY(${fyStart-2})` },
    { id: 'q',               label: 'This Quarter',                                    fn: 'setQ()' },
    { id: 'month',           label: 'This Month',                                      fn: 'setMonth()' },
  ];
  btns.forEach(b => {
    const el = document.createElement('button');
    el.className = 'fy-btn'; el.id = 'btn-' + b.id;
    el.textContent = b.label;
    el.setAttribute('onclick', b.fn);
    container.appendChild(el);
  });
  // Default: current FY
  setFY(fyStart);
})();

async function openDashboard() {
  const btn = event.target;
  btn.textContent = 'Starting dashboard...';
  btn.disabled = true;
  try {
    const r = await fetch('/api/open-dashboard');
    const d = await r.json();
    window.open(d.url, '_blank');
  } catch(e) {
    window.open('http://localhost:8766', '_blank');
  }
  btn.textContent = 'Open MIS Dashboard →';
  btn.disabled = false;
}

function _fyLabelCP(frm){
  if(!frm) return '';
  try{ const y=parseInt(String(frm).replace(/-/g,'').substring(0,4));
       return `FY ${y}-${String(y+1).slice(2)}`; }
  catch(e){ return ''; }
}

async function deleteSnapshot(encodedFile, btn){
  if(!confirm('Delete snapshot for "' + btn.dataset.company + '"? This cannot be undone.')) return;
  btn.disabled = true; btn.textContent = '...';
  await fetch('/api/delete-snapshot?file=' + encodedFile);
  loadSavedCompanies();
}

async function loadSavedCompanies() {
  try {
    const r = await fetch('/api/saved-companies');
    const d = await r.json();
    const el = document.getElementById('savedList');
    if (!d.companies || d.companies.length === 0) {
      el.innerHTML = '<p style="color:#9ca3af;font-size:13px;">No snapshots yet. Fetch a company to save it here.</p>';
      return;
    }
    el.innerHTML = d.companies.map(c => {
      const fy = _fyLabelCP(c.from);
      return `
      <div style="display:flex;align-items:center;justify-content:space-between;
                  padding:12px 14px;border:1px solid #e5e7eb;border-radius:8px;margin-bottom:8px;">
        <div>
          <div style="font-weight:600;font-size:14px">${c.company}</div>
          <div style="font-size:12px;color:#9ca3af">
            ${fy ? '<span style="background:#e0e7ff;color:#3730a3;border-radius:4px;padding:1px 7px;font-size:11px;font-weight:600;margin-right:6px">'+fy+'</span>' : ''}
            ${c.ledgers} ledgers &nbsp;·&nbsp; Pulled: ${c.pulled}
          </div>
        </div>
        <div style="display:flex;gap:8px">
          <button onclick="openDashboardCompany('${encodeURIComponent(c.file)}')"
            style="padding:6px 14px;background:#4f46e5;color:#fff;border:none;border-radius:6px;
                   font-size:12px;font-weight:600;cursor:pointer">
            View →
          </button>
          <button data-company="${c.company}"
            onclick="deleteSnapshot('${encodeURIComponent(c.file)}', this)"
            style="padding:6px 10px;background:#fff;color:#dc2626;border:1px solid #fca5a5;border-radius:6px;
                   font-size:12px;cursor:pointer" title="Delete this snapshot">
            🗑
          </button>
        </div>
      </div>`;
    }).join('');
  } catch(e) {}
}

async function openDashboardCompany(file) {
  const r = await fetch('/api/open-dashboard');
  const d = await r.json();
  window.open(d.url + '?company=' + file, '_blank');
}

// Load saved companies on page load
window.addEventListener('load', loadSavedCompanies);

async function detectTally() {
  const btn = document.getElementById('detectBtn');
  const status = document.getElementById('detectStatus');
  btn.disabled = true;
  btn.textContent = '🔍 Scanning...';
  status.textContent = 'Scanning ports 9000–9010, please wait...';
  document.getElementById('companyList').innerHTML = '';
  selectedPort = null; selectedCompany = null;
  document.getElementById('fetchBtn').disabled = true;

  try {
    const r = await fetch('/api/detect');
    const data = await r.json();
    renderCompanies(data.results);
    if (data.results.length === 0) {
      status.textContent = 'No Tally found. Make sure Tally is open with a company loaded.';
    } else {
      const total = data.results.reduce((a,r)=>a+r.companies.length,0);
      status.textContent = `Found ${total} company(s) open in Tally.`;
    }
  } catch(e) {
    status.textContent = 'Scan failed: ' + e.message;
  }
  btn.disabled = false;
  btn.textContent = '🔍 Scan Again';
}

function renderCompanies(results) {
  const list = document.getElementById('companyList');
  list.innerHTML = '';
  if (!results || results.length === 0) {
    list.innerHTML = '<div class="no-tally">No Tally found. Make sure Tally is open with a company loaded and connectivity is enabled.</div>';
    return;
  }
  results.forEach(r => {
    const comps = r.companies.length ? r.companies : [`Tally on port ${r.port}`];
    const nameUnknown = r.companies.length === 0;
    comps.forEach(name => {
      const div = document.createElement('div');
      div.className = 'company-option';
      div.innerHTML = `
        <input type="radio" name="company" value="${name}" data-port="${r.port}">
        <div style="flex:1">
          <div class="company-name">${name}</div>
          <div class="company-port">Port ${r.port}${nameUnknown ? ' · company name could not be read' : ''}</div>
          ${nameUnknown && r.snippet ? `<details style="margin-top:6px"><summary style="font-size:11px;color:#9ca3af;cursor:pointer">Show Tally response (for support)</summary><div style="font-size:11px;color:#6b7280;background:#f9fafb;padding:8px;border-radius:6px;margin-top:4px;word-break:break-all;font-family:monospace">${r.snippet}</div></details>` : ''}
        </div>`;
      div.onclick = (e) => {
        if (e.target.tagName === 'SUMMARY' || e.target.tagName === 'DETAILS') return;
        document.querySelectorAll('.company-option').forEach(d=>d.classList.remove('selected'));
        div.classList.add('selected');
        div.querySelector('input').checked = true;
        selectedPort = r.port;
        selectedCompany = nameUnknown ? '' : name;
        document.getElementById('fetchBtn').disabled = false;
      };
      list.appendChild(div);
    });
  });
  // Auto-select if only one option
  const opts = list.querySelectorAll('.company-option');
  if (opts.length === 1) opts[0].click();
}

function resetFetchUI() {
  clearInterval(pollInterval);
  const fetchBtn = document.getElementById('fetchBtn');
  fetchBtn.disabled = false;
  fetchBtn.textContent = '⬇ Fetch from Tally';
  document.getElementById('warningBanner').style.display = 'none';
  document.getElementById('resetBtn').style.display = 'none';
}

async function fetchData() {
  if (!selectedPort) { alert('Please select a company first.'); return; }
  const frm = document.getElementById('fromDate').value.replace(/-/g,'');
  const to  = document.getElementById('toDate').value.replace(/-/g,'');
  if (!frm || !to) { alert('Please set the date range.'); return; }

  const fetchBtn = document.getElementById('fetchBtn');
  const logEl    = document.getElementById('log');
  const banner   = document.getElementById('successBanner');
  fetchBtn.disabled = true;
  fetchBtn.textContent = '⏳ Fetching — please wait...';
  logEl.style.display = 'block';
  logEl.textContent   = '';
  banner.style.display = 'none';
  document.getElementById('warningBanner').style.display = 'block';
  document.getElementById('resetBtn').style.display = 'inline-block';

  try {
    // Start fetch (up to 360s — Tally ledger pull can take a while)
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 360000);

    const r = await fetch('/api/fetch', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({port: selectedPort, company: selectedCompany, from: frm, to: to}),
      signal: controller.signal
    });
    clearTimeout(timeoutId);

    // Poll log while waiting for response body
    pollInterval = setInterval(async () => {
      try {
        const lr = await fetch('/api/log');
        const ld = await lr.json();
        logEl.textContent = ld.lines.join('\n');
        logEl.scrollTop = logEl.scrollHeight;
      } catch(e) {}
    }, 600);

    const data = await r.json();
    clearInterval(pollInterval);

    // Final log refresh
    try {
      const lr = await fetch('/api/log');
      const ld = await lr.json();
      logEl.textContent = ld.lines.join('\n');
    } catch(e) {}

    if (data.ok) {
      banner.style.display = 'block';
      document.getElementById('successMsg').textContent =
        `${data.company}  ·  ${data.ledgers} ledgers  ·  Pulled at ${data.pulled}`;
      loadSavedCompanies();
    } else {
      logEl.textContent += '\n\nFAILED: ' + (data.message || 'Unknown error');
    }
  } catch(e) {
    clearInterval(pollInterval);
    if (e.name === 'AbortError') {
      logEl.textContent += '\n\nTIMED OUT after 6 minutes. Tally may have hung. Restart Tally and try again.';
    } else {
      logEl.textContent += '\n\nCONNECTION LOST: ' + e.message + '\nThe server may have restarted. Refresh this page (F5) and try again.';
    }
  }

  resetFetchUI();
}
</script>
</body>
</html>"""


# ── HTTP server ───────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass   # silence access log

    def _cors(self):
        # The MIS dashboard (a different port = different origin) calls
        # /api/fetch directly so it can offer a "change period" control
        # without leaving the dashboard. Allow that cross-origin call.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(body))
            self.end_headers()
            self.wfile.write(body)

        elif self.path == "/api/detect":
            results = detect_tally()
            self._json({"results": results})

        elif self.path == "/api/log":
            self._json({"lines": list(_fetch_log)})

        elif self.path == "/api/saved-companies":
            self._json({"companies": _list_saved_companies()})

        elif self.path == "/api/open-dashboard":
            url = _ensure_mis_running()
            self._json({"url": url})

        elif self.path.startswith("/api/delete-snapshot"):
            from urllib.parse import urlparse, parse_qs as _pqs
            fn = _pqs(urlparse(self.path).query).get("file", [""])[0]
            fn = os.path.basename(fn)  # prevent path traversal
            if fn and fn.endswith(".json"):
                path = os.path.join(COMPANIES_DIR, fn)
                if os.path.exists(path):
                    os.remove(path)
                    self._json({"ok": True, "deleted": fn})
                else:
                    self._json({"ok": False, "error": "File not found"})
            else:
                self._json({"ok": False, "error": "Invalid filename"})

        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        if self.path == "/api/fetch":
            length = int(self.headers.get("Content-Length", 0))
            body   = json.loads(self.rfile.read(length))
            company = body.get("company", "")
            frm    = body.get("from", "")
            to     = body.get("to", "")
            port   = body.get("port") or None
            port   = int(port) if port else _auto_port(company)
            if not port:
                self._json({"ok": False, "message": "No live Tally connection found. Open Tally and make sure a company is on the Gateway of Tally screen."})
                return
            with _fetch_lock:
                result = fetch_data(port, company, frm, to)
            self._json(result)
        else:
            self.send_response(404); self.end_headers()


def _list_saved_companies():
    """Return list of {company, pulled, ledgers} from saved snapshots."""
    out = []
    if not os.path.isdir(COMPANIES_DIR):
        return out
    for fn in sorted(os.listdir(COMPANIES_DIR)):
        if not fn.endswith(".json"):
            continue
        try:
            d = json.load(open(os.path.join(COMPANIES_DIR, fn), encoding="utf-8"))
            ledgers_count = d.get("ledgers_xml", "").count("<LEDGER ")
            out.append({
                "company": d.get("company", fn),
                "pulled":  d.get("pulled", ""),
                "from":    d.get("from", ""),
                "to":      d.get("to", ""),
                "ledgers": ledgers_count,
                "file":    fn,
            })
        except Exception:
            continue
    return out

_mis_process = None

def _ensure_mis_running():
    """Start mis.py if not already running. Returns the dashboard URL."""
    global _mis_process
    url = f"http://localhost:{MIS_PORT}"
    # Check if already up
    try:
        urllib.request.urlopen(url, timeout=2)
        return url  # already running
    except Exception:
        pass
    # Start it
    py = sys.executable
    _mis_process = subprocess.Popen(
        [py, os.path.join(HERE, "mis.py")],
        cwd=HERE,
        creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
    )
    # Wait up to 8s for it to start
    import time
    for _ in range(16):
        time.sleep(0.5)
        try:
            urllib.request.urlopen(f"http://localhost:{MIS_PORT}", timeout=1)
            return url
        except Exception:
            continue
    return url  # return anyway, browser will retry


def main():
    port = SERVER_PORT
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{port}"
    print(f"Connector Panel running at {url}")
    print("Press Ctrl+C to stop.\n")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
