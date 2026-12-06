# -*- coding: utf-8 -*-
"""
make_fixture_db.py - deterministic synthetic books for tests (no client data)
===========================================================================
Builds a warehouse through the REAL sync engine (tally_sync.SyncEngine) talking
to the mock Tally (app/_tests/mock_tally.py), i.e. the same code path as a live
sync: company list -> masters -> month-by-month vouchers with item lines ->
edits in "Tally" (altered / deleted / added vouchers) -> incremental sync ->
deep check -> "Fetch closing stock" for every month-end.

Three companies, placeholder names only:
  * Acme Trading Private Limited - books from 1 Apr 2024, entries up to "today"
  * Alpha Plywood                - books start this financial year (1 Apr 2026)
  * Beta Infra                   - stale: last entry 14 Aug 2026
Fixed random seed and fixed today (2026-11-20, use it as config today_override).

Run:   python3 tools/make_fixture_db.py [out.db]     (default app/data/fixture_books.db)
Prints row counts and sums; two runs print identical numbers (and digest).
"""
import os, sys, random, hashlib, datetime as dt
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "_tests"))
import warehouse as W, tally_sync as S, mock_tally as M   # noqa: E402

TODAY = dt.date(2026, 11, 20)
SEED = 20261120
DEFAULT_OUT = os.path.join(APP, "data", "fixture_books.db")

COMPANIES = [
    dict(name="Acme Trading Private Limited", books_from=dt.date(2024, 4, 1), last=TODAY, scale=1.0, seed=1, edits=True),
    dict(name="Alpha Plywood", books_from=dt.date(2026, 4, 1), last=dt.date(2026, 11, 19), scale=0.5, seed=2),
    dict(name="Beta Infra", books_from=dt.date(2024, 4, 1), last=dt.date(2026, 8, 14), scale=0.7, seed=3),
]

# Tally's reserved groups: (name, parent, is_revenue, is_deemed_positive); a user sub-group last
GROUPS = [
    ("Capital Account", "Primary", 0, 0), ("Reserves & Surplus", "Capital Account", 0, 0),
    ("Loans (Liability)", "Primary", 0, 0), ("Secured Loans", "Loans (Liability)", 0, 0),
    ("Unsecured Loans", "Loans (Liability)", 0, 0), ("Bank OD A/c", "Loans (Liability)", 0, 0),
    ("Current Liabilities", "Primary", 0, 0), ("Duties & Taxes", "Current Liabilities", 0, 0),
    ("Provisions", "Current Liabilities", 0, 0), ("Sundry Creditors", "Current Liabilities", 0, 0),
    ("Fixed Assets", "Primary", 0, 1), ("Investments", "Primary", 0, 1), ("Current Assets", "Primary", 0, 1),
    ("Bank Accounts", "Current Assets", 0, 1), ("Cash-in-Hand", "Current Assets", 0, 1),
    ("Deposits (Asset)", "Current Assets", 0, 1), ("Loans & Advances (Asset)", "Current Assets", 0, 1),
    ("Stock-in-Hand", "Current Assets", 0, 1), ("Sundry Debtors", "Current Assets", 0, 1),
    ("Sales Accounts", "Primary", 1, 0), ("Purchase Accounts", "Primary", 1, 1),
    ("Direct Incomes", "Primary", 1, 0), ("Direct Expenses", "Primary", 1, 1),
    ("Indirect Incomes", "Primary", 1, 0), ("Indirect Expenses", "Primary", 1, 1),
    ("Suspense A/c", "Primary", 0, 0), ("Misc. Expenses (ASSET)", "Primary", 0, 1),
    ("Branch / Divisions", "Primary", 0, 0),
    ("Sundry Debtors - Retail", "Sundry Debtors", 0, 1),
]
VTYPES = [("Sales", "Sales"), ("Purchase", "Purchase"), ("Receipt", "Receipt"), ("Payment", "Payment"),
          ("Contra", "Contra"), ("Journal", "Journal"), ("Credit Note", "Credit Note"), ("Debit Note", "Debit Note"),
          ("GST Sale", "Sales"), ("Delivery Note", "Delivery Note"), ("Sales Order", "Sales Order")]

