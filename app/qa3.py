# -*- coding: utf-8 -*-
"""
qa3.py - "Ask your books" on the local warehouse (100% offline)
================================================================
    answer(question, an, cids, today, cfg=None, default_period=None) -> dict
is a plain function, so the same engine can be called by the dashboard
(Ctrl+K), by a script, or later by a chat channel such as WhatsApp.

default_period is the period already selected on the dashboard. It is used
only when the question itself does not name a date. WhatsApp leaves it unset,
so those answers still default to today / this FY.

Every figure comes from SQL on the local database (analytics.py).  Natural
language understanding is rule-based (English + Hinglish) with fuzzy matching
of party / expense-head names; an optional local Ollama model may only help
pick the *intent* - it never produces numbers.
"""
import re, datetime as dt, difflib
from collections import defaultdict

import mis_qa as Q            # date parser, intent rules, fuzzy matcher (v2, unchanged)
import analytics as A
import mgmt as MGT
import ratios as RAT
from mis_engine import inr, nice_date, fy_label

norm, words, parse_period, Period = Q.norm, Q.words, Q.parse_period, Q.Period

SYN = {  # expense-head synonyms owners use -> words found in ledger / group names
    "travel": ["tour", "travel", "travelling", "conveyance", "air", "flight", "hotel", "taxi"],
    "travelling": ["tour", "travel", "travelling", "conveyance"], "tour": ["tour", "travel"],
    "salary": ["salary", "salaries", "wages", "staff", "bonus", "stipend"], "salaries": ["salary", "wages"],
    "wages": ["wages", "salary"], "staff": ["staff", "salary", "welfare"],
    "rent": ["rent", "lease"], "electricity": ["electricity", "power", "electric"],
    "fuel": ["fuel", "petrol", "diesel"], "petrol": ["fuel", "petrol"],
    "phone": ["telephone", "mobile", "phone", "internet"], "internet": ["internet", "telephone", "broadband"],
    "freight": ["freight", "transport", "cartage", "courier", "logistics", "shipping"],
    "transport": ["transport", "freight", "cartage"], "courier": ["courier", "postage"],
    "professional": ["professional", "legal", "consultancy", "audit"], "legal": ["legal", "professional"],
    "office": ["office"], "advertising": ["advertising", "advertisement", "marketing", "promotion"],
    "marketing": ["marketing", "advertising", "promotion", "business promotion"],
    "interest": ["interest"], "bank": ["bank charges", "bank"], "repair": ["repair", "maintenance"],
    "insurance": ["insurance"], "food": ["food", "refreshment", "staff welfare"], "printing": ["printing", "stationery"],
}
HEAD_STOP = set(Q.STOP) | set("""expense expenses exp kharcha kharche cost costs spent spend spending total all
charges paid head heads on for in of month year top biggest""".split()) | set(Q.MONTHS) | set(Q.MON3)


def _fmt(n):
    return inr(n)


def _rows(items, key="amount", n=8, sub=None):
    return [{"label": x["name"], "value": round(x[key], 2), "fmt": _fmt(x[key]),
             "sub": (sub(x) if sub else (x.get("group") or "")), "id": x.get("id")} for x in items[:n]]


def co_short(name):
    """'ACME TRADING PRIVATE LIMITED - (from 1-Apr-24)' -> 'Acme Trading'."""
    n = re.sub(r"\s*-\s*\(from.*$", "", str(name or ""), flags=re.I).strip()
    n = re.sub(r"\b(PRIVATE|PVT\.?)\s+(LIMITED|LTD\.?)$|\b(LIMITED|LTD\.?|LLP)$", "", n, flags=re.I).strip(" .,-")
    return " ".join(w[:1] + w[1:].lower() if w.isupper() and len(w) > 3 else w for w in n.split()) or str(name or "")


def co_map(ctx):
    """company_id -> short name, only when 2+ companies are selected (else {})."""
    if len(ctx.cids) < 2:
        return {}
    return {c["id"]: co_short(c.get("short") or c["name"]) for c in ctx.an.wh.companies() if c["id"] in ctx.cids}


def grouped_rows(items, ctx, key="bal", n=6, sub=None, count_word="parties"):
    """Breakdown rows grouped by company (2+ companies selected): a light heading
    per company with its FULL subtotal, then that company's largest rows.
    Same-named ledgers of different companies are never merged."""
    cm = co_map(ctx)
    if not cm:
        return _rows(items, key, n, sub)
    out = []
    groups = {}
    for x in items:
        groups.setdefault(x.get("company_id"), []).append(x)
    for cid, xs in sorted(groups.items(), key=lambda kv: -abs(sum(i[key] for i in kv[1]))):
        tot = round(sum(i[key] for i in xs), 2)
        co = cm.get(cid, "")
        out.append({"heading": True, "label": co, "value": tot, "fmt": _fmt(tot),
                    "sub": f"{len(xs)} {count_word}" + (f" · showing top {n}" if len(xs) > n else ""), "co": co})
        for r in _rows(xs, key, n, sub):
            r["co"] = co; r["grouped"] = True
            out.append(r)
    return out


def _n(q, d=5):
    m = Q.NUM_RE.search(norm(q))
    return max(1, min(25, int(m.group(1) or m.group(2)))) if m else d


class Ctx:
    def __init__(self, an, cids, today, default_period=None):
        self.an, self.cids, self.today = an, cids, today
        self.default_period = default_period
        self.first, self.last = an.data_range(cids)
        self.last_real = an.last_entry_date(cids, today) or today

    def cover(self):
        return (self.first, self.today)


# ------------------------------------------------------------------ period helpers
def months_in_text(q, ctx):
    """All explicit month names in the text (for comparisons), as Periods."""
    t = " " + Q.split_month_year(norm(q)) + " "
    out = []
    for m in re.finditer(r"\b([a-z]{3,9})\b(?:\s*[-',]?\s*(20\d{2}|\d{2})\b)?", t):
        mo = Q._mon(m.group(1))
        if mo and m.group(2) and len(m.group(2)) == 2 and not Q.year_ok(m.group(2), mo, ctx.today, ctx.cover()):
            continue                     # 'dec 31' is a day, not December 2031
        if not mo or (m.group(1) == "may" and not m.group(2) and not re.search(r"\b(in|of|for|during|vs|and)\s+may\b|\bmay\s+(vs|and)\b", t)):
            continue
        if m.group(1) in ("mar", "sat", "sun") and not m.group(2) and m.group(1) != "mar":
            continue
        y = int(m.group(2)) + (2000 if len(m.group(2) or "") == 2 else 0) if m.group(2) else None
        if not y:
            y = ctx.today.year if mo <= ctx.today.month else ctx.today.year - 1
        a, b = Q.month_range(y, mo)
        out.append(Period(a, b, a.strftime("%B %Y"), "month"))
    return out


NOW_RE = re.compile(
    r"\b(today|todays|aaj|aj|now|right now|abhi|abi|as on date|as of date|as on today|as of today|as on now|till now|"
    r"latest|present|currently|current(?!\s+(ratio|assets?|liabilit\w*|year|fy|month|quarter|week|account|a/c))|is waqt|filhaal|filhal)\b")


def wants_now(q):
    """The question asks for the position as on TODAY ("now", "current", "latest", "abhi", "aaj" ...)."""
    t = " " + norm(q) + " "
    if re.search(r"\babhi tak\b|\btill date\b|\bso far\b", t):        # "so far" = a period to date, not a day
        t = re.sub(r"\babhi tak\b|\btill date\b|\bso far\b", " ", t)
        return bool(NOW_RE.search(t))
    return bool(NOW_RE.search(t))


def resolve_period(q, ctx, default="fytd"):
    """THE date rule for every answer (dashboard Ask bar and Telegram):
    1. a date / period named in the question wins;
    2. 'today / now / current / latest / abhi / aaj' -> as on today's date (this FY to today for flows),
       even when another year is open on the dashboard;
    3. otherwise the period opened on the dashboard (Telegram: this FY to date / today);
    4. no dashboard period: today for balances, this FY to date for flows."""
    p = parse_period(q, ctx.today, ctx.cover())
    if p:
        return p, True
    if ctx.default_period and not wants_now(q):
        return ctx.default_period, False
    return None, False


def get_period(q, ctx, default="fytd"):
    p, has = resolve_period(q, ctx, default)
    if p:
        return p, has
    t = ctx.today
    if default == "fytd":
        a = A.fy_start(t)
        return Period(a, t, f"this FY ({fy_label(a)}, till {nice_date(t)})", "fy"), False
    if default == "month":
        return Period(t.replace(day=1), t, f"this month ({t:%b %Y})", "month"), False
    return Period(t, t, "today", "day"), False


def prev_period(p):
    if p.kind == "month" or (p.d1.day == 1 and p.d2 == A.month_end(p.d1)):
        a = A.add_months(p.d1, -1)
        return Period(a, A.month_end(a), a.strftime("%B %Y"), "month")
    if p.kind == "fy":
        a = dt.date(p.d1.year - 1, 4, 1)
        b = dt.date(p.d2.year - 1, p.d2.month, min(p.d2.day, 28 if p.d2.month == 2 else p.d2.day))
        return Period(a, b, f"same period last year ({fy_label(a)})", "fy")
    if p.d1.day == 1 and p.d2 == A.month_end(p.d2):      # whole months -> the same number of months before
        k = (p.d2.year - p.d1.year) * 12 + p.d2.month - p.d1.month + 1
        a = A.add_months(p.d1, -k)
        b = A.month_end(A.add_months(p.d1, -1))
        return Period(a, b, f"{a.strftime('%B %Y')} to {b.strftime('%B %Y')}", "range")
    n = (p.d2 - p.d1).days + 1
    b = p.d1 - dt.timedelta(days=1)
    a = b - dt.timedelta(days=n - 1)
    if n == 1:                        # a single day -> the day before, named
        return Period(b, b, f"the day before ({nice_date(b)})", "day")
    return Period(a, b, f"the previous {n} days ({nice_date(a)} to {nice_date(b)})", "range")


def _nob(ctx, pp):
    """True when the selected companies' books start after the comparison period ends."""
    f = getattr(ctx, "first", None)
    return bool(f and pp is not None and getattr(pp, "d2", None) and f > pp.d2)


def pct(a, b):
    if not b:
        return None
    return round((a - b) / abs(b) * 100, 1)


def chg_txt(a, b, label, nobooks=False):
    if nobooks:                       # the books do not reach back to the comparison period: say so, not "vs ₹0"
        return f"no data for {label} to compare – the books start later"
    p = pct(a, b)
    if p is None:
        return f"vs {_fmt(b)} in {label}"
    arrow = "▲" if a >= b else "▼"
    return f"{arrow} {abs(p)}% vs {label} ({_fmt(b)})"


def _span_value(ctx, key, d1, d2):
    """One chart figure for any date span, on the same basis as analytics.monthly()."""
    cs = ctx.an.cat_sum(ctx.cids, d1, d2)
    def met(k):
        cats, sign, _ = A.METRICS[k]
        return sign * sum(cs.get(c, [0, 0, 0, 0])[0] - cs.get(c, [0, 0, 0, 0])[1] for c in cats)
    if key in A.METRICS:
        return round(met(key), 2)
    if key == "collections":
        return round(cs.get("debtors", [0, 0, 0, 0])[2], 2)
    if key == "supplier_payments":
        return round(cs.get("creditors", [0, 0, 0, 0])[3], 2)
    if key == "cash_out":
        return round(sum(v[3] for v in cs.values()), 2)
    if key == "cash_in":
        return round(sum(v[2] for v in cs.values()), 2)
    if key == "profit_before_stock":
        return round(met("sales") + met("other_income") - met("purchases") - met("expenses"), 2)
    return None


def monthly_chart(ctx, key, p, name):
    a = A.month_start(p.d1)
    if (p.d2 - p.d1).days < 62:   # short period: show the 6 months around it
        a = A.add_months(A.month_start(p.d2), -5)
    ms = ctx.an.monthly(ctx.cids, max(a, A.month_start(ctx.first or a)), A.month_end(p.d2))
    # a bar is highlighted only when the answer covers that whole month (or the month to date), so the
    # highlighted bar always equals the headline; a single day or a part-month range highlights nothing
    whole = p.d1 == A.month_start(p.d1) and (p.d2 >= A.month_end(p.d2) or p.d2 >= ctx.today or p.d2 >= (ctx.last or p.d2))
    hi = {m["ym"] for m in ms if A.ym_of(p.d1) <= m["ym"] <= A.ym_of(p.d2)} if whole else set()
    if whole and p.d2 < A.month_end(p.d2):
        # the answer stops before the month ends (month / quarter / FY to date): the last bar covers the same
        # days as the headline, so entries dated later in that month (e.g. post-dated) are not in the bar either
        v = _span_value(ctx, key, A.month_start(p.d2), p.d2)
        if v is not None:
            ms = [dict(x, **{key: v}) if x["ym"] == A.ym_of(p.d2) else x for x in ms]
    return {"type": "bar", "labels": [m["label"] for m in ms],
            "series": [{"name": name, "data": [m[key] for m in ms]}], "highlight": [m["label"] for m in ms if m["ym"] in hi]}


