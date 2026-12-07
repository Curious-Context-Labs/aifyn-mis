# -*- coding: utf-8 -*-
"""Masks a question before it may leave the PC for the AI fallback (WORKPLAN P4-1).

Company, party, ledger, item and person names become typed placeholders (COMPANY_1, PARTY_1, LEDGER_1, ITEM_1,
PERSON_1) by matching the masters (exact, by a distinctive word, or fuzzy). Amounts become AMOUNT_1, absolute dates
DATE_1; relative dates and period words stay ("last month", "this year"; small counts become words: "last three
months", "top ten"). When a name match is unclear the result asks "did you mean X or Y?" instead of guessing. The
placeholder -> value map stays on the PC. The masked text contains no digits except inside placeholders.
"""
import difflib
import re

KINDS = ("COMPANY", "PARTY", "LEDGER", "ITEM", "PERSON")
# words that say what kind of thing something is, not who: never enough on their own to identify a master
COMMON = set("""
a ac account accounts adv advance advances agencies agency and associates bag bank bills branch builders business
capital cash cc cgst charges client clients co company construction constructions consultants corporation creditor
creditors current customer customers debtor debtors deposit deposits direct distributors duties electricity
enterprise enterprises expense expenses exports fd fixed fixtures food foods fund furniture general gst hardware
igst imports income indirect industries infra input interest international investment investments limited liquid
llp loan loans loss ltd machinery mart mutual od office one output owner partner party payable person personal
plan plant private profit pvt purchase purchases receivable rent retail salary sales secured security services
sgst staff stock stores supplier suppliers suspense tax taxes tds term the traders trading transport travel two
unsecured vendor vendors wages
""".split())
SUFFIX = {"pvt", "private", "ltd", "limited", "llp", "a", "c", "ac", "the"}
MONTHS = r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen twenty").split()
TENS = {30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety", 100: "hundred"}

DATE_RX = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{MONTHS})\.?(?:,?\s+\d{{4}})?"
    rf"|(?:{MONTHS})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?"
    rf"|(?:{MONTHS})\.?\s*'?\d{{2,4}}"
    r"|(?:fy\s*)?(?:19|20)\d{2}\s*[-/]\s*\d{2,4}|(?:19|20)\d{2})\b", re.I)
AMOUNT_RX = re.compile(
    r"(?:₹|\brs\.?|\binr)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:lakhs?|lacs?|crores?|cr|k|l|thousand|million|mn)\b)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?|cr|k|thousand|million|mn)\b"
    r"|\b\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\b|\b\d+\.\d+\b|\b\d{3,}\b", re.I)
SMALL_RX = re.compile(r"\b\d{1,3}\b")


def norm(s):
    return " ".join(re.sub(r"[^0-9a-z]+", " ", str(s).lower()).split())


def core(s):
    t = norm(s).split()
    while t and t[-1] in SUFFIX:
        t.pop()
    return " ".join(t)


