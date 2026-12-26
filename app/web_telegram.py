# -*- coding: utf-8 -*-
"""Telegram setup and bot (optional; starts only with a token), owner tools object, admin helpers.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import datetime as dt
import os
import consent
import ops as OPS
import qa3
import telegram_bot as TGB
import v2api as V2API
from web_core import AN, CFG, DATA, ENGINE, HERE, WH, ask_default_period, tag_companies, today
from web_voice import voice_model_ready, voice_transcribe_tg
from web_people import ACCESS


# ---------------------------------------------------------------- Telegram (optional; starts only with a token)
def tg_companies():
    o = CFG.get("company_display_names")
    return [{"id": c["id"], "name": V2API.company_label(c, o)} for c in WH.companies()]


def tg_ask(q, ids):
    """Same engine and wording as the new design's Ask bar (/api/v2/ask), for one Telegram user's
    companies only, with the dashboard's default period (this FY to date)."""
    valid = {c["id"] for c in WH.companies()}
    ids = [int(i) for i in ids if int(i) in valid]
    if not ids:
        return {"ok": False, "headline": "Your companies are not in the MIS right now. Please contact the office."}
    t = today()
    fy = dt.date(t.year if t.month >= 4 else t.year - 1, 4, 1)
    # Telegram has no "opened year": balances are as on TODAY, flows this FY to date. (It used to move to the
    # latest FY with entries when the books stopped before this FY - that made "bank balance now" answer
    # as on 31 Mar. The "Last entry in Tally" line now says how far the books go instead.)
    dp = ask_default_period({"from": [fy.isoformat()], "to": [t.isoformat()], "period": ["fy"]})
    r = tag_companies(qa3.answer(q, AN, ids, t, CFG, default_period=dp), ids)
    return V2API.relabel(V2API.neutral(r), V2API.company_names(WH.companies(), CFG.get("company_display_names")))


def tg_samples(ids):
    return V2API.sample_questions(qa3, AN, [int(i) for i in ids], today())


TG_TOKENS = TGB.TokenStore(os.path.join(DATA, "telegram_token.txt"))
MIS_BUILD = "3-1122-night"
# owner tools: licence switch, remote-admin owner id, log retention, Google Sheet backup (all local; data/owner_settings.json)
OWNER = OPS.Ops(DATA, ACCESS, log=lambda *a: print("[owner]", *a, flush=True))
# P2-5: AiFyn-issued licence on top of the local switch (no data/licence.json = exactly the old behaviour)
import licence as LIC  # noqa: E402
OWNER.issued = LIC.IssuedLicence(os.path.join(DATA, "licence.json"),
                                 cloud_url=lambda: os.environ.get("AIFYN_CLOUD_URL") or CFG.get("aifyn_cloud_url") or "")
# P2-7: signed updates (only for installs made by the AiFyn installer: env AIFYN_INSTALL_ROOT)
import updater as UPmod  # noqa: E402
UPDATER = UPmod.Updater(cloud_url=OWNER.issued.cloud_url)
# P2-6: health check-in every 6 hours (only with the owner's tick and an activated licence)
import heartbeat as HB  # noqa: E402


def _hb_payload(iid):
    st = UPDATER.state() if UPDATER.enabled() else {}
    return HB.build(iid, MIS_BUILD, WH.companies(), ENGINE.status, st.get("channel") or CFG.get("update_channel") or "stable",
                    extra_errors={"update_failed": 1} if st.get("last_failure") else None)


HEARTBEAT = HB.Heartbeat(OWNER.issued, OWNER.issued.cloud_url, _hb_payload)



def tg_brief(cos, when):
    """Daily brief blocks for a person's companies (names exactly as in Tally)."""
    ls = {c["id"]: c.get("last_sync") for c in WH.companies()}
    return OPS.brief_text(AN, cos, when, today(), qa3._fmt, last_sync=ls, esc=TGB.esc)


def mis_status():
    cos = WH.companies()
    return {"version": MIS_BUILD, "companies": len(cos),
            "last_sync": max([c.get("last_sync") or "" for c in cos] or [""]).replace("T", " ") or None}


def remove_company(cid, stop_sync, channel="admin"):
    """Remove ONE company from the MIS warehouse (never Tally): database backup first, then its rows,
    then it is taken off every person's access list; cached answers are dropped (data_version)."""
    if ENGINE.status.get("running"):
        raise ValueError("A sync is running - please wait for it to finish, then try again.")
    backup = os.path.join(DATA, "_backup") if os.environ.get("AIFYN_DATA_DIR") else os.path.join(HERE, "_backup")
    r = WH.remove_company(int(cid), backup, stop_sync=bool(stop_sync))
    n = ACCESS.drop_company(int(cid), r["name"])
    ACCESS.note("company removed" + (" (sync stopped)" if stop_sync else " (data only)"),
                f"{sum(r['rows'].values())} rows; backup {os.path.basename(r['backup'])}", [r["name"]], True, channel=channel)
    r["people_updated"] = n
    return r