# ------------------------------------------------------------------ name matching
def match_party(q, ctx, cats=None, k=4):
    def build():
        L = ctx.an.ledgers(ctx.cids)
        bal = ctx.an.balances(ctx.cids, ctx.today)
        items = [{"name": l["name"], "company": l["company_id"], "closing": abs(bal.get(i, 0)), "id": i, "category": l["category"]}
                 for i, l in L.items() if (not cats or l["category"] in cats)]
        return Q.Matcher(items)
    # the name index is built once per data version (rebuilt automatically after a sync)
    m = ctx.an.cached(("matcher", tuple(ctx.cids), tuple(cats or ()), ctx.today), build)
    drop = set(Q.MONTHS) | set(Q.MON3) | {"sept", "week", "month", "year", "today", "yesterday", "fy", "quarter",
                                           "mahine", "hafte", "pichle", "pichhle", "aaj", "kal", "did", "we", "pay",
                                           "aaya", "aya", "aayi", "aai", "gaya", "gayi", "diya", "liya", "hua", "hui", "mila", "mili"}
    qq = " ".join(w for w in words(q) if w not in drop and not w.isdigit())
    return m.match(qq, k=k) if qq else []


def match_heads(q, ctx, cats=("dexp", "iexp")):
    """Find expense ledgers / groups named in the question ('salary', 'travel', 'fuel')."""
    toks = [w for w in words(q) if w not in HEAD_STOP and len(w) >= 3 and not w.isdigit()]
    if not toks:
        return [], []
    want = set()
    for w in toks:
        want.add(w)
        for s in SYN.get(w, []):
            want.add(s)
    L = ctx.an.ledgers(ctx.cids)
    hit_l, hit_g = [], set()

    def hit(name):
        nw = words(name)
        for w in want:
            for x in nw:
                if x == w or (len(w) >= 4 and (x.startswith(w) or (w.startswith(x) and len(x) >= max(4, 0.75 * len(w))))) or \
                        (len(w) >= 5 and difflib.SequenceMatcher(None, w, x).ratio() >= 0.85):
                    return True
        return False
    for lid, l in L.items():
        if l["category"] not in cats:
            continue
        if hit(l["parent"] or ""):
            hit_g.add(l["parent"]); hit_l.append(lid)
        elif hit(l["name"]):
            hit_l.append(lid)
    return hit_l, sorted(hit_g)


# ------------------------------------------------------------------ answers
def res(intent, title, value, headline, rows=None, chart=None, period=None, extra=None, note="", follow=None):
    r = {"ok": True, "intent": intent, "title": title, "value": value, "fmt": _fmt(value) if isinstance(value, (int, float)) else value,
         "headline": headline, "rows": rows or [], "chart": chart, "note": note, "followups": follow or []}
    if period:
        r["period"] = {"from": period.d1.isoformat(), "to": period.d2.isoformat(), "label": period.label}
    if extra:
        r.update(extra)
    _highlight_guard(r)
    return r


FLOW_INTENTS = {"sales", "purchases", "expenses", "collections", "payments", "profit", "ebitda", "expense_head"}


def _highlight_guard(r):
    """A highlighted bar must show the same amount as the headline (same period, same basis). For a flow answer,
    when the highlighted bars do not add up to the headline (e.g. an after-stock profit over bars that are
    before stock, or a period that starts or ends inside a month), nothing is highlighted and the chart is
    left as monthly context."""
    ch = r.get("chart")
    if not ch or r.get("intent") not in FLOW_INTENTS or not isinstance(r.get("value"), (int, float)):
        return
    hl = ch.get("highlight") or []
    if not hl or not ch.get("series"):
        return
    vals = dict(zip(ch.get("labels") or [], ch["series"][0].get("data") or []))
    tot = sum(vals.get(h) or 0 for h in hl)
    if abs(tot - r["value"]) > max(1.0, abs(r["value"]) * 1e-6):
        ch["highlight"] = []
        ch["note"] = "Monthly bars for context – no bar is highlighted because the bars are on a different basis from the figure above."


def ans_position(intent, q, ctx):
    p, has = get_period(q, ctx, "day")
    d = min(p.d2, ctx.today)
    pos = ctx.an.positions(ctx.cids, d)
    when = "today" if d == ctx.today else f"as on {nice_date(d)}"
    n = _n(q, 6)
    if intent == "cash_bank":
        r = ans_cash_bank(q, ctx, pos, when)
        r["asof"] = d.isoformat()
        return r
    if intent == "fds":
        r = ans_fds(q, ctx, pos, when)
        r["asof"] = d.isoformat()
        return r
    key = {"receivables": "receivables", "payables": "payables", "customer_adv": "customer_advances",
           "supplier_adv": "supplier_advances", "loans_taken": "loans_taken", "loans_given": "loans_advances_given",
           "taxes": "taxes", "fixed_assets": "fixed_assets", "investments": "investments",
           "deposits": "loans_advances_given"}[intent]
    x = pos[key]
    titles = {"receivables": "Who owes us (customers with debit balances)",
              "payables": "Whom we owe (suppliers with credit balances)",
              "customer_advances": "Advances received from customers (customers with credit balances)",
              "supplier_advances": "Advances paid to suppliers (suppliers with debit balances)",
              "loans_taken": "Loans taken", "loans_advances_given": "Loans, advances & deposits given",
              "taxes": "Duties & taxes (GST/TDS) net position", "fixed_assets": "Fixed assets (book value)",
              "investments": "Investments"}
    hl = f"{titles[key].split(' (')[0]} {when}: *{_fmt(x['total'])}*"
    if "count" in x:
        hl += f" across {x['count']} parties"
    note = ""
    if key == "receivables":
        ca = pos["customer_advances"]
        note = f"Separately, {ca['count']} customers have paid in advance: {_fmt(ca['total'])} (not netted above)."
        ag = ctx.an.aging(ctx.cids, d, "debtors")
        b = ag["buckets"]
        note += f" Ageing (FIFO): 0-30 d {_fmt(b['0-30'])}, 31-90 d {_fmt(b['31-60'] + b['61-90'])}, over 90 d {_fmt(b['91-180'] + b['180+'])}."
    if key == "payables":
        sa = pos["supplier_advances"]
        note = f"Separately, {sa['count']} suppliers hold our advances: {_fmt(sa['total'])} (not netted above)."
    if key == "taxes":
        note = "Positive = payable to government; negative = input credit / refund due."
    if key in ("loans_advances_given", "investments") and pos["fixed_deposits"]["total"] >= 0.5:
        note = (note + " " if note else "") + (f"Fixed deposits ({_fmt(pos['fixed_deposits']['total'])}) are not in this figure – "
                                                "they are shown beside cash & bank; ask “fixed deposits”.")
    return res(intent, titles[key], x["total"], hl, grouped_rows(x["items"], ctx, "bal", n), note=note, extra={"asof": d.isoformat()},
               follow={"receivables": ["Overdue receivables", "Collections last month", "Advances from customers"],
                       "payables": ["Payments to suppliers this month", "Advances to suppliers", "Purchases last month"]}.get(key, []))


def cash_scope(q):
    """'bank' = bank accounts only, 'cash' = cash in hand only, 'both' = cash & bank."""
    t = " " + norm(q) + " "
    cashw = re.search(r"\bcash in hand\b|\bcash[- ]?in[- ]?hand\b|\bhand cash\b|\bpetty cash\b|\bnakad\b|\bnaqad\b|\bhaath (mein|me|main)\b|\bgalla\b|\bcash balance\b|\bcash kitna\b|\bkitna cash\b", t)
    bankw = re.search(r"\bbanks?\b|\bbank (mein|me|main)\b", t)
    both = re.search(r"\bcash\s*(and|&|n|aur|or|in|\+|,)\s*bank|\bbank\s*(and|&|n|aur|or|\+|,)\s*cash|\bliquid|\bmoney\b|\bpaisa\b|\bpaise\b|\bfunds?\b", t)
    if both or (cashw and bankw):
        return "both"
    if bankw:
        return "bank"
    if cashw or re.search(r"\bcash\b", t):
        return "cash"
    return "both"