def num_word(n):
    if n <= 20:
        return WORDS[n]
    if n in TENS:
        return TENS[n]
    if n < 100:
        return TENS[n // 10 * 10] + "-" + WORDS[n % 10]
    return None


class Masker:
    def __init__(self, masters):
        """masters = {"COMPANY": [names], "PARTY": [...], "LEDGER": [...], "ITEM": [...], "PERSON": [...]}"""
        self.entries = []
        seen = set()
        for kind in KINDS:
            for name in masters.get(kind) or ():
                c = core(name)
                if not c or (kind, c) in seen:
                    continue
                seen.add((kind, c))
                toks = c.split()
                dist = {t for t in toks if len(t) >= 4 and t not in COMMON and not t.isdigit()}
                if kind == "LEDGER" and not dist and not any(t not in COMMON for t in toks if len(t) >= 3):
                    continue                    # a generic ledger ("Cash", "Rent", "Sales"): not identifying
                self.entries.append({"kind": kind, "name": name, "core": c, "n": len(toks), "dist": dist})
        self.by_core, self.by_n = {}, {}
        for e in self.entries:
            self.by_core.setdefault(e["core"], []).append(e)
            self.by_n.setdefault(e["n"], []).append(e)

    def _candidates(self, span):
        c = core(span)
        if not c:
            return [], False
        exact = self.by_core.get(c, [])
        if exact:
            return exact, True
        toks = c.split()
        out = []
        if len(toks) == 1 and len(toks[0]) >= 4 and toks[0] not in COMMON:
            out = [e for e in self.entries if toks[0] in e["dist"]]
        if not out and len(c) >= 6 and toks[0] not in COMMON:
            # a typo: same number of words, same first letter, close spelling
            for e in self.by_n.get(len(toks), ()):
                if e["dist"] and e["core"][0] == c[0]:
                    sm = difflib.SequenceMatcher(None, c, e["core"])
                    if sm.quick_ratio() >= 0.88 and sm.ratio() >= 0.88:
                        out.append(e)
        return out, False

    def mask(self, question):
        """{"masked": text, "map": {placeholder: value}, "clarify": None | {"term", "options": [names]}}"""
        q = str(question or "")
        mapping, back = {}, {}
        counters = {k: 0 for k in KINDS + ("AMOUNT", "DATE")}

        def ph(kind, value):
            key = (kind, value)
            if key not in back:
                counters[kind] += 1
                back[key] = f"{kind}_{counters[kind]}"
                mapping[back[key]] = value
            return back[key]

        # 1. names (before numbers: names may contain digits, e.g. "Plywood 18mm"); longest span first
        toks = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[A-Za-z0-9&][A-Za-z0-9&.'/-]*", q)]
        out, i, last = [], 0, 0
        while i < len(toks):
            hit = None
            for n in range(min(7, len(toks) - i), 0, -1):
                span = q[toks[i][1]:toks[i + n - 1][2]]
                cands, exact = self._candidates(span)
                names = {e["name"] for e in cands}
                if len(names) == 1 or (exact and cands):
                    hit = (n, cands[0])
                    break
                if len(names) > 1:
                    opts = sorted(names)[:3]
                    return {"masked": None, "map": {}, "clarify": {"term": span, "options": opts,
                            "question": "Did you mean " + ", ".join(opts[:-1]) + " or " + opts[-1] + "?"}}
            if hit:
                n, e = hit
                out.append(q[last:toks[i][1]])
                out.append(ph(e["kind"], e["name"]))
                last = toks[i + n - 1][2]
                i += n
            else:
                i += 1
        out.append(q[last:])
        s = "".join(out)

        # 2. absolute dates, 3. amounts, 4. small counts -> words, anything else numeric -> AMOUNT
        protect = re.compile(r"\b(?:%s)_\d+\b" % "|".join(KINDS + ("AMOUNT", "DATE")))

        def sub_outside(rx, fn, text):
            parts, pos = [], 0
            for m in protect.finditer(text):
                parts.append(rx.sub(fn, text[pos:m.start()]))
                parts.append(m.group(0))
                pos = m.end()
            parts.append(rx.sub(fn, text[pos:]))
            return "".join(parts)

        s = sub_outside(DATE_RX, lambda m: ph("DATE", m.group(0)), s)
        s = sub_outside(AMOUNT_RX, lambda m: ph("AMOUNT", m.group(0)), s)
        s = sub_outside(SMALL_RX, lambda m: num_word(int(m.group(0))) or ph("AMOUNT", m.group(0)), s)
        s = sub_outside(re.compile(r"\d+"), lambda m: ph("AMOUNT", m.group(0)), s)
        return {"masked": s, "map": mapping, "clarify": None}


def masters_from(wh, cids=None, people=()):
    """Master names from the warehouse (and the Access page's people) for the companies asked about."""
    where = f" WHERE company_id IN ({','.join(str(int(c)) for c in cids)})" if cids else ""
    m = {"COMPANY": [r[0] for r in wh.q("SELECT name FROM companies" + (where.replace("company_id", "id") if cids else ""))],
         "PARTY": [], "LEDGER": [], "ITEM": [], "PERSON": list(people)}
    for name, cat in wh.q("SELECT name, category FROM ledgers" + where):
        (m["PARTY"] if cat in ("debtors", "creditors") else m["LEDGER"]).append(name)
    try:
        m["ITEM"] = [r[0] for r in wh.q("SELECT DISTINCT item FROM inv_lines" + where)]
    except Exception:
        pass
    return m