# customers: (name, group, interstate, pay-lag days, weight, credit period)
CUSTOMERS = [
    ("Delta Traders", "Sundry Debtors", 0, 8, 6, "30 Days"),
    ("Epsilon Builders", "Sundry Debtors", 0, 20, 5, "30 Days"),
    ("Zeta Hardware", "Sundry Debtors", 1, 32, 5, "45 Days"),
    ("Omega Foods", "Sundry Debtors", 0, 40, 4, "45 Days"),
    ("Client B Beverages", "Sundry Debtors", 1, 55, 4, "60 Days"),
    ("Client C Infra", "Sundry Debtors", 0, 70, 3, "60 Days"),
    ("Eta Enterprises", "Sundry Debtors", 0, 95, 3, "60 Days"),
    ("Theta Retail", "Sundry Debtors - Retail", 0, 14, 2, "15 Days"),
    ("Iota Stores", "Sundry Debtors - Retail", 0, 130, 2, "30 Days"),
    ("Kappa Distributors", "Sundry Debtors", 1, 170, 2, "90 Days"),
    ("Lambda Agencies", "Sundry Debtors", 0, 240, 1, "30 Days"),
    ("Mu Constructions", "Sundry Debtors", 0, 9999, 1, "30 Days"),     # stopped paying: 180+ bucket
]
ADV_CUSTOMER = "Nu Projects"          # paid an advance, nothing billed yet
# suppliers: (name, interstate, pay-lag days, weight, credit period)
SUPPLIERS = [
    ("Gamma Industries", 0, 25, 5, "30 Days"), ("Sigma Mills", 1, 40, 4, "45 Days"),
    ("Tau Polymers", 0, 60, 3, "60 Days"), ("Upsilon Steel", 1, 15, 3, "15 Days"),
    ("Chi Chemicals", 0, 100, 2, "90 Days"), ("Psi Packaging", 0, 200, 1, "30 Days"),
]
ADV_SUPPLIER = "Omicron Machinery"    # we paid an advance, nothing billed yet
# items: (name, unit, sale rate)
ITEMS = [("Plywood 18mm", "Sht", 2150.0), ("Plywood 12mm", "Sht", 1640.0), ("Laminate Sheet", "Sht", 980.0),
         ("Steel Pipe", "Nos", 760.0), ("Cement Bag", "Bags", 410.0), ("Door Hinge", "Nos", 85.0),
         ("Adhesive 5kg", "Box", 1250.0), ("Wire Roll", "Rol", 1890.0)]
COST = 0.70                            # cost of goods as a share of sale value

L_B1, L_B2, L_CASH, L_CC = "Bank One Current A/c", "Bank Two Current A/c", "Cash", "Bank One CC A/c"
L_FD, L_TL, L_UL = "Fixed Deposit - Bank One", "Term Loan - Bank Two", "Unsecured Loan - Owner Person"
L_SL, L_SI, L_PL, L_PI = "Sales Local", "Sales Interstate", "Purchase Local", "Purchase Interstate"
OUT = ("Output CGST", "Output SGST", "Output IGST")
INP = ("Input CGST", "Input SGST", "Input IGST")
L_GST = "GST Payable"
SEASON = {4: .85, 5: .9, 6: .95, 7: .9, 8: .95, 9: 1.0, 10: 1.15, 11: 1.1, 12: 1.05, 1: 1.0, 2: 1.05, 3: 1.3}


def d2i(d):
    return d.year * 10000 + d.month * 100 + d.day


def tdate(d):
    return f"{d.day}-{d:%b}-{d:%y}"


def fy_end(d):
    return dt.date(d.year + (d.month >= 4), 3, 31)


def month_end(d):
    return dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1) - dt.timedelta(days=1)


def r2(x):
    return round(x + 0.0, 2)


def xml_recs(rows):
    return ("<MISDATA>" + "".join("<R>" + "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in r.items()) + "</R>"
                                  for r in rows) + "</MISDATA>").encode("utf-8")