def ans_cash_bank(q, ctx, pos, when):
    """Standing rule: every cash / bank question lists cash in hand AND every bank
    account separately, CC/OD (and overdrawn banks) separately, with the total.
    Grouped by company when 2+ companies are selected. Exact zeros are left out."""
    scope = cash_scope(q)
    if scope == "cash" and not re.search(r"\bin[- ]?hand\b|\bhand cash\b|\bpetty\b|\bnakad\b|\bnaqad\b|\bhaath\b|\bgalla\b", " " + norm(q) + " "):
        scope = "both"                                   # 'cash today', 'cash position': whole cash & bank
    cm = co_map(ctx)
    big = lambda i: abs(i["bal"]) >= 0.5
    allc = [i for i in pos["cash_bank"]["items"] + pos["od"]["items"] if big(i)]

    def sec(i):
        if i.get("kind") == "cash":
            return "cash"
        if i["bal"] < 0:               # CC / OD drawn or an overdrawn bank (a CC in credit is money in the bank)
            return "od"
        return "bank"
    tot = lambda xs: round(sum(i["bal"] for i in xs), 2)
    parts = lambda xs: {k: tot([i for i in xs if sec(i) == k]) for k in ("cash", "bank", "od")}
    P = parts(allc)
    n = {k: sum(1 for i in allc if sec(i) == k) for k in ("cash", "bank", "od")}
    total = round(P["cash"] + P["bank"], 2)              # cash in hand + banks in credit with us
    net = round(total + P["od"], 2)                      # after CC/OD used and overdrawn banks
    pl = lambda k, w: f"{n[k]} {w}{'s' * (n[k] != 1)}"
    lead = {"cash": f"Cash in hand {when}: *{_fmt(P['cash'])}*", "bank": f"Bank balances {when}: *{_fmt(P['bank'])}* ({pl('bank', 'account')})",
            "both": f"Cash & bank {when}: *{_fmt(total)}*"}[scope]
    bits = []
    if scope != "cash":
        bits.append(f"cash in hand {_fmt(P['cash'])}")
    if scope != "bank":
        bits.append(f"{pl('bank', 'bank account')} {_fmt(P['bank'])}")
    if scope != "both":
        bits.append(f"total cash & bank *{_fmt(total)}*")
    if n["od"]:
        bits.append(f"CC / OD used {_fmt(-P['od'])} (separate, not deducted)")
    hl = lead + " – " + " · ".join(bits)
    SEC = (("cash", "Cash in hand"), ("bank", "Bank accounts"), ("od", "CC / OD used (incl. overdrawn banks)"))

    def item_rows(xs, co=""):
        rows = []
        for k, name in SEC:
            ys = sorted([i for i in xs if sec(i) == k], key=lambda i: -i["bal"])
            for r in _rows(ys, "bal", len(ys), sub=lambda i, name=name, k=k: name + (" · negative" if k == "cash" and i["bal"] < 0 else "")):
                r["section"] = k
                if co:
                    r["co"] = co
                r["grouped"] = True
                rows.append(r)
        return rows
    rows = []
    if cm:
        by = {}
        for i in allc:
            by.setdefault(i["company_id"], []).append(i)
        for cid in sorted(by, key=lambda c: -(parts(by[c])["cash"] + parts(by[c])["bank"])):
            xs = by[cid]; c = parts(xs); cb = round(c["cash"] + c["bank"], 2)
            sub = f"Cash {_fmt(c['cash'])} · Bank {_fmt(c['bank'])}" + (f" · CC/OD used {_fmt(-c['od'])} (separate)" if any(sec(i) == "od" for i in xs) else "")
            rows.append({"heading": True, "label": cm[cid], "value": cb, "fmt": _fmt(cb), "sub": sub, "co": cm[cid]})
            rows += item_rows(xs, cm[cid])
    else:
        for k, name in SEC[:2]:
            ys = [i for i in allc if sec(i) == k]
            rows.append({"heading": True, "label": name, "value": P[k], "fmt": _fmt(P[k]),
                         "sub": f"{len(ys)} account{'s' * (len(ys) != 1)}" if ys else "none", "section": k})
            rows += item_rows(ys)
    rows.append({"heading": True, "total": True, "label": "Total cash & bank",
                 "value": total, "fmt": _fmt(total), "sub": f"Cash {_fmt(P['cash'])} + Bank {_fmt(P['bank'])}" + (" · CC / OD shown separately below" if n["od"] else "")})
    if not cm and n["od"]:
        ys = [i for i in allc if sec(i) == "od"]
        rows.append({"heading": True, "label": SEC[2][1], "value": -P["od"], "fmt": _fmt(-P["od"]),
                     "sub": f"drawn on {len(ys)} account{'s' * (len(ys) != 1)} – borrowing, not deducted from cash", "section": "od"})
        rows += item_rows(ys)
    lt = (pos.get("loans_taken") or {}).get("total") or 0
    if n["od"] or abs(lt) >= 0.5:
        if abs(lt) >= 0.5:
            rows.append({"heading": True, "label": "Loans taken (shown separately)", "value": lt, "fmt": _fmt(lt), "sub": "term, vehicle and other loans – not part of cash", "section": "loans"})
        if n["od"]:
            rows.append({"label": "For reference: cash & bank net of CC / OD used", "value": net, "fmt": _fmt(net), "sub": "secondary figure only", "section": "ref"})
    fdp = pos.get("fixed_deposits") or {"total": 0, "items": [], "count": 0, "lien_total": 0, "credit_items": [], "credit_total": 0}
    fd_t, lien_t = fdp["total"], fdp["lien_total"]
    has_fd = scope != "cash" and fd_t >= 0.5
    combo = round(total + fd_t, 2)
    if has_fd:
        fd_sub = (f"{fdp['count']} FD{'s' * (fdp['count'] != 1)} under Deposits / Investments – beside cash & bank, not inside it"
                  + (f" · of which lien-marked (margin money) {_fmt(lien_t)}" if lien_t >= 0.5 else ""))
        at = len(rows)
        for i, r_ in enumerate(rows):                      # right after "Total cash & bank"
            if r_.get("total") and r_.get("label") == "Total cash & bank":
                at = i + 1
        fd_rows = [{"heading": True, "label": "Fixed deposits (FDs / FDRs)", "value": fd_t, "fmt": _fmt(fd_t), "sub": fd_sub, "section": "fd"}]
        for x in fdp["items"]:
            fr = {"label": x["name"], "value": round(x["bal"], 2), "fmt": _fmt(x["bal"]), "id": x.get("id"), "section": "fd", "grouped": True,
                  "sub": "Lien-marked (margin money) – locked" if x.get("lien") else "Fixed deposit", "lien": bool(x.get("lien"))}
            if cm:
                fr["co"] = cm.get(x.get("company_id"), "")
            fd_rows.append(fr)
        fd_rows.append({"heading": True, "total": True, "label": "Cash, bank & FDs", "value": combo, "fmt": _fmt(combo), "section": "cbfd",
                        "sub": f"Cash & bank {_fmt(total)} + FDs {_fmt(fd_t)}" + (f" · of which lien-marked {_fmt(lien_t)}" if lien_t >= 0.5 else "")})
        rows[at:at] = fd_rows
        hl += f" · fixed deposits {_fmt(fd_t)} (separate) · cash, bank & FDs *{_fmt(combo)}*" + (f" (of which lien-marked {_fmt(lien_t)})" if lien_t >= 0.5 else "")
    neg = [i for i in allc if i["bal"] < 0 and i.get("kind") == "cash"]       # overdrawn banks already sit in the CC/OD section
    note = ("Overdrawn / negative: " + ", ".join(f"{i['name']}{' (' + cm[i['company_id']] + ')' if cm else ''} {_fmt(i['bal'])}" for i in neg) + ". ") if neg else ""
    note += (f"All {len(allc)} cash, bank and CC/OD accounts listed (zero balances left out). Cash & bank = cash in hand + bank accounts in credit;"
             " CC / OD drawn and loans are borrowings, shown separately and never deducted.")
    if has_fd:
        note += " Fixed deposits are shown beside cash & bank, not inside it."
    if scope != "cash" and fdp.get("credit_items"):
        note += (f" {len(fdp['credit_items'])} FD ledger{'s are' if len(fdp['credit_items']) != 1 else ' is'} in credit "
                 f"({_fmt(fdp['credit_total'])}) – not counted; worth checking in Tally.")
    title = {"both": "Cash & bank balance", "bank": "Bank balances", "cash": "Cash in hand"}[scope]
    tiles = [{"label": "Cash in hand", "value": P["cash"], "fmt": _fmt(P["cash"]), "sub": pl("cash", "ledger")},
             {"label": "Bank", "value": P["bank"], "fmt": _fmt(P["bank"]), "sub": pl("bank", "account")}]
    tiles.append({"label": "Total cash & bank", "value": total, "fmt": _fmt(total), "sub": "cash + bank", "total": True})
    if n["od"]:
        tiles.append({"label": "CC / OD used", "value": -P["od"], "fmt": _fmt(-P["od"]), "sub": pl("od", "account") + " · separate"})
    if has_fd:
        tiles.append({"label": "Fixed deposits", "value": fd_t, "fmt": _fmt(fd_t),
                      "sub": f"{fdp['count']} FD{'s' * (fdp['count'] != 1)}" + (f" · lien-marked {_fmt(lien_t)}" if lien_t >= 0.5 else "") + " · separate"})
        tiles.append({"label": "Cash, bank & FDs", "value": combo, "fmt": _fmt(combo), "sub": "cash & bank + FDs", "combo": True})
    short_hl = lead
    val = {"cash": P["cash"], "bank": P["bank"], "both": total}[scope]
    return res("cash_bank", title, val, hl, rows, note=note,
               extra={"rows_title": "By company" if cm else "Cash, bank and CC/OD accounts", "summary_tiles": tiles, "short_headline": short_hl,
                      "totals": {"cash": P["cash"], "bank": P["bank"], "od": P["od"], "od_used": -P["od"], "total": total, "net": net,
                                 "fds": fd_t if scope != "cash" else 0, "fd_lien": lien_t if scope != "cash" else 0,
                                 "cash_bank_fd": combo if scope != "cash" else total}},
               follow=["Cash flow this month", "Collections this week", "Payments to suppliers last month"])


def ans_fds(q, ctx, pos, when):
    """Fixed deposits (FD / FDR ledgers under Deposits (Asset) or Investments, debit balances), shown beside cash & bank
    with the combined 'Cash, bank & FDs' total; lien-marked (margin money) FDs called out. Never netted with CC / OD or loans."""
    f = pos["fixed_deposits"]
    cb = pos["cash_bank"]["total"]
    combo = pos["cash_bank_fd"]["total"]
    lien = f["lien_total"]
    n = _n(q, 10)
    cnt = f"{f['count']} FD{'s' * (f['count'] != 1)}"
    if f["count"]:
        hl = (f"Fixed deposits {when}: *{_fmt(f['total'])}* ({cnt})"
              + (f", of which lien-marked (margin money) {_fmt(lien)}" if lien >= 0.5 else "")
              + f" · cash & bank {_fmt(cb)} · cash, bank & FDs *{_fmt(combo)}*")
    else:
        hl = (f"No fixed deposits with a balance {when} under Deposits (Asset) or Investments · cash & bank {_fmt(cb)}")
    sub = lambda x: ("Lien-marked (margin money) – locked" if x.get("lien") else "Fixed deposit") + (f" · {x['group']}" if x.get("group") else "")
    rows = grouped_rows(f["items"], ctx, "bal", n, sub=sub, count_word="FDs") if f["items"] else []
    lien_ids = {x.get("id") for x in f["items"] if x.get("lien")}
    for r_ in rows:
        if not r_.get("heading"):
            r_["section"] = "fd"
            r_["lien"] = r_.get("id") in lien_ids
    rows.append({"heading": True, "total": True, "label": "Cash, bank & FDs", "value": combo, "fmt": _fmt(combo), "section": "cbfd",
                 "sub": f"Cash & bank {_fmt(cb)} + FDs {_fmt(f['total'])}" + (f" · of which lien-marked {_fmt(lien)}" if lien >= 0.5 else "")})
    note = ("FDs are shown beside cash & bank, never inside it; CC / OD and loans are never netted. "
            "FDs = ledgers under Deposits (Asset) or Investments whose name says FD / FDR / fixed or term deposit, debit balances only; "
            "security, rent, EMD and tender deposits are not FDs.")
    if f["credit_items"]:
        note += (f" {len(f['credit_items'])} FD ledger{'s are' if len(f['credit_items']) != 1 else ' is'} in credit "
                 f"({_fmt(f['credit_total'])}) – not counted; worth checking in Tally.")
    tiles = [{"label": "Fixed deposits", "value": f["total"], "fmt": _fmt(f["total"]), "sub": cnt},
             {"label": "Cash & bank", "value": cb, "fmt": _fmt(cb), "sub": "cash in hand + banks"},
             {"label": "Cash, bank & FDs", "value": combo, "fmt": _fmt(combo), "sub": f"lien-marked {_fmt(lien)}" if lien >= 0.5 else "cash & bank + FDs", "combo": True}]
    return res("fds", "Fixed deposits", f["total"], hl, rows, note=note,
               extra={"rows_title": "Fixed deposits", "summary_tiles": tiles, "short_headline": f"Fixed deposits {when}: *{_fmt(f['total'])}*",
                      "totals": {"fds": f["total"], "fd_lien": lien, "cash_bank": cb, "cash_bank_fd": combo, "fd_count": f["count"]}},
               follow=["Cash today", "Interest received this year", "Loans taken"])


def ans_flow(metric, q, ctx):
    p, has = get_period(q, ctx)
    an = ctx.an
    name = A.METRICS[metric][2] if metric in A.METRICS else metric
    cats = A.METRICS[metric][0] if metric in A.METRICS else None
    sign = A.METRICS[metric][1] if metric in A.METRICS else 1
    # expense head ("salary", "travel") ?
    heads, groups = ([], [])
    if metric in ("expenses", "indirect_expenses", "direct_expenses", "purchases"):
        heads, groups = match_heads(q, ctx, cats)
    if heads:
        hs = set(heads)
        rows = an.top_ledgers(ctx.cids, cats, sign, p.d1, p.d2, n=0, like=lambda l: l["id"] in hs if "id" in l else False)
        L = an.ledgers(ctx.cids)
        rows = [r for r in an.top_ledgers(ctx.cids, cats, sign, p.d1, p.d2, n=0) if r["id"] in hs]
        total = round(sum(r["amount"] for r in rows), 2)
        loose = sorted({L[h]["name"] for h in heads if L[h]["parent"] not in groups})
        label = ", ".join(groups + loose[:3]) + (f" +{len(loose) - 3} more" if len(loose) > 3 else "")
        pp = prev_period(p)
        prev = round(sum(r["amount"] for r in an.top_ledgers(ctx.cids, cats, sign, pp.d1, pp.d2, n=0) if r["id"] in hs), 2)
        a0 = A.month_start(p.d1) if (p.d2 - p.d1).days >= 62 else A.add_months(A.month_start(p.d2), -5)
        ms = an.monthly(ctx.cids, max(a0, A.month_start(ctx.first or a0)), A.month_end(p.d2))
        # monthly series for just these ledgers; a month the answer only partly covers uses the same days
        whole = p.d1 == A.month_start(p.d1)
        ser = []
        for m in ms:
            y, mo = m["ym"] // 100, m["ym"] % 100
            a, b = dt.date(y, mo, 1), A.month_end(dt.date(y, mo, 1))
            if whole and m["ym"] == A.ym_of(p.d2):
                b = min(b, p.d2)
            ser.append(round(sum(r["amount"] for r in an.top_ledgers(ctx.cids, cats, sign, a, b, n=0) if r["id"] in hs), 2))
        chart = {"type": "bar", "labels": [m["label"] for m in ms], "series": [{"name": label, "data": ser}],
                 "highlight": [m["label"] for m in ms if A.ym_of(p.d1) <= m["ym"] <= A.ym_of(p.d2)] if whole else []}
        return res("expense_head", f"{label} - {p.label}", total,
                   f"{label} in {p.label}: *{_fmt(total)}* ({chg_txt(total, prev, pp.label, _nob(ctx, pp))})",
                   _rows(rows, n=10), chart, p, note=f"Matched {len(hs)} ledger(s) under {name.lower()}.")
    total = an.metric_total(ctx.cids, metric, p.d1, p.d2)
    pp = prev_period(p)
    prev = an.metric_total(ctx.cids, metric, pp.d1, pp.d2)
    n = _n(q, 8)
    if metric == "sales":
        rows = party_billing(ctx, p, "sales", n)
        sub = "Top customers by billing"
    elif metric == "purchases":
        rows = party_billing(ctx, p, "purchase", n)
        sub = "Top suppliers by billing"
    else:
        rows = _rows(an.top_ledgers(ctx.cids, cats, sign, p.d1, p.d2, n=n), n=n)
        sub = "Top heads"
    extra = {}
    if metric in ("expenses", "indirect_expenses", "direct_expenses"):
        extra["groups"] = [{"label": g["group"], "value": g["amount"], "fmt": _fmt(g["amount"])}
                           for g in an.group_totals(ctx.cids, cats, sign, p.d1, p.d2)[:8]]
    note = "Sales = net of returns/credit notes, excluding GST." if metric == "sales" else ""
    if total == 0 and p.d2 >= ctx.today - dt.timedelta(days=40):
        note += f" No {name.lower()} entered for this period yet - the latest entry in Tally is dated {nice_date(ctx.last_real)}."
    return res(metric, f"{name} - {p.label}", total, f"{name} {p.label}: *{_fmt(total)}* ({chg_txt(total, prev, pp.label, _nob(ctx, pp))})",
               rows, monthly_chart(ctx, metric, p, name), p, extra=dict(extra, rows_title=sub), note=note.strip(),
               follow=[f"{name} last month", f"Top {name.lower()} this FY", f"Compare {name.lower()} this month vs last month"])


