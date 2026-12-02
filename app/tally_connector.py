#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Universal Tally Connector
=========================
A standalone bridge between TallyPrime and any local tool.

It does ONE job - talk to Tally - so no tool has to:
  * auto-discovers the live Tally HTTP gateway by scanning ports 9000-9010
    (works no matter which Tally instance / port is the server),
  * picks the instance that actually has a COMPANY OPEN,
  * pulls that company's groups, ledger closing balances and bill-wise
    outstanding,
  * writes them to the shared cache folder (tally_exports\\) plus a _status.json
    describing the connection (port, company, ledger count, time, any error).

Tools (like the MIS dashboard) just read those cache files - they never talk
to Tally directly.

Run standalone:
    python tally_connector.py            # connect + pull once, print status
    python tally_connector.py watch 30   # keep refreshing every 30 seconds

100% local. Standard library only.
"""
import os, sys, json, re, time, socket, datetime as dt
import urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
EXPORT_DIR = os.path.join(HERE, "tally_exports")
GROUPS_FILE = os.path.join(EXPORT_DIR, "_groups.xml")
LEDGERS_FILE = os.path.join(EXPORT_DIR, "_ledgers.xml")
BILLS_FILE = os.path.join(EXPORT_DIR, "_bills.xml")
META_FILE = os.path.join(EXPORT_DIR, "_meta.json")
STATUS_FILE = os.path.join(EXPORT_DIR, "_status.json")

HOST = "localhost"
PORTS = list(range(9000, 9011))      # scan 9000 .. 9010


def _coll(name, ctype, fetch, frm="", to=""):
    df = f"<SVFROMDATE>{frm.replace('-', '')}</SVFROMDATE>" if frm else ""
    dtt = f"<SVTODATE>{to.replace('-', '')}</SVTODATE>" if to else ""
    return (f"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
            f"<TYPE>Collection</TYPE><ID>{name}</ID></HEADER><BODY><DESC><STATICVARIABLES>"
            f"<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{df}{dtt}</STATICVARIABLES>"
            f"<TDL><TDLMESSAGE><COLLECTION NAME=\"{name}\" ISMODIFY=\"No\"><TYPE>{ctype}</TYPE>"
            f"<FETCH>{fetch}</FETCH></COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>")


def _post(port, payload, timeout=8):
    req = urllib.request.Request(f"http://{HOST}:{port}", data=payload.encode("utf-8"),
                                 headers={"Content-Type": "text/xml"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")


def _companies(port):
    """Names of companies currently LOADED in the Tally on this port."""
    try:
        x = _post(port, _coll("CoList", "Company", "NAME"), timeout=6)
        names = re.findall(r'<COMPANY NAME="([^"]*)"', x)
        if not names:
            names = re.findall(r"<NAME>(.*?)</NAME>", x)
        out, seen = [], set()
        for n in names:
            n = n.replace("&amp;", "&").strip()
            if n and n.lower() not in seen:
                seen.add(n.lower()); out.append(n)
        return out
    except Exception:
        return []


def discover():
    """Scan ports; return the best live Tally - prefer one with a company open."""
    found, busy = [], []
    for p in PORTS:
        try:
            x = _post(p, _coll("Probe", "Ledger", "NAME"), timeout=5)
        except (socket.timeout, TimeoutError):
            busy.append(p); continue
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError)):
                busy.append(p)
            continue
        except Exception:
            continue
        n_led = x.count("<LEDGER ")
        comps = _companies(p)
        found.append({"port": p, "ledgers": n_led, "companies": comps})
        if n_led > 0:
            return {"ok": True, "port": p, "ledgers": n_led, "companies": comps, "candidates": found}
    if found:
        best = max(found, key=lambda d: d["ledgers"])
        return {"ok": False, "port": best["port"], "ledgers": 0, "companies": best["companies"],
                "candidates": found,
                "message": ("Tally is reachable but no company is open. Open a company and stay on "
                            "the Gateway of Tally screen, then it will load.")}
    if busy:
        return {"ok": False, "port": busy[0], "ledgers": 0, "companies": [], "candidates": [],
                "message": (f"Tally is running on port {busy[0]} but not responding - it's on a dialog "
                            f"or report (e.g. the 'Select Company' screen). Go to the Gateway of Tally "
                            f"screen and it will connect.")}
    return {"ok": False, "port": None, "ledgers": 0, "companies": [], "candidates": [],
            "message": ("No Tally gateway found on ports 9000-9010. Make sure Tally is running and "
                        "Connectivity is set to act as 'Both' (Help > Settings > Connectivity).")}


def _write_status(st):
    os.makedirs(EXPORT_DIR, exist_ok=True)
    try:
        json.dump(st, open(STATUS_FILE, "w"))
    except Exception:
        pass


def _fy_dates():
    """Return (from, to) for the current Indian financial year."""
    today = dt.date.today()
    if today.month >= 4:
        return f"{today.year}-04-01", f"{today.year + 1}-03-31"
    else:
        return f"{today.year - 1}-04-01", f"{today.year}-03-31"


def pull(frm="", to=""):
    """Discover Tally and pull the open company's data into the cache.
    Returns a status dict {ok, port, company, ledgers, pulled, message}."""
    os.makedirs(EXPORT_DIR, exist_ok=True)

    # Always use current FY dates if none given — prevents Tally from scanning
    # all historical vouchers which is what causes it to hang/crash.
    if not frm or not to:
        frm, to = _fy_dates()

    disc = discover()
    if not disc["ok"]:
        st = {"ok": False, "port": disc.get("port"), "company": "",
              "companies": disc.get("companies", []), "ledgers": 0, "pulled": "",
              "message": disc.get("message", "Could not connect to Tally.")}
        _write_status(st)
        return st
    port = disc["port"]
    try:
        g = _post(port, _coll("CGroups", "Group", "NAME, PARENT"), timeout=15)
        # No date filter on ledgers — date range forces Tally to recompute from scratch (slow/crash).
        # Current closing balances are pre-cached by Tally and return fast.
        l = _post(port, _coll("CLedgers", "Ledger",
                              "NAME, PARENT, OPENINGBALANCE, CLOSINGBALANCE"), timeout=300)
        # Bills skipped — it is the heaviest pull and crashes Tally on large datasets.
        b = ""
        open(GROUPS_FILE, "w", encoding="utf-8").write(g)
        open(LEDGERS_FILE, "w", encoding="utf-8").write(l)
        open(BILLS_FILE, "w", encoding="utf-8").write(b)
        company = disc["companies"][0] if disc["companies"] else "(open company)"
        pulled = dt.datetime.now().strftime("%d-%b-%Y %H:%M")
        json.dump({"from": frm, "to": to, "port": port, "company": company, "pulled": pulled},
                  open(META_FILE, "w"))
        st = {"ok": True, "port": port, "company": company,
              "companies": disc["companies"], "ledgers": l.count("<LEDGER "),
              "pulled": pulled, "message": ""}
        _write_status(st)
        return st
    except Exception as ex:
        st = {"ok": False, "port": port, "company": "", "companies": disc.get("companies", []),
              "ledgers": 0, "pulled": "",
              "message": f"Connected on port {port} but the data pull failed: {ex}"}
        _write_status(st)
        return st


def read_status():
    try:
        return json.load(open(STATUS_FILE))
    except Exception:
        return {"ok": False, "message": "Not connected yet."}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "watch":
        interval = int(sys.argv[2]) if len(sys.argv) > 2 else 30
        print(f"[connector] Watching Tally - refreshing every {interval}s. Press Ctrl+C to stop.")
        while True:
            st = pull()
            tag = "CONNECTED" if st["ok"] else "WAITING  "
            print(f"[connector] {tag} {st.get('company') or ''}  {st.get('message','')}".rstrip(), flush=True)
            time.sleep(interval)
    else:
        st = pull()
        print(json.dumps(st, indent=2))


if __name__ == "__main__":
    main()
