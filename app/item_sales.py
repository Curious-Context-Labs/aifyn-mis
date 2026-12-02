# -*- coding: utf-8 -*-
"""
item_sales.py - billed item-wise sales & purchases ("what sold most?")
=====================================================================
Figures come ONLY from the stock-item lines printed on invoices, as stored in
the warehouse table inv_lines at sync time:
    Sales (+)    and Credit Note (- = sales return)     -> kind 'S'
    Purchase (+) and Debit Note  (- = purchase return)  -> kind 'P'
Delivery / receipt notes, orders, stock journals, physical stock and
manufacturing journals are never counted. Nothing here is a stock position:
no closing stock, consumption, wastage, yield or item-wise profit, because many
companies do not maintain stock-out or Bills of Material in Tally.
If invoices for a company / period carry no item lines, the answer says so -
it never estimates item figures.
"""
import re, datetime as dt

import mis_qa as Q
import analytics as A
from analytics import _in

SALE_BASES = ("sales", "credit note")
BUY_BASES = ("purchase", "debit note")

DROP = set(Q.STOP) | set(Q.MONTHS) | set(Q.MON3) | set("""
item items product products sku skus goods stock maal cheez cheeze cheezen saman samaan
sell sells selling sold seller sellers sale sales buy buys buying bought purchase purchases purchased
most least lowest highest best worst slow slowest fast moving movers mover maximum minimum max min fewest
which what who whom customer customers client clients buyer buyers party parties supplier suppliers vendor vendors
quantity quantities qty units unit pieces pcs nos volume count much many did we do does our us
kitna kitne kitni bika biki bike becha bech kharida kharide kharid kya kaun kaunsa konsa kis kisne sabse zyada jyada kam
top bottom first month months monthly wise each per mahine mahina week year fy quarter today yesterday
this last next previous pichle pichhle current so far till date ytd mtd invoice invoices bill bills billed
of in on for by from to the a an and or vs all overall total net gross amount value rupees rs got was were has have had
sept sep wala wali wale mein me main ka ki ke se ko tak ne hua hui hue liya lia diya
""".split())


def _num_txt(x):
    """Quantity in Indian grouping, up to 3 decimals, trailing zeros trimmed."""
    x = round(float(x or 0), 3)
    neg = x < 0
    x = abs(x)
    whole = int(x)
    frac = f"{x - whole:.3f}"[1:].rstrip("0").rstrip(".")
    from mis_engine import inr_full
    return ("-" if neg else "") + inr_full(whole) + frac


def qty_txt(q, unit, mixed=False):
    if mixed:
        return f"{_num_txt(q)} (mixed units)"
    return f"{_num_txt(q)} {unit}".strip()


# ------------------------------------------------------------------ queries
def _pairs_sql(pairs):
    """[(cid, item)] -> SQL condition + args (items are never merged across companies)."""
    if not pairs:
        return "", []
    return " AND (" + " OR ".join("(company_id=? AND item=?)" for _ in pairs) + ")", [a for p in pairs for a in p]


def item_totals(an, cids, kind, d1, d2, pairs=None):
    cond, args = _pairs_sql(pairs)
    rows = an.wh.q(f"""SELECT company_id, item, SUM(qty) q, SUM(amt) a,
                         SUM(CASE WHEN amt<0 THEN -amt ELSE 0 END) ra, SUM(CASE WHEN qty<0 THEN -qty ELSE 0 END) rq,
                         COUNT(DISTINCT master_id) b, MIN(NULLIF(unit,'')) u1, MAX(NULLIF(unit,'')) u2
                       FROM inv_lines WHERE company_id IN {_in(cids)} AND kind=? AND date BETWEEN ? AND ?{cond}
                       GROUP BY company_id, item""", [kind, A.d2i(d1), A.d2i(d2)] + args)
    return [{"company_id": r["company_id"], "name": r["item"], "qty": round(r["q"] or 0, 3), "amount": round(r["a"] or 0, 2),
             "ret_amt": round(r["ra"] or 0, 2), "ret_qty": round(r["rq"] or 0, 3), "bills": r["b"],
             "unit": r["u1"] or "", "mixed": bool(r["u1"] and r["u2"] and r["u1"] != r["u2"])} for r in rows]