def party_billing(ctx, p, cat, n):
    """Customer-wise sales (or supplier-wise purchases): the party side of
    vouchers that contain a Sales (Purchase) ledger line."""
    an = ctx.an
    pc = "debtors" if cat == "sales" else "creditors"
    sign = 1 if cat == "sales" else -1
    rows = list(an.party_sum(ctx.cids, "S" if cat == "sales" else "P", p.d1, p.d2).items())   # summary table, kept at sync time
    L = an.ledgers(ctx.cids)
    out = [{"name": L[r[0]]["name"], "amount": sign * r[1], "id": r[0], "group": L[r[0]]["parent"]}
           for r in rows if r[0] in L and sign * r[1] > 0.5 and L[r[0]]["category"] in (pc, "cash", "bank")]
    out.sort(key=lambda x: -x["amount"])
    return _rows(out, n=n, sub=lambda x: "incl. GST, billed")


def ans_cash_moves(kind, q, ctx, party=None):
    """collections / payments, optionally for one party."""
    p, has = get_period(q, ctx, "month" if kind == "collections" else "month")
    an = ctx.an
    pp = prev_period(p)
    if party:
        lid = party["id"]
        cf = an._sum_by(ctx.cids, p.d1, p.d2, table="cash").get(lid, [0, 0, 0])
        cfp = an._sum_by(ctx.cids, pp.d1, pp.d2, table="cash").get(lid, [0, 0, 0])
        v, vp = (cf[0], cfp[0]) if kind == "collections" else (cf[1], cfp[1])
        st = an.ledger_statement(lid, p.d1, p.d2, limit=50)
        rows = [{"label": f"{r['date']}  {r['type']} {r['no']}", "value": abs(r["amt"]), "fmt": _fmt(abs(r["amt"])),
                 "sub": (r["other"] or "")[:60]} for r in st["rows"]
                if r["other"] and ((kind == "collections" and r["amt"] < 0) or (kind == "payments" and r["amt"] > 0))
                and any(c in (r["other"] or "") for c in [l["name"] for l in an.ledgers(ctx.cids).values() if l["is_cash"]])]
        verb = "Received from" if kind == "collections" else "Paid to"
        return res("party_" + kind, f"{verb} {party['name']} - {p.label}", round(v, 2),
                   f"{verb} *{party['name']}* in {p.label}: *{_fmt(v)}* ({chg_txt(v, vp, pp.label, _nob(ctx, pp))})",
                   rows[:15], period=p, note=f"{cf[2]} cash/bank entries. Balance now: {_fmt(an.balances(ctx.cids, ctx.today).get(lid, 0))} "
                                              f"({'they owe us' if an.balances(ctx.cids, ctx.today).get(lid, 0) > 0 else 'we owe / advance'}).")
    if kind == "collections":
        gi, go = an.collections(ctx.cids, p.d1, p.d2)
        pgi, _ = an.collections(ctx.cids, pp.d1, pp.d2)
        rows = _rows(an.cash_by_party(ctx.cids, p.d1, p.d2, ("debtors",), "in", _n(q, 8)), n=_n(q, 8))
        note = f"Refunds paid back to customers in the same period: {_fmt(go)}." if go else ""
        if gi == 0 and p.d2 >= ctx.last_real:
            note += f" Nothing received yet - the latest entry in Tally is dated {nice_date(ctx.last_real)}."
        return res("collections", f"Collections from customers - {p.label}", gi,
                   f"Collected from customers {p.label}: *{_fmt(gi)}* ({chg_txt(gi, pgi, pp.label, _nob(ctx, pp))})", rows,
                   monthly_chart(ctx, "collections", p, "Collections"), p, note=note.strip(),
                   follow=["Who owes us", "Collections last month", "Overdue receivables"])
    go, gi = an.supplier_payments(ctx.cids, p.d1, p.d2)
    cf = an.cash_flow(ctx.cids, p.d1, p.d2)
    allout = cf["total_out"]
    pcf = an.cash_flow(ctx.cids, pp.d1, pp.d2)
    rows = _rows(an.cash_by_party(ctx.cids, p.d1, p.d2, None, "out", _n(q, 8)), n=_n(q, 8),
                 sub=lambda x: A.CAT_LABEL.get(an.ledgers(ctx.cids)[x["id"]]["category"], ""))
    return res("payments", f"Payments made - {p.label}", allout,
               f"Total paid out {p.label}: *{_fmt(allout)}* ({chg_txt(allout, pcf['total_out'], pp.label, _nob(ctx, pp))}); to suppliers {_fmt(go)}",
               rows, monthly_chart(ctx, "cash_out", p, "Payments"), p,
               follow=["Payments to suppliers last month", "Cash flow this month", "Whom do we owe"])


def ans_profit(q, ctx):
    p, has = get_period(q, ctx)
    pl = ctx.an.pl(ctx.cids, p.d1, p.d2)
    best = _mg(ctx).pl_best(ctx.cids, p.d1, p.d2)        # closing stock: same store and rule as the Management screens
    rows = [{"label": k, "value": v, "fmt": _fmt(v)} for k, v in [
        ("Sales", pl["sales"]), ("+ Direct income", pl["direct_income"]), ("- Purchases", -pl["purchases"]),
        ("- Direct expenses", -pl["direct_expenses"]), ("= Gross profit (before stock change)", pl["gross_profit_before_stock"]),
        ("+ Other income", pl["other_income"]), ("- Indirect expenses", -pl["indirect_expenses"]),
        ("= Net profit (before stock change)", pl["net_profit_before_stock"])]]
    if best["adjusted"]:
        m = best["pl"]
        st = m["stock"]
        rows[4:4] = [{"label": "+ Closing stock", "value": st["closing"], "fmt": _fmt(st["closing"])},
                     {"label": "- Opening stock", "value": -st["opening"], "fmt": _fmt(-st["opening"])}]
        rows[6] = {"label": "= Gross profit", "value": m["gross_profit"], "fmt": _fmt(m["gross_profit"])}
        rows[-1] = {"label": "= Net profit", "value": m["net_profit"], "fmt": _fmt(m["net_profit"])}
        v = m["net_profit"]
        ms, chart = _mg_series(ctx, p, "net_profit")
        return res("profit", f"Profit & loss - {p.label}", v,
                   f"Net {'profit' if v >= 0 else 'loss'} {p.label}: *{_fmt(abs(v))}* (after closing stock)", rows, chart, p,
                   note="Includes the change in closing stock (entered under Stock values, fetched from the books, or the stock ledger). "
                        "Depreciation or provisions booked only at year-end are not in the vouchers yet.")
    v = pl["net_profit_before_stock"]
    note = "Indicative: Tally adds the change in closing stock (and depreciation/provisions entered at year-end), which is not in the vouchers."
    head = f"Net {'profit' if v >= 0 else 'loss'} {p.label}: *{_fmt(abs(v))}* (before closing-stock adjustment)"
    want_after = bool(re.search(r"\bafter\b.{0,20}\bstock\b|\bwith\b.{0,12}\bstock\b|\bstock[- ]adjusted\b|\bincl\w*\b.{0,12}\bstock\b", q, re.I))
    if want_after and not best["upto"]:
        # asked for after-stock but the stock is not known at both ends: say exactly which date is missing,
        # and offer the latest full FY that has stock at both ends (computed, not estimated)
        mg = _mg(ctx)
        o_d = p.d1 - dt.timedelta(days=1)
        c_d = p.d2 if p.d2 == A.month_end(p.d2) else A.month_end(A.add_months(A.month_start(p.d2), -1))
        miss = [d for d in (o_d, c_d) if any(d not in mg.stock_points(c) for c in ctx.cids)]
        head = (f"Net {'profit' if v >= 0 else 'loss'} {p.label}: *{_fmt(abs(v))}* – "
                f"No closing stock entered in MIS for {' and '.join(nice_date(d) for d in miss) or nice_date(c_d)}, so this is before stock. "
                "Enter it on the dashboard (Management › Stock values) to get after-stock.")
        alt = None
        fy0 = A.fy_start(min(p.d2, ctx.last_real or p.d2))
        for k in range(0, 6):
            f = dt.date(fy0.year - k, 4, 1)
            e = dt.date(f.year + 1, 3, 31)
            if e > ctx.today:
                continue
            if all((f - dt.timedelta(days=1)) in mg.stock_points(c) and e in mg.stock_points(c) for c in ctx.cids):
                alt = (f, e)
                break
        if alt:
            ma = mg.pl(ctx.cids, alt[0], alt[1])
            if ma["gp_adjusted"]:
                lab = fy_label(alt[0])
                rows.append({"label": f"Net profit after stock, {lab}", "value": ma["net_profit"], "fmt": _fmt(ma["net_profit"])})
                head += f" After stock is available for {lab}: *{_fmt(ma['net_profit'])}*."
                r = res("profit", f"Profit & loss - {p.label}", v, head, rows,
                        monthly_chart(ctx, "profit_before_stock", p, "Profit before stock"), p,
                        note=f"Stock is known at both ends of {lab} only.")
                r["followups"] = [f"Net profit after stock {lab}"] + [x for x in (r.get("followups") or []) if "stock" not in x.lower()][:2]
                r["stock_missing"] = [d.isoformat() for d in miss]
                return r
    if best["upto"]:
        u, e = best["upto"], best["upto_to"]
        head += f"; after closing stock to {nice_date(e)}: *{_fmt(u['net_profit'])}*"
        rows.append({"label": f"Net profit after closing stock, {p.d1:%d %b %Y} – {e:%d %b %Y}", "value": u["net_profit"], "fmt": _fmt(u["net_profit"])})
        note = (f"Closing stock is kept at month-ends and is known up to {nice_date(e)}, so the after-stock profit is shown to that date. "
                "The period total is before stock.")
    elif len(ctx.cids) > 1:
        sc = best["pl"]["stock"]["companies"]
        have = [x["company"] for x in sc if x["known_dates"]]
        if have:
            note += (f" Closing stock is entered for {', '.join(have)} only; a total for several companies includes stock only when "
                     "every company has it at both ends (enter 0 for a company that holds no stock).")
    return res("profit", f"Profit & loss - {p.label}", v, head, rows,
               monthly_chart(ctx, "profit_before_stock", p, "Profit before stock"), p, note=note)