class Gen:
    """Generates one company's books as the mock Tally will serve them."""

    def __init__(self, spec):
        self.s = spec
        self.k = spec["scale"]
        self.rng = random.Random(SEED * 10 + spec["seed"])
        self.bf, self.last = spec["books_from"], spec["last"]
        self.book = M.Book()
        self.book.company = spec["name"]
        self.book.books_from = d2i(self.bf)
        self.ledgers = {}           # name -> [parent, opening (+ = debit)]
        self.bal = {}               # running balance, + = debit
        self.fy1 = None             # balances at the end of the first financial year
        self.open = {}              # party -> [[date, amount, bill no]] unsettled bills (FIFO)
        self.vno = {}
        self.stock = 0.0
        self.cogs30 = []            # (date, cost) for the purchase rule
        self.gst_due = 0.0

    # ------------------------------------------------ masters
    def ledger(self, name, parent, opening=0.0):
        self.ledgers[name] = [parent, r2(opening)]
        self.bal[name] = r2(opening)

    def setup(self):
        k = self.k
        self.ledger(L_B1, "Bank Accounts", 600000 * k)
        self.ledger(L_B2, "Bank Accounts", 250000 * k)
        self.ledger(L_CASH, "Cash-in-Hand", 80000 * k)
        self.ledger(L_CC, "Bank OD A/c", -1500000 * k)
        self.ledger(L_FD, "Deposits (Asset)", 500000 * k)
        self.ledger("Security Deposit - Office", "Deposits (Asset)", 200000 * k)
        self.ledger("Mutual Fund - Liquid Plan", "Investments", 400000 * k)
        self.ledger(L_TL, "Secured Loans", -2000000 * k)
        self.ledger(L_UL, "Unsecured Loans", 0)
        self.ledger("Plant & Machinery", "Fixed Assets", 1800000 * k)
        self.ledger("Furniture & Fixtures", "Fixed Assets", 300000 * k)
        self.ledger("Computers", "Fixed Assets", 150000 * k)
        self.ledger("Capital Account - Owner Person", "Capital Account", -1000000 * k)
        self.ledger("Profit & Loss A/c", "Primary", 0)
        self.ledger("Staff Advance", "Loans & Advances (Asset)", 25000 * k)
        for n in (L_SL, L_SI):
            self.ledger(n, "Sales Accounts")
        for n in (L_PL, L_PI):
            self.ledger(n, "Purchase Accounts")
        for n in OUT + INP:
            self.ledger(n, "Duties & Taxes")
        self.ledger(L_GST, "Duties & Taxes", -120000 * k)
        self.ledger("TDS Payable", "Duties & Taxes")
        for n in ("Freight Inward", "Wages", "Power & Fuel"):
            self.ledger(n, "Direct Expenses")
        for n in ("Salary", "Rent", "Electricity", "Office Expenses", "Telephone & Internet", "Repairs & Maintenance",
                  "Bank Charges", "Interest on CC", "Interest on Term Loan", "Depreciation", "Travelling Expenses"):
            self.ledger(n, "Indirect Expenses")
        self.ledger("Interest on FD", "Indirect Incomes")
        self.ledger("Discount Received", "Indirect Incomes")
        self.ledger("Scrap Sales", "Direct Incomes")
        for i, (n, g, *_r) in enumerate(CUSTOMERS):
            op = (180000, 0, 95000, 0, 140000, 0, 60000, 0, 45000, 120000, 35000, 220000)[i] * k
            self.ledger(n, g, op)
            self.open[n] = [[self.bf - dt.timedelta(days=1), r2(op), "Opening"]] if op else []
        self.ledger(ADV_CUSTOMER, "Sundry Debtors")
        self.open[ADV_CUSTOMER] = []
        for i, (n, *_r) in enumerate(SUPPLIERS):
            op = (260000, 180000, 0, 90000, 120000, 75000)[i] * k
            self.ledger(n, "Sundry Creditors", -op)
            self.open[n] = [[self.bf - dt.timedelta(days=1), r2(op), "Opening"]] if op else []
        self.ledger(ADV_SUPPLIER, "Sundry Creditors")
        self.open[ADV_SUPPLIER] = []
        # opening stock (fetched as the Stock-in-Hand closing on the day before books begin) is
        # part of the capital side, as in Tally: P&L opening balances the trial balance
        self.stock = r2(3000000 * k)
        self.book.stock[d2i(self.bf - dt.timedelta(days=1))] = self.stock
        tot = r2(sum(v[1] for v in self.ledgers.values()))
        self.ledgers["Profit & Loss A/c"][1] = r2(-tot - self.stock)
        self.bal["Profit & Loss A/c"] = self.ledgers["Profit & Loss A/c"][1]

    # ------------------------------------------------ vouchers
    def vch(self, d, vt, party, lines, items=(), cancelled=False, prefix=None):
        lines = [(l, r2(a)) for l, a in lines if r2(a)]
        assert abs(sum(a for _, a in lines)) < 0.005, (vt, lines)
        fy = fy_end(d).year
        key = (prefix or vt[:3].upper(), fy)
        self.vno[key] = self.vno.get(key, 0) + 1
        no = f"{key[0]}/{(fy - 1) % 100:02d}-{fy % 100:02d}/{self.vno[key]:04d}"
        mid = len(self.book.v) + 1
        self.book.v[mid] = {"D": str(d2i(d)), "T": vt, "N": no, "I": str(mid), "A": str(mid), "P": party,
                            "C": "Yes" if cancelled else "No", "O": "No",
                            "E": [] if cancelled else [(l, f"{-a:.2f}") for l, a in lines], "J": list(items)}
        self.book.max_alter = mid
        if not cancelled:
            for l, a in lines:
                self.bal[l] = r2(self.bal[l] + a)
        return no

    def settle(self, party, amt):
        """FIFO: amt clears the oldest unsettled bills of party; returns what was left over."""
        q = self.open[party]
        while q and amt > 0.005:
            x = min(q[0][1], amt)
            q[0][1] = r2(q[0][1] - x)
            amt = r2(amt - x)
            if q[0][1] < 0.005:
                q.pop(0)
        return amt

    def pick(self, rows, wi):
        return self.rng.choices(rows, weights=[r[wi] for r in rows])[0]

    def lines_for(self, buy):
        out, tot = [], 0.0
        for name, unit, rate in self.rng.sample(ITEMS, self.rng.randint(1, 3)):
            qty = self.rng.randint(25, 120) if buy else self.rng.randint(5, 40)
            r = rate * (COST if buy else 1) * self.rng.uniform(0.95, 1.05)
            amt = r2(qty * r)
            tot += amt
            out.append((name, unit, qty, amt))
        return out, r2(tot)

    def taxes(self, taxable, inter, names):
        if inter:
            return [(names[2], r2(taxable * 0.18))]
        h = r2(taxable * 0.09)
        return [(names[0], h), (names[1], h)]

    def sale(self, d, cust=None):
        c = cust or self.pick(CUSTOMERS, 4)
        if c[3] > 5000 and (d - self.bf).days > 120:
            c = CUSTOMERS[0]              # the customer who stopped paying is not billed any more
        items, taxable = self.lines_for(False)
        tx = self.taxes(taxable, c[2], OUT)
        total = r2(taxable + sum(a for _, a in tx))
        vt = "GST Sale" if c[2] else "Sales"
        no = self.vch(d, vt, c[0], [(c[0], total), (L_SI if c[2] else L_SL, -taxable)] + [(n, -a) for n, a in tx],
                      [(n, f" {q} {u}", f" {q} {u}", f"{a:.2f}", "No") for n, u, q, a in items], prefix="S")
        self.open[c[0]].append([d, total, no])
        self.stock -= taxable * COST
        self.cogs30.append((d, taxable * COST))

    def purchase(self, d):
        s = self.pick(SUPPLIERS, 3)
        items, taxable = self.lines_for(True)
        tx = self.taxes(taxable, s[1], INP)
        fr = r2(taxable * 0.01) if self.rng.random() < 0.4 else 0.0
        total = r2(taxable + fr + sum(a for _, a in tx))
        no = self.vch(d, "Purchase", s[0], [(L_PI if s[1] else L_PL, taxable), ("Freight Inward", fr)] + tx + [(s[0], -total)],
                      [(n, f" {q} {u}", f" {q} {u}", f"{-a:.2f}", "Yes") for n, u, q, a in items], prefix="P")
        self.open[s[0]].append([d, total, no])
        self.stock += taxable

    def credit_note(self, d):
        c = self.pick(CUSTOMERS[:8], 4)
        name, unit, rate = self.rng.choice(ITEMS)
        q = self.rng.randint(1, 6)
        taxable = r2(q * rate)
        tx = self.taxes(taxable, c[2], OUT)
        total = r2(taxable + sum(a for _, a in tx))
        self.vch(d, "Credit Note", c[0], [(L_SI if c[2] else L_SL, taxable)] + tx + [(c[0], -total)],
                 [(name, f" {q} {unit}", f" {q} {unit}", f"{-taxable:.2f}", "Yes")], prefix="CN")
        self.settle(c[0], total)
        self.stock += taxable * COST

    def debit_note(self, d):
        s = self.pick(SUPPLIERS[:4], 3)
        name, unit, rate = self.rng.choice(ITEMS)
        q = self.rng.randint(2, 10)
        taxable = r2(q * rate * COST)
        tx = self.taxes(taxable, s[1], INP)
        total = r2(taxable + sum(a for _, a in tx))
        self.vch(d, "Debit Note", s[0], [(s[0], total), (L_PI if s[1] else L_PL, -taxable)] + [(n, -a) for n, a in tx],
                 [(name, f" {q} {unit}", f" {q} {unit}", f"{taxable:.2f}", "No")], prefix="DN")
        self.settle(s[0], total)
        self.stock -= taxable

    def pay(self, d, ledger, amt, bank, party=None, vt="Payment"):
        self.vch(d, vt, party or ledger, [(ledger, amt), (bank, -amt)])

    def collect(self, d):
        for c in CUSTOMERS:
            if self.rng.random() >= 0.09:
                continue
            due = r2(sum(b[1] for b in self.open[c[0]] if (d - b[0]).days >= c[3]))
            if due <= 0:
                continue
            amt = due if self.rng.random() > 0.2 else r2(due * 0.5)
            bank = self.rng.choices([L_B1, L_B2, L_CASH], weights=[6, 3, 1])[0]
            if bank == L_CASH:
                amt = min(amt, 150000.0)
            self.vch(d, "Receipt", c[0], [(bank, amt), (c[0], -amt)])
            self.settle(c[0], amt)

    def pay_suppliers(self, d):
        for s in SUPPLIERS:
            if self.rng.random() >= 0.08:
                continue
            due = r2(sum(b[1] for b in self.open[s[0]] if (d - b[0]).days >= s[2]))
            if due <= 0:
                continue
            bank = L_CC if self.rng.random() < 0.6 else L_B1
            self.vch(d, "Payment", s[0], [(s[0], due), (bank, -due)])
            self.settle(s[0], due)

    def month_end_entries(self, d):
        k = self.k
        cc = -self.bal[L_CC]
        if cc > 0:
            self.vch(d, "Journal", "Interest on CC", [("Interest on CC", cc * 0.0085), (L_CC, -cc * 0.0085)])
        self.pay(d, "Bank Charges", self.rng.randint(300, 1800), L_B1)
        # GST: set inputs off against outputs; the net goes to GST Payable
        out = {n: -self.bal[n] for n in OUT}
        inp = {n: self.bal[n] for n in INP}
        lines = [(n, a) for n, a in out.items()] + [(n, -a) for n, a in inp.items()]
        net = r2(sum(out.values()) - sum(inp.values()))
        self.vch(d, "Journal", L_GST, lines + [(L_GST, -net)])
        self.gst_due = max(0.0, -self.bal[L_GST])
        if d.month in (6, 9, 12, 3):
            fd = r2(self.bal[L_FD] * 0.07 / 4)
            self.vch(d, "Journal", "Interest on FD", [(L_FD, fd), ("Interest on FD", -fd)])
        if d.month == 3:
            for n, rate in (("Plant & Machinery", .15), ("Furniture & Fixtures", .10), ("Computers", .40)):
                dep = r2(self.bal[n] * rate)
                self.vch(d, "Journal", "Depreciation", [("Depreciation", dep), (n, -dep)])
        if d.month == 9 and self.rng.random() < 0.5:
            self.vch(d, "Journal", "Discount Received", [("Gamma Industries", 2500 * k), ("Discount Received", -2500 * k)])
            self.settle("Gamma Industries", r2(2500 * k))

    def day(self, d):
        k, rng = self.k, self.rng
        sunday = d.weekday() == 6
        years = (d - dt.date(2024, 4, 1)).days / 365.0
        if not sunday:
            lam = 1.6 * k * SEASON[d.month] * (1 + 0.12 * years)
            n = int(lam) + (1 if rng.random() < lam - int(lam) else 0)
            for _ in range(n):
                self.sale(d)
            self.cogs30 = [(x, c) for x, c in self.cogs30 if (d - x).days < 30]
            target = max(1.3 * sum(c for _, c in self.cogs30), 600000 * k)
            if self.stock < target and rng.random() < 0.6:
                for _ in range(rng.randint(1, 2)):
                    self.purchase(d)
            self.collect(d)
            self.pay_suppliers(d)
            if rng.random() < 0.04:
                self.credit_note(d)
            if rng.random() < 0.02:
                self.debit_note(d)
            if rng.random() < 0.05:
                self.pay(d, "Office Expenses", rng.randint(800, 6500), L_CASH)
            if rng.random() < 0.03:
                self.pay(d, "Travelling Expenses", rng.randint(2000, 18000), L_B1)
        if d.day == 1:
            self.pay(d, "Salary", r2(200000 * k * (1 + 0.08 * int(years))), L_B1)
        if d.day == 5:
            self.pay(d, "Rent", r2(60000 * k * (1.05 ** int(years))), L_B1)
        if d.day == 7:
            tl = -self.bal[L_TL]
            if tl > 0:
                it = r2(tl * 0.10 / 12)
                pr = min(r2(60000 * k), r2(tl))
                self.vch(d, "Payment", L_TL, [(L_TL, pr), ("Interest on Term Loan", it), (L_B2, -(pr + it))])
        if d.day == 10:
            self.pay(d, "Electricity", rng.randint(28000, 46000) * k, L_B2)
            self.pay(d, "Power & Fuel", rng.randint(15000, 30000) * k, L_B2)
        if d.day == 15:
            self.pay(d, "Telephone & Internet", rng.randint(4000, 7000), L_B1)
            rep = 180000 * k if (d.year, d.month) == (2026, 10) else rng.randint(12000, 26000) * k
            self.pay(d, "Repairs & Maintenance", rep, L_B1)
        if d.day == 20 and self.gst_due > 0:
            self.pay(d, L_GST, self.gst_due, L_B1)
            self.gst_due = 0.0
        if d.weekday() == 5:
            self.pay(d, "Wages", rng.randint(18000, 30000) * k, L_CASH)
        # one-off events
        if d == dt.date(2025, 6, 18):
            self.pay(d, "Computers", 240000 * k, L_B1)
        if d == dt.date(2025, 8, 12):
            self.pay(d, L_FD, 300000 * k, L_B1)
        if d == dt.date(2026, 1, 9):
            self.vch(d, "Receipt", L_UL, [(L_B1, 500000 * k), (L_UL, -500000 * k)])
        if d == dt.date(2025, 11, 3):
            self.vch(d, "Journal", "Scrap Sales", [(L_CASH, 14000 * k), ("Scrap Sales", -14000 * k)])
        if d == self.last - dt.timedelta(days=24):
            self.vch(d, "Receipt", ADV_CUSTOMER, [(L_B1, 250000 * k), (ADV_CUSTOMER, -250000 * k)])
        if d == self.last - dt.timedelta(days=30):
            self.pay(d, ADV_SUPPLIER, 120000 * k, L_B1)
        if d == self.last - dt.timedelta(days=40):
            self.vch(d, "Sales", "Delta Traders", [], cancelled=True, prefix="S")      # a cancelled invoice
        # money between accounts (contra)
        if not sunday:
            if self.bal[L_CASH] > 150000 * k:
                amt = r2(self.bal[L_CASH] - 50000 * k)
                self.vch(d, "Contra", L_B1, [(L_B1, amt), (L_CASH, -amt)])
            elif self.bal[L_CASH] < 20000 * k:
                self.vch(d, "Contra", L_CASH, [(L_CASH, 60000 * k), (L_B1, -60000 * k)])
            if self.bal[L_B2] > 800000 * k:
                amt = r2(self.bal[L_B2] - 300000 * k)
                self.vch(d, "Contra", L_B1, [(L_B1, amt), (L_B2, -amt)])
            if self.bal[L_B1] < 200000 * k:
                self.vch(d, "Contra", L_B1, [(L_B1, 500000 * k), (L_CC, -500000 * k)])
            elif self.bal[L_B1] > 1500000 * k and self.bal[L_CC] < -500000 * k:
                amt = min(r2(self.bal[L_B1] - 800000 * k), r2(-self.bal[L_CC] - 500000 * k))   # CC stays drawn
                self.vch(d, "Contra", L_CC, [(L_CC, amt), (L_B1, -amt)])
        if d == month_end(d):
            self.month_end_entries(d)

    def run(self):
        self.setup()
        first_fy_end = fy_end(self.bf)
        d = self.bf
        while d <= self.last:
            self.day(d)
            if d == month_end(d):
                self.book.stock[d2i(d)] = r2(self.stock)
            if d == first_fy_end:
                self.fy1 = dict(self.bal)
            d += dt.timedelta(days=1)
        # Tally still answers the stock as at later month-ends (nothing moved after the last entry)
        while d <= TODAY:
            if d == month_end(d):
                self.book.stock[d2i(d)] = r2(self.stock)
            d += dt.timedelta(days=1)
        if self.fy1 is None:
            self.fy1 = dict(self.bal)
        self.masters()
        return self.book

    def masters(self):
        cp = {c[0]: c[5] for c in CUSTOMERS}
        cp.update({s[0]: s[4] for s in SUPPLIERS})
        fe = fy_end(self.bf)
        self.book.masters["Group"] = xml_recs(
            {"N": n, "P": p, "PG": n if p == "Primary" or n != "Sundry Debtors - Retail" else "Sundry Debtors",
             "Y": "Yes" if y else "No", "DB": "Yes" if db else "No"} for n, p, y, db in GROUPS)
        self.book.masters["VoucherType"] = xml_recs({"N": n, "P": p} for n, p in VTYPES)
        self.book.masters["Ledger"] = xml_recs(
            {"N": n, "P": p, "O": f"{-o:.2f}", "C": f"{-self.fy1[n]:.2f}", "A": i + 1, "I": i + 1,
             "PF": tdate(self.bf), "PT": tdate(fe)} for i, (n, (p, o)) in enumerate(self.ledgers.items()))
        bills = []
        for party, q in self.open.items():
            sign = 1 if self.ledgers[party][0].startswith("Sundry Debtors") else -1
            for d, amt, no in q:
                bills.append({"N": no, "P": party, "D": d2i(d), "B": f"{-sign * amt:.2f}", "CP": cp.get(party, "")})
        self.book.masters["Bills"] = xml_recs(bills)