def party_totals(an, cids, kind, d1, d2, pairs=None):
    cond, args = _pairs_sql(pairs)
    rows = an.wh.q(f"""SELECT company_id, party, SUM(qty) q, SUM(amt) a, COUNT(DISTINCT master_id) b,
                         COUNT(DISTINCT item) ni, MIN(NULLIF(unit,'')) u1, MAX(NULLIF(unit,'')) u2
                       FROM inv_lines WHERE company_id IN {_in(cids)} AND kind=? AND date BETWEEN ? AND ?{cond}
                       GROUP BY company_id, party""", [kind, A.d2i(d1), A.d2i(d2)] + args)
    return [{"company_id": r["company_id"], "name": r["party"] or "(no party on bill)", "qty": round(r["q"] or 0, 3),
             "amount": round(r["a"] or 0, 2), "bills": r["b"], "items": r["ni"], "unit": r["u1"] or "",
             "mixed": bool(r["u1"] and r["u2"] and r["u1"] != r["u2"])} for r in rows]


def monthly(an, cids, kind, a, b, pairs=None):
    cond, args = _pairs_sql(pairs)
    got = {r[0]: (r[1] or 0, r[2] or 0) for r in an.wh.q(
        f"""SELECT date/100, SUM(amt), SUM(qty) FROM inv_lines WHERE company_id IN {_in(cids)} AND kind=? AND date BETWEEN ? AND ?{cond}
            GROUP BY date/100""", [kind, A.d2i(a), A.d2i(b)] + args)}
    out, m = [], A.month_start(a)
    while m <= b:
        ym = A.ym_of(m)
        v = got.get(ym, (0, 0))
        out.append({"ym": ym, "label": m.strftime("%b %y"), "amount": round(v[0], 2), "qty": round(v[1], 3)})
        m = A.add_months(m, 1)
    return out


def coverage(an, cids, d1, d2):
    """Per company: months in the period, how many were read from Tally with item
    lines, and whether any item line exists in the period. Status:
    'none' = never read with items, 'partial', 'ok'."""
    want = set()
    m = A.month_start(d1)
    while m <= d2:
        want.add(A.ym_of(m)); m = A.add_months(m, 1)
    out = {}
    for cid in cids:
        have = {r[0] for r in an.wh.q("SELECT ym FROM inv_months WHERE company_id=?", (cid,))} & want
        out[cid] = {"months": len(want), "read": len(have),
                    "status": "ok" if have == want else ("partial" if have else "none")}
    return out


def plain_invoices(an, cids, kind, d1, d2):
    """Invoices (Sales or Purchase vouchers, not notes) in the period with NO item
    lines - accounting-only bills whose value cannot be split by item."""
    base = "sales" if kind == "S" else "purchase"
    rows = an.wh.q(f"""SELECT v.company_id, COUNT(*),
                         SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM inv_lines i WHERE i.company_id=v.company_id AND i.master_id=v.master_id)
                             THEN 1 ELSE 0 END)
                       FROM vouchers v LEFT JOIN vtypes t ON t.company_id=v.company_id AND t.name=v.vtype
                       WHERE v.company_id IN {_in(cids)} AND v.date BETWEEN ? AND ? AND v.cancelled=0 AND v.optional=0
                         AND LOWER(COALESCE(t.base, v.vtype))=?
                       GROUP BY v.company_id""", (A.d2i(d1), A.d2i(d2), base))
    return {r[0]: (r[1], r[2]) for r in rows}


def item_names(an, cids):
    return an.cached(("item_names", tuple(cids)), lambda: [
        {"name": r[1], "company": r[0], "closing": r[2] or 0} for r in an.wh.q(
            f"SELECT company_id, item, SUM(ABS(amt)) FROM inv_lines WHERE company_id IN {_in(cids)} GROUP BY company_id, item")])


def has_any_items(an, cids):
    return an.cached(("has_items", tuple(cids)), lambda: bool(an.wh.q1(
        f"SELECT 1 FROM inv_lines WHERE company_id IN {_in(cids)} LIMIT 1")))


