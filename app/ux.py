# -*- coding: utf-8 -*-
"""Morning briefing, alerts since the last visit and movers for the new design (/v2).
(The internal bank-ratio check below only feeds the briefing's ratio line and alerts - no score is shown anywhere.)
Everything is worked out from the warehouse (read-only), deterministically – no LLM."""
import datetime as dt
from collections import defaultdict
import analytics as A
import mgmt as MG
import ratios as RA
from mis_engine import inr
import v2api as V2API

HOLIDAYS = {(1, 26), (8, 15), (10, 2)}          # national holidays (fixed dates)


def _d(d):
    return f"{d.day} {d:%b %Y}"


def _dm(d):
    return f"{d.day} {d:%b}"


def _pct(a, b):
    return None if abs(b) < 0.5 else (a - b) / abs(b) * 100


class UX:
    def __init__(self, an, mgm, rat, wh):
        self.an, self.mgm, self.rat, self.wh = an, mgm, rat, wh

    # ------------------------------------------------------------ helpers
    def _co(self, cids):
        cos = {c["id"]: c for c in self.wh.companies()}
        ov = getattr(self, "names", None)
        return lambda cid: (V2API.company_label(cos.get(cid, {}), ov) if len(cids) > 1 and cid else "")

    def asof(self, cids, t):
        return min(self.an.last_entry_date(cids, t) or t, t)

    def _who(self, cids, row):
        co = self._co(cids)(row.get("company_id"))
        return RA.co_short(row["name"]) + (f" ({co})" if co else "")

    # ------------------------------------------------------------ morning briefing
    def briefing(self, cids, t):
        def calc():
            a = self.asof(cids, t)
            m1 = A.month_start(a)
            pm1 = A.add_months(m1, -1)
            pm2 = min(dt.date(pm1.year, pm1.month, min(a.day, A.month_end(pm1).day)), A.month_end(pm1))
            ly1, ly2 = MG.shift(m1, -12, False), MG.shift(a, -12)
            so_far = f"so far in {a:%B} (to {_dm(a)})" if a != A.month_end(a) else f"in {a:%B %Y}"
            L = self.an.ledgers(cids)
            lines = []

            def line(key, tone, text, proof, figs):
                lines.append({"key": key, "tone": tone, "text": text, "proof": proof, "figs": figs})

            # 1. sales and collections so far this month vs the same point last month
            # 2. collections
            c, cp = self.an.collections(cids, m1, a)[0], self.an.collections(cids, pm1, pm2)[0]
            cb = {r["id"]: r["amount"] for r in self.an.cash_by_party(cids, m1, a, ("debtors",), "in", 0)}
            cbp = {r["id"]: r["amount"] for r in self.an.cash_by_party(cids, pm1, pm2, ("debtors",), "in", 0)}
            d2 = c - cp
            cdrv = sorted(((lid, cb.get(lid, 0) - cbp.get(lid, 0)) for lid in set(cb) | set(cbp) if lid in L),
                         key=lambda x: x[1] if d2 >= 0 else -x[1], reverse=True)
            cdt = (f", mostly {self._who(cids, L[cdrv[0][0]])} ({'+' if cdrv[0][1] > 0 else '−'}{inr(abs(cdrv[0][1]))})"
                    if cdrv and abs(d2) >= 0.5 and (cdrv[0][1] > 0) == (d2 > 0) and abs(cdrv[0][1]) >= 0.5 else "")
            ctxt = (f" No money received from customers yet ({pm1:%B} by this date: {inr(cp)})." if c < 0.5 else
                    f" Collections are {inr(c)} – {inr(abs(d2))} {'ahead of' if d2 >= 0 else 'behind'} {pm1:%B}{cdt}.")
            # 1. sales vs the same point last month and last year
            s = self.an.pl(cids, m1, a)["sales"]; sp = self.an.pl(cids, pm1, pm2)["sales"]; sl = self.an.pl(cids, ly1, ly2)["sales"]
            cur, prv = self.an.party_sum(cids, "S", m1, a), self.an.party_sum(cids, "S", pm1, pm2)
            diff = s - sp
            drv = sorted(((lid, cur.get(lid, 0) - prv.get(lid, 0)) for lid in set(cur) | set(prv) if lid in L),
                         key=lambda x: x[1] if diff >= 0 else -x[1], reverse=True)
            dtxt = ""
            if drv and abs(drv[0][1]) >= 0.5 and abs(diff) >= 0.5 and (drv[0][1] > 0) == (diff > 0):
                dtxt = f", mostly {self._who(cids, dict(L[drv[0][0]], company_id=L[drv[0][0]]['company_id']))} ({'+' if drv[0][1] > 0 else '−'}{inr(abs(drv[0][1]))})"
            if dtxt and abs(drv[0][1]) < 0.25 * abs(diff):
                dtxt = ""
            if abs(s) < 0.5 and abs(sp) < 0.5:
                txt = f"No sales billed {so_far}, and none by this date in {pm1:%B} either."
            elif abs(s) < 0.5:
                txt = f"No sales billed {so_far} – by this date in {pm1:%B} sales were {inr(sp)}."
            elif s < 0:
                txt = f"Sales {so_far} are negative ({inr(s)}): returns / credit notes are larger than new billing ({pm1:%B} by this date: {inr(sp)})."
            elif abs(sp) < 0.5:
                # nothing billed by this date last month: compare with the whole of last month instead
                spf = self.an.pl(cids, pm1, A.month_end(pm1))["sales"]
                txt = (f"Sales {so_far} are {inr(s)}; nothing had been billed by this date in {pm1:%B}"
                       + (f" ({pm1:%B} in full: {inr(spf)})" if abs(spf) >= 0.5 else f" or in the whole of {pm1:%B}")
                       + (f"; {abs(round(_pct(s, sl)))}% {'up' if s >= sl else 'down'} on {ly1:%b %Y}." if _pct(s, sl) is not None else "."))
            else:
                txt = (f"Sales {so_far} are {inr(s)} – {inr(abs(diff))} {'ahead of' if diff >= 0 else 'behind'} the same point in {pm1:%B}{dtxt}"
                       + (f"; {abs(round(_pct(s, sl)))}% {'up' if s >= sl else 'down'} on {ly1:%b %Y}." if _pct(s, sl) is not None else "."))
            line("sales", "good" if diff >= 0 else "bad", txt + ctxt,
                 {"open": {"type": "metric", "metric": "sales", "from": m1.isoformat(), "to": a.isoformat()}},
                 {"cur": s, "prev": sp, "ly": sl, "coll": c, "coll_prev": cp, "periods": [[m1.isoformat(), a.isoformat()], [pm1.isoformat(), pm2.isoformat()], [ly1.isoformat(), ly2.isoformat()]]})

            # 3. overdue (90+ days) now vs 30 days ago
            b = a - dt.timedelta(days=30)
            ag, ag0 = self.an.aging(cids, a, "debtors"), self.an.aging(cids, b, "debtors")
            o, o0 = ag["buckets"]["91-180"] + ag["buckets"]["180+"], ag0["buckets"]["91-180"] + ag0["buckets"]["180+"]
            p0 = {p["id"]: p["over_90"] for p in ag0["parties"]}
            grow = sorted(((p, p["over_90"] - p0.get(p["id"], 0)) for p in ag["parties"]), key=lambda x: -x[1])
            dtxt = f" – biggest increase {self._who(cids, grow[0][0])} (+{inr(grow[0][1])})" if grow and grow[0][1] >= 0.5 and o > o0 else ""
            txt = ("Nothing is overdue for more than 90 days." if o < 0.5 and o0 < 0.5 else
                   f"Overdue for 90+ days: {inr(o)}, unchanged since {_dm(b)}." if abs(o - o0) < 0.5 else
                   f"Overdue for 90+ days: {inr(o)}, {'up' if o >= o0 else 'down'} {inr(abs(o - o0))} since {_dm(b)}{dtxt}.")
            line("overdue", "bad" if o > o0 + 0.5 else "good" if o < o0 - 0.5 else "neutral", txt,
                 {"open": {"type": "list", "kind": "receivables"}}, {"cur": o, "prev": o0, "dates": [a.isoformat(), b.isoformat()]})

            # 4. cash now and the forecast low point
            fc = self.mgm.forecast_full(cids, t)
            low = min(fc["weeks"], key=lambda w: w["closing"])
            neg = fc["neg_weeks"]
            od = (fc.get("opening_split") or {}).get("od") or 0
            odt = f" (CC / OD drawn {inr(od)}, shown separately)" if od >= 0.5 else ""
            wk = f"{low['label']} (week to {_dm(dt.date.fromisoformat(low['to']))})"
            if neg:      # never a negative cash figure: say how short it runs instead
                txt = (f"Cash & bank is {inr(fc['opening'])} today{odt}; at the expected pace it runs short from {neg[0]} – "
                       f"up to {inr(-low['closing'])} more would be needed by {wk}.")
            else:
                txt = f"Cash & bank is {inr(fc['opening'])} today{odt}; the 8-week forecast low is {inr(low['closing'])} in {wk}."
            fdp = self.an.positions(cids, t).get("fixed_deposits") or {}
            if (fdp.get("total") or 0) >= 0.5:      # FDs: a buffer beside cash, never inside the forecast / runway
                txt += (f" Fixed deposits of {inr(fdp['total'])}" + (f" (of which {inr(fdp['lien_total'])} lien-marked)" if fdp.get("lien_total", 0) >= 0.5 else "")
                        + " are a further buffer, not counted in the forecast.")
            line("cash", "bad" if neg else "good", txt, {"view": "mgmt", "tab": "fc"},
                 {"cur": fc["opening"], "low": low["closing"], "low_week": low["label"]})

            # 5. unusual expense: last full month vs the 3 months before, ledger by ledger
            fm2 = A.month_end(a) if a == A.month_end(a) else m1 - dt.timedelta(days=1)
            fm1 = A.month_start(fm2)
            base1 = A.add_months(fm1, -3)
            now = {r["id"]: r for r in self.an.top_ledgers(cids, ("dexp", "iexp"), 1, fm1, fm2, n=0)}
            before = {r["id"]: r["amount"] / 3 for r in self.an.top_ledgers(cids, ("dexp", "iexp"), 1, base1, fm1 - dt.timedelta(days=1), n=0)}
            tot = sum(r["amount"] for r in now.values())
            floor = max(50000, 0.02 * tot)
            sp_ = sorted(((r, r["amount"] - before.get(lid, 0)) for lid, r in now.items()
                          if r["amount"] >= 1.5 * before.get(lid, 0) and r["amount"] - before.get(lid, 0) >= floor), key=lambda x: -x[1])
            if sp_:
                r, x = sp_[0]
                avg = before.get(r["id"], 0)
                head = f"{nice(r['name'])}{self._cos(cids, r['id'], L)}"
                txt = (f"Unusual expense in {fm1:%B}: {head} was {inr(r['amount'])} – nothing was spent on it in the 3 months before"
                       if avg < 0.5 else
                       f"Unusual expense in {fm1:%B}: {head} was {inr(r['amount'])}, {r['amount'] / avg:.1f}× its usual {inr(avg)} a month")
                txt += (f"; {len(sp_) - 1} other head{'s' if len(sp_) > 2 else ''} also jumped." if len(sp_) > 1 else ".")
                line("expense", "bad", txt, {"open": {"type": "ledger", "id": r["id"]}},
                     {"cur": r["amount"], "avg": round(avg, 2), "month": fm1.isoformat(), "ledger": r["id"]})
            else:
                big = max(now.values(), key=lambda r: r["amount"], default=None)
                txt = (f"No unusual expense jumps in {fm1:%B} – every head is within 1.5× its 3-month average"
                       + (f" (largest: {nice(big['name'])}{self._cos(cids, big['id'], L)} {inr(big['amount'])})." if big else "."))
                line("expense", "good", txt,
                     {"open": {"type": "metric", "metric": "expenses", "from": fm1.isoformat(), "to": fm2.isoformat()}},
                     {"cur": tot, "month": fm1.isoformat()})

            # 6. ratio red flags (bank ratios, financial year to date)
            R = self.readiness(cids, t)
            reds = [x for x in R["sheet_flags"] if x["light"] == "red"]
            if reds:
                txt = (f"{len(reds)} bank ratio{'s are' if len(reds) > 1 else ' is'} in the red: "
                       + "; ".join(f"{x['name']} {x['shown']} (comfort {bench_short(x['bench'])})" for x in reds[:2])
                       + ".")
                proof = {"view": "mgmt", "tab": "ratios", "mgr": reds[0]["key"]}
            else:
                txt = "No bank ratio is outside the comfort level this year."
                proof = {"view": "mgmt", "tab": "ratios"}
            line("ratios", "bad" if reds else "good", txt, proof, {"reds": [x["key"] for x in reds]})
            return {"asof": a.isoformat(), "today": t.isoformat(), "stale_days": (t - a).days, "lines": lines}
        return self.an.cached(("ux_brief", tuple(cids), t), lambda: mfix(calc()))

    def _cos(self, cids, lid, L):
        co = self._co(cids)(L.get(lid, {}).get("company_id"))
        return f" ({co})" if co else ""


    # ------------------------------------------------------------ top movers (last 30 days vs the 30 before)
    def movers(self, cids, t):
        def calc():
            a = self.asof(cids, t)
            d1, p2 = a - dt.timedelta(days=29), a - dt.timedelta(days=30)
            p1 = p2 - dt.timedelta(days=29)
            L = self.an.ledgers(cids)
            cur, prv = self.an.party_sum(cids, "S", d1, a), self.an.party_sum(cids, "S", p1, p2)
            cust = []
            for lid in set(cur) | set(prv):
                if lid not in L:
                    continue
                x, y = cur.get(lid, 0), prv.get(lid, 0)
                if abs(x - y) >= 0.5:
                    cust.append({"id": lid, "name": nice(L[lid]["name"]), "company_id": L[lid]["company_id"], "cur": round(x, 2), "prev": round(y, 2), "change": round(x - y, 2)})
            cust.sort(key=lambda r: -abs(r["change"]))
            e1 = {r["id"]: r for r in self.an.top_ledgers(cids, ("dexp", "iexp"), 1, d1, a, n=0)}
            e0 = {r["id"]: r["amount"] for r in self.an.top_ledgers(cids, ("dexp", "iexp"), 1, p1, p2, n=0)}
            exp = []
            for lid in set(e1) | set(e0):
                if lid not in L:
                    continue
                x, y = (e1[lid]["amount"] if lid in e1 else 0), e0.get(lid, 0)
                if abs(x - y) >= 0.5:
                    exp.append({"id": lid, "name": nice(L[lid]["name"]), "company_id": L[lid]["company_id"], "cur": round(x, 2), "prev": round(y, 2), "change": round(x - y, 2)})
            exp.sort(key=lambda r: -abs(r["change"]))
            return {"asof": a.isoformat(), "period": [d1.isoformat(), a.isoformat()], "prev": [p1.isoformat(), p2.isoformat()],
                    "customers": cust[:6], "expenses": exp[:6]}
        return self.an.cached(("ux_movers", tuple(cids), t), lambda: mfix(calc()))

    # ------------------------------------------------------------ bank-readiness score
    COMPONENTS = [
        # key, weight, plain label, curve points (value -> points), higher_is_better, what it means
        ("b_current", 20, "Current ratio", [(0.5, 0), (0.75, 20), (1.0, 60), (1.33, 100)], True,
         "Short-term assets ÷ short-term dues. Banks like 1.33 or more."),
        ("b_toltnw", 20, "TOL / TNW", [(3.0, 100), (4.0, 60), (6.0, 0)], False,
         "Everything owed to outsiders ÷ the owners' own money. 3 or less is comfortable."),
        ("b_dscr", 15, "DSCR", [(0.8, 0), (1.0, 30), (1.2, 60), (1.5, 100)], True,
         "Cash earnings ÷ loan instalments + interest due in the year. 1.5 or more is comfortable."),
        ("b_iscr", 10, "Interest cover (ISCR)", [(0.5, 0), (1.0, 20), (1.5, 60), (2.0, 100)], True,
         "EBITDA ÷ interest. 2 or more means interest is easily covered."),
        ("mpbf", 15, "CC / OD within MPBF", [(0.75, 100), (1.0, 70), (1.25, 20), (1.5, 0)], False,
         "CC / OD drawn ÷ the bank limit your working capital supports (Tandon II). Below 1 is within limit."),
        ("b_debtdays", 10, "Debtor days", [(60, 100), (90, 80), (150, 30), (240, 0)], False,
         "How many days of sales customers owe. Fewer is better."),
        ("b_nw", 10, "Net worth positive", None, True, "Capital + reserves. Must be above zero."),
    ]

    @staticmethod
    def _curve(v, pts, up):
        if up:
            if v <= pts[0][0]:
                return pts[0][1]
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                if v <= x1:
                    return y0 + (y1 - y0) * (v - x0) / (x1 - x0)
            return pts[-1][1]
        if v <= pts[0][0]:
            return pts[0][1]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if v <= x1:
                return y0 + (y1 - y0) * (v - x0) / (x1 - x0)
        return pts[-1][1]

    def _score(self, vals, V):
        """vals: key -> (v, cap, na). Returns components list and the 0-100 score."""
        comps = []
        for key, w, lab, pts, up, about in self.COMPONENTS:
            c = {"key": key, "weight": w, "label": lab, "about": about, "points": None, "value": None, "shown": "–", "note": ""}
            if key == "mpbf":
                drawn, lim = V["c.wc_bank"], vals["b_mpbf2"][0]
                c["value"] = None if lim is None else round(drawn / lim, 2) if lim > 0.5 else None
                if drawn < 0.5:
                    c["points"], c["shown"], c["note"] = 100, "no CC / OD used", "No CC / OD drawn"
                elif lim is None or lim <= 0.5:
                    c["points"], c["shown"], c["note"] = 0, f"{inr(drawn)} drawn, MPBF nil", "Working capital does not support the CC / OD drawn"
                else:
                    c["points"] = self._curve(drawn / lim, pts, False)
                    c["shown"] = f"{inr(drawn)} of {inr(lim)} ({drawn / lim * 100:.0f}%)"
            elif key == "b_nw":
                v = vals[key][0]
                c["value"] = v
                c["points"] = None if v is None else (100 if v > 0 else 0)
                c["shown"] = "–" if v is None else inr(v)
            else:
                v, cap, na = vals[key]
                c["value"] = v
                if v is None:
                    if key == "b_toltnw" and na and "negative" in na:
                        c["points"], c["shown"], c["note"] = 0, "n/a", "Net worth is negative"
                    elif key == "b_iscr" and na and "nil" in na:
                        c["points"], c["shown"], c["note"] = 100, "no interest", "No interest cost"
                    else:
                        c["note"] = "Not scored – " + (na or "not available")
                else:
                    c["points"] = self._curve(v, pts, up)
                    c["shown"] = cap or (f"{v:.2f}×" if key != "b_debtdays" else f"{v:.0f} days")
            if c["points"] is not None:
                c["points"] = round(c["points"], 1)
            comps.append(c)
        used = [c for c in comps if c["points"] is not None]
        wsum = sum(c["weight"] for c in used)
        score = round(sum(c["weight"] * c["points"] for c in used) / wsum) if wsum else None
        for c in comps:
            c["contrib"] = round(c["weight"] * c["points"] / wsum, 1) if c["points"] is not None and wsum else None
            c["max"] = round(c["weight"] * 100 / wsum, 1) if c["points"] is not None and wsum else None
        return comps, score

    def _vals(self, F):
        out = {}
        for key in ("b_current", "b_toltnw", "b_dscr", "b_iscr", "b_mpbf2", "b_debtdays", "b_nw"):
            v, terms, na, notes, sok, cap = RA._period_values(RA.SPEC[key], F)
            out[key] = (v, cap if cap and not cap.lstrip("<>−").startswith("0") else None, na)
        return out

    @staticmethod
    def _recalc(V, delta):
        V2 = dict(V)
        for k, d in delta.items():
            V2["c." + k] = V2.get("c." + k, 0.0) + d
        for k in list(RA.SUM_OF) + list(RA.NEG_OF):
            if k in RA.NEG_OF:
                a, b = RA.NEG_OF[k]
                V2["c." + k] = sum(V2.get("c." + x, 0) for x in a) - sum(V2.get("c." + x, 0) for x in b)
            else:
                V2["c." + k] = sum(V2.get("c." + x, 0) for x in RA.SUM_OF[k])
        for k in set(x[2:] for x in V2 if x.startswith("c.")):
            if "o." + k in V2:
                V2["a." + k] = (V2["c." + k] + V2["o." + k]) / 2
        return V2

    def readiness(self, cids, t, month=None):
        def calc():
            a = self.asof(cids, t)
            m = A.month_start(month or a)
            P = MG.mode_periods("ytd", m, t)
            F = self.rat.figures(cids, *P["cur"])
            V = F["v"]
            vals = self._vals(F)
            comps, score = self._score(vals, V)
            band, tone = (("Bank-ready", "good") if (score or 0) >= 75 else ("Needs some work", "watch") if (score or 0) >= 55 else ("Weak", "bad"))
            # actions: what would move the score most
            acts = []
            ag = self.an.aging(cids, P["cur"][1], "debtors")
            x180 = ag["buckets"]["180+"]
            drawn, pay, cash = V["c.wc_bank"], V["c.payables"], V["c.cash_bank"]

            def trial(title, delta, how):
                F2 = dict(F); F2["v"] = self._recalc(V, delta)
                v2 = self._vals(F2)
                c2, s2 = self._score(v2, F2["v"])
                if s2 is None or score is None or s2 - score < 1:
                    return
                moves = []
                for o, n in zip(comps, c2):
                    if o["shown"] != n["shown"] and (n["points"] or 0) - (o["points"] or 0) >= 0.5:
                        moves.append(f"{o['label']} {o['shown']} → {n['shown']}")
                acts.append({"title": title, "how": how, "gain": s2 - score, "new_score": s2, "moves": moves[:3]})
            if x180 >= 0.5:
                use_bank = min(x180, max(drawn, 0))
                trial(f"Collect {inr(x180)} of debtors older than 180 days and use it to "
                      + ("repay CC / OD" if use_bank >= x180 - 0.5 else "repay CC / OD and suppliers" if use_bank > 0.5 else "pay suppliers"),
                      {"receivables": -x180, "wc_bank": -use_bank, "payables": -(x180 - use_bank) if x180 - use_bank <= pay else -pay,
                       "cash_bank": (x180 - use_bank - pay) if x180 - use_bank > pay else 0},
                      "Follow up the oldest customers in the receivables list.")
            if V["c.unsecured_loans"] >= 0.5:
                y = V["c.unsecured_loans"]
                trial(f"Treat {inr(y)} of unsecured loans (promoters / relatives) as equity or sign a subordination letter",
                      {"unsecured_loans": -y, "capital": y}, "Banks count subordinated promoter loans as quasi-equity.")
            lim = vals["b_mpbf2"][0]
            if drawn >= 0.5 and lim is not None and drawn > 0.9 * max(lim, 0):
                z = drawn - 0.9 * max(lim, 0)
                trial(f"Bring in {inr(z)} of fresh capital to repay CC / OD to 90% of MPBF", {"capital": z, "wc_bank": -z},
                      "Brings drawings back within the limit the balance sheet supports.")
            if V["c.TNW"] <= 0:
                z = -V["c.TNW"] + max(100000, 0.1 * abs(V["c.TOL"]) / 3)
                trial(f"Bring in {inr(z)} of capital so net worth turns positive", {"capital": z, "cash_bank": z},
                      "Negative net worth stops most bank appraisals.")
            if cash >= 0.5 and pay >= 0.5 and V["c.CL"] > 0 and V["c.CA"] / V["c.CL"] > 1:
                w = min(cash * 0.5, pay)
                trial(f"Use {inr(w)} of idle cash to pay suppliers", {"cash_bank": -w, "payables": -w},
                      "With a current ratio above 1, paying dues from cash lifts it.")
            if V.get("rev_ann", 0) > 0 and V["c.receivables"] > 0:
                r30 = min(V["c.receivables"], V["rev_ann"] / 365 * 30)
                trial(f"Collect debtors 30 days faster (≈ {inr(r30)}) and repay CC / OD" if drawn >= 0.5 else
                      f"Collect debtors 30 days faster (≈ {inr(r30)})",
                      {"receivables": -r30, "wc_bank": -min(r30, drawn)} if drawn >= 0.5 else {"receivables": -r30, "cash_bank": r30},
                      "Shorter credit terms or earlier follow-up.")
            acts.sort(key=lambda x: -x["gain"])
            sheet = self.rat.sheet(cids, P["cur"], P["ly"], (MG.short_label("ytd", *P["cur"]), MG.short_label("ytd", *P["ly"])))
            flags = [{"key": x["key"], "name": x["name"], "light": x["light"], "bench": x.get("bench") or "",
                      "shown": V2API.ratio_text(x, "cur", RA_fmt)}
                     for x in sheet["ratios"] if x["sec"] == "bank" and x.get("light") in ("red", "amber") and x["cur"] is not None]
            return {"asof": P["cur"][1].isoformat(), "period": [P["cur"][0].isoformat(), P["cur"][1].isoformat()],
                    "label": MG.short_label("ytd", *P["cur"]), "score": score, "band": band, "tone": tone,
                    "components": comps, "actions": acts[:3], "sheet_flags": flags,
                    "method": "Each measure earns 0–100 points on a sliding scale between the bank's comfort level and a weak level; "
                              "the score is the weighted average of the measures that can be worked out (weights shown)."}
        return self.an.cached(("ux_ready", tuple(cids), t, month), lambda: mfix(calc()))

    # ------------------------------------------------------------ alerts since a date
    def alerts(self, cids, since, t):
        def calc():
            a = self.asof(cids, t)
            s = since or (a - dt.timedelta(days=30))
            s = max(min(s, a - dt.timedelta(days=1)), a - dt.timedelta(days=92))
            L = self.an.ledgers(cids)
            out = []
            add = lambda kind, sev, aid, title, detail, proof, amount=0: out.append(
                {"kind": kind, "sev": sev, "id": aid, "title": title, "detail": detail, "proof": proof, "amount": round(amount, 2)})
            # new overdue parties (crossed 90 days since s)
            ag, ag0 = self.an.aging(cids, a, "debtors"), self.an.aging(cids, s, "debtors")
            p0 = {p["id"]: p["over_90"] for p in ag0["parties"]}
            for p in ag["parties"]:
                if p["over_90"] >= 10000 and p0.get(p["id"], 0) < 0.5:
                    add("overdue", "amber", f"od:{p['id']}", f"{self._who(cids, p)} is now overdue 90+ days",
                        f"{inr(p['over_90'])} over 90 days (balance {inr(p['bal'])}); nothing was over 90 days on {_dm(s)}",
                        {"open": {"type": "ledger", "id": p["id"]}}, p["over_90"])
            od = [x for x in out if x["kind"] == "overdue"]
            if len(od) > 5:
                rest = od[5:]
                del out[:]
                out.extend(od[:5])
                add("overdue", "amber", f"od-more:{len(rest)}:{a.isoformat()}", f"{len(rest)} more customers crossed 90 days overdue",
                    f"{inr(sum(x['amount'] for x in rest))} in all – see the receivables list with ageing", {"open": {"type": "list", "kind": "receivables"}},
                    sum(x["amount"] for x in rest))
            # ratio dips across the bank's comfort level (FY to date at s vs now)
            rank = {"green": 0, "amber": 1, "red": 2, None: -1}
            fy_now = (A.fy_start(a), a)
            fy_then = (A.fy_start(s), s)
            sh = self.rat.sheet(cids, fy_now, MG.mode_periods("ytd", A.month_start(a), t)["ly"])
            sh0 = self.rat.sheet(cids, fy_then, MG.mode_periods("ytd", A.month_start(s), t)["ly"])
            old = {x["key"]: x for x in sh0["ratios"]}
            for x in sh["ratios"]:
                o = old.get(x["key"])
                if x["sec"] != "bank" or not o or x["light"] is None or o["light"] is None:
                    continue
                if rank[x["light"]] > rank[o["light"]]:
                    add("ratio", "red" if x["light"] == "red" else "amber", f"ratio:{x['key']}:{x['light']}",
                        f"{x['name']} slipped to {'red' if x['light'] == 'red' else 'watch'}",
                        f"{V2API.ratio_text(x, 'cur', RA_fmt)} now vs {V2API.ratio_text(o, 'cur', RA_fmt)} on {_dm(s)} · comfort {bench_short(x.get('bench'))}",
                        {"view": "mgmt", "tab": "ratios", "mgr": x["key"]})
            # unusual entries dated after s
            ids = ",".join(str(int(c)) for c in cids)
            rows = self.wh.q(f"""SELECT e.company_id, e.master_id, e.ledger_id, e.date, e.amt, v.vtype, v.vno
                FROM entries e JOIN vouchers v ON v.company_id=e.company_id AND v.master_id=e.master_id
                WHERE e.company_id IN ({ids}) AND e.date>? AND e.date<=? AND ABS(e.amt)>=50000 AND v.cancelled=0""",
                             (A.d2i(s), A.d2i(a)))
            big = [r for r in rows if L.get(r[2]) and not L[r[2]]["is_cash"]]
            lids = sorted({r[2] for r in big})
            norm = {}
            for i in range(0, len(lids), 400):
                ch = lids[i:i + 400]
                for lid, avg, n in self.wh.q(f"""SELECT ledger_id, AVG(ABS(amt)), COUNT(*) FROM entries WHERE company_id IN ({ids})
                        AND ledger_id IN ({','.join(map(str, ch))}) AND date BETWEEN ? AND ? GROUP BY ledger_id""",
                                              (A.d2i(s - dt.timedelta(days=365)), A.d2i(s))):
                    norm[lid] = (avg or 0, n)
            seen = set()
            for cid, mid, lid, d, amt, vt, vno in sorted(big, key=lambda r: -abs(r[4])):
                dd = A.i2d(d); l = L[lid]; key = (cid, mid)
                if key in seen:
                    continue
                avg, n = norm.get(lid, (0, 0))
                who = nice(l["name"]) + self._cos(cids, lid, L)
                if n >= 5 and abs(amt) >= 100000 and abs(amt) >= 5 * avg:
                    seen.add(key)
                    add("entry", "amber", f"ent:{cid}:{mid}:{lid}", f"Large entry: {inr(abs(amt))} to {who}",
                        f"{vt} {vno or ''} on {_d(dd)} – {abs(amt) / avg:.0f}× this ledger's usual entry ({inr(avg)})",
                        {"open": {"type": "ledger", "id": lid}}, abs(amt))
                elif (dd.weekday() == 6 or (dd.month, dd.day) in HOLIDAYS) and abs(amt) >= 100000:
                    seen.add(key)
                    add("entry", "info", f"ent:{cid}:{mid}:{lid}", f"{'Sunday' if dd.weekday() == 6 else 'Holiday'} entry: {inr(abs(amt))} – {who}",
                        f"{vt} {vno or ''} dated {dd:%A} {_d(dd)}", {"open": {"type": "ledger", "id": lid}}, abs(amt))
            crow = self.wh.q(f"""SELECT e.company_id, e.master_id, e.ledger_id, e.date, e.amt, v.vtype, v.vno
                FROM entries e JOIN vouchers v ON v.company_id=e.company_id AND v.master_id=e.master_id
                JOIN ledgers l ON l.id=e.ledger_id WHERE e.company_id IN ({ids}) AND e.date>? AND e.date<=? AND l.category='cash'
                AND ABS(e.amt)>=50000 AND CAST(ABS(e.amt) AS INTEGER) % 10000 = 0 AND ABS(e.amt)=CAST(ABS(e.amt) AS INTEGER) AND v.cancelled=0""",
                              (A.d2i(s), A.d2i(a)))
            for cid, mid, lid, d, amt, vt, vno in sorted(crow, key=lambda r: -abs(r[4]))[:10]:
                if (cid, mid) in seen:
                    continue
                seen.add((cid, mid))
                dd = A.i2d(d)
                add("entry", "info", f"cash:{cid}:{mid}", f"Round-sum cash {'receipt' if amt > 0 else 'payment'}: {inr(abs(amt))}",
                    f"{vt} {vno or ''} on {_d(dd)} – {nice(L[lid]['name'])}{self._cos(cids, lid, L)}",
                    {"open": {"type": "ledger", "id": lid}}, abs(amt))
            fc = self.mgm.forecast_full(cids, t)
            snap = {"neg_weeks": [w["from"] for w in fc["weeks"] if w["closing"] < 0],
                    "neg_detail": {w["from"]: {"label": w["label"], "to": w["to"], "closing": w["closing"]} for w in fc["weeks"] if w["closing"] < 0}}
            ents = [x for x in out if x["kind"] == "entry"]
            others = [x for x in out if x["kind"] != "entry"]
            return {"asof": a.isoformat(), "since": s.isoformat(), "today": t.isoformat(),
                    "alerts": others + sorted(ents, key=lambda x: -x["amount"])[:25], "snapshot": snap}
        return self.an.cached(("ux_alerts", tuple(cids), since, t), lambda: mfix(calc()))


def bench_short(b):
    b = (b or "").split(";")[0]
    return b.replace("(indicative)", "").replace("comfortable", "").replace("average", "").strip() or "–"


def mfix(o):
    """minus sign: '-₹' -> '−₹' everywhere in the strings we send."""
    if isinstance(o, str):
        return o.replace("-₹", "−₹")
    if isinstance(o, list):
        return [mfix(x) for x in o]
    if isinstance(o, dict):
        return {k: mfix(v) for k, v in o.items()}
    return o


def nice(n):
    return RA.co_short(n)


def RA_fmt(v, unit):
    if v is None:
        return "n/a"
    if unit == "x":
        return f"{v:.2f}×"
    if unit == "%":
        return f"{v:.1f}%"
    if unit == "days":
        return f"{v:.0f} days" if abs(v) <= 999 else (">" if v > 0 else "<−") + "999 days"
    return inr(v)
