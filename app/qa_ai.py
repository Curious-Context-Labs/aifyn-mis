# -*- coding: utf-8 -*-
"""AI help for questions the rules can't answer (WORKPLAN P4-5).

qa3.answer() calls the installed fallback (qa3.AI_FALLBACK, set by the app) after the rules. It runs only when the
rules could not understand the question, or the question has an amount / days filter the rules don't apply ("more
than 1 lakh for over 60 days"), and only with the owner's "AI help" tick, an activated AiFyn licence and a reachable
cloud. Steps: mask names / amounts / dates on the PC (qa_mask) -> the AiFyn cloud turns the masked question into a
SELECT over the business views (qa_views) -> the query guard runs it locally (qa_guard) -> phrased here and labelled
"Worked out by AI". The AI never sees names, figures or results. When anything is missing or fails, the reply is
exactly the rules' reply (None from here)."""
import datetime as dt
import json
import re
import urllib.request

import consent
import outbound
import qa_guard
import qa_mask
import qa_views

FILTER_RX = re.compile(
    r"\b(?:more than|greater than|less than|at least|atleast|above|below|over|under|upto|up to|exceeding)\s+"
    r"(?:rs\.?\s*|inr\s*|₹\s*)?\d"
    r"|\d[\d,.]*\s*(?:lakhs?|lacs?|crores?|cr|k|days?|din)?\s+(?:se|say)\s+(?:zyada|jyada|jada|upar|adhik|kam)\b", re.I)
PLAIN_COLS = re.compile(r"count|days|number|qty|quantity|bills|vouchers|entries|^n$|_n$|age", re.I)


def wants_ai(question, rules_result):
    """The rules could not understand it, or it filters on an amount / days the rules ignore."""
    q = (question or "").strip()
    if not q:
        return False
    if not rules_result.get("ok") and rules_result.get("intent") is None:
        return True
    return bool(FILTER_RX.search(q)) and not rules_result.get("filtered")


def _label(col):
    return re.sub(r"_+", " ", str(col)).strip().capitalize() or "Value"


def _fmt(col, v, money):
    if v is None:
        return "-"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "ymd" in str(col).lower() and isinstance(v, int) and 19000101 <= v <= 29991231:
            return dt.date(v // 10000, v // 100 % 100, v % 100).strftime("%d %b %Y")
        if PLAIN_COLS.search(str(col)):
            return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
        return money(v)
    return str(v)


def phrase(result, explanation, money):
    """An answer dict (same shape as qa3's) from the guard's rows."""
    cols, rows = result["columns"], result["rows"]
    note = "Worked out by AI" + (f": {explanation}" if explanation else "") + \
           (" Showing the first 500 rows." if result.get("truncated") else "")
    base = {"ok": True, "intent": "ai", "ai": True, "title": "Worked out by AI", "note": note, "chart": None,
            "followups": [], "rows": []}
    if not rows or (len(rows) == 1 and all(v is None for v in rows[0])):
        return dict(base, value=0, fmt="-", headline="Nothing in the books matches that.")
    if len(rows) == 1 and len(cols) == 1:
        v = rows[0][0]
        return dict(base, value=v, fmt=_fmt(cols[0], v, money), headline=f"{_label(cols[0])}: {_fmt(cols[0], v, money)}")
    out = []
    for r in rows[:50]:
        nums = [(c, v) for c, v in zip(cols, r) if isinstance(v, (int, float)) and not isinstance(v, bool)
                and "ymd" not in c.lower() and c.lower() not in ("company_id", "ledger_id", "voucher_id")]
        text = [_fmt(c, v, money) for c, v in zip(cols, r) if (c, v) not in nums and not c.lower().endswith("_id")]
        out.append({"label": " · ".join(t for t in text if t != "-") or "-",
                    "fmt": " · ".join(_fmt(c, v, money) for c, v in nums),
                    "value": nums[-1][1] if nums else None})
    n = len(rows)
    head = f"{n} result{'s' * (n != 1)}" + (" (first 500)" if result.get("truncated") else "") + \
           (", top 50 shown" if n > 50 else "")
    return dict(base, value=n, fmt=str(n), headline=head + ":", rows=out)


class Fallback:
    """Installed as qa3.AI_FALLBACK. licence = licence.IssuedLicence; cloud_url() -> base URL; people() -> names."""

    def __init__(self, licence, cloud_url, people=lambda: (), money=None):
        self.licence, self.cloud_url, self.people = licence, cloud_url, people
        self.money = money or (lambda v: f"₹{v:,.2f}")
        self.last = ""                     # why the last question did not go to the AI (no data in it)

    def ready(self):
        if not consent.allowed("ai"):
            return False, "not ticked"
        iid, _ = self.licence.credentials()
        if not iid:
            return False, "licence not activated"
        if not self.licence.status().get("active"):
            return False, "licence not active"
        base = (self.cloud_url() or "").rstrip("/")
        if not (base.startswith("https://") or base.startswith("http://127.0.0.1")):
            return False, "no cloud address"
        return True, ""

    def _ask_cloud(self, masked):
        iid, sec = self.licence.credentials()
        body = json.dumps({"question": masked, "views": qa_views.describe()}).encode()
        req = urllib.request.Request(self.cloud_url().rstrip("/") + "/api/ai/query", data=body,
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {iid}.{sec}"})
        with outbound.urlopen("aifyn_ai", req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def __call__(self, question, rules_result, wh, cids, today=None):
        if not wants_ai(question, rules_result):
            return None
        ok, why = self.ready()
        if not ok:
            self.last = why
            return None
        try:
            m = qa_mask.Masker(qa_mask.masters_from(wh, cids, list(self.people() or ()))).mask(question)
            if m["clarify"]:
                opts = m["clarify"]["options"]
                return {"ok": False, "intent": "clarify", "headline": "Did you mean " + " or ".join(opts[:4]) + "?",
                        "suggestions": opts[:4]}
            r = self._ask_cloud(m["masked"])
            if not r.get("sql"):
                self.last = "the AI could not answer"
                return None
            res = qa_guard.run(wh.path, r["sql"], m["map"], cids=list(cids), today=today)
        except qa_guard.Refused:
            self.last = "query refused by the guard"
            return None
        except Exception as ex:            # offline, cloud error, no key in the cloud ...: today's reply
            self.last = type(ex).__name__
            return None
        self.last = ""
        return phrase(res, r.get("explanation", ""), self.money)