def match_items(q, ctx, min_score=0.6):
    """Items named in the question -> (score, [(cid, item)], label, leftover_text)."""
    toks = [w for w in Q.words(q) if w not in DROP]
    n = Q.NUM_RE.search(Q.norm(q))
    if n:
        nn = n.group(1) or n.group(2)
        if nn in toks:
            toks.remove(nn)
    toks = [w for w in toks if not re.fullmatch(r"20\d\d|\d{1,2}", w) or len(toks) > 1]
    left = " ".join(toks)
    if not left:
        return 0, [], "", ""
    names = item_names(ctx.an, ctx.cids)
    if not names:
        return 0, [], "", left
    m = ctx.an.cached(("item_matcher", tuple(ctx.cids)), lambda: Q.Matcher(names))
    cands = m.match(left, k=12)
    if not cands:
        return 0, [], "", left
    best = cands[0][0]
    if best < min_score and not (best >= 0.5 and (len(cands) == 1 or best - cands[1][0] >= 0.1)):
        return best, [], "", left
    near = [c for s, c in cands if s >= best - 0.03]
    pairs = sorted({(c["company"], c["name"]) for c in near})
    # the same item name in every selected company counts (each kept separate)
    nm = {c["name"].lower() for c in near}
    pairs = sorted(set(pairs) | {(x["company"], x["name"]) for x in names if x["name"].lower() in nm})
    label = cands[0][1]["name"] if len(nm) == 1 else f"items matching “{left}”"
    return best, pairs, label, left


# ------------------------------------------------------------------ question parsing
def item_trigger(q):
    """'strong' = clearly about items ('what sold most', 'top items', 'kya bika');
    'weak' = could be ('how much of X', 'qty', 'sold') - an item only if one is
    named; None = not an item question (account questions never are)."""
    t = " " + Q.norm(q) + " "
    if Q.ITEM_NOT_RE.search(t):
        return None
    if Q.ITEM_RE.search(t):
        return "strong"
    if Q.ITEM_WEAK_RE.search(t):
        return "weak"
    return None


def is_item_question(q):
    return item_trigger(q) == "strong"


def direction(q):
    t = " " + Q.norm(q) + " "
    cust = re.search(r"\b(customers?|clients?|buyers?)\b", t)
    if cust:
        return "S"
    if re.search(r"\b(suppliers?|vendors?)\b", t) or (Q.ITEM_PURCHASE_RE.search(t) and not re.search(
            r"\b(sell|sold|selling|sales?|bika|biki|becha|bikri)\b", t)):
        return "P"
    return "S"


def _top_n(q, d=10):
    t = Q.norm(q)
    m = Q.NUM_RE.search(t) or re.search(r"\b(?:bottom|least|lowest|last)\s+(\d{1,2})\b|\b(\d{1,2})\s+(?:items?|products?|least|lowest|slowest)\b", t)
    if not m:
        return d
    v = next(g for g in m.groups() if g)
    return max(1, min(25, int(v)))


