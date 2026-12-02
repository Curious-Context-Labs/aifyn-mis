# -*- coding: utf-8 -*-
"""Source-neutral wording for the new design (/v2).

The new dashboard must read the same whether the books come from Tally, SAP, Marg, Zoho or anything
else, so every text the /api/v2/* and /api/ux/* endpoints send is passed through `neutral()`:
source-specific words (Tally, voucher, Stock-in-Hand, Sundry Debtors ...) become plain accounting words.
Only values that are sentences (contain a space) are touched - codes, ids and keys stay as they are.
The original dashboard (/) and its /api/* endpoints are NOT affected.
"""
import re

RULES = [
    (r"\\nTally works out", r"\\nThe source system works out"),
    (r"Sync with Tally now", "Check the source for new entries now"),
    (r"Checking Tally for", "Checking the source for"),
    (r"Tally is not open or not reachable", "The source system is not reachable"),
    (r"Open Tally with your company", "Open your accounting software with your company"),
    (r"Tally data runs to", "Data runs to"),
    (r"your Tally data", "your books"),
    (r"Tally may be slow", "the source system may be slow"),
    (r"Tally may feel slow", "the source system may feel slow"),
    (r"Tally works out", "The source system works out"),
    (r"Tally only gives", "the source only gives"),
    (r"Tally ledger value", "ledger value in the books"),
    (r"Tally's pending-bill list", "the pending-bill list"),
    (r"Tally's bill-wise", "the bill-wise"),
    (r"Tally's Stock Summary", "the stock summary"),
    (r"Tally's", "the books'"),
    (r"Tally groups?", lambda m: "account group" + ("s" if m.group(0).endswith("s") else "")),
    (r"Tally books", "books"),
    (r"Tally balances", "balances"),
    (r"Tally closing balances", "closing balances in the books"),
    (r"latest Tally entry", "latest entry in the books"),
    (r"Latest Tally entry", "Latest entry in the books"),
    (r"Tally (adds|does not|gives|has)\b", lambda m: "the books " + {"adds": "add", "does not": "do not", "gives": "give", "has": "have"}[m.group(1)]),
    (r"Tally shows", "your accounting software shows"),
    (r"Fetch each Tally company", "Fetch each company"),
    (r"Fetch closing stock from Tally", "Fetch closing stock from the source"),
    (r"Fetch from Tally", "Fetch from the source"),
    (r"Asks Tally", "Asks the source system"),
    (r"(?<![A-Za-z_$.])Tally(?![A-Za-z_(])", "the books"),
    (r"(?<![A-Za-z_$.])Vouchers(?![A-Za-z_(])", "Documents"),
    (r"(?<![A-Za-z_$.])Voucher(?![A-Za-z_(])", "Document"),
    (r"(?<![A-Za-z_$.])vouchers(?![A-Za-z_(])", "documents"),
    (r"(?<![A-Za-z_$.])voucher's(?![A-Za-z_(])", "document's"),
    (r"(?<![A-Za-z_$.])voucher(?![A-Za-z_(])", "document"),
    (r"Stock-in-[Hh]and (ledger|group)", "stock account"),
    (r"Stock-in-[Hh]and", "Stock in hand"),
    (r"Sundry Debtors", "Trade receivables"),
    (r"Sundry Creditors", "Trade payables"),
    (r"\bthe books the books\b", "the books"),
]
_C = [(re.compile(a), b) for a, b in RULES]


def neutral_text(s):
    for rx, rep in _C:
        s = rx.sub(rep, s)
    return s


