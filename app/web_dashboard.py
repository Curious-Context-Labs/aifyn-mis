# -*- coding: utf-8 -*-
"""Dashboard routes: overview, KPIs, ageing, meta, drill-down, lists, attention cards.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import datetime as dt
import analytics as A
import qa3
from web_core import AN, CFG, ENGINE, MGM, WH, cids_from, co_suffix, period_from, tally_reachable, today, visible_companies


def prev_of(d1, d2):
    if d1.day == 1 and d2 == A.month_end(d2) and d1.year * 12 + d1.month == d2.year * 12 + d2.month:
        a = A.add_months(d1, -1)
        return a, A.month_end(a)
    if d1.day == 1 and d1.month == 4 and (d2 - d1).days > 31:   # FY / YTD -> same span last year
        try:
            return dt.date(d1.year - 1, 4, 1), d2.replace(year=d2.year - 1)
        except ValueError:
            return dt.date(d1.year - 1, 4, 1), d2.replace(year=d2.year - 1, day=28)
    n = (d2 - d1).days + 1
    b = d1 - dt.timedelta(days=1)
    return b - dt.timedelta(days=n - 1), b


def profit_stock(cids, d1, d2):
    """Net profit with the change in closing stock, from the one stock store both views edit
    (Mgmt.pl_best: entered > fetched from Tally > ledger). basis = after_stock (whole period),
    after_stock_upto (to the latest month-end with stock, see 'to') or before_stock.
    The comparison is shown only like for like (after stock vs after stock)."""
    b = MGM.pl_best(cids, d1, d2)
    if b["adjusted"] or b["upto"]:
        pl, to = (b["pl"], d2) if b["adjusted"] else (b["upto"], b["upto_to"])
        p1, p2 = prev_of(d1, to)
        pp = MGM.pl(cids, p1, p2)
        return {"basis": "after_stock" if b["adjusted"] else "after_stock_upto", "value": pl["net_profit"],
                "prev": pp["net_profit"] if pp["gp_adjusted"] else None, "from": d1.isoformat(), "to": to.isoformat(),
                "stock_change": pl["stock"]["change"]}
    p1, p2 = prev_of(d1, d2)
    return {"basis": "before_stock", "value": b["pl"]["net_profit_before_stock"],
            "prev": AN.pl(cids, p1, p2)["net_profit_before_stock"], "from": d1.isoformat(), "to": d2.isoformat(), "stock_change": None}


def kpi_block(cids, d1, d2):
    p1, p2 = prev_of(d1, d2)
    pl, plp = AN.pl(cids, d1, d2), AN.pl(cids, p1, p2)
    col, colp = AN.collections(cids, d1, d2)[0], AN.collections(cids, p1, p2)[0]
    cf, cfp = AN.cash_totals(cids, d1, d2), AN.cash_totals(cids, p1, p2)
    sp, spp = AN.supplier_payments(cids, d1, d2)[0], AN.supplier_payments(cids, p1, p2)[0]
    return {
        "sales": [pl["sales"], plp["sales"]], "purchases": [pl["purchases"], plp["purchases"]],
        "expenses": [pl["direct_expenses"] + pl["indirect_expenses"], plp["direct_expenses"] + plp["indirect_expenses"]],
        "other_income": [pl["other_income"] + pl["direct_income"], plp["other_income"] + plp["direct_income"]],
        "profit": [pl["net_profit_before_stock"], plp["net_profit_before_stock"]],
        "collections": [col, colp], "supplier_payments": [sp, spp],
        "cash_in": [cf["total_in"], cfp["total_in"]], "cash_out": [cf["total_out"], cfp["total_out"]],
        "net_cash": [cf["net_change"], cfp["net_change"]], "prev": [p1.isoformat(), p2.isoformat()],
        "profit_stock": profit_stock(cids, d1, d2),
    }


def overview(qs):
    cids = cids_from(qs)
    if not cids:
        return {"empty": True}
    d1, d2 = period_from(qs)
    t = today()
    asof = min(d2, t)
    pos = AN.positions(cids, asof)
    first, last = AN.data_range(cids)
    s_from = max(A.month_start(first or d1), A.add_months(A.month_start(asof), -17))
    months = AN.monthly(cids, min(s_from, A.month_start(d1)), A.month_end(max(asof, d2) if d2 <= t else t))
    if months:      # + profit after closing stock for months whose opening and closing stock are known (same store as Management)
        mm = {x["ym"]: x for x in MGM.monthly(cids, dt.date(months[0]["ym"] // 100, months[0]["ym"] % 100, 1),
                                               A.month_end(dt.date(months[-1]["ym"] // 100, months[-1]["ym"] % 100, 1)))}
        months = [dict(x, profit=(mm[x["ym"]]["net_profit"] if x["ym"] in mm and mm[x["ym"]]["stock_adj"] else x.get("profit_before_stock")),
                       profit_stock_adj=bool(x["ym"] in mm and mm[x["ym"]]["stock_adj"])) for x in months]
    lite = lambda x, n=8: {"total": x["total"], "count": x.get("count", len(x["items"])), "items": x["items"][:n],
                           "neg_count": sum(1 for i in x["items"] if i["bal"] < -0.5),
                           "neg_total": -sum(i["bal"] for i in x["items"] if i["bal"] < -0.5),
                           **{k: x[k] for k in ("cash_in_hand", "bank", "note", "lien_total", "lien_count", "credit_total") if k in x}}
    out = {
        "period": {"from": d1.isoformat(), "to": d2.isoformat(), "asof": asof.isoformat()},
        "kpi": kpi_block(cids, d1, d2),
        "positions": {k: lite(pos[k]) for k in ("cash_bank", "od", "receivables", "customer_advances", "payables",
                                                 "supplier_advances", "loans_taken", "loans_advances_given", "taxes",
                                                 "fixed_assets", "investments", "capital", "fixed_deposits")},
        "cash_bank_fd": pos["cash_bank_fd"],      # cash & bank + fixed deposits (FDs beside cash, never inside it)
        "net_liquidity": pos["net_liquidity"], "net_working": pos["net_working"],
        "monthly": months,
        "bridge": AN.cash_flow(cids, d1, d2),
        "top_expense_groups": AN.group_totals(cids, ("dexp", "iexp"), 1, d1, d2)[:8],
        "top_customers": qa3.party_billing(qa3.Ctx(AN, cids, t), qa3.Period(d1, d2, ""), "sales", 8),
        "last_entry": (AN.last_entry_date(cids, t) or t).isoformat(),
    }
    if not qs.get("lite"):       # the classic (/old) page wants ageing in the same call
        out["aging"] = aging_block(cids, asof)
    return out


def aging_block(cids, asof, top=8):
    return {"receivables": AN.aging(cids, asof, "debtors", top), "payables": AN.aging(cids, asof, "creditors", top)}


def aging_api(qs):
    cids = cids_from(qs)
    d1, d2 = period_from(qs)
    asof = min(d2, today())
    return dict(aging_block(cids, asof, int(qs.get("top", ["8"])[0])), asof=asof.isoformat())


def meta():
    cos = visible_companies()
    t = today()
    first, last = AN.data_range([c["id"] for c in cos]) if cos else (None, None)
    return {"companies": [{"id": c["id"], "name": c["name"], "short": c["short"], "last_sync": c["last_sync"],
                           "last_full_sync": c["last_full_sync"], "last_deep_sync": c["last_deep_sync"],
                           "stats": AN.cached(("stats", c["id"]), lambda c=c: WH.stats(c["id"]))} for c in cos],
            "today": t.isoformat(), "data_from": first.isoformat() if first else None,
            "data_to": min(last, t).isoformat() if last else None,
            "fy_start": A.fy_start(t).isoformat(), "sync": ENGINE.status, "tally_reachable": tally_reachable(),
            "auto_sync_minutes": CFG.get("auto_sync_minutes"), "suggestions": qa3.HELP,
            "checks": AN.checks([c["id"] for c in cos], t) if cos else [], "db": AN.cached(("stats", 0), WH.stats)}


def drill(qs):
    cids = cids_from(qs)
    d1, d2 = period_from(qs)
    m = qs.get("metric", ["sales"])[0]
    t = today()
    months = AN.monthly(cids, A.month_start(d1), A.month_end(min(d2, t)))
    key = {"expenses": "expenses", "sales": "sales", "purchases": "purchases", "collections": "collections",
           "profit": "profit_before_stock", "other_income": "other_income", "supplier_payments": "supplier_payments",
           "cash_in": "cash_in", "cash_out": "cash_out", "net_cash": "net_cash"}.get(m, m)
    series = [{"label": x["label"], "ym": x["ym"], "value": x.get(key, 0)} for x in months]
    top, groups = [], []
    if m in ("sales", "purchases"):
        top = qa3.party_billing(qa3.Ctx(AN, cids, t), qa3.Period(d1, d2, ""), "sales" if m == "sales" else "purchase", 15)
        heads = AN.top_ledgers(cids, ("sales",) if m == "sales" else ("purchase",), -1 if m == "sales" else 1, d1, d2, 10)
        groups = [{"label": h["name"], "value": h["amount"]} for h in heads]
    elif m in ("expenses",):
        top = [{"label": x["name"], "value": x["amount"], "sub": x["group"], "id": x["id"]}
               for x in AN.top_ledgers(cids, ("dexp", "iexp"), 1, d1, d2, 15)]
        groups = [{"label": g["group"], "value": g["amount"]} for g in AN.group_totals(cids, ("dexp", "iexp"), 1, d1, d2)[:12]]
    elif m == "other_income":
        top = [{"label": x["name"], "value": x["amount"], "sub": x["group"], "id": x["id"]}
               for x in AN.top_ledgers(cids, ("dinc", "iinc"), -1, d1, d2, 15)]
    elif m in ("collections",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"]} for x in AN.cash_by_party(cids, d1, d2, ("debtors",), "in", 15)]
    elif m in ("supplier_payments",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"]} for x in AN.cash_by_party(cids, d1, d2, ("creditors",), "out", 15)]
    elif m in ("cash_out",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"], "sub": x["group"]} for x in AN.cash_by_party(cids, d1, d2, None, "out", 15)]
    elif m in ("cash_in",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"], "sub": x["group"]} for x in AN.cash_by_party(cids, d1, d2, None, "in", 15)]
    elif m == "profit":
        pl = AN.pl(cids, d1, d2)
        top = [{"label": k.replace("_", " ").capitalize(), "value": v} for k, v in pl.items()]
    extra = {"after_stock": profit_stock(cids, d1, d2)} if m == "profit" else {}
    return {"metric": m, "from": d1.isoformat(), "to": d2.isoformat(), "series": series, "top": top, "groups": groups, **extra}


def listing(qs):
    cids = cids_from(qs)
    kind = qs.get("kind", ["receivables"])[0]
    d = dt.date.fromisoformat(qs["asof"][0]) if qs.get("asof") else today()
    pos = AN.positions(cids, d)
    items = pos.get(kind, {"items": []})["items"]
    f = (qs.get("q", [""])[0] or "").lower()
    if f:
        items = [i for i in items if f in i["name"].lower()]
    off, lim = int(qs.get("offset", ["0"])[0]), int(qs.get("limit", ["50"])[0])
    extra = {}
    if kind in ("receivables", "payables"):
        ag = {p["id"]: p for p in AN.aging(cids, d, "debtors" if kind == "receivables" else "creditors")["parties"]}
        items = [dict(i, aging=ag.get(i["id"], {}).get("buckets"), over_90=ag.get(i["id"], {}).get("over_90")) for i in items]
    if kind in ("cash_bank", "fixed_deposits"):      # FDs sit beside cash & bank: both pages carry the combined total
        fd = pos["fixed_deposits"]
        extra = {"fds": fd["total"], "fd_count": fd["count"], "fd_lien": fd["lien_total"], "cash_bank": pos["cash_bank"]["total"],
                 "cash_bank_fd": pos["cash_bank_fd"]["total"], "fd_credit_count": len(fd["credit_items"]), "fd_credit_total": fd["credit_total"]}
    return dict(kind=kind, asof=d.isoformat(), total=round(sum(i["bal"] for i in items), 2), count=len(items),
                items=items[off:off + lim], offset=off, limit=lim, **extra)


def short_party(n):
    w = [x for x in n.split() if x]
    return " ".join((x[:1].upper() + x[1:].lower() if x.isupper() else x).replace("?", "i") for x in w[:2])


def attention(qs):
    """'Needs your attention' cards. Each rule looks at the data and only
    produces a card when it applies. Sorted: red first, then amber, then info."""
    cids = cids_from(qs)
    if not cids:
        return {"items": []}
    d1, d2 = period_from(qs)
    t = today()
    asof = min(d2, t)
    pos = AN.positions(cids, asof)
    out = []
    add = lambda sev, icon, title, detail, action, score=0: out.append(
        {"sev": sev, "icon": icon, "title": title, "detail": detail, "action": action, "score": score})
    # 1. overdrawn bank accounts / net negative cash
    neg = [i for i in pos["cash_bank"]["items"] + pos["od"]["items"] if i["bal"] < -0.5 and i.get("kind") != "od"]   # not a CC / OD drawn
    if neg:
        tot = -sum(i["bal"] for i in neg)
        names = ", ".join(f"{i['name']}{co_suffix(cids, i['company_id'])} {qa3._fmt(-i['bal'])}" for i in neg[:2]) + (f" and {len(neg) - 2} more" if len(neg) > 2 else "")
        only_cash = all(("cash" in i["name"].lower() and "bank" not in i["name"].lower()) for i in neg)
        title = f"Cash in hand is negative by {qa3._fmt(tot)}" if only_cash else \
            f"Bank overdrawn by {qa3._fmt(tot)}" if len(neg) == 1 else f"{len(neg)} accounts overdrawn by {qa3._fmt(tot)} in all"
        detail = (f"{neg[0]['name']}{co_suffix(cids, neg[0]['company_id'])} is in the red" if len(neg) == 1 else f"Largest: {names}")
        add("red", "!", title,
            detail + (f"; total cash & bank {qa3._fmt(pos['cash_bank']['total'])}" if pos["cash_bank"]["total"] < 0 else
                      f"; cash & bank is still {qa3._fmt(pos['cash_bank']['total'])}" if len(neg) > 1 else ""),
            {"type": "list", "kind": "cash_bank"}, 100)
    elif pos["cash_bank"]["total"] < 0:
        add("red", "!", f"Cash & bank is negative ({qa3._fmt(pos['cash_bank']['total'])})", "Check bank balances",
            {"type": "list", "kind": "cash_bank"}, 95)
    # 2. old receivables
    ag = AN.aging(cids, asof, "debtors")
    o90 = ag["buckets"]["91-180"] + ag["buckets"]["180+"]
    rec = pos["receivables"]["total"]
    if rec > 0 and o90 >= max(1000, 0.15 * rec):
        top = [p for p in ag["parties"] if p["over_90"] > 0.5][:3]
        add("amber", "90", f"{qa3._fmt(o90)} unpaid for 90+ days",
            f"{round(o90 / rec * 100)}% of receivables · " + ", ".join(f"{short_party(p['name'])}{co_suffix(cids, p.get('company_id'))} {qa3._fmt(p['over_90'])}" for p in top[:2]),
            {"type": "list", "kind": "receivables"}, 80 + min(15, o90 / max(rec, 1) * 15))
    # 3. old payables
    agp = AN.aging(cids, asof, "creditors")
    p90 = agp["buckets"]["91-180"] + agp["buckets"]["180+"]
    pay = pos["payables"]["total"]
    if pay > 0 and p90 >= max(1000, 0.25 * pay):
        add("amber", "↗", f"{qa3._fmt(p90)} owed to suppliers for 90+ days",
            f"{round(p90 / pay * 100)}% of payables – check for disputes or missed payments",
            {"type": "list", "kind": "payables"}, 60)
    # month series around the as-of date
    first, last = AN.data_range(cids)
    ms = AN.monthly(cids, A.add_months(A.month_start(asof), -12), A.month_end(asof)) if first else []
    ms = [m for m in ms if first and m["ym"] >= A.ym_of(first)]
    cur_ym = A.ym_of(asof)
    ML = lambda m: dt.date(m["ym"] // 100, m["ym"] % 100, 1).strftime("%b %Y")
    full = [m for m in ms if m["ym"] < cur_ym] if asof != A.month_end(asof) else ms
    # 4. expense spike: latest full month vs the month before
    if len(full) >= 2:
        a, b = full[-1], full[-2]
        if b["expenses"] > 0 and a["expenses"] > 1.4 * b["expenses"] and a["expenses"] - b["expenses"] > 50000:
            add("amber", "↑", f"Expenses up {round((a['expenses'] - b['expenses']) / b['expenses'] * 100)}% in {ML(a)}",
                f"{qa3._fmt(a['expenses'])} vs {qa3._fmt(b['expenses'])} in {ML(b)}",
                {"type": "drill", "metric": "expenses", "from": f"{a['ym']//100}-{a['ym']%100:02d}-01",
                 "to": A.month_end(dt.date(a['ym'] // 100, a['ym'] % 100, 1)).isoformat()}, 70)
    # 5. no billing in recent months
    if ms:
        with_sales = [m for m in ms if m["sales"] > 0.5]
        if with_sales:
            lastm = with_sales[-1]
            gap = [m for m in ms if m["ym"] > lastm["ym"]]
            if len(gap) >= 2 or (len(gap) == 1 and asof.day >= 20):
                add("amber", "₹0", f"No sales billed since {ML(lastm)}",
                    f"{len(gap)} month{'' if len(gap) == 1 else 's'} without a sales invoice – check pending invoicing",
                    {"type": "drill", "metric": "sales"}, 75)
    # 6. no customer receipts in the latest full month while customers owe money
    if full and rec > 0 and full[-1]["collections"] < 0.5:
        add("amber", "⏸", f"No customer receipts in {ML(full[-1])}",
            f"Customers still owe {qa3._fmt(rec)}", {"type": "drill", "metric": "collections"}, 65)
    # 7. loss for the period
    pl = AN.pl(cids, d1, asof)
    ps = profit_stock(cids, d1, asof)
    if pl["sales"] > 0 and ps["basis"] != "before_stock":
        if ps["value"] < 0:
            upto = "" if ps["basis"] == "after_stock" else f" (to {qa3.nice_date(dt.date.fromisoformat(ps['to']))})"
            add("info", "−", f"Loss of {qa3._fmt(-ps['value'])} after closing stock{upto}",
                "Includes the change in the closing stock entered or fetched under Stock values", {"type": "drill", "metric": "profit"}, 40)
    elif pl["sales"] > 0 and pl["net_profit_before_stock"] < 0:
        add("info", "−", f"Loss of {qa3._fmt(-pl['net_profit_before_stock'])} before stock adjustment",
            "Closing stock is not in the books yet – add it for the real profit", {"type": "drill", "metric": "profit"}, 40)
    # 8. customer advances larger than receivables
    ca = pos["customer_advances"]["total"]
    if ca > 0 and ca > rec:
        add("info", "⇄", f"Customers have paid {qa3._fmt(ca)} in advance",
            "More than they owe – goods or services still to be delivered/billed", {"type": "list", "kind": "customer_advances"}, 35)
    # 9. data health: vouchers dated in the future
    fut = WH.q1(f"SELECT COUNT(*) FROM vouchers WHERE company_id IN ({','.join(str(int(c)) for c in cids)}) AND date>? AND cancelled=0",
                (A.d2i(t),))[0]
    if fut:
        add("info", "⏱", f"{fut} voucher(s) dated in the future", "Tally's closing balances include them; this MIS shows today's position",
            {"type": "checks"}, 20)
    rank = {"red": 0, "amber": 1, "info": 2}
    out.sort(key=lambda x: (rank[x["sev"]], -x["score"]))
    return {"asof": asof.isoformat(), "items": out}
