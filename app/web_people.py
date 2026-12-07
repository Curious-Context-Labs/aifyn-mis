# -*- coding: utf-8 -*-
"""Access / people: access codes, WhatsApp bot and channel, activity-log answer text.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import os
import re
import access as AC
import qa3
import whatsapp as WA
from web_core import AN, CFG, DATA, HERE, WH, tag_companies, today
from web_voice import voice_status, voice_transcribe


# ---------------------------------------------------------------- access codes + WhatsApp
ACCESS = AC.Access(os.path.join(DATA, "access.db"))
import lan as LANmod  # noqa: E402
LAN = LANmod.Lan(ACCESS, os.path.join(DATA, "lan_pins.json"))    # P5-2: office PINs + sessions
WA_SET = WA.Settings(os.path.join(DATA, "whatsapp_private.json"))
def _brand():
    """Product name shown in WhatsApp replies: 'MIS Tool' unless a neutral one was set (never a group / old brand)."""
    b = (WA_SET.load().get("brand") or "").strip()
    return "MIS Tool" if not b or re.search(r"team\s*24|aifyn", b, re.I) else b



def wa_ask(q, ids):
    """Q&A for one WhatsApp person: only their company ids, never a fallback to others."""
    valid = {c["id"] for c in WH.companies()}
    ids = [int(i) for i in ids if int(i) in valid]
    if not ids:
        return {"ok": False, "headline": "Your companies are not in the MIS right now. Please contact the office."}
    return tag_companies(qa3.answer(q, AN, ids, today(), CFG), ids)


def wa_voice(audio):
    r = voice_transcribe(audio) if voice_status().get("available") else {"ok": False}
    return r.get("text") if r.get("ok") else None


BOT = AC.Bot(ACCESS, wa_ask, lambda: WH.companies(), voice=wa_voice if voice_status().get("available") else None,
             brand=_brand(), chart_png=AC.chart_png)
BOT.short = qa3.co_short
CHANNEL = WA.Channel(WA_SET, BOT, log=lambda *a: print(*a, flush=True))
TUNNEL = WA.Tunnel(HERE, log=lambda *a: print(*a, flush=True))


def answer_text(r):
    """Plain text of an Ask answer for the activity log (headline, rows, note)."""
    L = [re.sub(r"\*([^*\n]{1,200})\*", r"\1", str(r.get("headline") or ""))]
    for x in r.get("rows") or []:
        if isinstance(x, dict) and x.get("label") is not None:
            L.append(f"{x.get('label')}: {x.get('fmt', x.get('value', ''))}")
    if r.get("dates") and " · ".join(r["dates"]) not in str(r.get("note") or ""):
        L[1:1] = [str(x) for x in r["dates"]]
    if r.get("note"):
        L.append(str(r["note"]))
    return "\n".join(L)


def access_companies():
    return [{"id": c["id"], "name": c["name"], "short": qa3.co_short(c["name"])} for c in WH.companies()]


def _co_list(ids):
    m = {c["id"]: c for c in WH.companies()}
    return [{"id": int(i), "name": m[int(i)]["name"]} for i in ids if int(i) in m]


def access_post(path, d):
    """Admin actions from the Access page (this computer only)."""
    pid = int(d.get("id") or 0)
    if path == "add":
        pid, code = ACCESS.add_person(d.get("name"), _co_list(d.get("companies") or []), d.get("note") or "")
        return {"ok": True, "id": pid, "code": code}
    if path == "update":
        ACCESS.update_person(pid, d.get("name"), _co_list(d["companies"]) if "companies" in d else None, d.get("note"))
        return {"ok": True}
    if path == "lan-pin":                     # P5-2: office-network PIN (empty = remove it)
        if (d.get("pin") or "").strip():
            LAN.set_pin(pid, d.get("pin"))
        else:
            LAN.clear_pin(pid)
        return {"ok": True, "lan_pin": LAN.has_pin(pid)}
    if path == "regenerate":
        return {"ok": True, "code": ACCESS.regenerate(pid)}
    if path == "revoke":
        ACCESS.revoke(pid); return {"ok": True}
    if path == "unlink":
        ACCESS.unlink(pid); return {"ok": True}
    if path == "delete":
        ACCESS.delete(pid); return {"ok": True}
    if path == "settings":
        if d.get("consent"):                  # the tick box next to Save (P2-2)
            import consent
            consent.default().grant("whatsapp")
        r = WA_SET.update(d)
        BOT.brand = _brand()
        return {"ok": True, "settings": r}
    if path == "try":
        import base64
        reps = BOT.handle(d.get("phone") or "", d.get("text") or "", channel="test")
        return {"ok": True, "replies": [{"type": r["type"], "body": r.get("body", ""), "caption": r.get("caption", ""),
                                          "img": ("data:image/png;base64," + base64.b64encode(r["png"]).decode()) if r.get("png") else ""}
                                         for r in reps]}
    if path == "tunnel/start":
        st = WA_SET.load()
        return {"ok": True, "tunnel": TUNNEL.start(CHANNEL.port or st["webhook_port"], st.get("tunnel_token") or "")}
    if path == "tunnel/stop":
        return {"ok": True, "tunnel": TUNNEL.stop()}
    return {"ok": False, "error": "unknown action"}


def access_state():
    st = WA_SET.public()
    st["webhook_port"] = CHANNEL.port
    t = TUNNEL.status()
    if st.get("public_url") and st.get("tunnel_token_set"):
        t["url"] = t["url"] or (st["public_url"] if t["state"] == "running" else "")
    return {"settings": st, "tunnel": t, "channel": CHANNEL.stats, "voice": voice_status().get("available", False),
            "companies": access_companies()}