def neutral(obj):
    """Recursively reword sentence-like strings in an API payload (keys untouched)."""
    if isinstance(obj, str):
        if re.search(r"Stock-in-|Sundry (Debtors|Creditors)", obj) or (" " in obj and re.search(r"Tally|[Vv]ouchers?", obj)):
            return neutral_text(obj)
        return obj
    if isinstance(obj, dict):
        if obj.get("keep_words"):              # e.g. the "last entry in Tally" answer: wording asked for as is
            return obj
        # "dates" lines ("As on ..", "Last entry in Tally: ..") are kept word for word
        return {k: (v if k in ("dates", "dates_short") else neutral(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [neutral(v) for v in obj]
    return obj


# ------------------------------------------------------------ company display names
# The new design must always show a company by the name the MIS shows for it (its short name, tidied the same
# way everywhere), never the raw name from the source books. An optional config map overrides it:
#   "company_display_names": {"3": "Client C Infra", "<name in the books>": "..."}
_TAIL = re.compile(r"(\s*-\s*\([^)]*\))+\s*$")       # trailing period tails: " - (2021-23)", " - (from 1-Apr-24)"
_SUFFIX = re.compile(r"\b(PRIVATE|PVT\.?)\s+(LIMITED|LTD\.?)$|\b(PVT\.?\s*LTD\.?|LIMITED|LTD\.?|LLP)$", re.I)


def _tidy(n):
    """Older shortening (still produced by shared code) - used only to recognise a spelling, never shown."""
    n = _TAIL.sub("", str(n or "")).strip()
    n = _SUFFIX.sub("", n).strip(" .,-")
    return " ".join(w[:1] + w[1:].lower() if w.isupper() and len(w) > 3 else w for w in n.split())


def _tidy_case(n):
    return " ".join(w[:1] + w[1:].lower() if w.isupper() and len(w) > 3 else w for w in str(n or "").split())


def company_label(c, overrides=None):
    """The company's name exactly as in the books, minus a trailing period tail like ' - (2021-23)'.
    config.json "company_display_names" (empty by default) may override it, keyed by id or name in the books."""
    o = overrides or {}
    for k in (str(c.get("id")), c.get("name")):
        if k and o.get(k):
            return str(o[k]).strip()
    raw = str(c.get("name") or c.get("short") or "").strip()
    return _TAIL.sub("", raw).strip() or raw


_LCACHE = {}


def company_names(companies, overrides=None):
    """(one regex of every spelling of every company's name, lower-cased spelling -> name as in the books)."""
    key = (tuple((c.get("id"), c.get("name"), c.get("short")) for c in companies), tuple(sorted((overrides or {}).items())))
    if key in _LCACHE:
        return _LCACHE[key]
    m, clash = {}, set()
    labels = {}
    for c in companies:
        labels[c.get("id")] = company_label(c, overrides)
    for c in companies:
        lab = labels[c.get("id")]
        vs = {lab}
        for raw in (c.get("name"), c.get("short")):
            if not raw:
                continue
            raw = str(raw).strip(); base = _TAIL.sub("", raw).strip()
            q = re.sub(r"\b(PRIVATE|PVT\.?)\s+(LIMITED|LTD\.?)$|\b(LIMITED|LTD\.?|LLP)$", "", base, flags=re.I)
            for v in (raw, base, _SUFFIX.sub("", base).strip(" .,-"), q.strip(), q.strip(" .,-"),
                      re.sub(r"\s*-\s*\(from.*$", "", raw, flags=re.I).strip()):
                vs |= {v, _tidy_case(v)}
        for v in vs:
            if not v or len(v) < 4:
                continue
            k = v.lower()
            if k in m and m[k] != lab:
                clash.add(k)
            m[k] = lab
    for k in clash:                     # a spelling two companies share stays as it is
        m.pop(k, None)
    out = None
    if m:
        alts = sorted(m, key=len, reverse=True)
        out = (re.compile(r"(?<![\w])(" + "|".join(re.escape(a) for a in alts) + r")(?![\w])(?!\.?\s*(?:\(P\)|PVT|PRIVATE|LTD|LIMITED|LLP)\b)", re.I), m)   # never rewrite inside a longer legal name (a party)
    if len(_LCACHE) > 20:
        _LCACHE.clear()
    _LCACHE[key] = out
    return out


def relabel(obj, names):
    """Show every company by its name as in the books (period tail dropped) in every string value; keys untouched."""
    if not names:
        return obj
    if isinstance(obj, str):
        if len(obj) < 4:
            return obj
        rx, m = names
        return rx.sub(lambda g: m.get(g.group(0).lower(), g.group(0)), obj)
    if isinstance(obj, dict):
        return {k: (v if k in ("name_in_books", "tally_name") else relabel(v, names)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [relabel(v, names) for v in obj]
    return obj


# ------------------------------------------------------------ ratio values that would read as nonsense
def _coverage(key):
    k = (key or "").lower()
    return "dscr" in k or "iscr" in k or k.endswith("_icr")


def ratio_text(x, w="cur", fmt=None):
    """How a ratio value is shown in the new design. A negative multiple (loss-making period, or a negative base)
    is not a meaningful 'times' figure: coverage ratios read 'negative (loss)', other multiples 'n/a (negative base)'."""
    v, cap, unit = x.get(w), x.get("cap_" + w), x.get("unit")
    if unit == "x" and v is not None and v < 0:
        return "negative (loss)" if _coverage(x.get("key")) else "n/a (negative base)"
    if cap:
        return cap
    return fmt(v, unit) if fmt else v


# ------------------------------------------------------------------ sample questions (new design, Ask bar "Ideas")
# One catalogue of questions the Q&A (qa3.py) really answers, grouped for the Ask bar popover.
# Each entry: (question template, intents the answer must come back with). Placeholders are filled
# with real names from the selected companies: {cust} top customer, {supp} top supplier, {exp} top
# expense ledger, {item} top billed item, {month} / {lastmonth}. _tests/test_sample_questions.py asks
# every question for Alpha, all companies and a stale company and fails on any non-answer.
SAMPLE_QUESTIONS = [
    ("Sales & customers", [
        ("Total sales this year", "sales"),
        ("Sales in {month}", "sales"),
        ("Who are our top customers this year?", "sales"),
        ("Who owes us the most?", "receivables"),
        ("How much does {cust} owe us?", "party"),
        ("Show the account of {cust} this year", "party"),
        ("Which customers are overdue more than 90 days?", "overdue"),
        ("How much have we collected this month?", "collections"),
    ]),
    ("Purchases & suppliers", [
        ("Total purchases this year", "purchases"),
        ("Purchases in {month}", "purchases"),
        ("Who are our top suppliers this year?", "purchases"),
        ("Whom do we owe the most?", "payables"),
        ("How much do we owe {supp}?", "party"),
        ("Show the account of {supp} this year", "party"),
        ("Supplier dues older than 30 days", "overdue overdue_pay"),
        ("How much did we pay suppliers this month?", "payments"),
    ]),
    ("Cash & bank", [
        ("How much cash and bank do we have?", "cash_bank"),
        ("Cash in hand", "cash_bank"),
        ("Bank balances", "cash_bank"),
        ("Cash and bank including CC / OD", "cash_bank"),
        ("Loans taken", "loans_taken"),
        ("Cash flow this year", "cashflow"),
        ("Where did the money go this year?", "cashflow"),
    ]),
    ("Profit & costs", [
        ("What is our profit this year?", "profit"),
        ("Expenses this year", "expenses"),
        ("How much did we spend on {exp} this year?", "expense_head expenses"),
        ("Indirect expenses this year", "expense_head expenses"),
        ("Gross margin this year", "margin"),
        ("EBITDA this year", "ebitda"),
        ("Net profit margin trend", "margin"),
    ]),
    ("Ratios & bank metrics", [
        ("Show the key bank ratios", "ratio"),
        ("What is our current ratio?", "ratio"),
        ("What is our TOL/TNW?", "ratio"),
        ("What is our DSCR?", "ratio"),
        ("Debt equity ratio", "ratio"),
        ("Interest coverage ratio", "ratio"),
        ("Debtor days", "ratio"),
        ("Creditor days", "ratio"),
    ]),
    ("Items (billed)", [
        ("Top items sold this year", "items_top"),
        ("Top items bought this year", "items_top"),
        ("How much {item} did we sell this year?", "item_named"),
        ("Which customers bought {item} this year?", "item_party"),
    ]),
    ("Forecast & runway", [
        ("Cash forecast for the next 8 weeks", "forecast"),
        ("Cash forecast for the next 3 months", "forecast"),
        ("Will we run out of cash?", "forecast"),
        ("Cash position next month", "forecast"),
    ]),
    ("Compare & trends", [
        ("Sales vs last year", "compare"),
        ("Purchases vs last year", "compare"),
        ("Compare sales {month} vs {lastmonth}", "compare"),
        ("Expenses vs last year", "compare"),
        ("Profit vs last year", "compare"),
        ("Monthly sales trend this year", "sales"),
    ]),
]

_SQ_CACHE = {}


def sample_questions(qa, an, cids, today):
    """The catalogue with real names filled in. Names come from the Q&A's own answers, so every
    name is one the Q&A recognises. A question whose name cannot be found is left out."""
    import datetime as _dt
    key = (tuple(cids or ()), today)
    if key in _SQ_CACHE:
        return _SQ_CACHE[key]

    def top(*qs):
        for q in qs:
            try:
                r = qa.answer(q, an, cids, today)
            except Exception:
                continue
            for x in r.get("rows") or []:
                lab = (x.get("label") or "").strip()
                if lab and not x.get("heading") and lab != x.get("co"):
                    return lab
        return None
    lm = (today.replace(day=1) - _dt.timedelta(days=1))
    names = {"cust": top("top customers this year", "top customers last year"),
             "supp": top("top suppliers this year", "top suppliers last year"),
             "exp": top("expenses this year", "expenses last year"),
             "item": top("top items sold this year", "top items sold last year"),
             "month": today.strftime("%B"), "lastmonth": lm.strftime("%B")}
    groups = []
    for cat, qs in SAMPLE_QUESTIONS:
        items = []
        for tpl, intents in qs:
            need = re.findall(r"\{(\w+)\}", tpl)
            if any(not names.get(n) for n in need):
                continue
            items.append({"q": tpl.format(**names), "intents": intents.split()})
        if items:
            groups.append({"category": cat, "questions": items})
    out = {"groups": groups, "names": names, "count": sum(len(g["questions"]) for g in groups)}
    if len(_SQ_CACHE) > 64:
        _SQ_CACHE.clear()
    _SQ_CACHE[key] = out
    return out