TG = TGB.TelegramBot(ACCESS, TG_TOKENS, tg_ask, tg_companies, samples=tg_samples, voice=voice_transcribe_tg,
                     voice_ready=voice_model_ready, api_base=lambda: (os.environ.get("MIS_TELEGRAM_API") or CFG.get("telegram_api_base") or TGB.DEFAULT_API),
                     log=lambda *a: print(*a, flush=True), short=qa3.co_short, ops=OWNER,
                     admin={"status": mis_status, "remove_company": remove_company,
                            "companies": lambda: [{"id": c["id"], "name": c["name"]} for c in WH.companies()]}, brief=tg_brief)

# P3-2: Telegram mode "own" (the owner's own bot, as before) or "relay" (one AiFyn bot through the cloud relay).
import json as _json  # noqa: E402
import relay_client as RC  # noqa: E402
MODE_FILE = os.path.join(DATA, "telegram_mode.json")
RELAY = RC.RelayApi(OWNER.issued, OWNER.issued.cloud_url, on_link=lambda ev: RC.bind_link(TG, ACCESS, ev))
from web_people import BOT as _WA_BOT  # noqa: E402
RELAY.on_whatsapp = RC.whatsapp_handler(RELAY, _WA_BOT)       # P3-4: WhatsApp as the relay's second channel
# P4-5: AI help for questions the rules can't answer (dashboard Ask bar and bots); does nothing unless ticked,
# the licence is activated and the cloud is reachable
import qa_ai  # noqa: E402
AI = qa_ai.Fallback(OWNER.issued, OWNER.issued.cloud_url, people=lambda: [p["name"] for p in ACCESS.people()],
                    money=qa3._fmt)
qa3.AI_FALLBACK = AI


class _RelayTokens:
    """Stands in for the token store in relay mode (the AiFyn bot's token lives in the cloud)."""
    def get(self):
        return "relay" if RELAY.ready()[0] else ""

    def source(self):
        return "AiFyn bot (relay)"


_OWN = {"api": TG.api, "tokens": TG.tokens}


def telegram_mode():
    try:
        with open(MODE_FILE, encoding="utf-8") as f:
            m = _json.load(f).get("mode")
    except (OSError, ValueError):
        m = None
    return m if m in ("own", "relay") else "own"


def apply_telegram_mode(mode=None):
    mode = mode or telegram_mode()
    if mode == "relay":
        TG.api, TG.tokens, TG.consent_feature = RELAY, _RelayTokens(), "relay"
    else:
        TG.api, TG.tokens, TG.consent_feature = _OWN["api"], _OWN["tokens"], "telegram"
    return mode


apply_telegram_mode()


def telegram_post(path, d):
    if path == "token":
        if d.get("consent"):                  # the tick box next to Save (P2-2)
            consent.default().grant("telegram")
        TG_TOKENS.save(d.get("token"))
        r = TG.test_token()
        TG.restart()
        return {"ok": True, "saved": True, "test": r, "consent": consent.allowed("telegram")}
    if path == "test":
        return TG.test_token(d.get("token"))
    if path == "mode":                        # P3-2: own bot or AiFyn bot (relay)
        m = d.get("mode")
        if m not in ("own", "relay"):
            raise ValueError("mode must be own or relay")
        if m == "relay" and d.get("consent"):
            consent.default().grant("relay")
        with open(MODE_FILE, "w", encoding="utf-8") as f:
            _json.dump({"mode": m}, f)
        apply_telegram_mode(m)
        TG.restart()
        ok, why = RELAY.ready() if m == "relay" else (True, "")
        return {"ok": True, "mode": m, "ready": ok, "why": why}
    if path == "relay-link":                  # P3-2: a person's link to the AiFyn bot (t.me/...?start=...)
        if telegram_mode() != "relay":
            raise ValueError("Switch Telegram to the AiFyn bot (relay) first.")
        try:
            r = RELAY.link_code(int(d.get("id") or 0))
        except TGB.TgError as ex:
            raise ValueError(ex.desc)
        return {"ok": True, "link": r.get("link") or "", "code": r.get("code"), "expires_in": r.get("expires_in")}
    if path == "remove":
        TG_TOKENS.clear()
        TG.restart()
        return {"ok": True, "env_token": TG_TOKENS.source() == "environment variable"}
    raise ValueError("unknown action")