def edit_in_tally(book):
    """What a user does in Tally after the first sync: alter, delete and add vouchers."""
    vs = sorted(book.v.values(), key=lambda v: int(v["I"]))
    pays = [int(v["I"]) for v in vs if v["T"] == "Payment" and v["P"] in ("Telephone & Internet", "Travelling Expenses")
            and v["D"] >= "20260901"]
    for mid in pays[:2]:
        book.alter(mid, factor=2)
    gone = [int(v["I"]) for v in vs if v["D"].startswith("202609") and v["T"] in ("Sales", "Payment") and v["E"]
            and v["P"] in ("Office Expenses", "Omega Foods")][:3]
    for mid in gone:
        book.delete(mid)
    book.add(20261119, L_B1, "Delta Traders", 50000.0)
    return len(pays[:2]), len(gone), 1


SUMS = [("companies", "COUNT(*), SUM(books_from), SUM(last_vch_date), SUM(alt_vch_id)"),
        ("groups", "COUNT(*), SUM(is_revenue), SUM(is_debit)"),
        ("ledgers", "COUNT(*), ROUND(SUM(opening),2), ROUND(SUM(tally_closing),2), SUM(is_cash)"),
        ("vtypes", "COUNT(*), SUM(accounting)"),
        ("vouchers", "COUNT(*), SUM(master_id), SUM(alter_id), SUM(date), SUM(cancelled)"),
        ("entries", "COUNT(*), ROUND(SUM(amt),2), ROUND(SUM(ABS(amt)),2)"),
        ("inv_lines", "COUNT(*), ROUND(SUM(qty),3), ROUND(SUM(amt),2)"),
        ("inv_months", "COUNT(*), SUM(ym)"),
        ("bills", "COUNT(*), ROUND(SUM(amount),2)"),
        ("closing_stock", "COUNT(*), ROUND(SUM(value),2), SUM(as_of)"),
        ("sum_month", "COUNT(*), ROUND(SUM(dr),2), ROUND(SUM(cr),2), SUM(n)"),
        ("sum_day", "COUNT(*), ROUND(SUM(dr),2), ROUND(SUM(cr),2)"),
        ("cash_day", "COUNT(*), ROUND(SUM(inflow),2), ROUND(SUM(outflow),2)"),
        ("party_month", "COUNT(*), ROUND(SUM(amt),2)"),
        ("bal_month", "COUNT(*), ROUND(SUM(cum_dr),2), ROUND(SUM(cum_cr),2)"),
        ("cat_month", "COUNT(*), ROUND(SUM(dr),2), ROUND(SUM(cr),2), ROUND(SUM(cash_in),2), ROUND(SUM(cash_out),2)"),
        ("month_state", "COUNT(*), SUM(vouchers), SUM(entries)")]