def ans_cashflow(q, ctx):
    """Cash & bank bridge. Cash & bank (cash in hand + banks in credit) and CC / OD used are always separate:
    the change in CC / OD drawn is its own line, so opening + flows + CC/OD drawn = closing cash & bank."""
    p, has = get_period(q, ctx, "month")
    cf = ctx.an.cash_flow(ctx.cids, p.d1, p.d2)
    po = ctx.an.positions(ctx.cids, p.d1 - dt.timedelta(days=1))
    pc = ctx.an.positions(ctx.cids, p.d2)
    c0, c1 = po["cash_bank"]["total"], pc["cash_bank"]["total"]
    o0, o1 = po["od"]["total"], pc["od"]["total"]
    d0 = (p.d1 - dt.timedelta(days=1))
    rows = [{"label": "Opening cash & bank", "short": "Opening cash & bank", "value": c0, "fmt": _fmt(c0), "sub": f"on {nice_date(d0)}", "section": "open"}]
    for s, v in cf["sections"].items():
        for l in v["lines"]:
            rows.append({"label": l["line"], "short": SHORT_LINE.get(l["line"], l["line"]), "value": l["net"], "fmt": _fmt(l["net"]), "sub": s})
    dod = round(o1 - o0, 2)
    if abs(dod) >= 0.5:
        rows.append({"label": "CC / OD drawn (net)" if dod > 0 else "CC / OD repaid (net)", "short": "CC/OD drawn" if dod > 0 else "CC/OD repaid",
                     "value": dod, "fmt": _fmt(dod), "sub": "Financing"})
    rows.append({"label": "Closing cash & bank", "short": "Closing cash & bank", "value": c1, "fmt": _fmt(c1), "sub": f"on {nice_date(p.d2)}", "section": "close"})
    wf = [r for r in rows]
    if o0 >= 0.5 or o1 >= 0.5:
        rows.append({"label": "CC / OD used (not deducted)", "value": o1, "fmt": _fmt(o1),
                     "sub": f"{_fmt(o0)} on {nice_date(d0)} → {_fmt(o1)} on {nice_date(p.d2)}", "section": "ref"})
    gap = round(c0 + sum(r["value"] for r in wf[1:-1]) - c1, 2)
    chg = round(c1 - c0, 2)
    drawn = (f"; CC / OD {'drawn' if dod > 0 else 'repaid'} {_fmt(abs(dod))}" if abs(dod) >= 0.5 else "")
    return res("cashflow", f"Cash flow - {p.label}", chg,
               f"Cash & bank {p.label}: *{'+' if chg > 0 else ''}{_fmt(chg)}* – from {_fmt(c0)} to {_fmt(c1)}; "
               f"money in {_fmt(cf['total_in'])}, out {_fmt(cf['total_out'])} (net {_fmt(cf['net_change'])}){drawn}"
               + (f"; CC / OD used {_fmt(o1)} (separate)" if o1 >= 0.5 else ""), rows,
               {"type": "waterfall", "labels": [r.get("short") or r["label"] for r in wf], "series": [{"name": "Cash", "data": [r["value"] for r in wf]}]},
               p, note=("Reconciles to the bank/cash ledgers. CC / OD is never deducted from cash & bank." if abs(gap) < 1 and abs(cf["difference"]) < 1
                        else f"Unreconciled difference {_fmt(gap if abs(gap) >= 1 else cf['difference'])}"))


SHORT_LINE = {"Collections from customers": "Collections", "Cash sales & other receipts": "Other receipts",
              "Payments to suppliers": "Suppliers", "Direct purchases & expenses": "Direct costs",
              "Operating expenses (salary, rent, etc.)": "Expenses", "Taxes paid (GST / TDS etc.)": "Taxes",
              "Advances & deposits (net)": "Advances", "Other operating items (net)": "Other",
              "Fixed assets bought / sold": "Fixed assets", "Investments made / redeemed": "Investments",
              "Loans taken / repaid (net)": "Loans", "Capital introduced / drawings": "Capital"}


def ans_overdue(q, ctx, kind="debtors"):
    days = 90
    m = re.search(r"\b(\d{2,3})\s*(days|din)\b", norm(q))
    if m:
        days = int(m.group(1))
    ag = ctx.an.aging(ctx.cids, ctx.today, kind)
    tot = 0
    rows = []
    for x in ag["parties"]:
        b = x["buckets"]
        v = (b["91-180"] + b["180+"]) if days >= 90 else (b["61-90"] + b["91-180"] + b["180+"]) if days >= 60 else \
            (b["31-60"] + b["61-90"] + b["91-180"] + b["180+"])
        if v > 0.5:
            tot += v
            rows.append({"label": x["name"], "value": round(v, 2), "fmt": _fmt(v), "sub": f"total due {_fmt(x['bal'])}"})
    rows.sort(key=lambda r: -r["value"])
    lbl = "Receivables" if kind == "debtors" else "Payables"
    b = ag["buckets"]
    return res("overdue", f"{lbl} older than {days if days in (30, 60) else 90} days", round(tot, 2),
               f"{lbl} pending over {days if days in (30, 60) else 90} days: *{_fmt(tot)}* ({len(rows)} parties)", rows[:_n(q, 10)],
               {"type": "bar", "labels": list(b), "series": [{"name": "Outstanding", "data": list(b.values())}]},
               note="Ageing is FIFO (latest bills assumed unpaid). Bill-wise ageing in Tally may differ where receipts are matched against specific bills.", extra={"asof": ctx.today.isoformat()})


