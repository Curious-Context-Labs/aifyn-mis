# -*- coding: utf-8 -*-
"""Owner settings routes and the licence banner.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import re
from web_core import CALC, WH
from web_people import ACCESS
from web_telegram import OWNER, TG


def owner_public():
    s = OWNER.load()
    return {"owner_ids": OWNER.owner_ids(), "licence": OWNER.licence(), "sheet": OWNER.sheet_public(),
            "retention_days": OWNER.retention_days(), "brief": s.get("brief"), "hide_names": bool(s.get("hide_names")),
            "owner_names": list(s.get("owner_names") or []),
            "calc": CALC.public(WH.companies()),
            "calc_companies": [{"id": c["id"], "name": c["name"]} for c in WH.companies()],
            "telegram": {"username": TG.st.get("username", ""), "running": TG.status().get("running")}}


def owner_post(path, d):
    if path == "owner":
        ok, msg = OWNER.set_owner_ids(d.get("ids"), d.get("current"))
        if ok:
            ACCESS.note("owner Telegram id changed", "", (), True)
        return {"ok": ok, "message": msg, "settings": owner_public()}
    if path == "sheet":
        ok, msg = OWNER.set_sheet(d.get("url"), d.get("secret"), d.get("enabled"), clear=bool(d.get("clear")))
        return {"ok": ok, "message": msg, "settings": owner_public()}
    if path == "sheet-test":
        ok, msg = OWNER.test_row()
        return {"ok": ok, "message": msg}
    if path == "sheet-sync":
        try:
            n = OWNER.sync_once()
            return {"ok": True, "message": f"{n} row(s) sent", "settings": owner_public()}
        except Exception as ex:
            return {"ok": False, "message": str(ex)}
    if path == "sheet-rebuild":            # owner button "Rebuild Sheet from MIS log" (needs Apps Script v2)
        if not d.get("confirm"):
            return {"ok": False, "message": "Please confirm the rebuild."}
        r = OWNER.rebuild(force=bool(d.get("force")))
        r.setdefault("message", r.get("error", ""))
        r["settings"] = owner_public()
        return r
    if path == "brief":
        def f(s):
            b = s["brief"]
            if d.get("default") in ("morning", "evening", "both", "off"):
                b["default"] = d["default"]
            for k in ("morning", "evening"):
                if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", str(d.get(k) or "")):
                    b[k] = d[k]
        OWNER.update(f)
        return {"ok": True, "settings": owner_public()}
    if path == "retention":
        days = max(90, int(d.get("days") or 90))
        OWNER.update(lambda s: s.__setitem__("retention_days", days))
        return {"ok": True, "settings": owner_public()}
    if path == "owner-names":           # the owner's name(s) as on the People tab: shown as "Owner", never by name
        names = [re.sub(r"\s+", " ", x).strip()[:80] for x in re.split(r"[,\n]", str(d.get("names") or ""))]
        names = [x for x in names if x][:10]
        OWNER.update(lambda s: s.__setitem__("owner_names", names))
        return {"ok": True, "settings": owner_public()}
    if path == "calc":                  # P2-1 "How figures are worked out": install-wide or one company
        CALC.save(d.get("values") or {}, d.get("company_id"))
        return {"ok": True, "settings": owner_public()}
    if path == "names":
        OWNER.update(lambda s: s.__setitem__("hide_names", bool(d.get("on"))))
        return {"ok": True, "settings": owner_public()}
    raise ValueError("unknown action")


def licence_banner(html_text):
    """When the licence is paused, every page shows a notice (nothing is deleted, the figures stay)."""
    lic = OWNER.licence()
    if lic["active"]:
        return html_text
    note = ('<div id="mis-licence-note" style="position:sticky;top:0;z-index:99999;background:#7a2e0e;color:#fff;'
            'padding:8px 14px;font:600 13px system-ui,sans-serif;text-align:center">Service paused – please contact your '
            'administrator. Your data is safe; nothing has been deleted.</div>')
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + note, html_text, count=1)
