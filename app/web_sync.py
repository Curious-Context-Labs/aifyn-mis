# -*- coding: utf-8 -*-
"""Sync control / Companies page: companies in Tally, remove a company.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import os
from web_core import CFG, CONNECTOR, ENGINE, WH, tally_reachable
from web_telegram import remove_company


def companies_remove_post(d):
    """Companies page > Remove company. The name must be typed exactly as in Tally."""
    cid = int(d.get("id") or 0)
    co = {c["id"]: c for c in WH.companies()}.get(cid)
    if not co:
        raise ValueError("That company is not in the MIS.")
    if (d.get("confirm") or "").strip() != co["name"]:
        raise ValueError("To confirm, type the company name exactly as shown: " + co["name"])
    mode = d.get("mode")
    if mode not in ("stop", "data"):
        raise ValueError("Choose 'Remove and stop syncing' or 'Remove data only'.")
    r = remove_company(cid, mode == "stop", "admin")
    return {"ok": True, "name": r["name"], "rows": r["rows"], "backup": os.path.basename(r["backup"]),
            "people_updated": r["people_updated"], "stopped": mode == "stop"}


def tally_companies():
    """Every company open in Tally right now + what the MIS already holds for it."""
    stored = {c["name"].lower(): c for c in WH.companies()}
    counts = {r[0]: r[1] for r in WH.q("SELECT company_id, COUNT(*) FROM vouchers GROUP BY company_id")}
    out, err = [], ""
    if tally_reachable():
        try:
            live = CONNECTOR.discover()
        except Exception as ex:
            live, err = [], f"{type(ex).__name__}: {ex}"
    else:
        live, err = [], "Tally is not reachable on port %s" % CFG["tally_default_port"]
    seen = set()
    for c in live:
        s = stored.get(c["name"].lower())
        seen.add(c["name"].lower())
        out.append({"name": c["name"], "short": (s or {}).get("short") or c["name"].split(" - (")[0],
                    "open_in_tally": True, "id": (s or {}).get("id"),
                    "vouchers": counts.get((s or {}).get("id"), 0),
                    "last_sync": (s or {}).get("last_sync"), "full_synced": bool((s or {}).get("last_full_sync")),
                    "tally_last_voucher": c.get("last_vch_date"), "books_from": c.get("books_from")})
    for k, s in stored.items():
        if k not in seen:
            out.append({"name": s["name"], "short": s["short"], "open_in_tally": False, "id": s["id"],
                        "vouchers": counts.get(s["id"], 0), "last_sync": s.get("last_sync"),
                        "full_synced": bool(s.get("last_full_sync"))})
    excl = {x.lower() for x in WH.excluded()}
    for c in out:
        c["excluded"] = c["name"].lower() in excl
    return {"companies": out, "error": err, "sync": ENGINE.status, "excluded": WH.excluded(),
            "queue": [{"kind": k, "companies": list(c)} for k, c in list(ENGINE.queue)]}