def ans_party(q, ctx, party):
    an = ctx.an
    lid = party["id"]
    p, has = get_period(q, ctx)
    d = min(p.d2, ctx.today)
    bal = an.balances(ctx.cids, d).get(lid, 0)
    st = an.ledger_statement(lid, p.d1, p.d2, limit=12, offset=0)
    L = an.ledgers(ctx.cids)[lid]
    cat = L["category"]
    if cat == "debtors":
        word = "owes us" if bal > 0 else "has paid us in advance"
    elif cat == "creditors":
        word = "we owe them" if bal < 0 else "holds our advance"
    else:
        word = "debit balance" if bal > 0 else "credit balance"
    ms = an.ledger_monthly(lid, A.add_months(A.month_start(ctx.today), -11), ctx.today)
    chart = {"type": "bar", "labels": [dt.date(m["ym"] // 100, m["ym"] % 100, 1).strftime("%b %y") for m in ms],
             "series": [{"name": "Debits", "data": [m["dr"] for m in ms]}, {"name": "Credits", "data": [m["cr"] for m in ms]}]}
    rows = [{"label": f"{r['date']}  {r['type']} {r['no']}", "value": r["amt"],
             "fmt": _fmt(abs(r["amt"])) + (" debit" if r["amt"] > 0 else " credit"), "sub": (r["other"] or "")[:60]}
            for r in st["rows"][-12:]]
    return res("party", party["name"], round(abs(bal), 2),
               f"*{party['name']}*: {_fmt(abs(bal))} - {word} (as on {nice_date(d)}). "
               f"In {p.label}: debits {_fmt(st['debit'])}, credits {_fmt(st['credit'])}", rows, chart, p,
               extra={"ledger_id": lid, "group": L["parent"], "asof": d.isoformat()})


def ans_compare(metric, q, ctx):
    ps = months_in_text(q, ctx)
    nq = norm(q)
    vs_ly = re.search(r"\b(vs|versus|compared? (to|with)|against|than)\s+(the\s+)?(last|previous|pichle|pichhle)\s+(year|fy|saal)\b", nq)
    if len(ps) < 2 and vs_ly and not re.search(r"\b(fy|20\d\d|month|quarter|mahine)\b", nq[:vs_ly.start()]):
        # "sales vs last year" = this FY so far vs the same days last year
        t = ctx.today
        f0 = A.fy_start(t)
        try:
            ly_t = t.replace(year=t.year - 1)
        except ValueError:
            ly_t = t.replace(year=t.year - 1, day=28)
        ps = [Period(f0, t, f"{fy_label(f0)} till {t:%d %b %Y}"), Period(f0.replace(year=f0.year - 1), ly_t, f"{fy_label(f0.replace(year=f0.year - 1))} till {ly_t:%d %b %Y}")]
    if len(ps) < 2:
        p, _ = get_period(q, ctx, "month")
        ps = [p, prev_period(p)]
    a, b = ps[0], ps[1]
    if metric == "collections":
        va, vb = ctx.an.collections(ctx.cids, a.d1, a.d2)[0], ctx.an.collections(ctx.cids, b.d1, b.d2)[0]
    elif metric == "payments":
        va, vb = ctx.an.cash_flow(ctx.cids, a.d1, a.d2)["total_out"], ctx.an.cash_flow(ctx.cids, b.d1, b.d2)["total_out"]
    elif metric == "profit":
        mg = _mg(ctx)
        ma, mb = mg.pl(ctx.cids, a.d1, a.d2), mg.pl(ctx.cids, b.d1, b.d2)
        if ma["gp_adjusted"] and mb["gp_adjusted"]:          # both after closing stock: compare like with like
            va, vb, pname = ma["net_profit"], mb["net_profit"], "Net profit (after closing stock)"
        else:
            va, vb, pname = ma["net_profit_before_stock"], mb["net_profit_before_stock"], "Net profit (before stock)"
    else:
        va, vb = ctx.an.metric_total(ctx.cids, metric, a.d1, a.d2), ctx.an.metric_total(ctx.cids, metric, b.d1, b.d2)
    name = pname if metric == "profit" else A.METRICS.get(metric, (0, 0, metric.title()))[2]
    p = pct(va, vb)
    diff = va - vb
    hl = (f"{name}: {a.label} *{_fmt(va)}* vs {b.label} *{_fmt(vb)}* - "
          + ("no change" if abs(diff) < 0.5 else f"{'up' if diff >= 0 else 'down'} {_fmt(abs(diff))}" + (f" ({abs(p)}%)" if p is not None else "")))
    return res("compare", f"{name}: {a.label} vs {b.label}", round(diff, 2), hl,
               [{"label": a.label, "value": va, "fmt": _fmt(va)}, {"label": b.label, "value": vb, "fmt": _fmt(vb)},
                {"label": "Difference", "value": diff, "fmt": _fmt(diff)}],
               {"type": "bar", "labels": [b.label, a.label], "series": [{"name": name, "data": [vb, va]}]})


def ans_summary(q, ctx):
    t0 = ctx.today
    pos = ctx.an.positions(ctx.cids, t0)
    t = t0
    if ctx.last_real and ctx.last_real < A.fy_start(t0):
        t = ctx.last_real               # books end before this FY: show the flows of the last FY that has data
    fyw = f"{fy_label(t)} (till {nice_date(t)})" if t == t0 else f"{fy_label(t)} (books till {nice_date(t)})"
    m0 = t.replace(day=1)
    lm = A.add_months(m0, -1)
    fy = A.fy_start(t)
    s_m = ctx.an.metric_total(ctx.cids, "sales", m0, t)
    s_lm = ctx.an.metric_total(ctx.cids, "sales", lm, A.month_end(lm))
    s_fy = ctx.an.metric_total(ctx.cids, "sales", fy, t)
    c_lm = ctx.an.collections(ctx.cids, lm, A.month_end(lm))[0]
    pl = ctx.an.pl(ctx.cids, fy, t)
    rows = [{"label": l, "value": v, "fmt": _fmt(v)} for l, v in [
        ("Cash & bank", pos["cash_bank"]["total"]), ("Receivables (who owes us)", pos["receivables"]["total"]),
        ("Payables (whom we owe)", pos["payables"]["total"]), ("Advances from customers", pos["customer_advances"]["total"]),
        ("Advances to suppliers", pos["supplier_advances"]["total"]), ("Loans taken", pos["loans_taken"]["total"]),
        (f"Sales this month ({t:%b})" if t == t0 else f"Sales {t:%b %Y}", s_m), (f"Sales last month ({lm:%b})" if t == t0 else f"Sales {lm:%b %Y}", s_lm),
        (f"Collections last month ({lm:%b})" if t == t0 else f"Collections {lm:%b %Y}", c_lm),
        (f"Sales {fyw}", s_fy), (f"Net profit {fyw} (before stock)", pl["net_profit_before_stock"])]]
    best = _mg(ctx).pl_best(ctx.cids, fy, t)
    if best["adjusted"]:
        rows[-1] = {"label": f"Net profit {fyw} (after closing stock)", "value": best["pl"]["net_profit"], "fmt": _fmt(best["pl"]["net_profit"])}
    elif best["upto"]:
        rows.append({"label": f"Net profit to {best['upto_to']:%d %b} (after closing stock)", "value": best["upto"]["net_profit"],
                     "fmt": _fmt(best["upto"]["net_profit"])})
    hl = (f"Cash & bank *{_fmt(pos['cash_bank']['total'])}* | customers owe *{_fmt(pos['receivables']['total'])}* | "
          f"we owe suppliers *{_fmt(pos['payables']['total'])}* | sales {fyw} *{_fmt(s_fy)}*")
    return res("summary", f"Business snapshot - {nice_date(t0)}", pos["cash_bank"]["total"], hl, rows,
               note=f"Data up to {nice_date(ctx.last_real)} (latest entry in Tally).")


# ------------------------------------------------------------------ management metrics (EBITDA, margins, cash forecast)
MG_EBITDA = re.compile(r"\bebitda\b|\bpbdit\b|\boperating profit\b")
MG_GP = re.compile(r"\bgross (profit|margin)s?\b|\bgp\b|\bgp ?%|\bgross ?margins?\b")
MG_MARGIN = re.compile(r"\b(net (profit )?margin|profit margin|net profit %|margins?)\b")
MG_FC = re.compile(r"\bforecast\b|\bprojection\b|\bprojected cash\b|\bcash (outlook|position) (for )?(the )?next\b|"
                   r"\bnext (\d+ |few )?(weeks?|months?)\b.*\b(cash|bank|money)\b|\b(cash|bank|money)\b.*\bnext (\d+ |few )?(weeks?|months?)\b|"
                   r"\brun out of (cash|money)\b")


def _mg(ctx):
    return MGT.Mgmt(ctx.an)


def _stock_note(pl):
    if pl["gp_adjusted"]:
        return "Includes the change in stock from Tally."
    return ("Before stock adjustment: Tally's closing stock for this period is not in the data, so the change in stock "
            "is not included.")


def _mg_series(ctx, p, key):
    a = A.month_start(p.d1)
    if (p.d2 - p.d1).days < 62:
        a = A.add_months(A.month_start(p.d2), -5)
    if (A.month_start(p.d2) - a).days > 400:
        a = A.add_months(A.month_start(p.d2), -11)
    ms = _mg(ctx).monthly(ctx.cids, max(a, A.month_start(ctx.first or a)), A.month_end(p.d2))
    hi = [m["label"] for m in ms if A.ym_of(p.d1) <= m["ym"] <= A.ym_of(p.d2)]
    return ms, {"type": "bar", "labels": [m["label"] for m in ms], "series": [{"name": key, "data": [m[key] for m in ms]}], "highlight": hi}


def ans_ebitda(q, ctx):
    p, has = get_period(q, ctx)
    mg = _mg(ctx)
    pl = mg.pl(ctx.cids, p.d1, p.d2)
    pp = prev_period(p)
    plp = mg.pl(ctx.cids, pp.d1, pp.d2)
    rows = [{"label": "Net profit (book profit)", "value": pl["net_profit"], "fmt": _fmt(pl["net_profit"])}]
    for k, lab in (("interest", "+ Interest"), ("depreciation", "+ Depreciation & amortisation"), ("tax", "+ Income tax (if booked)")):
        rows.append({"label": lab, "value": pl[k], "fmt": _fmt(pl[k])})
        for x in pl["addbacks"][k][:6]:
            rows.append({"label": "   " + x["name"], "value": x["amount"], "fmt": _fmt(x["amount"]), "id": x["id"], "sub": x["group"]})
    rows.append({"label": "= EBITDA", "value": pl["ebitda"], "fmt": _fmt(pl["ebitda"])})
    m = f" ({pl['ebitda_pct']}% of revenue)" if pl["ebitda_pct"] is not None else ""
    _, chart = _mg_series(ctx, p, "ebitda")
    return res("ebitda", f"EBITDA - {p.label}", pl["ebitda"],
               f"EBITDA {p.label}: *{_fmt(pl['ebitda'])}*{m}; {chg_txt(pl['ebitda'], plp['ebitda'], pp.label, _nob(ctx, pp))}", rows, chart, p,
               note="EBITDA = net profit + interest + depreciation + income tax (ledgers picked by name under Indirect Expenses). "
                    + _stock_note(pl) + " Monthly bars are before stock.",
               follow=["Gross margin trend", "Cash forecast next month"])


def ans_margin(q, ctx, kind):
    t = " " + norm(q) + " "
    trend = bool(re.search(r"\b(trend|monthly|month wise|month-wise|by month|each month|over time)\b", t))
    p, has = get_period(q, ctx)
    mg = _mg(ctx)
    pl = mg.pl(ctx.cids, p.d1, p.d2)
    key, pkey, name = {"gp": ("gross_profit", "gp_pct", "Gross margin"), "net": ("net_profit", "net_pct", "Net margin")}[kind]
    pp = prev_period(p)
    plp = mg.pl(ctx.cids, pp.d1, pp.d2)
    if trend and (p.d2 - p.d1).days < 300:
        p = Period(A.add_months(A.month_start(p.d2), -11), p.d2, f"12 months to {p.d2:%b %Y}", "range")
    ms, chart = _mg_series(ctx, p, "gross_profit" if kind == "gp" else "net_profit")
    rows = []
    for x in ms:
        v = x["gross_profit"] if kind == "gp" else x["net_profit"]
        mp = (v / x["revenue"] * 100) if x["revenue"] else None
        rows.append({"label": A.dt.date(x["ym"] // 100, x["ym"] % 100, 1).strftime("%b %Y"), "value": v,
                     "fmt": (f"{mp:.1f}% · " if mp is not None else "– · ") + _fmt(v), "sub": f"revenue {_fmt(x['revenue'])}"})
    cur = pl[pkey]
    prev = plp[pkey]
    cmp = f"; {pp.label}: {prev}%" if prev is not None else ""
    head = (f"{name} {p.label}: *{cur}%* ({'gross profit' if kind == 'gp' else 'net profit'} {_fmt(pl[key])} on revenue "
            f"{_fmt(pl['revenue'])}){cmp}" if cur is not None else f"No revenue {p.label}, so there is no {name.lower()}")
    if trend and len(ms) > 1:
        tot_r = sum(x["revenue"] for x in ms)
        tot_v = sum((x["gross_profit"] if kind == "gp" else x["net_profit"]) for x in ms)
        if tot_r:
            head = f"{name} over the {len(ms)} months to {A.dt.date(ms[-1]['ym'] // 100, ms[-1]['ym'] % 100, 1):%b %Y}: *{tot_v / tot_r * 100:.1f}%* overall"
            best = max((x for x in ms if x["revenue"] > 0), key=lambda x: (x["gross_profit"] if kind == "gp" else x["net_profit"]) / x["revenue"], default=None)
            if best:
                bv = (best["gross_profit"] if kind == "gp" else best["net_profit"]) / best["revenue"] * 100
                head += f"; best {A.dt.date(best['ym'] // 100, best['ym'] % 100, 1):%b %Y} at {bv:.1f}%"
    return res("margin", f"{name} - {p.label}", f"{cur}%" if cur is not None else "–", head, rows, chart, p,
               note=("Monthly figures are before stock adjustment (Tally does not book stock month by month). " if True else "")
                    + ("Period total: " + _stock_note(pl)),
               extra={"rows_title": f"{name} by month"}, follow=["EBITDA this FY", "Cash forecast next month"])


def ans_forecast(q, ctx):
    t = " " + norm(q) + " "
    fc = _mg(ctx).forecast(ctx.cids, ctx.today)
    monthly = bool(re.search(r"\bmonths?\b|\bquarter\b|\b90 days\b", t)) and not re.search(r"\bweeks?\b", t)
    m = re.search(r"\bnext (\d+) weeks?\b", t)
    rows_src = fc["months"] if monthly else fc["weeks"][:max(1, min(8, int(m.group(1))))] if m else fc["months"] if monthly else fc["weeks"]
    if re.search(r"\bnext month\b", t):
        rows_src = fc["weeks"][:4] + []
        monthly = False
    last = rows_src[-1]
    low = min(rows_src, key=lambda x: x["closing"])
    neg = [x["label"] for x in rows_src if x["closing"] < 0]
    od = (fc.get("opening_split") or {}).get("od") or 0
    rows = [{"label": "Cash & bank today (cash + banks in credit)", "value": fc["opening"], "fmt": _fmt(fc["opening"]),
             "sub": f"CC / OD drawn {_fmt(od)} is borrowing – not deducted" if od >= 0.5 else ""}]
    for x in rows_src:
        rows.append({"label": f"{x['label']} · {A.i2d(int(x['from'].replace('-', ''))):%d %b} – {A.i2d(int(x['to'].replace('-', ''))):%d %b}",
                     "value": x["closing"], "fmt": _fmt(x["closing"]),
                     "sub": f"in {_fmt(x['collections'])} · suppliers {_fmt(x['payments'])} · regular {_fmt(x['fixed'])}"})
    end = A.i2d(int(last["to"].replace("-", "")))
    endtxt = f"*{_fmt(last['closing'])}*" if last["closing"] >= 0 else f"*{_fmt(-last['closing'])} short*"
    head = (f"Cash forecast: *{_fmt(fc['opening'])}* today → {endtxt} by {end:%d %b %Y}; " +
            (f"runs short from {neg[0]} (needs up to {_fmt(-low['closing'])} more by {low['label']})" if neg else f"lowest {_fmt(low['closing'])} in {low['label']}"))
    chart = {"type": "bar", "labels": ["Today"] + [x["label"] for x in rows_src],
             "series": [{"name": "Closing cash", "data": [fc["opening"]] + [x["closing"] for x in rows_src]}], "highlight": []}
    note = ("Expected receipts and supplier payments come from the bills still open (FIFO), dated by each party's usual "
            "days to settle; salaries, rent, EMIs and taxes are monthly averages of the last months. New sales and purchases "
            "are not assumed. Bills older than 180 days are left out.")
    if fc["stale_days"] > 15:
        note = f"Latest Tally entry is {A.i2d(int(fc['last_entry'].replace('-', ''))):%d %b %Y} – sync for a better forecast. " + note
    return res("forecast", "Cash forecast", last["closing"], head, rows, chart, None, note=note,
               extra={"rows_title": "Closing cash & bank"}, follow=["Who owes us the most?", "Whom do we owe"])


# ------------------------------------------------------------------ ratios (Schedule III / banking)
RATIO_Q = [
    (re.compile(r"\bmpbf\b|\bmaximum permissible bank finance\b|\btandon\b|\bnayak\b|\bdrawing power\b|\bworking capital (limit|gap)\b"), "b_mpbf2"),
    (re.compile(r"\btol\s*/?\s*tnw\b|\btol tnw\b|\btotal outside liabilit"), "b_toltnw"),
    (re.compile(r"\bdscr\b|\bdebt service\b"), "b_dscr"),
    (re.compile(r"\bdebt\s*[-/ ]?\s*equity\b|\bd\s*/\s*e ratio\b|\bde ratio\b"), "s3_de"),
    (re.compile(r"\bquick ratio\b|\bacid test\b|\bliquid ratio\b"), "b_quick"),
    (re.compile(r"\bcash ratio\b"), "b_cash"),
    (re.compile(r"\bcurrent ratio\b"), "b_current"),
    (re.compile(r"\binterest (service )?coverage\b|\biscr\b"), "b_iscr"),
    (re.compile(r"\bfacr\b|\bfixed asset coverage\b"), "b_facr"),
    (re.compile(r"\bdebt\s*/\s*ebitda\b|\bdebt to ebitda\b"), "b_debt_ebitda"),
    (re.compile(r"\broce\b|\breturn on capital"), "s3_roce"),
    (re.compile(r"\broe\b|\breturn on (equity|net worth)\b"), "s3_roe"),
    (re.compile(r"\bgearing\b"), "b_gearing"),
    (re.compile(r"\btnw\b|\btangible net worth\b"), "b_tnw"),
    (re.compile(r"\bnet worth\b"), "b_nw"),
    (re.compile(r"\b(debtor|receivable)s? (days|holding|turnover)\b|\bdso\b"), "b_debtdays"),
    (re.compile(r"\b(creditor|payable)s? (days|holding|turnover)\b|\bdpo\b"), "b_creddays"),
    (re.compile(r"\b(inventory|stock) (days|holding|turnover)\b"), "b_stockdays"),
    (re.compile(r"\bcash conversion cycle\b|\bccc\b"), "b_ccc"),
    (re.compile(r"\b(financial |bank(ing)? |key |all )?ratios\b|\bbankability\b"), "_summary"),
]


def _rfmt(v, unit):
    if v is None:
        return "n/a"
    if unit == "x":
        return f"{v:.2f}×"
    if unit == "%":
        return f"{v:.1f}%"
    if unit == "days":
        return f"{round(v):,} days"
    return _fmt(v)


def _rv(r, which="cur"):
    """A ratio value as shown: the '>100×' cap for absurd multiples, else the number."""
    cap = r.get("cap_" + which)
    return cap if cap else _rfmt(r[which], r["unit"])


def ans_ratio(q, ctx):
    t = " " + norm(q) + " "
    key = next((k for rx, k in RATIO_Q if rx.search(t)), None)
    if not key:
        return None
    p, has = get_period(q, ctx)
    d2 = min(p.d2, ctx.today)
    cur = (p.d1, d2)
    cmp_ = (MGT.shift(p.d1, -12, False), MGT.shift(d2, -12))
    rt = RAT.Ratios(MGT.Mgmt(ctx.an))
    sh = rt.sheet(ctx.cids, cur, cmp_, (p.label, f"same period last year ({nice_date(cmp_[0])} to {nice_date(cmp_[1])})"))
    R = {r["key"]: r for r in sh["ratios"]}
    LW = {"green": "comfortable", "amber": "watch", "red": "weak"}
    if key == "_summary":
        keys = ["b_current", "b_quick", "b_toltnw", "s3_de", "b_dscr", "b_iscr", "b_debt_ebitda", "b_debtdays", "b_stockdays", "b_creddays", "s3_roe", "s3_roce"]
        rows = [{"label": R[k]["name"], "value": R[k]["cur"] or 0, "fmt": _rv(R[k]) + (f" · {LW[R[k]['light']]}" if R[k].get("light") else ""),
                 "sub": (R[k]["na_cur"] or (R[k]["notes"] or [""])[0] or R[k]["bench"])[:120]} for k in keys]
        weak = [R[k]["name"] for k in keys if R[k].get("light") == "red"]
        head = f"Key ratios {p.label}: current ratio *{_rv(R['b_current'])}*, TOL/TNW *{_rv(R['b_toltnw'])}*, DSCR *{_rv(R['b_dscr'])}*"
        if weak:
            head += f"; weak: {', '.join(weak[:4])}"
        return res("ratio", f"Ratios - {p.label}", R["b_current"]["cur"] or "n/a", head, rows, None, p,
                   note="Full list with formulas and ledgers on the Management view → Ratios tab. Ratios are from the Tally books as they stand.",
                   extra={"rows_title": "Key ratios"}, follow=["DSCR", "MPBF", "Debt equity ratio"])
    r = R[key]
    rows = []
    if key == "b_mpbf2":
        for k in ("b_wcgap", "b_mpbf1", "b_mpbf2", "b_nayak"):
            rows.append({"label": R[k]["name"], "value": R[k]["cur"] or 0, "fmt": _rfmt(R[k]["cur"], "₹"), "sub": R[k]["formula"]})
        rows.append({"label": "Bank CC / OD drawn (incl. overdrawn banks)", "value": r.get("drawn") or 0, "fmt": _fmt(r.get("drawn") or 0)})
        head = (f"MPBF {p.label} (Tandon II): *{_rfmt(r['cur'], '₹')}* against CC/OD drawn {_fmt(r.get('drawn') or 0)}; "
                f"Tandon I {_rfmt(R['b_mpbf1']['cur'], '₹')}, turnover method {_rfmt(R['b_nayak']['cur'], '₹')}")
    else:
        for tm in r.get("terms_cur") or []:
            if tm.get("key") is None and key != "b_ccc":
                continue
            fac = tm.get("factor", 1)
            rows.append({"label": ("Numerator: " if tm.get("side") == "num" and r.get("terms_cur") and any(x.get("side") == "den" for x in r["terms_cur"]) else
                                   "Denominator: " if tm.get("side") == "den" else "") + tm["label"] + (f" × {abs(fac):g}" if abs(fac) != 1 else "") + (" (deducted)" if fac < 0 else ""),
                         "value": tm.get("base", tm["value"]), "fmt": (f"{round(tm['value'])} days" if key == "b_ccc" else _fmt(tm.get("base", tm["value"])))})
        cmpv = f"; same period last year {_rv(r, 'cmp')}" if r["cmp"] is not None else (f"; same period last year n/a ({r['na_cmp']})" if r.get("na_cmp") else "")
        lt = f" – {LW[r['light']]}" if r.get("light") else ""
        if r["cur"] is None:
            head = f"{r['name']} {p.label}: not worked out – {r['na_cur']}"
        else:
            head = f"{r['name']} {p.label}: *{_rv(r)}*{lt}{cmpv}"
        if r.get("bench"):
            head += f" (bank comfort: {r['bench']})"
    notes = [r["formula"] + "."] + (r.get("notes") or [])
    if r.get("annualised"):
        notes.append("Flows annualised for the part-year period.")
    if key in ("b_dscr", "s3_dscr") and R["s3_dscr"]["cur"] is not None and key == "b_dscr":
        notes.append(f"Schedule III DSCR (all borrowings): {_rfmt(R['s3_dscr']['cur'], 'x')}.")
    return res("ratio", f"{r['name']} - {p.label}", r["cur"] if r["cur"] is not None else "n/a", head, rows, None, p,
               note=" ".join(notes)[:700], extra={"rows_title": "How it is worked out"},
               follow=["Key ratios", "Current ratio", "DSCR"])


def ans_mgmt(q, ctx):
    """EBITDA / gross or net margin / cash forecast questions, or None."""
    t = " " + norm(q) + " "
    r = ans_ratio(q, ctx)
    if r:
        return r
    if MG_FC.search(t) and re.search(r"\b(cash|bank|money|fund|funds|liquidity|forecast)\b", t):
        return ans_forecast(q, ctx)
    if MG_EBITDA.search(t):
        return ans_ebitda(q, ctx)
    if MG_GP.search(t):
        return ans_margin(q, ctx, "gp")
    if MG_MARGIN.search(t):
        return ans_margin(q, ctx, "net")
    return None


HELP = ["Cash and bank balance", "Who owes us", "Whom do we owe", "December sales", "October expenses",
        "Salary expenses in October", "Collections this week", "Collection today", "Sales last month",
        "Payments to <party> in September", "Top 5 expenses in August", "Nov vs Oct sales", "Profit this FY",
        "Cash flow last month", "Overdue receivables", "Advances from customers", "<party name> balance",
        "What sold most this FY", "Top 5 items last month", "How much of <item> did we sell in October",
        "What did we buy most this FY", "EBITDA last quarter", "Gross margin trend", "Cash forecast next month", "Current ratio last FY", "DSCR", "MPBF"]


LAST_ENTRY_RE = re.compile(
    r"\blast (entry|entries|voucher|vouchers|update|updated|sync|synced)\b|\b(tally|books|data)\b.*\b(last )?(updated|synced|entered)\b"
    r"|\bwhen (was|were|did)\b.*\b(tally|books|data|entries)\b.*\b(update|updated|sync|synced|entered)\b|\bkab tak\b.*\b(entry|entries|data)\b"
    r"|\b(entry|entries|data)\b.*\bkab tak\b|\bentries? (up ?to|till) (when|which date|kab)\b|\bdata (up ?to|till) (when|which date|kab)\b")


def last_entries(an, cids, today):
    """[(company id, exact Tally name, last voucher date or None, last sync iso or '')] for the companies asked about."""
    out = []
    for c in an.wh.companies():
        if c["id"] in cids:
            out.append((c["id"], c["name"], an.last_entry_date([c["id"]], today), c.get("last_sync") or ""))
    return out


def ans_last_entry(q, ctx):
    L = last_entries(ctx.an, ctx.cids, ctx.today)
    rows = []
    for cid, name, d, ls in L:
        sync = ls.replace("T", " ")[:16] if ls else "not yet"
        rows.append({"label": name, "value": 0, "fmt": nice_date(d) if d else "no entries",
                     "sub": f"last fetched from Tally {sync}"})
    latest = max((d for _, _, d, _ in L if d), default=None)
    if len(L) == 1:
        cid, name, d, ls = L[0]
        hl = (f"Last entry in Tally for {name}: *{nice_date(d)}*" if d else f"No entries in Tally for {name} yet") + \
             (f" (last fetched {ls.replace('T', ' ')[:16]})" if ls else "")
    else:
        hl = f"Last entry in Tally, {len(L)} companies: latest *{nice_date(latest) if latest else '–'}*"
    r = res("last_entry", "Last entry in Tally", nice_date(latest) if latest else "–", hl, rows,
            note=f"Today is {nice_date(ctx.today)}. Entries made in Tally after the last fetch appear after the next sync.")
    r["keep_words"] = True              # "Tally" stays as is in this answer (also on the new design and Telegram)
    r["rows_title"] = "Company · last entry date"
    return r


def add_dates(r, ctx):
    """Every answer names its dates: balances 'As on <date>', flows the exact period, plus the last entry in
    Tally (per company when several) and a short note when the books stop before the date asked about."""
    if not isinstance(r, dict) or not r.get("ok") or r.get("intent") in ("help", "last_entry"):
        return r
    try:
        if r.get("asof"):
            upto = dt.date.fromisoformat(r["asof"])
            first = f"As on {nice_date(upto)}"
        elif r.get("period") and r["period"].get("from") and r["period"].get("to"):
            a, b = dt.date.fromisoformat(r["period"]["from"]), dt.date.fromisoformat(r["period"]["to"])
            upto = b
            if a == b:
                rng = nice_date(a)
            elif a.year == b.year and a.month == b.month:
                rng = f"{a.day}–{nice_date(b)}"
            else:
                rng = f"{nice_date(a)} – {nice_date(b)}"
            first = f"Period: {rng}"
        else:
            return r
        L = last_entries(ctx.an, ctx.cids, ctx.today)
        if not L:
            return r
        lines = [first]
        if len(L) == 1:
            d = L[0][2]
            lines.append(f"Last entry in Tally: {nice_date(d) if d else 'none yet'}")
        else:
            lines.append("Last entry in Tally: " + "; ".join(f"{name} {nice_date(d) if d else 'none yet'}" for _, name, d, _ in L))
        stale = [(name, d) for _, name, d, _ in L if d and d < upto]
        if stale:
            if len(L) == 1:
                lines.append(f"Tally entries are up to {nice_date(stale[0][1])} – figures may not include later transactions.")
            else:
                lines.append("Tally entries are up to " + "; ".join(f"{nice_date(d)} ({n})" for n, d in stale) +
                             " – figures may not include later transactions.")
        r["dates"] = lines
        if len(L) > 3:
            # chat (Telegram) with 4+ companies: newest and oldest last entry (exact Tally names) so the reply stays
            # one message; "last entry date" lists every company
            nm = lambda n: re.sub(r"\s*-\s*\((from [^)]*|\d{4}-\d{2,4})\)", "", n).strip()
            have = sorted([(d, nm(name)) for _, name, d, _ in L if d])
            if have:
                hi, lo = have[-1], have[0]
                ln = f"Last entry in Tally: {nice_date(hi[0])} ({hi[1]}) to {nice_date(lo[0])} ({lo[1]}); ask “last entry date” for each"
            else:
                ln = "Last entry in Tally: none yet"
            short = [first, ln]
            if stale:
                short.append(f"Entries of {len(stale)} of {len(L)} companies stop earlier – may miss later ones.")
            r["dates_short"] = short
    except Exception:
        pass
    return r


AI_FALLBACK = None      # set by the app to qa_ai.Fallback (P4-5); None = rules only, exactly as before


# ------------------------------------------------ "more than 1 lakh", "for over 60 days", "50k se zyada"
_NUM = r"(?:rs\.?|inr|₹)?\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>lakhs?|lacs?|crores?|cr|k|thousands?|hazaa?r|days?|din|months?|mahine)?\b"
_MORE = r"more than|greater than|older than|above|over|at least|atleast|exceeding|beyond"
_LESS = r"less than|below|under|up ?to"
FILTER_RES = [re.compile(rf"\b(?:(?P<more>{_MORE})|(?P<less>{_LESS}))\s+{_NUM}", re.I),
              re.compile(rf"{_NUM}\s*(?:se|say)\s+(?:(?P<more>zyaa?da|jyaa?da|jada|upar|adhik|purana|purane)|(?P<less>kam|neeche))\b", re.I)]
_UNIT = {"l": 1e5, "c": 1e7, "k": 1e3, "t": 1e3, "h": 1e3}


def parse_filters(q):
    """{"min", "max": amounts, "days": older than} named in the question; {} when there is none, None when one of
    them is unclear (a bare small number, "less than 30 days") so nothing is guessed."""
    out = {}
    for rx in FILTER_RES:
        for m in rx.finditer(q or ""):
            v, u = float(m.group("num").replace(",", "")), (m.group("unit") or "").lower()
            if u[:1] == "d" or u.startswith(("month", "mahin")):
                if m.group("less"):
                    return None
                out["days"] = int(v * (1 if u[:1] == "d" else 30))
            elif not u and v < 1000:
                return None
            else:
                out["max" if m.group("less") else "min"] = v * _UNIT.get(u[:1], 1)
    return out


def ans_owed_filtered(q, ctx, kind, f):
    """Who owes us / whom we owe, only parties whose balance (or its part older than N days) passes the amount.
    Older part = balance less the bills of the last N days (FIFO, the same basis as the ageing)."""
    d = ctx.today
    x = ctx.an.positions(ctx.cids, d)["receivables" if kind == "debtors" else "payables"]
    days = f.get("days")
    recent = ctx.an._sum_by(ctx.cids, d - dt.timedelta(days=days), d) if days else {}
    items = []
    for it in x["items"]:
        old = max(0.0, it["bal"] - recent.get(it["id"], (0, 0, 0))[0 if kind == "debtors" else 1]) if days else it["bal"]
        if old > 0.5 and old > f.get("min", 0) and old < f.get("max", float("inf")):
            items.append(dict(it, old=round(old, 2)))
    items.sort(key=lambda i: -i["old"])
    tot = round(sum(i["old"] for i in items), 2)
    cond = " and ".join(f"{w} than {_fmt(f[k])}" for k, w in (("min", "more"), ("max", "less")) if k in f)
    cond = " ".join(x for x in (cond, f"for over {days} days" if days else "") if x)
    who = "Customers who owe us" if kind == "debtors" else "Suppliers we owe"
    n = _n(q, 10)
    return res("receivables" if kind == "debtors" else "payables", f"{who} {cond}", tot,
               f"{who} {cond}: *{_fmt(tot)}* across {len(items)} parties" if items else f"No {'customer owes us' if kind == 'debtors' else 'supplier is owed'} {cond}.",
               _rows(items, "old", n, (lambda i: f"total due {_fmt(i['bal'])}") if days else None),
               note=(f"Only the part older than {days} days is counted. Ageing is FIFO (latest bills assumed unpaid); bill-wise "
                     "ageing in Tally may differ." if days else "") + (f" Showing the top {n}." if len(items) > n else ""),
               extra={"asof": d.isoformat(), "filtered": True})


SALE_AND_COLLECTION = re.compile(r"\b(sales?|bikri)\b(?: \w+){0,2} (and|aur|n|or) (?:\w+ ){0,2}(collections?|receipts?|vasuli|vasooli)\b|"
                                 r"\b(collections?|receipts?|vasuli|vasooli)\b(?: \w+){0,2} (and|aur|n|or) (?:\w+ ){0,2}(sales?|bikri)\b")
WE_PAY = re.compile(r"\bkis ?ko\b.*\b(dena|dene|deni)\b|\bhum(e|ko|en|ein)?\b.*\b(dena|dene|deni) (hai|hain|he|h)\b")
WE_GET = re.compile(r"\bkis ?ne\b.*\b(dena|dene|deni)\b|\bkis ?s[ei]\b.*\b(lena|lene|leni)\b|\bhum(e|ko|en|ein)?\b.*\b(lena|lene|leni) (hai|hain|he|h)\b")


def ans_sales_and_collections(q, ctx):
    """"Today's sale and collection": both figures for the same period, each exactly as its own question gives it."""
    if not resolve_period(q, ctx)[0]:
        q += " this month"
    s, c = ans_flow("sales", q, ctx), ans_cash_moves("collections", q, ctx)
    r = res("sales_collections", f"Sales and collections - {s['period']['label']}", s["value"], s["headline"] + "\n" + c["headline"],
            [{"label": "Sales", "value": s["value"], "fmt": s["fmt"]}, {"label": "Collections from customers", "value": c["value"], "fmt": c["fmt"]}],
            note=" ".join(dict.fromkeys(x for x in (s["note"], c["note"]) if x)), follow=["Who owes us", "Top customers", "Overdue receivables"])
    r["period"] = s["period"]
    return r


def answer(question, an, cids, today=None, cfg=None, default_period=None):
    today = today or dt.date.today()
    ctx = Ctx(an, cids, today, default_period=default_period)
    q = (question or "").strip()
    if q and LAST_ENTRY_RE.search(" " + norm(q) + " "):
        return ans_last_entry(q, ctx)
    r = add_dates(_answer(question, an, cids, today, cfg, default_period, ctx), ctx)
    if AI_FALLBACK is not None:                 # P4-5: AI help, only when installed, ticked and reachable
        a = AI_FALLBACK(question, r, an.wh, cids, today)
        if a:
            return a
    return r


FD_Q = re.compile(r"\bfds?\b|\bfdrs?\b|\bfixed deposits?\b|\bterm deposits?\b|\bmargin money\b")


def _answer(question, an, cids, today=None, cfg=None, default_period=None, ctx=None):
    today = today or dt.date.today()
    q = (question or "").strip()
    if not q:
        return {"ok": False, "headline": "Type a question, e.g. 'December sales'.", "suggestions": HELP}
    ctx = ctx or Ctx(an, cids, today, default_period=default_period)
    t = " " + norm(q) + " "
    ranked = Q.detect(q)
    if re.search(r"\bhow much (money|cash|balance)\b|\bmoney in (the )?bank\b|\bbank balances?\b|\bcash (today|now|position|status|balances?|available|in hand|in bank|and bank|n bank|& bank|aur bank)\b"
                 r"|\b(bank|cash|liquidity) position\b|\bbalance in (the )?bank\b|^ (cash|bank|banks|cash bank) $", t) and not re.search(
                 r"\bflow|\bforecast|\bsales?\b|\bpurchases?\b|\bpayments?\b|\breceipts?\b|\bcollections?\b|\bexpenses?\b|\bspent\b|\bpaid\b|\breceived\b", t):
        ranked = [("cash_bank", 99)] + ranked
    if FD_Q.search(t) and not re.search(r"\binterest\b|\btds\b|\bbook(ed|ing)? (an? )?(new )?fd\b", t):
        ranked = [("fds", 100)] + ranked            # 'money in FDs', 'margin money', 'cash, bank and FDs' -> fixed deposits answer
    if not ranked or ranked[0][0] in ("cash_bank", "receivables", "payables"):    # 'kisko paise dene hain' is not about cash
        way = "receivables" if WE_GET.search(t) else "payables" if WE_PAY.search(t) else None
        if way:
            ranked = [(way, 98)] + [x for x in ranked if x[0] != "cash_bank"]
    intents = [i for i, s in ranked]
    top = intents[0] if intents else None
    if top is None and cfg:
        g = Q.ollama_classify(q, cfg)
        if g:
            top = g["intent"]
    is_cmp = bool(Q.COMPARE_RE.search(t)) or (len(months_in_text(q, ctx)) >= 2 and re.search(r"\b(and|vs)\b", t)
                                               and not re.search(r"\bbetween\b|\bfrom\b.+\b(to|till)\b", t))   # 'between X and Y' = one span
    flow_map = {"sales": "sales", "purchases": "purchases", "expenses": "expenses", "collections": "collections",
                "payments": "payments", "profit": "profit"}
    if top == "help":
        return {"ok": True, "intent": "help", "title": "What you can ask", "headline": "Try any of these:",
                "rows": [{"label": h} for h in HELP], "suggestions": HELP}
    r = ans_mgmt(q, ctx) if top != "fds" else None
    if r:
        return r
    # billed item-wise sales / purchases (from invoice item lines, never stock)
    import item_sales as IS
    trig = IS.item_trigger(q)
    if trig:
        named = IS.match_items(q, ctx) if IS.has_any_items(ctx.an, ctx.cids) else (0, [], "", "")
        cust_q = re.search(r"\b(top|biggest|largest|major|main)\b.*\b(customers?|clients?|suppliers?|vendors?)\b", t)
        if named[1] or (trig == "strong" and not cust_q):
            r = IS.answer(q, ctx, named=named)
            if r:
                return r
    if SALE_AND_COLLECTION.search(t) and not is_cmp:
        return ans_sales_and_collections(q, ctx)
    if is_cmp:
        for i in intents:
            if i in flow_map:
                return ans_compare(flow_map[i], q, ctx)
    # party-specific?
    party = None
    if top in (None, "party", "payments", "collections", "receivables", "payables", "sales", "purchases") or "balance" in t:
        cands = match_party(q, ctx, None if top in (None, "party") else ("debtors", "creditors", "loans", "adv", "cur_liab", "cur_assets", "capital", "iexp", "dexp", "bank", "cash"))
        if cands and (cands[0][0] >= 0.55 or (cands[0][0] >= 0.45 and (len(cands) == 1 or cands[0][0] - cands[1][0] >= 0.1))):
            party = cands[0][1]
            if party["category"] in ("bank", "cash") and top in ("cash_bank",):
                party = None
    if party and party["category"] in ("bank", "cash") and not re.search(r"\b(received|paid|payments?|receipts?|deposited|withdrawn)\b", t):
        return ans_party(q, ctx, party)
    if party and top in ("payments", "collections"):
        return ans_cash_moves(top, q, ctx, party)
    if party and (top in (None, "party", "receivables", "payables") or "balance" in t) and party["category"] not in ("sales",):
        return ans_party(q, ctx, party)
    if not party and top in ("receivables", "payables", "overdue", "overdue_pay"):
        f = parse_filters(q)
        if f and not (top.startswith("overdue") and set(f) == {"days"} and f["days"] in (30, 60, 90)):   # ans_overdue has these
            return ans_owed_filtered(q, ctx, "creditors" if top in ("payables", "overdue_pay") else "debtors", f)
    if top in ("cashflow",) or re.search(r"\bcash ?flow\b|\bfund ?flow\b|\bbridge\b|\bwhere did (the )?money go\b|\bpaisa kahan gaya\b", t):
        return ans_cashflow(q, ctx)
    owe = re.search(r"\b(owe|owes|outstanding|due|dues|pending|advance|advances)\b", t)
    if not owe and re.search(r"\b(top|biggest|largest|major|main)\b.*\b(customers?|clients?|buyers?)\b", t):
        return ans_flow("sales", q, ctx)
    if not owe and re.search(r"\b(top|biggest|largest|major|main)\b.*\b(suppliers?|vendors?)\b", t):
        return ans_flow("purchases", q, ctx)
    if top == "overdue":
        return ans_overdue(q, ctx, "debtors")
    if top == "overdue_pay":
        return ans_overdue(q, ctx, "creditors")
    if top in ("cash_bank", "receivables", "payables", "customer_adv", "supplier_adv", "loans_taken", "loans_given",
               "taxes", "fixed_assets", "investments", "fds", "deposits"):
        return ans_position(top, q, ctx)
    if top in ("sales", "purchases") and not is_cmp:
        # "sales of <item> last month": an item name that matches better than any ledger
        pc = match_party(q, ctx, ("debtors", "creditors"))
        r = IS.named_fallback(q, ctx, "S" if top == "sales" else "P", pc[0][0] if pc else 0.0)
        if r:
            return r
    if top == "sales":
        return ans_flow("sales", q, ctx)
    if top == "purchases":
        return ans_flow("purchases", q, ctx)
    if top == "expenses":
        m = "direct_expenses" if re.search(r"\bdirect\b", t) and "indirect" not in t else "indirect_expenses" if "indirect" in t else "expenses"
        return ans_flow(m, q, ctx)
    if top == "collections":
        return ans_cash_moves("collections", q, ctx)
    if top == "payments":
        return ans_cash_moves("payments", q, ctx)
    if top == "profit":
        return ans_profit(q, ctx)
    if top in ("summary", "networth"):
        return ans_summary(q, ctx)
    if re.search(r"\bincome\b", t):
        return ans_flow("other_income", q, ctx)
    # last resort: an expense head on its own ("travel in october"), or a party name
    heads, _ = match_heads(q, ctx)
    if heads:
        return ans_flow("expenses", q, ctx)
    cands = match_party(q, ctx)
    if cands and cands[0][0] >= 0.5:
        return ans_party(q, ctx, cands[0][1])
    return {"ok": False, "intent": None, "headline": "Sorry, I could not understand that. Try one of these:",
            "suggestions": HELP}


def to_text(r):
    """Plain chat text (WhatsApp-style *bold*) for any answer - for future chat channels."""
    if not r.get("ok"):
        return r.get("headline", "") + "\n" + "\n".join("- " + s for s in r.get("suggestions", [])[:8])
    out = [r["headline"]]
    if r.get("intent") == "cash_bank":          # standing rule: every cash / bank / CC-OD account, then the total
        for x in r.get("rows", []):
            if x.get("heading"):
                out.append(f"*{x.get('label')}: {x.get('fmt', '')}*")
            else:
                out.append(f"- {x.get('label')}: {x.get('fmt', '')}" + (f" ({ {'cash': 'cash in hand', 'bank': 'bank', 'od': 'CC/OD or overdrawn', 'fd': 'fixed deposit'}.get(x['section'], x['section'])})" if x.get("co") and x.get("section") else ""))
    else:
        for x in r.get("rows", [])[:8]:
            out.append(f"- {x.get('label')}: {x.get('fmt', '')}")
    if r.get("note"):
        out.append("_" + r["note"] + "_")
    return "\n".join(out)