def summary(wh):
    out = []
    for t, expr in SUMS:
        out.append(f"{t:<14} " + " ".join(str(x) for x in wh.q1(f"SELECT {expr} FROM {t}")))
    for c in wh.companies():
        n = wh.q1("SELECT COUNT(*), ROUND(SUM(ABS(amt)),2) FROM entries WHERE company_id=?", (c["id"],))
        out.append(f"company {c['id']} {c['name']}: books_from {c['books_from']} last {c['last_vch_date']} "
                   f"entries {n[0]} turnover {n[1]}")
    return out


def build(out=DEFAULT_OUT, quiet=False):
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(out + ext):
            os.remove(out + ext)
    books = [Gen(s).run() for s in COMPANIES]
    tally = M.MultiBook(books)
    srv = M.serve(tally, 0)
    try:
        wh = W.Warehouse(out)
        eng = S.SyncEngine(wh, {"sync_pause_s": 0}, client=S.TallyClient("127.0.0.1", srv.server_address[1], retries=1),
                           log=lambda m: None)
        eng.backfill(today=TODAY)
        alt, dele, add = edit_in_tally(books[0])
        inc = eng.incremental(today=TODAY)
        deep = eng.deep_check(today=TODAY)
        for c in wh.companies():
            b = tally.books[c["name"]]
            dates = sorted(x for x in b.stock if x <= d2i(TODAY))
            res = S.fetch_closing_stock(c["name"], dates, client=eng.client, wh=wh, cid=c["id"], pause=0)
            bad = [r for r in res if r["value"] is None]
            if bad:
                raise SystemExit(f"stock fetch failed for {c['name']}: {bad[:2]}")
        wh.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        srv.shutdown()
    lines = summary(wh)
    if not quiet:
        print(f"built {out}")
        print(f"edits in Tally: altered {alt}, deleted {dele}, added {add}; incremental {inc}; "
              f"deep check re-pulled {[(n, [m[0] for m in r]) for n, r in deep]}")
        print("\n".join(lines))
        print("digest", hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16])
    return wh, lines


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OUT)
