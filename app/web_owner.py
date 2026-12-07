# -*- coding: utf-8 -*-
"""Owner settings routes and the licence banner.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import json
import os
import re
import consent
from web_core import CALC, CFG, ENGINE, HERE, WH
from web_people import ACCESS, WA_SET
from web_telegram import OWNER, TG, UPDATER


def owner_public():
    s = OWNER.load()
    return {"owner_ids": OWNER.owner_ids(), "licence": OWNER.licence(), "sheet": OWNER.sheet_public(),
            "retention_days": OWNER.retention_days(), "brief": s.get("brief"), "hide_names": bool(s.get("hide_names")),
            "owner_names": list(s.get("owner_names") or []),
            "calc": CALC.public(WH.companies()),
            "calc_companies": [{"id": c["id"], "name": c["name"]} for c in WH.companies()],
            "consent": consent.default().public(), "tally_port": CFG.get("tally_default_port"),
            "updates": UPDATER.public(),
            "telegram": {"username": TG.st.get("username", ""), "running": TG.status().get("running")}}


def owner_post(path, d):
    if path == "owner":
        ok, msg = OWNER.set_owner_ids(d.get("ids"), d.get("current"))
        if ok:
            ACCESS.note("owner Telegram id changed", "", (), True)
        return {"ok": ok, "message": msg, "settings": owner_public()}
    if path == "sheet":
        if d.get("consent"):                # the tick box next to Save (P2-2)
            consent.default().grant("sheet")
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
    if path == "consent":               # P2-2: the tick boxes (Owner settings, or the /v2 banner)
        consent.default().set({k: bool(v) for k, v in (d.get("choices") or {}).items()})
        return {"ok": True, "settings": owner_public()}
    if path == "first-run":             # P2-2: first-run setup page
        return first_run_save(d)
    if path == "licence-activate":      # P2-5: AiFyn licence key -> signed licence file
        from web_telegram import MIS_BUILD
        OWNER.issued.activate(d.get("key"), MIS_BUILD)
        return {"ok": True, "settings": owner_public()}
    if path == "update":                # P2-7: channel, pin a version, roll back, check now
        a = d.get("action")
        if not UPDATER.enabled():
            raise ValueError("Updates are installed by the AiFyn installer; this copy was not installed with it.")
        if a == "channel":
            UPDATER.set_channel(d.get("channel"))
        elif a == "pin":
            UPDATER.pin(str(d.get("version") or "") or None)
        elif a == "rollback":
            UPDATER.rollback()
        elif a == "check":
            UPDATER.check_and_stage()
        else:
            raise ValueError("unknown action")
        return {"ok": True, "settings": owner_public()}
    if path == "names":
        OWNER.update(lambda s: s.__setitem__("hide_names", bool(d.get("on"))))
        return {"ok": True, "settings": owner_public()}
    raise ValueError("unknown action")


def first_run_needed():
    """A fresh install: no consent file yet and no books (WORKPLAN P2-2)."""
    return not consent.default().exists() and not WH.companies()


def consent_startup():
    """First start after the update on an install that already has books (or a feature switched on): features
    that were already on keep working; the owner is asked once on /v2 to confirm the tick boxes."""
    if consent.default().exists():
        return False
    sheet = OWNER.load().get("sheet") or {}
    enabled = {"telegram": TG.configured(), "whatsapp": bool(WA_SET.load().get("enabled")),
               "sheet": bool(sheet.get("enabled") and sheet.get("url"))}
    if WH.companies() or any(enabled.values()):
        return consent.default().adopt_existing(enabled)
    return False


def first_run_save(d):
    """Owner's name(s), Tally port and one tick box per feature that sends anything off the PC."""
    port = d.get("tally_port")
    if port not in (None, ""):
        port = int(port)
        if not 1 <= port <= 65535:
            raise ValueError("Tally port must be a number from 1 to 65535")
        p = os.path.join(HERE, "config.json")
        try:
            with open(p, encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            cfg = {}
        cfg["tally_default_port"] = port
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=1)
        CFG["tally_default_port"] = port
        try:
            ENGINE.client.url = f"http://{CFG.get('tally_default_host', 'localhost')}:{port}"
        except AttributeError:
            pass
    if d.get("owner_names") is not None:
        owner_post("owner-names", {"names": d.get("owner_names")})
    choices = {k: bool((d.get("consent") or {}).get(k)) for k in consent.FEATURES}
    consent.default().set(choices)
    return {"ok": True, "settings": owner_public()}


def consent_banner(html_text):
    """Installs from before P2-2: ask the owner once to confirm what may leave this PC."""
    if not consent.default().needs_confirm():
        return html_text
    note = ('<div id="mis-consent-note" style="position:sticky;top:0;z-index:99998;background:#fff4d6;color:#5a3d00;'
            'padding:8px 14px;font:600 13px system-ui,sans-serif;text-align:center;border-bottom:1px solid #e8d49a">'
            'New: please confirm what this tool may send off this computer – '
            '<a href="/owner-setup#c-consent" style="color:inherit">open Owner settings → What leaves this PC</a>.</div>')
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + note, html_text, count=1)


FIRST_RUN_REDIRECT = ('<!doctype html><html><head><meta charset="utf-8"><title>Setup - MIS Tool by AiFyn</title>'
                      '<meta http-equiv="refresh" content="0;url=/first-run"></head><body>'
                      '<a href="/first-run">First-time setup</a></body></html>')


def licence_banner(html_text):
    """When the licence is paused, every page shows a notice (nothing is deleted, the figures stay)."""
    lic = OWNER.licence()
    if lic["active"]:
        if lic.get("warning"):          # P2-5: e.g. no contact with AiFyn for 30+ days (figures keep working)
            note = ('<div id="mis-licence-warn" style="position:sticky;top:0;z-index:99999;background:#fff4d6;color:#5a3d00;'
                    'padding:8px 14px;font:600 13px system-ui,sans-serif;text-align:center">'
                    + lic["warning"].replace("&", "&amp;").replace("<", "&lt;") + '</div>')
            return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + note, html_text, count=1)
        return html_text
    note = ('<div id="mis-licence-note" style="position:sticky;top:0;z-index:99999;background:#7a2e0e;color:#fff;'
            'padding:8px 14px;font:600 13px system-ui,sans-serif;text-align:center">Service paused – please contact your '
            'administrator. Your data is safe; nothing has been deleted.</div>')
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + note, html_text, count=1)