# ------------------------------------------------------------------ answers
def answer(q, ctx, kind=None, named=None):
    """Billed item answer dict (same shape as qa3.res), or None when the question
    is not about items after all."""
    import qa3
    t = " " + Q.norm(q) + " "
    kind = kind or direction(q)
    p, has = qa3.get_period(q, ctx, "fytd")
    d2 = min(p.d2, ctx.today) if p.d1 <= ctx.today else p.d2
    an, cids = ctx.an, ctx.cids
    cm = qa3.co_map(ctx)
    co_name = lambda cid: cm.get(cid) or qa3.co_short(next((c.get("short") or c["name"] for c in an.wh.companies() if c["id"] == cid), ""))
    sold = kind == "S"
    verb = "sold" if sold else "bought"
    doc = "sales invoices" if sold else "purchase bills"
    noun = "Sales" if sold else "Purchases"
    least = bool(Q.ITEM_LEAST_RE.search(t))
    by_qty = bool(Q.ITEM_QTY_RE.search(t)) and not re.search(r"\bhow (much|many)( units| qty| quantity| pieces| nos)? of\b", t)
    by_party = bool(Q.ITEM_PARTY_RE.search(t))
    by_month = bool(Q.ITEM_MONTH_RE.search(t))
    n = _top_n(q, 10)
    score, pairs, label, left = named if named else match_items(q, ctx)
    follow = ([f"Top items last month", "What sold least this FY", "Top customers this FY"] if sold else
              ["What did we buy most this FY", "Top suppliers this FY", "Purchases last month"])

    base_note = (f"From the item lines on {doc} (as billed, before GST), net of "
                 + ("sales returns (credit notes)" if sold else "purchase returns (debit notes)")
                 + ". Not a stock position.")
    cov = coverage(an, cids, p.d1, d2)
    plain = plain_invoices(an, cids, kind, p.d1, d2)
    allrows = item_totals(an, cids, kind, p.d1, d2)
    with_items = {r["company_id"] for r in allrows}

    def cov_notes():
        out = []
        for cid in cids:
            c = cov[cid]
            nm = co_name(cid)
            pre = f"{nm}: " if cm else ""
            if c["status"] == "none":
                out.append(f"{pre}item lines not yet read from Tally for this period (they come in at the next sync with Tally open).")
            elif c["status"] == "partial":
                out.append(f"{pre}item lines read for {c['read']} of {c['months']} months so far; the rest come in at the next sync.")
            elif cid not in with_items:
                out.append(f"{pre}item details are not in the {doc} for {p.label}.")
            tot, bare = plain.get(cid, (0, 0))
            if c["status"] != "none" and cid in with_items and bare:
                out.append(f"{pre}{bare} of {tot} {doc[:-1] if tot == 1 else doc} had no item lines (accounting-only), so they are not in these item figures.")
        return out

    # ---- nothing at all to show
    if not allrows:
        n_inv = sum(plain.get(c, (0, 0))[0] for c in cids)
        if n_inv == 0 and any(cov[c]["status"] != "none" for c in cids):
            hl = (f"No {doc} are entered for {p.label} in {', '.join(co_name(c) for c in cids) or 'this company'}"
                  f" yet, so there are no billed items to show. The latest entry in Tally is dated {qa3.nice_date(ctx.last_real)}.")
        elif all(cov[c]["status"] == "none" for c in cids):
            hl = (f"Item details for {p.label} are not available yet: the invoices of "
                  f"{', '.join(co_name(c) for c in cids) or 'this company'} have not been read from Tally with their item lines. "
                  f"They are fetched at the next sync (Tally open). No item figures are estimated.")
        else:
            hl = (f"Item details are not in the {doc} of {', '.join(co_name(c) for c in cids) or 'this company'} for {p.label}, "
                  f"so item-wise {noun.lower()} can't be shown. Total {noun.lower()} from the books is still available.")
        notes = [x for x in cov_notes() if "not in the" not in x and "not yet read" not in x]
        return qa3.res("items_none", f"Items {verb} - {p.label}", "No item data", hl, [], None, p,
                       note=" ".join(notes), follow=[f"{noun} {p.label.split(' (')[0]}", "Top customers this FY" if sold else "Top suppliers this FY"],
                       extra={"items": True, "kind": kind})
    # ---- a named item the books don't have
    if left and not pairs and re.search(r"\bof\b|\bhow (much|many)\b", t):
        top = sorted(allrows, key=lambda r: -r["amount"])[:5]
        return qa3.res("items_unknown", f"Items {verb} - {p.label}", "Not found",
                       f"I couldn't find an item called “{left}” on the {doc} for {p.label}. "
                       f"Top items {verb} then: " + ", ".join(r["name"] for r in top) + ".",
                       [], None, p, note=base_note, follow=follow, extra={"items": True, "kind": kind})

    win_a = A.month_start(p.d1) if (d2 - p.d1).days >= 62 else A.add_months(A.month_start(d2), -5)
    if ctx.first:
        win_a = max(win_a, A.month_start(ctx.first))

    def chart_for(pp, name):
        ms = monthly(an, cids, kind, win_a, A.month_end(d2), pp)
        return {"type": "bar", "labels": [m["label"] for m in ms], "series": [{"name": name, "data": [m["amount"] for m in ms]}],
                "highlight": [m["label"] for m in ms if A.ym_of(p.d1) <= m["ym"] <= A.ym_of(d2)]}

    def row(x, co=None, sub=None):
        r = {"label": x["name"], "value": x["amount"],
             "fmt": f"{qa3._fmt(x['amount'])} · {qty_txt(x['qty'], x.get('unit', ''), x.get('mixed'))}",
             "sub": sub if sub is not None else (f"{x['bills']} bill{'s' * (x['bills'] != 1)}"
                                                 + (f" · returns {qa3._fmt(x['ret_amt'])}" if x.get("ret_amt") else ""))}
        if co:
            r["co"] = co; r["grouped"] = True
        return r

    def grouped(items, key, n_, word):
        """Rows grouped per company (2+ companies): same-named items never merged."""
        if not cm:
            return [row(x) for x in items[:n_]]
        out, byc = [], {}
        for x in items:
            byc.setdefault(x["company_id"], []).append(x)
        for cid in sorted(byc, key=lambda c: -sum(i["amount"] for i in byc[c])):
            xs = byc[cid]
            tot = round(sum(i["amount"] for i in xs), 2)
            out.append({"heading": True, "label": cm.get(cid, ""), "value": tot, "fmt": qa3._fmt(tot), "co": cm.get(cid, ""),
                        "sub": f"{len(xs)} {word}" + (f" · showing {n_}" if len(xs) > n_ else "")})
            out += [row(x, cm.get(cid, "")) for x in xs[:n_]]
        return out

    notes = cov_notes()
    # ---- one named item (or a few matching a word)
    if pairs:
        rows = [r for r in allrows if (r["company_id"], r["name"]) in set(pairs)]
        if not rows:
            hl = f"No billed {noun.lower()} of *{label}* in {p.label} (as per the {doc})."
            return qa3.res("item_named", f"{label} - {p.label}", 0, hl, [], chart_for(pairs, label), p,
                           note=" ".join([base_note] + notes), follow=follow, extra={"items": True, "kind": kind})
        if by_party:
            pts = sorted(party_totals(an, cids, kind, p.d1, d2, pairs), key=lambda r: -(r["qty"] if by_qty else r["amount"]))
            pts = [x for x in pts if x["amount"] > 0.5 or x["qty"] > 0]
            who = "customer" if sold else "supplier"
            if not pts:
                hl = f"No {who} has a net billed {noun.lower()} of *{label}* in {p.label}."
            else:
                b0 = pts[0]
                hl = (f"Biggest {who} for *{label}* in {p.label} (as billed): *{b0['name']}*"
                      + (f" ({co_name(b0['company_id'])})" if cm else "")
                      + f" - {qty_txt(b0['qty'], b0['unit'], b0['mixed'])}, {qa3._fmt(b0['amount'])}")
            rws = []
            for x in pts[:max(n, 8)]:
                r = row(x, cm.get(x["company_id"]) if cm else None, sub=f"{x['bills']} bill{'s' * (x['bills'] != 1)}")
                rws.append(r)
            return qa3.res("item_party", f"{label}: by {who} - {p.label}", pts[0]["amount"] if pts else 0, hl, rws,
                           chart_for(pairs, label), p, note=" ".join([base_note] + notes), follow=follow,
                           extra={"items": True, "kind": kind, "rows_title": f"{who.title()}s for {label}"})
        parts = []
        for cid in sorted({r["company_id"] for r in rows}):
            xs = [r for r in rows if r["company_id"] == cid]
            units = {x["unit"] for x in xs if x["unit"]}
            mixed = len(units) > 1 or any(x["mixed"] for x in xs)
            q_ = round(sum(x["qty"] for x in xs), 3)
            a_ = round(sum(x["amount"] for x in xs), 2)
            ra = round(sum(x["ret_amt"] for x in xs), 2)
            s = f"*{qty_txt(q_, next(iter(units), ''), mixed)}* for *{qa3._fmt(a_)}*" + (f" (after returns of {qa3._fmt(ra)})" if ra else "")
            parts.append((f"{cm[cid]}: " if cm else "") + s)
        hl = f"*{label}* {verb} in {p.label} (as billed on {doc}): " + "; ".join(parts)
        if len({r['name'] for r in rows}) > 1 or cm:
            rws = grouped(sorted(rows, key=lambda r: -r["amount"]), "amount", 25, "items")
        else:
            rws = [row(x, sub=f"{x['bills']} bill{'s' * (x['bills'] != 1)}") for x in rows]
            pts = sorted(party_totals(an, cids, kind, p.d1, d2, pairs), key=lambda r: -r["amount"])[:5]
            rws += [row(x, sub=("customer" if sold else "supplier")) for x in pts if x["amount"] > 0.5]
        # value: one number only when it cannot merge different companies
        val = round(sum(r["amount"] for r in rows), 2) if not cm or len({r["company_id"] for r in rows}) == 1 else \
            f"{len({r['company_id'] for r in rows})} companies"
        return qa3.res("item_named", f"{label} {verb} - {p.label}", val, hl, rws, chart_for(pairs, label), p,
                       note=" ".join([base_note] + notes), follow=[f"Which customer bought the most {label}" if sold else f"Which supplier sold us the most {label}"] + follow[:2],
                       extra={"items": True, "kind": kind})

    total = round(sum(r["amount"] for r in allrows), 2)
    # ---- month-wise
    if by_month:
        ms = monthly(an, cids, kind, A.month_start(p.d1), d2)
        best = max(ms, key=lambda m: m["amount"]) if ms else None
        low = min(ms, key=lambda m: m["amount"]) if ms else None
        hl = (f"Billed item {noun.lower()} by month, {p.label}: total *{qa3._fmt(total)}*"
              + (f"; best month *{best['label']}* ({qa3._fmt(best['amount'])})" if best and best["amount"] else "")
              + (f", lowest {low['label']} ({qa3._fmt(low['amount'])})" if low and len(ms) > 1 else ""))
        rws = [{"label": m["label"], "value": m["amount"], "fmt": qa3._fmt(m["amount"])} for m in ms]
        return qa3.res("items_monthly", f"Items {verb} by month - {p.label}", total, hl, rws,
                       {"type": "bar", "labels": [m["label"] for m in ms], "series": [{"name": f"Billed item {noun.lower()}", "data": [m["amount"] for m in ms]}]},
                       p, note=" ".join([base_note] + notes), follow=follow, extra={"items": True, "kind": kind})
    # ---- customer-wise item billing (no item named)
    if by_party:
        pts = sorted(party_totals(an, cids, kind, p.d1, d2), key=lambda r: -r["amount"])
        pts = [x for x in pts if x["amount"] > 0.5]
        who = "customers" if sold else "suppliers"
        hl = (f"Top {who} by billed item value, {p.label}: " + ", ".join(
            f"*{x['name']}*{' (' + co_name(x['company_id']) + ')' if cm else ''} {qa3._fmt(x['amount'])}" for x in pts[:3])) if pts else \
            f"No net billed item {noun.lower()} in {p.label}."
        rws = [row(x, cm.get(x["company_id"]) if cm else None, sub=f"{x['items']} item{'s' * (x['items'] != 1)} · {x['bills']} bills")
               for x in pts[:n]]
        for r in rws:
            r["fmt"] = qa3._fmt(r["value"])   # quantities of different items can't be added
        return qa3.res("items_party", f"{who.title()} by billed items - {p.label}", total, hl, rws, chart_for(None, f"Billed item {noun.lower()}"),
                       p, note=" ".join([base_note] + notes), follow=follow, extra={"items": True, "kind": kind})
    # ---- most / least
    key = "qty" if by_qty else "amount"
    pos_ = [r for r in allrows if r["amount"] > 0.5 or (by_qty and r["qty"] > 0)]
    neg_ = [r for r in allrows if r not in pos_]
    order = sorted(pos_, key=lambda r: (r[key], r["amount"]) if least else (-r[key], -r["amount"]))
    head = order[:3]
    how = "by quantity" if by_qty else "by value"
    word = ("Least" if least else "Top") + f" items {verb}"
    hl = (f"{word} in {p.label} ({how}, as billed): "
          + ", ".join(f"*{x['name']}*{' (' + co_name(x['company_id']) + ')' if cm else ''} "
                      f"{qty_txt(x['qty'], x['unit'], x['mixed'])} / {qa3._fmt(x['amount'])}" for x in head)
          + f". Billed item {noun.lower()} total {qa3._fmt(total)} across {len(allrows)} items.") if head else \
        f"No item had net billed {noun.lower()} in {p.label} (returns equal or exceed billing)."
    if by_qty and len({r["unit"] for r in pos_ if r["unit"]}) > 1:
        notes.append("Items use different units, so the quantity ranking compares different units.")
    if neg_:
        notes.append(f"{len(neg_)} item{'s' * (len(neg_) != 1)} had more returns than billing in this period: "
                     + ", ".join(f"{x['name']} {qa3._fmt(x['amount'])}" for x in neg_[:3]) + ".")
    return qa3.res("items_least" if least else "items_top", f"{word} - {p.label}", total, hl,
                   grouped(order, key, n, "items"), chart_for(None, f"Billed item {noun.lower()}"), p,
                   note=" ".join([base_note] + notes), follow=follow,
                   extra={"items": True, "kind": kind, "rows_title": f"{word} ({how})"})


def named_fallback(q, ctx, kind, party_score=0.0):
    """'sales of cement last month' / 'purchases of tmt bars' with no item word:
    answer as items only when an item name clearly matches (better than any
    ledger/party name)."""
    if not has_any_items(ctx.an, ctx.cids):
        return None
    m = match_items(q, ctx, min_score=0.7)
    if not m[1] or m[0] < 0.7 or m[0] <= party_score:
        return None
    return answer(q, ctx, kind=kind, named=m)
