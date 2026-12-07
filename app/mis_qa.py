#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ask-your-books Q&A  (100% local)
================================
The owner types a plain-English (or Hinglish) question, e.g.
    "how much money do I have"      "kitna paisa hai bank mein"
    "how much do I owe"             "sales last month"
    "collection today"              "how much does Ketak owe"
and gets a number computed from the local Tally data, with a short breakdown.

How it works - no cloud, no internet:
  1. a rule-based intent detector (keyword patterns with weights),
  2. a date parser (today, yesterday, this week, last month, June 2025,
     this FY, last 30 days, 5 Jun 2025, between X and Y ...),
  3. fuzzy party / ledger name matching (typos are fine),
  4. the numbers come from mis_engine (the same figures as the dashboard).

Optional: if an Ollama server is running on THIS computer (localhost:11434),
questions the rules cannot understand are sent to it ONLY to classify the
question into one of the intents below. The numbers are still computed here,
so the model can never invent a figure. Without Ollama everything still works.
"""
import re, json, math, difflib, datetime as dt, urllib.request
from collections import Counter

import mis_engine as E

inr = E.inr

# ------------------------------------------------------------------ text helpers
def norm(s):
    s = (s or "").lower().replace("&", " and ").replace("\u20b9", " rs ")
    s = re.sub(r"[’'`]", "", s)
    return re.sub(r"[^a-z0-9%\.\-/ ]+", " ", s).strip()


def words(s):
    return re.findall(r"[a-z0-9]+", norm(s))


# ------------------------------------------------------------------ dates
MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"])}
MON3 = {k[:3]: v for k, v in MONTHS.items()}
MON3["sept"] = 9


def _mon(tok):
    """Month number for a month word: 'mar', 'march', 'sept', 'febr', or a near spelling
    ('febuary'). Ordinary words that merely start like a month ('marketing', 'margin',
    'junk', 'decent', 'augment', 'octroi') are NOT months."""
    tok = (tok or "").lower()
    if len(tok) < 3:
        return None
    if tok in MONTHS:
        return MONTHS[tok]
    if tok in MON3:
        return MON3[tok]
    m = MON3.get(tok[:3])
    if not m:
        return None
    name = [k for k, v in MONTHS.items() if v == m][0]
    if len(tok) >= 4 and name.startswith(tok):
        return m
    import difflib
    return m if difflib.SequenceMatcher(None, tok, name).ratio() >= 0.8 else None


def _year(y, ref):
    y = int(y)
    if y < 100:
        y += 2000
    return y


def month_range(y, m):
    a = dt.date(y, m, 1)
    b = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    return a, b


class Period:
    def __init__(self, d1, d2, label, kind="range"):
        self.d1, self.d2, self.label, self.kind = d1, d2, label, kind

    def __repr__(self):
        return f"Period({self.d1}, {self.d2}, {self.label!r})"


_DATE_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/\.]*(?:of\s+)?([a-z]{3,9})[\s\-/\.,]*(\d{2,4})?\b")
_DATE_NUM_RE = re.compile(r"\b(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{2,4})\b")
_DATE_MD_RE = re.compile(r"\b([a-z]{3,9})\s+(\d{1,2})(st|nd|rd|th)?(?:[\s,]+(\d{4}))?\b")
_MONYEAR_GLUED = re.compile(r"\b([a-z]{3,9})(\d{2}|\d{4})\b")


def split_month_year(t):
    """'may26' / 'mar2025' -> 'may 26' / 'mar 2025' (only when the letters are a month)."""
    return _MONYEAR_GLUED.sub(lambda m: f"{m.group(1)} {m.group(2)}" if _mon(m.group(1)) else m.group(0), t)


def year_ok(yy, mo, ref, cover=None):
    """Is a bare 2-digit number after a month a YEAR?  'may 26' -> May 2026 when that month lies in the
    range of financial years the tool can hold: not after today's month, and not before the earlier of
    six years back or the first year in the books.  Otherwise ('dec 31', 'may 05') it is a day."""
    y = 2000 + int(yy)
    lo = ref.year - 6
    if cover and cover[0]:
        lo = min(lo, cover[0].year - 1)
    try:
        return lo <= y and dt.date(y, mo, 1) <= ref
    except ValueError:
        return False


def _find_dates(t, ref, cover=None):
    """All explicit calendar dates in text -> list of (pos, date).
    'may 26' / 'mar 25' (month + bare 2-digit number) is a MONTH of a year, not a day, when that number is a
    valid year (see year_ok); a day is read only when it is unambiguous: '26 may', '26 may 2026',
    'may 26 2026', 'may 26th', '26/05/2026', 'on may 26'."""
    out = []
    for m in _DATE_NUM_RE.finditer(t):
        try:
            out.append((m.start(), dt.date(_year(m.group(3), ref), int(m.group(2)), int(m.group(1)))))
        except ValueError:
            pass
    for m in _DATE_RE.finditer(t):
        mo = _mon(m.group(2))
        if not mo:
            continue
        y = _year(m.group(3), ref) if m.group(3) else None
        try:
            d = dt.date(y or ref.year, mo, int(m.group(1)))
        except ValueError:
            continue
        if not y and d > ref:
            d = d.replace(year=d.year - 1)
        out.append((m.start(), d))
    for m in _DATE_MD_RE.finditer(t):
        mo = _mon(m.group(1))
        if not mo:
            continue
        y = int(m.group(4)) if m.group(4) else None
        if (not y and not m.group(3) and len(m.group(2)) == 2 and year_ok(m.group(2), mo, ref, cover)
                and not re.search(r"\bon\s+$", t[:m.start()])):
            continue                     # 'may 26' = May 2026 -> handled as a month below
        try:
            d = dt.date(y or ref.year, mo, int(m.group(2)))
        except ValueError:
            continue
        if not y and d > ref:
            d = d.replace(year=d.year - 1)
        if not any(abs(p - m.start()) < 4 for p, _ in out):
            out.append((m.start(), d))
    out.sort()
    return out


def parse_period(text, today, cover=None):
    """Return a Period or None. `cover`=(from,to) of the loaded data is used to
    pick the year when the owner says just 'June' or 'March'."""
    t = " " + split_month_year(norm(text)) + " "
    ref = today
    fy_a, fy_b = E.fy_of(ref)

    def has(*pats):
        return any(re.search(p, t) for p in pats)

    # between X and Y / from X to Y
    dates = _find_dates(t, ref, cover)
    if len(dates) >= 2 and has(r"\bbetween\b", r"\bfrom\b", r"\bto\b", r"\btill\b", r"\band\b"):
        a, b = sorted([dates[0][1], dates[1][1]])
        return Period(a, b, f"{E.nice_date(a)} to {E.nice_date(b)}")
    if dates and has(r"\bsince\b", r"\bfrom\b", r"\bafter\b", r"\bse\b"):
        a = dates[0][1]
        return Period(a, ref, f"since {E.nice_date(a)}")
    if dates:
        a = dates[0][1]
        return Period(a, a, E.nice_date(a), "day")

    if has(r"\bday before yesterday\b", r"\bparso\b", r"\bparson\b"):
        d = ref - dt.timedelta(days=2)
        return Period(d, d, f"day before yesterday ({E.nice_date(d)})", "day")
    if has(r"\byesterday\b", r"\byday\b", r"\bkal\b", r"\bkl\b"):
        d = ref - dt.timedelta(days=1)
        return Period(d, d, f"yesterday ({E.nice_date(d)})", "day")
    if has(r"\btoday\b", r"\baaj\b", r"\baj\b", r"\btodays\b", r"\btill now today\b"):
        return Period(ref, ref, f"today ({E.nice_date(ref)})", "day")

    m = re.search(r"\b(?:last|past|previous|pichle|pichhle)\s+(\d{1,3})\s+(day|days|din|week|weeks|month|months|mahine)\b", t)
    if m:
        n, u = int(m.group(1)), m.group(2)
        days = n if u.startswith(("day", "din")) else n * 7 if u.startswith("week") else None
        if days:
            a = ref - dt.timedelta(days=days - 1)
            return Period(a, ref, f"last {n} {u}")
        y, mo = ref.year, ref.month
        for _ in range(n):
            y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
        a = dt.date(y, mo, 1)
        b = dt.date(ref.year, ref.month, 1) - dt.timedelta(days=1)
        return Period(a, b, f"last {n} months")

    if has(r"\bthis week\b", r"\bis hafte\b", r"\bis week\b", r"\bcurrent week\b", r"\bweek to date\b", r"\bwtd\b", r"\bthis wk\b"):
        a = ref - dt.timedelta(days=ref.weekday())
        return Period(a, ref, f"this week ({E.nice_date(a)} to {E.nice_date(ref)})")
    if has(r"\blast week\b", r"\bprevious week\b", r"\bpichle hafte\b", r"\bpichhle hafte\b", r"\bpichla hafta\b"):
        a = ref - dt.timedelta(days=ref.weekday() + 7)
        b = a + dt.timedelta(days=6)
        return Period(a, b, f"last week ({E.nice_date(a)} to {E.nice_date(b)})")

    if has(r"\bthis month\b", r"\bis mahine\b", r"\bis month\b", r"\bcurrent month\b", r"\bmonth to date\b", r"\bmtd\b", r"\bis mahina\b"):
        a = dt.date(ref.year, ref.month, 1)
        return Period(a, ref, f"this month ({ref.strftime('%b %Y')})", "month")
    if has(r"\blast month\b", r"\bprevious month\b", r"\bpichle mahine\b", r"\bpichhle mahine\b", r"\bpichla mahina\b", r"\bprev month\b"):
        b = dt.date(ref.year, ref.month, 1) - dt.timedelta(days=1)
        a = dt.date(b.year, b.month, 1)
        return Period(a, b, f"last month ({a.strftime('%b %Y')})", "month")

    # quarters (Indian FY: Q1 Apr-Jun)
    def q_of(d):
        qi = ((d.month - 4) % 12) // 3
        start_m = 4 + qi * 3
        y = d.year if d.month >= 4 or start_m > 12 else d.year
        sm = (start_m - 1) % 12 + 1
        sy = d.year if sm <= d.month else d.year - 1
        a = dt.date(sy, sm, 1)
        b = month_range(*(lambda y, m: (y + (m > 12), (m - 1) % 12 + 1))(sy, sm + 2))[1]
        return a, b, qi + 1
    if has(r"\bthis quarter\b", r"\bcurrent quarter\b", r"\bqtd\b"):
        a, b, qn = q_of(ref)
        return Period(a, min(b, ref), f"this quarter (Q{qn})")
    if has(r"\blast quarter\b", r"\bprevious quarter\b"):
        a0, _, _ = q_of(ref)
        a, b, qn = q_of(a0 - dt.timedelta(days=1))
        return Period(a, b, f"last quarter (Q{qn}, {a.strftime('%b')}-{b.strftime('%b %Y')})")

    # explicit FY: fy 2025-26 / fy25-26 / 2025-26 / fy 26
    m = re.search(r"\b(?:fy|f\.y\.?|financial year|year)?\s*(20\d{2}|\d{2})\s*[-/]\s*(\d{2,4})\b", t)
    if m and (len(m.group(1)) == 4 or "fy" in t or "year" in t):
        y = _year(m.group(1), ref)
        a, b = dt.date(y, 4, 1), dt.date(y + 1, 3, 31)
        return Period(a, b, E.fy_label(a), "fy")
    m = re.search(r"\bfy\s*'?(\d{2,4})\b", t)
    if m:
        y = _year(m.group(1), ref) - 1
        a, b = dt.date(y, 4, 1), dt.date(y + 1, 3, 31)
        return Period(a, b, E.fy_label(a), "fy")
    if has(r"\blast fy\b", r"\bprevious fy\b", r"\blast financial year\b", r"\blast year\b", r"\bpichle saal\b", r"\bpichhle saal\b", r"\bprevious year\b"):
        a, b = dt.date(fy_a.year - 1, 4, 1), dt.date(fy_a.year, 3, 31)
        return Period(a, b, E.fy_label(a), "fy")
    if has(r"\bthis fy\b", r"\bcurrent fy\b", r"\bthis financial year\b", r"\bthis year\b", r"\bytd\b",
           r"\byear to date\b", r"\bis saal\b", r"\bcurrent year\b", r"\bso far\b", r"\btill date\b", r"\babhi tak\b"):
        return Period(fy_a, ref, f"this FY ({E.fy_label(fy_a)} till {E.nice_date(ref)})", "fy")

    # named month (+ optional year).  'may 26', "may '26", 'may-26', 'may26', 'may 2026' = May 2026.
    # Two month-years joined by between / from-to ('apr 26 to jun 26') = the whole span.
    mys = month_mentions(t, ref, cover)
    if len(mys) >= 2 and not COMPARE_RE.search(t) and has(r"\bbetween\b", r"\bfrom\b", r"\bto\b", r"\btill\b", r"\bse\b"):
        a, b = min(x[0] for x in mys[:2]), max(x[1] for x in mys[:2])
        return Period(a, b, f"{a.strftime('%B %Y')} to {b.strftime('%B %Y')}", "range")
    if mys:
        a, b = mys[0]
        return Period(a, b, a.strftime("%B %Y"), "month")
    return None


def month_mentions(t, ref, cover=None):
    """Named months in normalised text t, in order -> list of (first day, last day)."""
    out = []
    for m in re.finditer(r"\b([a-z]{3,9})\b(?:\s*[-',]?\s*(20\d{2}|\d{2})\b)?", t):
        mo = _mon(m.group(1))
        if not mo or m.group(1) in ("mar", "may", "jun", "dec", "jan", "oct", "nov", "sep", "aug", "feb", "apr", "jul") and False:
            continue
        if not mo:
            continue
        if m.group(1) in ("may",) and not m.group(2) and not re.search(r"\b(in|of|for|during)\s+may\b", t):
            continue  # 'may' is usually the verb
        if m.group(1) == "mar" and not m.group(2):
            pass
        if m.group(2) and len(m.group(2)) == 2 and not year_ok(m.group(2), mo, ref, cover):
            continue                     # 'dec-31': a day, already handled by the date rules
        if m.group(2):
            y = _year(m.group(2), ref)
        else:
            y = ref.year if mo <= ref.month else ref.year - 1
            if cover and cover[0] and cover[1]:
                a, b = month_range(y, mo)
                tries = [y, y - 1, y - 2]
                for yy in tries:
                    a, b = month_range(yy, mo)
                    if a >= cover[0] and b <= cover[1] + dt.timedelta(days=31):
                        y = yy
                        break
        out.append(month_range(y, mo))
    return out


# ------------------------------------------------------------------ intents
# (intent, weight, regex)  - highest total weight wins
RULES = [
    ("help", 5, r"\bhelp\b|what can (i|you) ask|what can you do|examples?\b|kya puch"),
    ("summary", 4, r"\bsummary\b|\boverview\b|how is (my |the )?business|how are we doing|business kaisa|kaisa chal|health|\bposition\b|\bsnapshot\b|\bdashboard\b|brief me"),
    ("cash_bank", 4, r"\bhow much money\b|\bmoney (do|have)\b|\bmoney i have\b|\bfunds?\b|\bliquidity\b|\bpaisa\b|\bpaise\b|\bcash in hand\b|\bcash balance\b|\bbank balance\b|\bbalance in bank\b|\bin (the )?bank\b|\bbank mein\b|\bbank me\b|\bcash and bank\b|\bbank and cash\b|\bliquid\b|\bkitna paisa\b|\bavailable money\b|\bmoney available\b|\bnakad\b|\bnaqad\b|\bhaath (mein|me|main)\b|\bkitna cash\b|\bcash kitna\b|\bpetty cash\b|\bcash in bank\b"),
    ("cash_bank", 2, r"\bcash\b|\bbank\b|\bbanks\b"),
    ("fds", 5, r"\bfds?\b|\bfixed deposits?\b|\bfdrs?\b|\bterm deposits?\b|\bmargin money\b"),
    ("deposits", 5, r"\bemd\b|\bearnest\b|\bsecurity deposits?\b|\btender deposits?\b|\bdeposits?\b"),
    ("receivables", 4, r"\breceivables?\b|\bdebtors?\b|\bowes? (me|us)\b|\bowed to (me|us)\b|\bto (be )?receive\b|\bto collect\b|\boutstanding from\b|\bcustomers? owe\b|\blena hai\b|\blene hai\b|\bleni hai\b|\bbakaya\b|\bdues? from\b|\bpending from\b|\bmarket (outstanding|se)\b|\bwho owes\b|\bwith (the )?customers\b|\bin (the )?market\b|\bmarket mein\b|\bcustomers? ke paas\b"),
    ("payables", 4, r"\bpayables?\b|\bcreditors?\b|\b(i|we) owe\b|\bdo (i|we) owe\b|\bowe to\b|\bhave to pay\b|\bneed to pay\b|\bto pay\b|\bdena hai\b|\bdene hai\b|\bdeni hai\b|\bsuppliers?\b|\bvendors?\b|\bdues? to\b|\bpending payments?\b|\bwe have to give\b|\budhar dena\b"),
    ("customer_adv", 6, r"\badvances? (from|received from) customers?\b|\bcustomer advances?\b|\bcredit balance customers?\b|\badvance received\b"),
    ("supplier_adv", 6, r"\badvances? (to|paid to|given to) (suppliers?|vendors?|creditors?)\b|\bsupplier advances?\b"),
    ("pipeline", 6, r"\bpipeline\b|\border book\b|\borders? in hand\b|\bpending orders?\b|\bupcoming (work|billing|projects?)\b|\btenders? (in hand|pipeline|pending|value)\b|\bunbilled\b|\bwork in hand\b|\bbacklog\b"),
    ("sales", 4, r"\bsales?\b|\bsold\b|\bselling\b|\bturnover\b|\brevenue\b|\bbikri\b|\bbiki\b|\bbecha\b|\bbilling\b|\binvoic(e|ed|es|ing)\b|\btop ?line\b"),
    ("purchases", 4, r"\bpurchases?\b|\bpurchased\b|\bbought\b|\bbuying\b|\bkharid\w*\b|\bmaal liya\b|\bprocurement\b"),
    ("collections", 6, r"\bcollections?\b|\bcollected\b|\breceived\b|\breceipts?\b|\bvasooli\b|\bwasooli\b|\brecovery\b|\bpayments? received\b|\bmoney came\b|\bkitna aaya\b|\baaya\b|\bincoming\b|\bmoney in\b|\binflows?\b"),
    ("payments", 5, r"\bpayments? (made|done|given)\b|\bpaid\b|\bhow much (did|have) (i|we) pay\b|\bpayments? to\b|\bmoney went\b|\bkitna gaya\b|\bgaya\b|\boutflows?\b|\boutgoing\b|\bmoney out\b|\bpayments?\b"),
    ("expenses", 5, r"\bexpenses?\b|\bexpenditure\b|\bkharcha\b|\bkharche\b|\bspent\b|\bspend(ing)?\b|\bcosts?\b|\boverheads?\b|\bindirect\b"),
    ("profit", 5, r"\bprofit\b|\bp ?and ?l\b|\bp ?l\b|\bpnl\b|\bmargin\b|\bmunafa\b|\bmunafaa\b|\bfayda\b|\bfaayda\b|\bnet income\b|\bearning\b|\bloss\b|\bbottom ?line\b"),
    ("loans_taken", 5, r"\bloans? taken\b|\bborrow\w*\b|\bloans? (from|payable)\b|\bdebt\b|\bunsecured loans?\b|\bsecured loans?\b|\budhar liya\b|\bloan liya\b|\bod\b|\boverdraft\b|\bloans?\b"),
    ("loans_given", 6, r"\bloans? (given|to)\b|\badvances? given\b|\bloans and advances\b|\blent\b|\budhar diya\b|\bloan diya\b|\bwho owes me loan\b"),
    ("investments", 6, r"\binvestments?\b|\binvested\b|\bshares\b"),
    ("taxes", 5, r"\bgst\b|\btax(es)?\b|\btds\b|\bcgst\b|\bsgst\b|\bigst\b|\bitc\b|\binput credit\b|\bgovernment dues\b|\bgovt dues\b|\bcess\b"),
    ("overdue", 6, r"\boverdue\b|\bpending (since|for)\b|\bolder than\b|\bmore than \d+ days\b|\bageing\b|\baging\b|\blong pending\b|\bstuck\b|\bnot paid\b|\bdelayed\b"),
    ("fixed_assets", 5, r"\bfixed assets?\b|\bcapex\b|\bvehicles?\b|\bmachinery\b"),
    ("networth", 5, r"\bnet worth\b|\bnetworth\b|\bnet position\b|\bnet cash\b|\bfree cash\b|\bsurplus\b"),
    ("party", 3, r"\bbalance of\b|\bledger\b|\baccount of\b|\bstatement\b|\bka balance\b|\bki balance\b|\bka hisab\b|\bhisaab\b|\bhisab\b"),
]
TOP_RE = re.compile(r"\b(top|biggest|largest|highest|major|main|maximum|max|sabse bade?|bade)\b(?:\s+(\d{1,2}))?")
NUM_RE = re.compile(r"\btop\s+(\d{1,2})\b|\b(\d{1,2})\s+(?:biggest|largest|top)\b")
COMPARE_RE = re.compile(r"\b(vs|versus|compare|compared|comparison|against)\b")

STOP = set("""what whats was is are the a an of to for in on at by my our me us we i you your how much many
do does did have has had can could tell show give list please kindly balance balances total amount current
now today yesterday this last month week year fy quarter till date so far since from between and with who
which whom owe owes owed outstanding due dues pending money rs inr lakh lakhs crore crores cr amount value
ka ki ke hai hain kitna kitni kitne se ko mein me tha thi the batao bata bolo kya aur abhi ne
sale sales sold purchase purchases bought collection collections collected received receipt receipts
payment payments paid expense expenses spent profit loss top biggest largest highest party ledger account
statement customer customers supplier suppliers vendor vendors debtor debtors creditor creditors
receivable receivables payable payables give get got take taken would should will any all
pay paying pays dena dene deni lena lene leni stuck lying pending baki baaki hisab hisaab with from about there""".split())
CATEGORY = set("""bank cash fd fds deposit deposits sales sale purchase purchases gst tds tax taxes loan loans
interest charges account accounts expense expenses income capital reserve surplus advance advances
input output cgst sgst igst cess salary salaries rent and of the a pvt private ltd limited llp co
company enterprises enterprise india no payable receivable provision provisions paid suspense""".split())


GENERIC = set("""pvt private ltd limited llp co company and of the india bank account a c ac
enterprises enterprise electricals electrical engineering services traders trading infra industries""".split())


class Matcher:
    """Fuzzy ledger-name matcher with IDF weighting (rare words count more)."""

    def __init__(self, ledgers):
        self.items = []
        df = Counter()
        seen_names = set()
        for l in ledgers:
            key = (l["name"], l["company"])
            if key in seen_names:
                continue
            seen_names.add(key)
            toks = words(l["name"])
            if not toks:
                continue
            self.items.append((l, toks))
            for w in set(toks):
                df[w] += 1
        n = max(1, len(self.items))
        self.idf = {w: math.log(1 + n / c) for w, c in df.items()}
        self.vocab = list(df)

    def match(self, text, k=4):
        qn = norm(text)
        qt = [w for w in words(text) if w not in STOP or w in ("hdfc",)]
        if not qt:
            return []
        qset = set(qt)
        res = []
        meaningful = [q for q in qt if q not in CATEGORY and len(q) >= 3]
        for l, toks in self.items:
            wt = lambda w: self.idf.get(w, 1) * (0.3 if w in GENERIC else 1.0)
            W = sum(wt(w) for w in toks)
            got, distinctive = 0.0, False
            qhit = set()
            for w in toks:
                hit = 0.0
                if w in qset:
                    hit = 1.0
                elif len(w) >= 4:
                    for q in qt:
                        if len(q) >= 4 and q[0] == w[0]:
                            r = difflib.SequenceMatcher(None, q, w).ratio()
                            lim = 0.8 if min(len(q), len(w)) >= 6 else 0.86
                            if r >= lim or (len(q) >= 5 and w.startswith(q)):
                                hit = max(hit, r if r >= lim else 0.9)
                                qhit.add(q)
                if w in qset:
                    qhit.add(w)
                if hit:
                    got += wt(w) * hit
                    if w not in CATEGORY and (len(w) >= 3 or w.isdigit()):
                        distinctive = True
            if not distinctive:
                continue
            score = got / W
            if meaningful:
                qcov = len([q for q in meaningful if q in qhit]) / len(meaningful)
                score = 0.55 * score + 0.45 * qcov
            full = " ".join(toks)
            if re.search(r"\b" + re.escape(full) + r"\b", " ".join(words(qn))):
                score += 0.5
            if score >= 0.45:
                res.append((round(score, 3), l))
        res.sort(key=lambda x: (-x[0], -abs(x[1]["closing"])))
        return res[:k]


# ------------------------------------------------------------------ Ollama (optional)
_OLLAMA = {"checked": 0, "ok": False, "model": ""}


def ollama_status(cfg=None):
    import time
    cfg = cfg or {}
    if str(cfg.get("ollama", "auto")).lower() in ("off", "no", "false", "0"):
        return {"ok": False, "model": "", "reason": "disabled in config.json"}
    if time.time() - _OLLAMA["checked"] < 60:
        return dict(_OLLAMA)
    _OLLAMA["checked"] = time.time()
    try:
        url = cfg.get("ollama_url", "http://127.0.0.1:11434")
        import outbound
        with outbound.urlopen("ollama", url + "/api/tags", timeout=0.6) as r:
            tags = json.loads(r.read().decode("utf-8"))
        models = [m.get("name") for m in tags.get("models", []) if m.get("name")]
        want = cfg.get("ollama_model") or ""
        _OLLAMA["model"] = want if want in models else (models[0] if models else "")
        _OLLAMA["ok"] = bool(_OLLAMA["model"])
    except Exception:
        _OLLAMA["ok"] = False
        _OLLAMA["model"] = ""
    return dict(_OLLAMA)


INTENT_LIST = ["cash_bank", "fds", "deposits", "receivables", "payables", "customer_adv", "supplier_adv",
               "pipeline", "sales", "purchases", "collections", "payments", "expenses", "profit",
               "loans_taken", "loans_given", "investments", "taxes", "overdue", "fixed_assets",
               "networth", "summary", "party"]


def ollama_classify(q, cfg=None):
    st = ollama_status(cfg)
    if not st["ok"]:
        return None
    url = (cfg or {}).get("ollama_url", "http://127.0.0.1:11434")
    prompt = ("You convert a business owner's question about his accounts into JSON. "
              "Reply with JSON only: {\"intent\": one of " + json.dumps(INTENT_LIST) +
              ", \"period\": short English time phrase like 'last month' or 'today' or '' , "
              "\"party\": customer/supplier/ledger name mentioned or ''}.\nQuestion: " + q)
    body = json.dumps({"model": st["model"], "prompt": prompt, "stream": False, "format": "json",
                       "options": {"temperature": 0}}).encode("utf-8")
    try:
        req = urllib.request.Request(url + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        import outbound
        with outbound.urlopen("ollama", req, timeout=25) as r:
            out = json.loads(r.read().decode("utf-8"))
        j = json.loads(out.get("response", "{}"))
        if j.get("intent") in INTENT_LIST:
            return {"intent": j["intent"], "period": str(j.get("period") or ""),
                    "party": str(j.get("party") or ""), "model": st["model"]}
    except Exception:
        return None
    return None


# ------------------------------------------------------------------ answering
def _rows(arr, n=6, key="amount"):
    return [{"label": x["name"], "value": x[key], "fmt": inr(x[key])} for x in arr[:n]]


def _n_from(q, default=5):
    m = NUM_RE.search(norm(q))
    if m:
        return max(1, min(25, int(m.group(1) or m.group(2))))
    return default


def detect(q):
    t = " " + norm(q) + " "
    score = Counter()
    for intent, w, pat in RULES:
        if re.search(pat, t):
            score[intent] += w
    # disambiguation
    if score["collections"] and re.search(r"\b(to be|yet to|pending|due) (be )?(received|collected)\b|\bto collect\b|\bto receive\b", t):
        score["receivables"] += 8
    if score["payments"] and re.search(r"\b(to be|yet to|pending) (be )?paid\b|\bhave to pay\b|\bto pay\b", t):
        score["payables"] += 8
    if score["sales"] and score["collections"] and "sale" in t and "received" not in t and "collection" not in t:
        score["collections"] -= 3
    if score["cash_bank"] and re.search(r"\bcustomers?\b|\bdebtors?\b|\bmarket\b|\bclients?\b", t) and not score["collections"]:
        score["receivables"] += 6
    if score["cash_bank"] and (score["collections"] >= 6 or score["payments"] >= 5):
        score["cash_bank"] -= 3
    if score["loans_given"] and score["loans_taken"]:
        score["loans_taken"] -= 5
    if score["overdue"] and score["payables"] and not score["receivables"]:
        score["overdue_pay"] = score["overdue"] + 1
    if score["fds"] and score["deposits"]:
        score["deposits"] -= 5
    if score["expenses"] and score["profit"] and "profit" not in t:
        score["profit"] -= 2
    if score["customer_adv"]:
        score["receivables"] -= 4
    if score["supplier_adv"]:
        score["payables"] -= 4
    ranked = [(i, s) for i, s in score.most_common() if s > 0]
    return ranked


def _cover(m):
    a = m["book_from"]
    b = max([x for x in (m["book_to"], m["last_txn"]) if x], default=None)
    return (a, b)


def _period_or_book(per, m, today):
    if per:
        return per
    a, b = m["book_from"], _cover(m)[1] or today
    if a and b:
        return Period(a, b, f"{E.fy_label(a)} ({E.nice_date(a)} to {E.nice_date(b)})", "book")
    return Period(today, today, "today", "day")


def _unavailable_flow(kind_label, per, r, m, fallback=None):
    a, b = _cover(m)
    if r.get("reason") == "outside":
        msg = (f"Your loaded Tally data covers {E.nice_date(a)} to {E.nice_date(b)} "
               f"(pulled {m['pulled']}), so there is nothing for {per.label}. "
               "Fetch the latest data from Tally (Connector Panel) and ask again.")
    else:
        msg = (f"{kind_label} for {per.label} needs voucher-level (date-wise) data, but only ledger "
               "balances were fetched from Tally. Add a Day Book export (see README_NEW.txt) to unlock "
               "day-wise and month-wise answers.")
    return msg


KIND_LABEL = {"sales": "Sales", "purchases": "Purchases", "expenses": "Expenses",
              "other_income": "Other income", "collections": "Collections from customers",
              "payments": "Payments to suppliers", "receipts": "Total money received",
              "outflows": "Total money paid out"}


def answer_flow(kind, q, m, today, per):
    per0 = per
    per = _period_or_book(per, m, today)
    r = E.flow(m, kind, per.d1, per.d2)
    lab = KIND_LABEL[kind]
    out = {"intent": kind, "period": per.label}
    if not r.get("ok"):
        out["status"] = "unavailable"
        out["headline"] = f"{lab} for {per.label}: not available in the loaded data"
        out["notes"] = [_unavailable_flow(lab, per, r, m)]
        # closest real figure we do have
        bp = _period_or_book(None, m, today)
        if kind in E.PNL_BUCKETS:
            rb = E.flow(m, kind, bp.d1, bp.d2)
            if rb.get("ok"):
                out["value"], out["value_fmt"] = rb["total"], inr(rb["total"])
                out["sub"] = f"Closest available: {lab.lower()} for {bp.label}"
                out["breakdown"] = _rows(rb["rows"])
        elif kind == "collections":
            t = E.positions(m)["t"]
            out["sub"] = "Closest available: amount still to be collected from customers"
            out["value"], out["value_fmt"] = t["receivables"], inr(t["receivables"])
        elif kind == "payments":
            t = E.positions(m)["t"]
            out["sub"] = "Closest available: amount you still owe suppliers"
            out["value"], out["value_fmt"] = t["payables"], inr(t["payables"])
        return out
    out["status"] = "ok"
    out["value"], out["value_fmt"] = r["total"], inr(r["total"])
    verb = {"sales": "Sales", "purchases": "Purchases", "expenses": "Expenses",
            "other_income": "Other income", "collections": "Collected from customers",
            "payments": "Paid to suppliers", "receipts": "Money received", "outflows": "Money paid out"}[kind]
    rel = re.match(r"(this|last|today|yesterday|day before)", per.label)
    out["headline"] = f"{verb} {('in ' if per.kind in ('month', 'fy', 'book') and not rel else '')}{per.label}: {inr(r['total'])}"
    out["breakdown"] = _rows(r["rows"], 8)
    notes = []
    if r.get("count") is not None:
        notes.append(f"{r['count']} entr{'y' if r['count'] == 1 else 'ies'} from {r['source']}.")
    else:
        notes.append(f"Source: {r['source']}.")
    if r.get("clip"):
        notes.append("Note: " + r["clip"] + ".")
    if kind == "profit":
        pass
    out["notes"] = notes
    # comparison with previous equivalent period
    if COMPARE_RE.search(norm(q)) or (per0 and per0.kind == "month"):
        span = (per.d2 - per.d1).days + 1
        if per.kind == "month":
            pe = per.d1 - dt.timedelta(days=1)
            pa = dt.date(pe.year, pe.month, 1)
            plabel = pa.strftime("%B %Y")
        else:
            pe = per.d1 - dt.timedelta(days=1)
            pa = pe - dt.timedelta(days=span - 1)
            plabel = f"{E.nice_date(pa)} to {E.nice_date(pe)}"
        rp = E.flow(m, kind, pa, pe)
        if rp.get("ok") and rp["total"]:
            ch = (r["total"] - rp["total"]) / abs(rp["total"]) * 100
            out["compare"] = {"label": plabel, "value": rp["total"], "fmt": inr(rp["total"]),
                              "change_pct": round(ch, 1)}
    return out


def answer_party(q, m, today, per, matches):
    sc, l = matches[0]
    b = l["bucket"]
    dr = -l["closing"]
    name = l["name"]
    out = {"intent": "party", "status": "ok", "party": name}
    if b == "receivables":
        if dr >= 0:
            out["headline"] = f"{name} owes you {inr(dr)}"
        else:
            out["headline"] = f"{name} has a credit balance of {inr(-dr)} (advance received / excess billing) - nothing is due from them"
    elif b == "payables":
        if dr <= 0:
            out["headline"] = f"You owe {name} {inr(-dr)}"
        else:
            out["headline"] = f"{name} has a debit balance of {inr(dr)} - you have paid them in advance"
    elif b in ("bank", "cash", "deposits"):
        out["headline"] = f"{name} balance: {inr(dr)}" + (" (overdrawn)" if dr < 0 else "")
    elif b == "loans_received":
        out["headline"] = f"Loan from {name}: {inr(-dr)} outstanding" if dr <= 0 else f"{name}: debit balance {inr(dr)}"
    elif b in ("loans_given", "investments"):
        out["headline"] = (f"{name}: {inr(dr)} given / invested, outstanding" if dr >= 0
                           else f"{name}: credit balance {inr(-dr)}")
    elif b in E.PNL_BUCKETS:
        mv = l["closing"] - l["opening"]
        v = mv if b in ("sales", "other_income") else -mv
        out["headline"] = f"{name}: {inr(v)} for the books period"
    else:
        out["headline"] = f"{name}: {inr(abs(dr))} {'Dr' if dr >= 0 else 'Cr'}"
    val = abs(dr) if b not in E.PNL_BUCKETS else abs(l["closing"] - l["opening"])
    out["value"], out["value_fmt"] = round(val), inr(val)
    out["sub"] = f"Ledger under '{l['parent']}'" + (f" - {l['company']}" if len(m["companies"]) > 1 else "")
    out["breakdown"] = [
        {"label": "Opening balance", "value": round(abs(l["opening"])),
         "fmt": inr(abs(l["opening"])) + (" Dr" if l["opening"] < 0 else " Cr" if l["opening"] > 0 else "")},
        {"label": "Closing balance", "value": round(abs(l["closing"])),
         "fmt": inr(abs(l["closing"])) + (" Dr" if l["closing"] < 0 else " Cr" if l["closing"] > 0 else "")},
        {"label": "Change during the period", "value": round(l["closing"] - l["opening"]),
         "fmt": inr(abs(l["closing"] - l["opening"])) + (" Dr" if l["closing"] - l["opening"] < 0 else " Cr")},
    ]
    tx = [x for x in m["lines"] if x["ledger"] == name and x["company"] == l["company"]]
    if per:
        tx = [x for x in tx if E.ds(per.d1) <= x["date"] <= E.ds(per.d2)]
    if tx:
        out["table"] = {"cols": ["Date", "Type", "Amount"],
                        "rows": [[E.nice_date(E.d8(x["date"])), x["vtype"],
                                  inr(abs(x["amount"])) + (" Dr" if x["amount"] < 0 else " Cr")]
                                 for x in tx[-8:]]}
    others = [x for x in matches[1:] if x[0] >= sc - 0.15]
    if others:
        out["did_you_mean"] = [x[1]["name"] for x in others[:3]]
    out["notes"] = ["Balance as per Tally ledger (pulled " + m["pulled"] + ")."]
    return out


HEAD_SKIP = set("charges expenses expense gst igst cgst sgst 18 12 5 and fees a c paid of the total all".split())


def head_match(q, m, bucket):
    """Ledgers of one P&L bucket whose words appear in the question (fuzzy)."""
    qt = [w for w in words(q) if len(w) >= 4 and w not in HEAD_SKIP and w not in
          ("expense", "expenses", "spent", "spend", "much", "what", "sales", "purchase", "purchases", "this", "last", "year", "month")]
    out = []
    for l in m["ledgers"]:
        if l["bucket"] != bucket:
            continue
        for w in words(l["name"]):
            if len(w) < 4 or w in HEAD_SKIP:
                continue
            if any(q == w or difflib.SequenceMatcher(None, q, w).ratio() >= 0.8 for q in qt):
                out.append(l["name"])
                break
    return out


def answer(q, m, today=None, cfg=None, _hint=None):
    today = today or dt.date.today()
    q = (q or "").strip()
    if not q:
        return {"status": "unknown", "headline": "Type a question, e.g. 'how much money do I have?'"}
    per = parse_period(_hint["period"] if _hint and _hint.get("period") else q, today, _cover(m))
    if _hint and not _hint.get("period"):
        per = parse_period(q, today, _cover(m))
    ranked = detect(q)
    intent = ranked[0][0] if ranked else None
    if _hint:
        intent = _hint["intent"]
    P = E.positions(m)
    t = P["t"]
    matcher = Matcher(m["ledgers"])
    matches = matcher.match(_hint["party"] if _hint and _hint.get("party") else q)
    party_ok = bool(matches) and matches[0][0] >= 0.6
    generic_party_intents = (None, "party", "receivables", "payables", "cash_bank", "loans_taken",
                             "loans_given", "investments", "deposits", "fds", "overdue")
    is_top = bool(TOP_RE.search(norm(q)))
    res = None
    if intent in (None, "party") and not party_ok:
        for b, it in (("expenses", "expenses"), ("sales", "sales"), ("purchases", "purchases")):
            if head_match(q, m, b):
                intent = it
                break

    if party_ok and intent in generic_party_intents and not is_top:
        res = answer_party(q, m, today, per, matches)
    elif party_ok and intent in ("collections", "payments", "sales", "purchases", "expenses") and m["lines"]:
        # e.g. "how much did Ketak pay us last month"
        res = answer_party(q, m, today, per, matches)
    elif intent == "help":
        res = {"status": "ok", "intent": "help", "headline": "You can ask me things like:",
               "breakdown": [{"label": s, "value": 0, "fmt": ""} for s in SUGGESTIONS]}
    elif intent == "summary":
        res = {"status": "ok", "intent": "summary", "headline": f"Business snapshot - {m['company']}",
               "breakdown": [
                   {"label": "Money in bank & cash", "value": t["liquid"], "fmt": inr(t["liquid"])},
                   {"label": "Fixed deposits (net)", "value": t["fds"], "fmt": inr(t["fds"])},
                   {"label": "Customers owe you", "value": t["receivables"], "fmt": inr(t["receivables"])},
                   {"label": "You owe suppliers", "value": t["payables"], "fmt": inr(t["payables"])},
                   {"label": f"Sales ({E.fy_label(m['book_from']) if m['book_from'] else 'period'})", "value": t["sales"], "fmt": inr(t["sales"])},
                   {"label": "Profit (indicative, before stock/depreciation adj.)", "value": t["profit"], "fmt": inr(t["profit"])},
               ], "notes": ["Balances as per Tally, pulled " + m["pulled"] + "."]}
    elif intent == "cash_bank":
        tt = norm(q)
        if False:  # standing rule: cash questions always list cash in hand AND every bank (below)
            res = {"status": "ok", "intent": "cash", "headline": f"Cash in hand: {inr(t['cash'])}",
                   "value": t["cash"], "value_fmt": inr(t["cash"]), "breakdown": _rows(P["cash"])}
        else:
            res = {"status": "ok", "intent": "cash_bank",
                   "headline": f"You have {inr(t['liquid'])} in bank and cash",
                   "value": t["liquid"], "value_fmt": inr(t["liquid"]),
                   "sub": f"Plus {inr(t['fds'])} in fixed deposits (net) = {inr(t['liquid_plus_fd'])} readily available",
                   "breakdown": _rows(P["banks"]) + [{"label": "Cash in hand", "value": t["cash"], "fmt": inr(t["cash"])},
                                                     {"label": "Fixed deposits (net)", "value": t["fds"], "fmt": inr(t["fds"])}],
                   "notes": [f"Not counted as cash: tender EMD / security deposits {inr(t['emd'])}."
                             if t["emd"] else "", "Balances as per Tally, pulled " + m["pulled"] + "."]}
            if t["bank_od"]:
                res["notes"].insert(0, f"Includes overdrawn bank balance(s) of {inr(t['bank_od'])}.")
    elif intent == "fds":
        pos = [x for x in P["fds"] if x["amount"] > 0]
        neg = [x for x in P["fds"] if x["amount"] < 0]
        res = {"status": "ok", "intent": "fds", "headline": f"Fixed deposits: {inr(t['fds'])} (net, {len(P['fds'])} FD ledgers)",
               "value": t["fds"], "value_fmt": inr(t["fds"]), "breakdown": _rows(pos, 8),
               "notes": [f"{len(neg)} FD ledger(s) show a credit balance of {inr(-sum(x['amount'] for x in neg))} - likely closed FDs; check in Tally."] if neg else []}
    elif intent == "deposits":
        res = {"status": "ok", "intent": "deposits", "headline": f"Tender EMD / security deposits: {inr(t['emd'])}",
               "value": t["emd"], "value_fmt": inr(t["emd"]), "breakdown": _rows(P["emd"]) + _rows(P["other_deposits"]),
               "notes": [f"Other deposits given: {inr(t['other_deposits'])}. FDs are separate: {inr(t['fds'])}."]}
    elif intent in ("receivables", "overdue") and not (intent == "overdue" and ranked and any(i == "overdue_pay" for i, _ in ranked)):
        if intent == "overdue":
            ag = E.aging(m)
            if ag:
                r = ag["receivables"]
                res = {"status": "ok", "intent": "overdue", "headline": f"Overdue from customers (over 30 days): {inr(r['overdue'])}",
                       "value": r["overdue"], "value_fmt": inr(r["overdue"]),
                       "breakdown": [{"label": k, "value": v, "fmt": inr(v)} for k, v in r["buckets"].items()],
                       "table": {"cols": ["Customer", "Total due", "Over 30 days"],
                                 "rows": [[p["name"], inr(p["total"]), inr(p["overdue"])] for p in r["parties"][:8]]},
                       "notes": ["Aging as on " + ag["as_on"] + " - " + ag["method"] + "."]}
            else:
                res = {"status": "unavailable", "intent": "overdue",
                       "headline": "Overdue / aging is not available in the loaded data",
                       "value": t["receivables"], "value_fmt": inr(t["receivables"]),
                       "sub": "Closest available: total due from customers (all ages)",
                       "breakdown": _rows(P["debtors"]),
                       "notes": ["Aging needs invoice dates. The connector skips bill-wise data (it can crash Tally), and no "
                                 "Day Book export is loaded. Add one (README_NEW.txt) and the tool computes aging automatically."]}
        else:
            n = _n_from(q, 6 if not is_top else 5)
            res = {"status": "ok", "intent": "receivables",
                   "headline": (f"Top {n} customers who owe you" if is_top else f"Customers owe you {inr(t['receivables'])}"),
                   "value": t["receivables"], "value_fmt": inr(t["receivables"]),
                   "sub": f"{len(P['debtors'])} customers with a balance due",
                   "breakdown": _rows(P["debtors"], n),
                   "notes": [f"Separately, {len(P['customer_advances'])} customer(s) have paid you in advance / have credit balances of "
                             f"{inr(t['customer_advances'])} (" + ", ".join(x['name'] + ' ' + inr(x['amount']) for x in P['customer_advances'][:3]) +
                             "). Net of these advances: " + inr(t['receivables_net']) + "."] if P["customer_advances"] else []}
    elif intent in ("payables", "overdue_pay") or (intent == "overdue"):
        if intent != "payables" and E.aging(m):
            ag = E.aging(m)["payables"]
            res = {"status": "ok", "intent": "overdue_pay", "headline": f"Supplier dues older than 30 days: {inr(ag['overdue'])}",
                   "value": ag["overdue"], "value_fmt": inr(ag["overdue"]),
                   "breakdown": [{"label": k, "value": v, "fmt": inr(v)} for k, v in ag["buckets"].items()]}
        else:
            n = _n_from(q, 6 if not is_top else 5)
            res = {"status": "ok", "intent": "payables",
                   "headline": (f"Top {n} suppliers you owe" if is_top else f"You owe suppliers {inr(t['payables'])}"),
                   "value": t["payables"], "value_fmt": inr(t["payables"]),
                   "sub": f"{len(P['creditors'])} suppliers / creditors with a balance",
                   "breakdown": _rows(P["creditors"], n),
                   "notes": ([f"You have also paid {inr(t['supplier_advances'])} in advance to {len(P['supplier_advances'])} supplier(s)."] if P["supplier_advances"] else []) +
                            [f"Other dues not included above: loans taken {inr(t['loans_taken'])}, net GST/taxes payable {inr(t['tax_net'])}."]}
    elif intent == "customer_adv":
        res = {"status": "ok", "intent": "customer_adv", "headline": f"Advances / credit balances from customers: {inr(t['customer_advances'])}",
               "value": t["customer_advances"], "value_fmt": inr(t["customer_advances"]), "breakdown": _rows(P["customer_advances"])}
    elif intent == "supplier_adv":
        res = {"status": "ok", "intent": "supplier_adv", "headline": f"Advances paid to suppliers: {inr(t['supplier_advances'])}",
               "value": t["supplier_advances"], "value_fmt": inr(t["supplier_advances"]), "breakdown": _rows(P["supplier_advances"])}
    elif intent == "pipeline":
        pl = E.pipeline()
        if pl and pl["rows"]:
            res = {"status": "ok", "intent": "pipeline", "headline": f"Pipeline: {inr(pl['total'])} across {len(pl['rows'])} projects",
                   "value": pl["total"], "value_fmt": inr(pl["total"]),
                   "sub": f"Probability-weighted: {inr(pl['weighted'])}", "breakdown": _rows(pl["rows"])}
        else:
            res = {"status": "unavailable", "intent": "pipeline", "headline": "Pipeline is not recorded in Tally",
                   "notes": ["Tally only has billed transactions; orders / tenders not yet billed are not in the ledgers.",
                             "To track it, fill pipeline.csv in the tool folder (project, client, value, stage, expected_date, probability) "
                             "- the dashboard and this Q&A will pick it up automatically.",
                             f"Related figures you do have: money due from customers {inr(t['receivables'])}; "
                             f"tender EMD / security deposits locked {inr(t['emd'])}."]}
    elif intent in ("sales", "purchases", "expenses", "collections", "payments"):
        kind = intent
        if intent == "collections" and not re.search(r"customer|debtor|party|client|collect|vasooli|wasooli|recovery", norm(q)):
            kind = "receipts" if m["has_cash_txns"] else "collections"
        if intent == "payments" and not re.search(r"supplier|vendor|creditor|party", norm(q)):
            kind = "outflows" if m["has_cash_txns"] else "payments"
        heads = head_match(q, m, kind) if kind in E.PNL_BUCKETS else []
        res = answer_flow(kind, q, m, today, per)
        if heads and res.get("status") == "ok":
            pr = _period_or_book(per, m, today)
            fr = E.flow(m, kind, pr.d1, pr.d2)
            rows = [r for r in fr.get("rows", []) if r["name"] in heads]
            tot = sum(r["amount"] for r in rows)
            nm = " / ".join(heads[:3])
            res.update({"headline": f"{nm} {('in ' + pr.label) if pr.kind != 'book' else 'for ' + pr.label}: {inr(tot)}",
                        "value": tot, "value_fmt": inr(tot), "breakdown": _rows(rows, 8),
                        "sub": f"{tot / res['value'] * 100:.1f}% of all {KIND_LABEL[kind].lower()} ({res['value_fmt']})" if res.get("value") else ""})
            intent = kind
        elif intent == "expenses" and res.get("status") == "ok" and res.get("breakdown"):
            res["headline"] = res["headline"].replace("Expenses", "Expenses (indirect + direct, excl. purchases)")
    elif intent == "profit":
        p0 = _period_or_book(per, m, today)
        rs = {k: E.flow(m, k, p0.d1, p0.d2) for k in ("sales", "other_income", "purchases", "expenses")}
        if all(r.get("ok") for r in rs.values()):
            v = {k: r["total"] for k, r in rs.items()}
            pr = v["sales"] + v["other_income"] - v["purchases"] - v["expenses"]
            res = {"status": "ok", "intent": "profit", "period": p0.label,
                   "headline": f"{'Profit' if pr >= 0 else 'Loss'} for {p0.label}: {inr(pr)}",
                   "value": pr, "value_fmt": inr(pr),
                   "sub": f"Margin {pr / v['sales'] * 100:.1f}% of sales" if v["sales"] else "",
                   "breakdown": [{"label": "Sales", "value": v["sales"], "fmt": inr(v["sales"])},
                                 {"label": "Other income", "value": v["other_income"], "fmt": inr(v["other_income"])},
                                 {"label": "Less: purchases", "value": -v["purchases"], "fmt": "-" + inr(v["purchases"])},
                                 {"label": "Less: expenses", "value": -v["expenses"], "fmt": "-" + inr(v["expenses"])}],
                   "notes": ["Indicative profit from ledger totals - before closing-stock, depreciation and tax provisions, which are not in the pulled data."]}
        else:
            bad = next(r for r in rs.values() if not r.get("ok"))
            res = {"status": "unavailable", "intent": "profit", "period": p0.label,
                   "headline": f"Profit for {p0.label}: not available in the loaded data",
                   "value": t["profit"], "value_fmt": inr(t["profit"]),
                   "sub": f"Closest available: indicative profit for the books period ({E.fy_label(m['book_from'])})",
                   "notes": [_unavailable_flow("Profit", p0, bad, m)]}
    elif intent == "loans_taken":
        res = {"status": "ok", "intent": "loans_taken", "headline": f"Loans taken (outstanding): {inr(t['loans_taken'])}",
               "value": t["loans_taken"], "value_fmt": inr(t["loans_taken"]), "breakdown": _rows([x for x in P["loans_taken"] if x["amount"]])}
    elif intent == "loans_given":
        res = {"status": "ok", "intent": "loans_given", "headline": f"Loans & advances given (outstanding): {inr(t['loans_given'])}",
               "value": t["loans_given"], "value_fmt": inr(t["loans_given"]), "sub": f"{len(P['loans_given'])} parties",
               "breakdown": _rows(P["loans_given"], _n_from(q, 6))}
    elif intent == "investments":
        res = {"status": "ok", "intent": "investments", "headline": f"Investments: {inr(t['investments'])}",
               "value": t["investments"], "value_fmt": inr(t["investments"]), "breakdown": _rows(P["investments"])}
    elif intent == "taxes":
        res = {"status": "ok", "intent": "taxes",
               "headline": (f"Net GST / duties payable: {inr(t['tax_net'])}" if t["tax_net"] >= 0 else f"Net GST / duties credit: {inr(-t['tax_net'])}"),
               "value": t["tax_net"], "value_fmt": inr(t["tax_net"]),
               "breakdown": [{"label": "Output tax & duties (payable)", "value": t["tax_payable"], "fmt": inr(t["tax_payable"])},
                             {"label": "Input tax credit (ITC)", "value": t["tax_credit"], "fmt": inr(t["tax_credit"])}] +
                            _rows([x for x in P["taxes"] if x["amount"] > 0], 4),
               "notes": ["From the 'Duties & Taxes' ledgers. TDS / advance tax / IT provision ledgers under other groups are not included."]}
    elif intent == "fixed_assets":
        res = {"status": "ok", "intent": "fixed_assets", "headline": f"Fixed assets (book value): {inr(t['fixed_assets'])}",
               "value": t["fixed_assets"], "value_fmt": inr(t["fixed_assets"]), "breakdown": _rows(P["fixed_assets"])}
    elif intent == "networth":
        net = t["liquid"] + t["fds"] + t["receivables"] - t["payables"] - t["loans_taken"] - max(t["tax_net"], 0)
        res = {"status": "ok", "intent": "networth", "headline": f"Net liquid position: {inr(net)}",
               "value": net, "value_fmt": inr(net),
               "sub": "Bank + cash + FDs + receivables - payables - loans taken - net GST payable",
               "breakdown": [{"label": "Bank & cash", "value": t["liquid"], "fmt": inr(t["liquid"])},
                             {"label": "Fixed deposits", "value": t["fds"], "fmt": inr(t["fds"])},
                             {"label": "Receivables", "value": t["receivables"], "fmt": inr(t["receivables"])},
                             {"label": "Less payables", "value": -t["payables"], "fmt": "-" + inr(t["payables"])},
                             {"label": "Less loans taken", "value": -t["loans_taken"], "fmt": "-" + inr(t["loans_taken"])},
                             {"label": "Less net GST payable", "value": -max(t["tax_net"], 0), "fmt": "-" + inr(max(t["tax_net"], 0))}],
               "notes": [f"Customer advances of {inr(t['customer_advances'])} are not deducted; if they are real liabilities the net position is {inr(net - t['customer_advances'])}."] if t["customer_advances"] else []}
    elif party_ok:
        res = answer_party(q, m, today, per, matches)

    if res is None:
        if not _hint:
            h = ollama_classify(q, cfg)
            if h:
                r2 = answer(q, m, today, cfg, _hint=h)
                r2["engine"] = "rules + local AI (" + h["model"] + ")"
                return r2
        res = {"status": "unknown", "intent": None,
               "headline": "Sorry, I didn't catch that.",
               "notes": ["Try one of the examples below, or name a customer / supplier / bank, e.g. 'balance of HDFC Bank'."]}
        if matches:
            res["did_you_mean"] = [x[1]["name"] for x in matches[:3]]
    res.setdefault("engine", "rules (offline)")
    res["q"] = q
    res["notes"] = [n for n in res.get("notes", []) if n]
    if per and "period" not in res:
        res["period"] = per.label
    res["followups"] = FOLLOWUPS.get(res.get("intent"), FOLLOWUPS[None])
    return res


SUGGESTIONS = [
    "How much money do I have?", "How much do I owe?", "Who owes me money?",
    "What is in the pipeline?", "What was the sale last month?", "What was the collection today?",
    "Collections this week", "Sales this FY", "Top 5 debtors", "Top 5 creditors",
    "What is my profit?", "Expenses this year", "How much are my FDs?", "GST payable",
    "Overdue from customers", "Balance of HDFC Bank", "Kitna paisa hai bank mein?", "Business summary",
]
FOLLOWUPS = {
    None: ["How much money do I have?", "Who owes me money?", "How much do I owe?", "Business summary"],
    "cash_bank": ["How much are my FDs?", "How much do I owe?", "Net position"],
    "receivables": ["Top 5 debtors", "Overdue from customers", "Advances from customers"],
    "payables": ["Top 5 creditors", "Loans taken", "GST payable"],
    "sales": ["What is my profit?", "Top 5 debtors", "Purchases this FY"],
    "collections": ["Who owes me money?", "Collections this week", "Payments this month"],
    "receipts": ["Who owes me money?", "Collections this week", "Payments this month"],
    "profit": ["Expenses this year", "Sales this FY", "Business summary"],
    "party": ["Top 5 debtors", "Top 5 creditors", "How much money do I have?"],
}


# ------------------------------------------------------------------ billed item questions (v3.3)
# "what sold most", "top items", "how much of <item> did we sell", "kya bika",
# "what did we buy most". Answered from the item lines ON INVOICES (as billed),
# never from stock. Used by qa3 / item_sales.
ITEM_RE = re.compile(
    r"\b(items?|products?|skus?|stock ?items?|maal|cheeze?n?|cheez|saman|samaan)\b"
    r"|\bwhat (all )?(did|do|have|has) (we|i|you|they) (sell|sold|buy|bought|purchase|purchased)\b"
    r"|\bwhat (all )?(sold|sells|sell|we sold|we bought|was sold|was bought|got sold)\b"
    r"|\b(best|top|least|worst|slow|fast|highest|lowest)[- ]?(selling|sellers?|moving|movers?)\b"
    r"|\b(sold|sell|sells|bought|buy|purchased|bika|biki|bike|becha|kharida)\s+(the\s+)?(most|least|maximum|minimum|max|min|zyada|jyada|kam)\b"
    r"|\b(most|least|zyada|jyada|kam|sabse)\s+(sold|bika|biki|becha|bought|kharida|selling)\b"
    r"|\bhow (much|many)\b.*\bof\b.*\b(did|do|have|has) (we|i|they) (sell|sold|buy|bought|purchase|purchased)\b"
    r"|\bkya (kya )?(bika|biki|becha|kharida|sell|bech)\b|\bkaun ?sa (item|maal|product)\b|\bkitna (maal|quantity)\b")
# weaker hints: only an item question when an item name also matches
ITEM_WEAK_RE = re.compile(r"\bhow (much|many)( units| qty| quantity| pieces| nos)? of\b|\b(qty|quantity|quantities|units|goods)\b"
                          r"|\b(sell|sold|bought|purchased|bika|becha|kharida)\b")
# account questions are never item questions ("XYZ Products balance")
ITEM_NOT_RE = re.compile(r"\b(balance|owes?|owed|outstanding|ledger|statement|paid|payments?|received|receipts?|collections?|"
                         r"advances?|dues?|hisa+b|overdue|expenses?|profit|cash|bank)\b")
ITEM_PURCHASE_RE = re.compile(r"\b(buy|bought|buying|purchases?|purchased|kharid\w*|procure\w*|suppliers?|vendors?|maal liya)\b")
ITEM_SALE_RE = re.compile(r"\b(customers?|clients?|buyers?|parties|sell|sold|selling|sales?|bika|biki|becha|bikri)\b")
ITEM_LEAST_RE = re.compile(r"\b(least|lowest|slowest|bottom|minimum|min|worst|slow[- ]?moving|kam|sabse kam|fewest)\b")
ITEM_QTY_RE = re.compile(r"\b(qty|quantity|quantities|units|pieces|pcs|nos|volume|by count|kitne)\b")
ITEM_PARTY_RE = re.compile(r"\b(which|what|kaun ?sa|kis)\s+(customers?|clients?|buyers?|party|parties|suppliers?|vendors?)\b"
                           r"|\bwho (bought|buys|purchased|took|ordered)\b|\b(customer|client|party|supplier|vendor)[- ]?wise\b"
                           r"|\bby (customer|client|party|supplier|vendor)s?\b|\b(customers?|clients?|suppliers?|vendors?) (of|for)\b|\bfrom whom\b|\bkis(ne| se)\b")
ITEM_MONTH_RE = re.compile(r"\bmonth[- ]?(wise|by[- ]month)\b|\bmonthly\b|\b(best|worst|top|highest|lowest) months?\b|\bkis mahine\b|\bmahine (wise|ke hisab)\b|\bper month\b|\beach month\b")
