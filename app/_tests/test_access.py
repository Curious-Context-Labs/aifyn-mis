"""Unit tests for access codes + WhatsApp message handling (no Meta, no Tally).
Run:  python _tests/test_access.py"""
import hashlib, hmac, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import access as AC

COS = [{"id": 1, "name": "ALPHA TRADING PRIVATE LIMITED - (from 1-Apr-25)"}, {"id": 2, "name": "Beta Foods"}, {"id": 3, "name": "Gamma Infra"}]
ASKED = []


def fake_ask(q, ids):
    ASKED.append((q, sorted(ids)))
    return {"ok": True, "headline": f"Answer for {sorted(ids)}", "rows": [{"label": f"Ledger of {i}", "fmt": "₹1", "co": str(i)} for i in ids],
            "chart": {"labels": ["Jan", "Feb"], "series": [{"data": [1, -2]}]}}


def run():
    d = tempfile.mkdtemp()
    A = AC.Access(os.path.join(d, "a.db"))
    bot = AC.Bot(A, fake_ask, lambda: COS, chart_png=AC.chart_png)
    ok = 0
    fails = []

    def t(name, cond):
        nonlocal ok
        if cond:
            ok += 1
        else:
            fails.append(name)
        print(("PASS " if cond else "FAIL ") + name)
    codes = {AC.new_code() for _ in range(2000)}
    t("codes unique & unambiguous", len(codes) == 2000 and not any(set(c) & set("0O1IL") for c in codes))
    t("code length >= 8", all(len(c) >= 8 for c in codes))
    pa, ca = A.add_person("Test Promoter A", [COS[0], COS[1]])
    pb, cb = A.add_person("Test Promoter B", [COS[2]])
    body = lambda r: r[0]["body"] if r else ""
    t("unknown -> asks for code", "access code" in body(bot.handle("911", "hello")))
    t("bad code -> generic refusal", "didn't work" in body(bot.handle("911", "ABCDE-ABCDE")))
    t("link with code", "connected" in body(bot.handle("911", ca)))
    t("same code other phone refused", "didn't work" in body(bot.handle("912", ca)))
    ASKED.clear(); r = bot.handle("911", "sales this month")
    t("question across all of person's companies", ASKED[-1][1] == [1, 2] and "All your companies" in body(r))
    t("chart sent as PNG image", any(x["type"] == "image" and x["png"][:4] == b"\x89PNG" for x in r))
    bot.handle("911", "beta sales"); t("company word narrows scope", ASKED[-1][1] == [2] and ASKED[-1][0].strip() == "sales")
    bot.handle("911", "gamma sales"); t("other company's name cannot widen scope", ASKED[-1][1] == [1, 2])
    t("other person's company id never asked", all(3 not in ids for _, ids in ASKED))
    t("duplicate WhatsApp delivery ignored", bot.handle("911", "x", msg_id="m1") != [] and bot.handle("911", "x", msg_id="m1") == [])
    A.revoke(pa); t("revoked -> no answer", "access code" in body(bot.handle("911", "sales")))
    t("revoked code cannot relink", "didn't work" in body(bot.handle("911", ca)))
    nc = A.regenerate(pa)
    t("regenerated: old code dead", "didn't work" in body(bot.handle("913", ca)))
    t("regenerated: new code links", "connected" in body(bot.handle("913", nc)))
    t("one phone = one person (new code moves the link)", "connected" in body(bot.handle("913", cb)) and A.person_by_phone("913")["id"] == pb)
    t("…and the old person is no longer linked to it", [p for p in A.people(reveal=True) if p["id"] == pa][0]["phone"] is None)
    for i in range(6):
        r = bot.handle("919", "QQQQQ-QQQQ" + "23456789"[i])
    t("brute-force lockout", "Too many" in body(r))
    for i in range(AC.Q_LIMIT):
        bot.handle("913", f"q {i}")
    t("question rate limit", "a lot of questions" in body(bot.handle("913", "one more")))
    t("non-text (image/sticker) -> asks for text", "text" in body(bot.handle("913", None, kind="image")))
    t("voice without local transcriber -> asks to type", "type" in body(bot.handle("913", None, kind="audio", audio=b"x")))
    sec = "s3cret"; raw = b'{"a":1}'
    sig = "sha256=" + hmac.new(sec.encode(), raw, hashlib.sha256).hexdigest()
    t("signature ok", AC.verify_signature(sec, raw, sig))
    t("signature bad", not AC.verify_signature(sec, raw + b" ", sig) and not AC.verify_signature("", raw, sig))
    pl = {"entry": [{"changes": [{"value": {"messages": [{"from": "911", "id": "w1", "type": "text", "text": {"body": "hi"}},
                                                          {"from": "911", "id": "w2", "type": "text", "group_id": "g", "text": {"body": "x"}}],
                                             "statuses": [{"id": "s"}]}}]}]}
    m = AC.parse_webhook(pl)
    t("webhook parse; group & status ignored", len(m) == 1 and m[0]["text"] == "hi")
    t("audit log has questions", any(x["event"] == "question" for x in A.audit_log()))
    print(f"\n{ok}/{ok + len(fails)} passed")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
