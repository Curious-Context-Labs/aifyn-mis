# -*- coding: utf-8 -*-
"""
tally_sync.py - READ-ONLY sync engine: Tally (port 9000) -> local warehouse
===========================================================================
Only "Export" requests are ever sent to Tally. Nothing is imported, altered
or deleted in Tally, and no Tally setting is changed.

Why this scales to very large companies
---------------------------------------
* Lean requests: an inline TDL report asks Tally for exactly 10 fields per
  voucher (date, type, number, ids, party, and ledger+amount per line)
  ~ 300 bytes per voucher instead of ~3,000 bytes for a full voucher dump.
* Small pieces: vouchers are pulled one month at a time using Tally's own
  period (SVFROMDATE/SVTODATE, which Tally serves from its date index), plus
  an exact YYYYMMDD trim. If a month is slow or fails, that month (and later
  ones) are automatically split into weeks, then single days.
* Streaming: the response is parsed while it downloads and written to SQLite
  in batches, so memory use stays flat whether a month has 100 or 1,00,000
  vouchers.
* Resumable: every finished month is check-pointed. If the PC sleeps or Tally
  is closed mid-way, the next run continues from the first unfinished month.
* Incremental: Tally gives every change a new AlterID. A sync first asks the
  company's latest AlterID (one tiny request). If it is unchanged, nothing
  else is asked. Otherwise only vouchers with AlterID > last-seen are pulled.
* Deletions: a "deep check" compares, month by month, the list of voucher IDs
  in Tally with the IDs stored locally and re-pulls only months that differ.
* Politeness: a short pause between requests so Tally stays responsive for
  the people working in it.
"""
import time, json, threading, datetime as dt, urllib.request, urllib.error, socket, re, traceback, html
from xml.sax.saxutils import escape as _x

import warehouse as W

FIELDS_V = [("D", '$$PyrlYYYYMMDDFormat:$Date:""'), ("T", "$VoucherTypeName"), ("N", "$VoucherNumber"),
            ("I", "$MasterID"), ("A", "$AlterID"), ("P", "$PartyLedgerName"), ("C", "$IsCancelled"),
            ("O", "$IsOptional")]
NUMK = '$$Number:($$PyrlYYYYMMDDFormat:$Date:"")'


def _sv(frm, to, company):
    s = "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
    if frm:
        s += f"<SVFROMDATE>{frm}</SVFROMDATE>"
    if to:
        s += f"<SVTODATE>{to}</SVTODATE>"
    if company:
        s += f"<SVCURRENTCOMPANY>{_x(company)}</SVCURRENTCOMPANY>"
    return s


def _env(rid, sv, tdl):
    return (f"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Data</TYPE>"
            f"<ID>{rid}</ID></HEADER><BODY><DESC><STATICVARIABLES>{sv}</STATICVARIABLES><TDL><TDLMESSAGE>"
            f"{tdl}</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>")


def _fields(prefix, fields):
    out = []
    for tag, expr in fields:
        extra = '<TYPE>Amount</TYPE><FORMAT>"NoComma,Signed"</FORMAT>' if expr.startswith("AMT:") else ""
        expr = expr[4:] if expr.startswith("AMT:") else expr
        out.append(f'<FIELD NAME="{prefix}{tag}">{extra}<SET>{expr}</SET><XMLTAG>"{tag}"</XMLTAG></FIELD>')
    return "".join(out)


# Billed item lines: the inventory lines of each voucher (Tally collection
# AllInventoryEntries). Only 5 short fields per line. $BilledQty / $ActualQty
# print as Tally shows them ("10 Nos", "2.500 Kgs"), so the unit comes free;
# $Amount is the item value on the bill (before GST) in Tally's sign
# (+ credit / - debit); $IsDeemedPositive = Yes for stock coming in. Vouchers
# without inventory (payments, journals, accounting-only invoices) add nothing.
FIELDS_INV = [("K", "$StockItemName"), ("Q", "$BilledQty"), ("U", "$ActualQty"), ("M", "AMT:$Amount"),
              ("Y", "$IsDeemedPositive")]
FETCH_INV = ("AllInventoryEntries.StockItemName,AllInventoryEntries.BilledQty,AllInventoryEntries.ActualQty,"
             "AllInventoryEntries.Amount,AllInventoryEntries.IsDeemedPositive")
INV_PART = ('<PART NAME="MisInvPart"><LINES>MisInvLine</LINES><REPEAT>MisInvLine : AllInventoryEntries</REPEAT><SCROLLED>Vertical</SCROLLED></PART>'
            '<LINE NAME="MisInvLine"><FIELDS>MjK,MjQ,MjU,MjM,MjY</FIELDS><XMLTAG>"J"</XMLTAG></LINE>'
            + _fields("Mj", FIELDS_INV))


def xml_vouchers(frm, to, filt, company="", ids_only=False, items=False, items_only=False):
    """Lean voucher report. frm/to = Tally period (YYYYMMDD); filt = TDL formula.
    items=True also sends each voucher's inventory lines (<J>) next to its ledger
    lines (<E>). items_only=True sends only date/type/ids/party + inventory lines
    (used once to fill item lines for months already stored, ledgers untouched)."""
    if ids_only:
        fv = [("D", FIELDS_V[0][1]), ("I", "$MasterID"), ("A", "$AlterID")]
    elif items_only:
        fv = [f for f in FIELDS_V if f[0] != "N"]
    else:
        fv = FIELDS_V
    names = ",".join("Mv" + t for t, _ in fv)
    led = not ids_only and not items_only
    inv = not ids_only and (items or items_only)
    explode = ("<EXPLODE>MisEntPart</EXPLODE>" if led else "") + ("<EXPLODE>MisInvPart</EXPLODE>" if inv else "")
    if ids_only:
        fetch = "Date,MasterID,AlterID"
    elif items_only:
        fetch = "Date,VoucherTypeName,MasterID,AlterID,PartyLedgerName,IsCancelled,IsOptional," + FETCH_INV
    else:
        fetch = "Date,VoucherTypeName,VoucherNumber,MasterID,AlterID,PartyLedgerName,IsCancelled,IsOptional,AllLedgerEntries.LedgerName,AllLedgerEntries.Amount"
        if inv:
            fetch += "," + FETCH_INV
    tdl = (f'<REPORT NAME="MisVchRpt"><FORMS>MisVchForm</FORMS></REPORT>'
           f'<FORM NAME="MisVchForm"><PARTS>MisVchPart</PARTS><XMLTAG>"MISDATA"</XMLTAG></FORM>'
           f'<PART NAME="MisVchPart"><LINES>MisVchLine</LINES><REPEAT>MisVchLine : MisVchColl</REPEAT><SCROLLED>Vertical</SCROLLED></PART>'
           f'<LINE NAME="MisVchLine"><FIELDS>{names}</FIELDS><XMLTAG>"V"</XMLTAG>{explode}</LINE>'
           + ("" if not led else
              '<PART NAME="MisEntPart"><LINES>MisEntLine</LINES><REPEAT>MisEntLine : AllLedgerEntries</REPEAT><SCROLLED>Vertical</SCROLLED></PART>'
              '<LINE NAME="MisEntLine"><FIELDS>MeL,MeM</FIELDS><XMLTAG>"E"</XMLTAG></LINE>'
              + _fields("Me", [("L", "$LedgerName"), ("M", "AMT:$Amount")]))
           + (INV_PART if inv else "")
           + _fields("Mv", fv)
           + f'<COLLECTION NAME="MisVchColl"><TYPE>Voucher</TYPE><FETCH>{fetch}</FETCH><FILTER>MisF</FILTER></COLLECTION>'
           f'<SYSTEM TYPE="Formulae" NAME="MisF">{filt}</SYSTEM>')
    return _env("MisVchRpt", _sv(frm, to, company), tdl)


def xml_master(kind, fields, company="", to="", frm=""):
    names = ",".join("Mf" + t for t, _ in fields)
    fetch = ",".join(sorted({re.sub(r"^AMT:", "", e).lstrip("$").split(":")[0].split(".")[0] for _, e in fields
                             if re.match(r"^(AMT:)?\$[A-Za-z]", e)}))
    tdl = (f'<REPORT NAME="MisMRpt"><FORMS>MisMForm</FORMS></REPORT>'
           f'<FORM NAME="MisMForm"><PARTS>MisMPart</PARTS><XMLTAG>"MISDATA"</XMLTAG></FORM>'
           f'<PART NAME="MisMPart"><LINES>MisMLine</LINES><REPEAT>MisMLine : MisMColl</REPEAT><SCROLLED>Vertical</SCROLLED></PART>'
           f'<LINE NAME="MisMLine"><FIELDS>{names}</FIELDS><XMLTAG>"R"</XMLTAG></LINE>'
           + _fields("Mf", fields)
           + f'<COLLECTION NAME="MisMColl"><TYPE>{kind}</TYPE><FETCH>{fetch}</FETCH></COLLECTION>')
    return _env("MisMRpt", _sv(frm, to, company), tdl)


def xml_ledgers(company, books_from):
    """Ledger masters with balances pinned to the company's books-beginning year.
    Tally's $OpeningBalance follows the period's FROM date (SVFROMDATE) and, when
    none is sent, whatever period is open in Tally's screen at that moment - so a
    pull made while Tally showed a later year stored that year's balance as the
    books opening and every voucher was then counted twice. Always send the
    books-beginning date. $ClosingBalance is then the closing of that first year;
    Tally reports the year's end date in PT so we store it with the balance."""
    to = fy_end_of(books_from)
    return xml_master("Ledger", [("N", "$Name"), ("P", "$Parent"), ("O", "AMT:$OpeningBalance"),
                                 ("C", "AMT:$ClosingBalance"), ("A", "$AlterID"), ("I", "$MasterID"),
                                 ("PF", "##SVFromDate"), ("PT", "##SVToDate")], company, to, frm=books_from)


def fy_end_of(d8):
    """YYYYMMDD of 31 March closing the Indian financial year that contains d8."""
    y, m = d8 // 10000, d8 // 100 % 100
    return (y + (1 if m >= 4 else 0)) * 10000 + 331


def tally_date(s):
    """'31-Mar-26' / '31-Mar-2026' -> 20260331 (None if unreadable)."""
    try:
        d, mon, y = (s or "").strip().split("-")
        y = int(y) + (2000 if len(y) == 2 else 0)
        return y * 10000 + MONTHS[mon[:3].lower()] * 100 + int(d)
    except Exception:
        return None


MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def xml_groups(company):
    return xml_master("Group", [("N", "$Name"), ("P", "$Parent"), ("PG", "$_PrimaryGroup"),
                                ("Y", "$IsRevenue"), ("DB", "$IsDeemedPositive")], company)


def xml_vtypes(company):
    return xml_master("VoucherType", [("N", "$Name"), ("P", "$Parent")], company)


def xml_bills(company, to):
    return xml_master("Bills", [("N", "$Name"), ("P", "$Parent"), ("D", '$$PyrlYYYYMMDDFormat:$BillDate:""'),
                                ("B", "AMT:$ClosingBalance"), ("CP", "$BillCreditPeriod")], company, to)


# ---------------------------------------------------------------- closing stock (manual button only)
# Tally's ledger list / trial balance has no closing stock when inventory is
# integrated with accounts: Tally works the value out from the stock items and
# shows it against the Stock-in-Hand GROUP, not against any ledger. So we ask
# for that ONE group's closing balance, ONE date per request. Never ask for
# item-level $ClosingBalance / $$AsOnDateStock - that froze Tally on big books.
# Everything that may need adjusting after probing Tally is in these constants
# and in xml_stock_group() below.
STOCK_GROUP = "Stock-in-Hand"          # Tally's reserved group name
STOCK_EXPR = "AMT:$ClosingBalance"     # group closing balance as at SVTODATE (Tally sign: debit = negative)
STOCK_TIMEOUT_S = 900                  # one value can take minutes on a large company
STOCK_PAUSE_S = 2.0                    # breathing room for Tally between dates


def xml_stock_group(company, date8, from8=None, group=STOCK_GROUP, expr=STOCK_EXPR):
    """One request = one value: the closing balance of the Stock-in-Hand group as
    at date8 (YYYYMMDD). from8 = start of that date's financial year (Tally needs a
    period; the closing balance is as at its TO date)."""
    from8 = from8 or (date8 // 10000 - (1 if date8 // 100 % 100 < 4 else 0)) * 10000 + 401
    fields = [("N", "$Name"), ("C", expr), ("PT", "##SVToDate")]
    names = ",".join("Ms" + t for t, _ in fields)
    tdl = (f'<REPORT NAME="MisStkRpt"><FORMS>MisStkForm</FORMS></REPORT>'
           f'<FORM NAME="MisStkForm"><PARTS>MisStkPart</PARTS><XMLTAG>"MISDATA"</XMLTAG></FORM>'
           f'<PART NAME="MisStkPart"><LINES>MisStkLine</LINES><REPEAT>MisStkLine : MisStkColl</REPEAT><SCROLLED>Vertical</SCROLLED></PART>'
           f'<LINE NAME="MisStkLine"><FIELDS>{names}</FIELDS><XMLTAG>"R"</XMLTAG></LINE>'
           + _fields("Ms", fields)
           + f'<COLLECTION NAME="MisStkColl"><TYPE>Group</TYPE><FETCH>Name,ClosingBalance</FETCH><FILTER>MisStkF</FILTER></COLLECTION>'
           f'<SYSTEM TYPE="Formulae" NAME="MisStkF">$Name = "{_x(group)}"</SYSTEM>')
    return _env("MisStkRpt", _sv(str(from8), str(date8), company), tdl)


def parse_stock_group(recs, group=STOCK_GROUP):
    """Records from xml_stock_group -> stock value (+ = asset), or None if Tally sent nothing usable."""
    for r in recs:
        if (r.get("N") or "").strip().lower() == group.lower():
            v = (r.get("C") or "").strip()
            if v == "":
                return 0.0          # Tally leaves the field empty when the balance is nil
            n = W.num(v)
            return None if n is None else round(-n, 2)    # Tally: debit = negative
    return None


def fetch_closing_stock(company, dates, client=None, wh=None, cid=None, timeout=STOCK_TIMEOUT_S, pause=STOCK_PAUSE_S,
                        progress=None, stop=None):
    """Closing stock of `company` (exact Tally name) at each date in `dates`
    (datetime.date or YYYYMMDD), asked SEQUENTIALLY, one date per request,
    with a long timeout. If wh and cid are given, each value is stored at once
    as source 'tally' (manual values stay in force; they take priority).
    Never called by the automatic sync - only by the 'Fetch closing stock from
    Tally' button. Returns [{date, value, error}]."""
    client = client or TallyClient(timeout=timeout, retries=1)
    old = client.timeout
    client.timeout = max(old, timeout)
    out = []
    try:
        for i, d in enumerate(dates):
            if stop and stop():
                break
            d8 = d if isinstance(d, int) else d2i(d)
            t0 = time.time()
            if progress:
                progress(i, len(dates), d8, None)
            try:
                recs = list(client.records(xml_stock_group(company, d8)))
                v = parse_stock_group(recs)
                err = "" if v is not None else f"Tally returned no '{STOCK_GROUP}' group"
                pt = next((tally_date(r.get("PT")) for r in recs if r.get("PT")), None)
                if v is not None and pt and pt != d8:       # Tally used another date: do not store it
                    v, err = None, f"Tally answered for {pt} instead of {d8}"
            except Exception as e:                       # one bad date never stops the rest
                v, err = None, f"{type(e).__name__}: {e}"
            ms = int((time.time() - t0) * 1000)
            if v is not None and wh is not None and cid is not None:
                wh.stock_set(cid, d8, v, "tally", f"Stock-in-Hand group closing balance, {ms // 1000} s")
            if wh is not None and cid is not None:
                wh.log(cid, "stock", f"{d8}: " + (f"{v:.2f}" if v is not None else err), ms)
            out.append({"date": d8, "value": v, "error": err, "ms": ms})
            if progress:
                progress(i + 1, len(dates), d8, out[-1])
            if i + 1 < len(dates):
                time.sleep(pause)
    finally:
        client.timeout = old
    return out


def xml_company_list():
    return ("<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
            "<ID>MisCo</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
            "</STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME=\"MisCo\"><TYPE>Company</TYPE>"
            "<FETCH>Name,AltVchId,AltMstId,LastVoucherDate,BooksFrom,StartingFrom</FETCH></COLLECTION>"
            "</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>")


def parse_company_list(text):
    out = []
    for m in re.finditer(r"<COMPANY NAME=\"([^\"]*)\"[^>]*>(.*?)</COMPANY>", text, re.S):
        body = m.group(2)
        g = lambda t: (re.search(rf"<{t}[^>]*>\s*([^<]*?)\s*</{t}>", body) or [None, ""])[1]
        nm = re.search(r"<NAME[^>]*>([^<]*)</NAME>", body)
        name = html.unescape(nm.group(1) if nm else m.group(1))
        out.append({"name": W.clean(name), "alt_vch_id": int(W.num(g("ALTVCHID"))),
                    "alt_mst_id": int(W.num(g("ALTMSTID"))), "last_vch_date": W.ymd(g("LASTVOUCHERDATE")),
                    "books_from": W.ymd(g("BOOKSFROM")) or W.ymd(g("STARTINGFROM"))})
    return out


# ---------------------------------------------------------------- date helpers
def d2i(d):
    return d.year * 10000 + d.month * 100 + d.day


def i2d(i):
    return dt.date(i // 10000, i // 100 % 100, i % 100)


def month_iter(a, b):
    y, m = a.year, a.month
    while (y, m) <= (b.year, b.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def month_bounds(y, m):
    a = dt.date(y, m, 1)
    b = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    return a, b


def split(a, b, level):
    """level 0 = whole range, 1 = weeks, 2 = days."""
    if level <= 0:
        return [(a, b)]
    step = 7 if level == 1 else 1
    out, x = [], a
    while x <= b:
        y = min(b, x + dt.timedelta(days=step - 1))
        out.append((x, y))
        x = y + dt.timedelta(days=1)
    return out


# ---------------------------------------------------------------- HTTP client
class TallyError(Exception):
    pass


class TallyClient:
    def __init__(self, host="localhost", port=9000, timeout=120, retries=3):
        self.url = f"http://{host}:{port}"
        self.timeout, self.retries = timeout, retries
        self.lock = threading.Lock()   # Tally answers one request at a time

    def stream(self, xml):
        """Yield the response body in 64 KB pieces (never held in memory whole)."""
        req = urllib.request.Request(self.url, data=xml.encode("utf-8"), method="POST",
                                     headers={"Content-Type": "text/xml;charset=utf-8"})
        with self.lock:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                while True:
                    b = r.read(1 << 16)
                    if not b:
                        break
                    yield b

    def text(self, xml):
        return b"".join(self.stream(xml)).decode("utf-8", "tallyfb")

    def records(self, xml):
        return W.iter_records(self.stream(xml))

    def with_retry(self, fn, what=""):
        last = None
        for i in range(self.retries):
            try:
                return fn()
            except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError, OSError) as e:
                last = e
                time.sleep(min(10, 1.5 * (2 ** i)))
        raise TallyError(f"{what}: {last}")


# ---------------------------------------------------------------- sync engine
class SyncEngine:
    def __init__(self, wh, cfg=None, client=None, log=print):
        cfg = cfg or {}
        self.wh, self.cfg = wh, cfg
        self.client = client or TallyClient(cfg.get("tally_default_host", "localhost"),
                                            int(cfg.get("tally_default_port", 9000)),
                                            timeout=int(cfg.get("sync_request_timeout_s", 120)))
        self.slow_ms = int(cfg.get("sync_slow_chunk_s", 20)) * 1000
        self.big_bytes = int(cfg.get("sync_big_chunk_mb", 20)) * 1048576
        self.pause = float(cfg.get("sync_pause_s", 0.15))
        # billed item lines (inventory lines on Sales / Purchase / Credit / Debit Notes)
        self.items = bool(cfg.get("sync_items", True))
        self.logf = log
        self.lock = threading.Lock()
        self.stop_flag = False
        self.status = {"running": False, "phase": "idle", "detail": "", "done": 0, "total": 0,
                       "vouchers": 0, "error": "", "started": None, "finished": None, "company": ""}
        self._auto = None
        self.queue, self._qlock = [], threading.Lock()

    # ---------------------------------------------- helpers
    def _set(self, **kw):
        self.status.update(kw)

    def _say(self, msg):
        self._set(detail=msg)
        try:
            self.logf(msg)
        except Exception:
            pass

    def companies_in_tally(self):
        return parse_company_list(self.client.with_retry(lambda: self.client.text(xml_company_list()), "company list"))

    def _target_companies(self, only=None):
        """Companies to work on. only = exact Tally names picked by the user
        (one company at a time from the Companies page); otherwise every
        company open in Tally (optionally narrowed by config sync_companies)."""
        live = self.companies_in_tally()
        try:
            excl = {x.lower() for x in self.wh.excluded()}
        except Exception:
            excl = set()
        if only:
            want = {W.clean(x).lower() for x in only if x}
            if excl & want:                      # an explicit pick brings a removed company back
                self.wh.set_excluded([x for x in self.wh.excluded() if x.lower() not in want])
            return [c for c in live if c["name"].lower() in want]
        live = [c for c in live if c["name"].lower() not in excl]     # removed with "stop syncing"
        want = [W.clean(x).lower() for x in (self.cfg.get("sync_companies") or []) if x]
        if want:
            live = [c for c in live if c["name"].lower() in want or any(w in c["name"].lower() for w in want)]
        return live

    def _books_from(self, cid, info=None):
        bf = (info or {}).get("books_from") or (self.wh.q1("SELECT books_from FROM companies WHERE id=?", (cid,)) or [None])[0]
        if not bf:
            t = dt.date.today()
            bf = d2i(dt.date(t.year - (t.month < 4), 4, 1))
        return int(bf)

    def _pull_masters(self, cid, cname, today, info=None):
        t0 = time.time()
        books_from = self._books_from(cid, info)
        n_g = self.wh.import_groups(cid, list(self.client.with_retry(
            lambda: list(self.client.records(xml_groups(cname))), "groups")))
        try:
            self.wh.import_vtypes(cid, self.client.with_retry(
                lambda: list(self.client.records(xml_vtypes(cname))), "voucher types"))
        except Exception:
            pass   # falls back to judging voucher types by name
        recs = self.client.with_retry(lambda: list(self.client.records(xml_ledgers(cname, books_from))), "ledgers")
        pf = next((tally_date(r.get("PF")) for r in recs if r.get("PF")), None)
        if pf and pf != books_from:
            raise TallyError(f"ledgers: Tally used period from {pf} instead of books beginning {books_from}; "
                             "opening balances not updated")
        pt = next((tally_date(r.get("PT")) for r in recs if r.get("PT")), None) or fy_end_of(books_from)
        n_l, _ = self.wh.import_ledgers(cid, recs, closing_date=pt)
        n_b = self.wh.import_bills(cid, self.client.with_retry(
            lambda: list(self.client.records(xml_bills(cname, d2i(today)))), "bills"))
        ms = int((time.time() - t0) * 1000)
        self.wh.log(cid, "masters", f"groups={n_g} ledgers={n_l} bills={n_b}", ms)
        return n_g, n_l, n_b

    def _fetch_range(self, cid, cname, a, b, lids, extra_filter=None, replace=True):
        """Pull vouchers dated a..b (dates). Tally's period = a .. b+1 day (Tally
        mis-reads some month-end dates, so we ask one extra day and trim exactly)."""
        lo, hi = d2i(a), d2i(b)
        filt = f"{NUMK} &gt;= {lo} AND {NUMK} &lt;= {hi}"
        if extra_filter:
            filt += f" AND {extra_filter}"
        xml = xml_vouchers(lo, d2i(b + dt.timedelta(days=1)), filt, cname, items=self.items)
        t0 = time.time()

        def run():
            recs = self.client.records(xml)
            return self.wh.import_vouchers(cid, recs, replace_range=(lo, hi) if replace else None, lids=lids,
                                           items=self.items)
        nv, ne, months = self.client.with_retry(run, f"vouchers {lo}-{hi}")
        ms = int((time.time() - t0) * 1000)
        nbytes = getattr(W.iter_records, "last_bytes", 0)
        time.sleep(self.pause)
        return nv, ne, months, ms, nbytes

    def _pull_month(self, cid, cname, y, m, lids, level, extra_filter=None, replace=True, upto=None):
        """Pull one month adaptively. Returns (vouchers, entries, months, ms, bytes, level_used)."""
        a, b = month_bounds(y, m)
        if upto and b > upto:
            b = upto
        tot = [0, 0, set(), 0, 0]
        pieces = split(a, b, level)
        i = 0
        while i < len(pieces):
            pa, pb = pieces[i]
            try:
                nv, ne, mo, ms, nb = self._fetch_range(cid, cname, pa, pb, lids, extra_filter, replace)
            except TallyError as e:
                if level < 2 and (pb - pa).days > 0:
                    level += 1
                    self._say(f"{y}-{m:02d}: Tally slow/failed ({e}); switching to {'weekly' if level == 1 else 'daily'} pieces")
                    pieces = pieces[:i] + split(pa, pb, level if level == 2 or (pb - pa).days > 7 else 2) + pieces[i + 1:]
                    continue
                raise
            tot[0] += nv; tot[1] += ne; tot[2] |= mo; tot[3] += ms; tot[4] += nb
            if (ms > self.slow_ms or nb > self.big_bytes) and level < 2:
                level += 1   # next pieces / months will be smaller
                self._say(f"{y}-{m:02d}: large piece ({nb // 1024} KB in {ms} ms) - using smaller pieces from now")
            i += 1
        if replace and self.items and not extra_filter:
            # the whole month (or up to 'upto') was re-read with its item lines
            self.wh.mark_inv_months(cid, {y * 100 + m})
        return tot[0], tot[1], tot[2], tot[3], tot[4], level

    def _months_for(self, info, today):
        a = i2d(info["books_from"]) if info.get("books_from") else dt.date(today.year - (today.month < 4), 4, 1)
        b = max(today, i2d(info["last_vch_date"])) if info.get("last_vch_date") else today
        return a, b

    # ---------------------------------------------- public: full backfill (resumable)
    def backfill(self, today=None, force=False, only=None, new_only=False):
        today = today or dt.date.today()
        for info in self._target_companies(only):
            if new_only:
                r = self.wh.q1("SELECT last_full_sync FROM companies WHERE name=?", (W.clean(info["name"]),))
                if r and r[0]:
                    continue
            if self.stop_flag:
                break
            cname = info["name"]
            cid = self.wh.company_id(cname)
            self._set(company=cname, phase="masters")
            self._say(f"{cname}: reading groups, ledgers and bills")
            self._pull_masters(cid, cname, today, info)
            lids = self.wh.ledger_ids(cid)
            a, b = self._months_for(info, today)
            months = list(month_iter(a, b))
            done = {r[0] for r in self.wh.q("SELECT ym FROM month_state WHERE company_id=? AND status='done'", (cid,))}
            todo = [(y, m) for y, m in months if force or (y * 100 + m) not in done]
            self._set(phase="vouchers", total=len(months), done=len(months) - len(todo))
            level = int(self.wh.kv_get(f"chunk_level:{cid}", 0) or 0)
            # remember where vouchers stood when we started, for the incremental mark
            start_alter = info["alt_vch_id"]
            for y, m in todo:
                if self.stop_flag:
                    break
                ym = y * 100 + m
                self._say(f"{cname}: vouchers {dt.date(y, m, 1):%b %Y}")
                nv, ne, mo, ms, nb, level = self._pull_month(cid, cname, y, m, lids, level)
                self.wh.rebuild_summaries(cid, {ym} | mo)
                with self.wh.write_lock:
                    self.wh.conn().execute(
                        "INSERT OR REPLACE INTO month_state VALUES (?,?,?,?,?,?,?,?,?)",
                        (cid, ym, nv, ne, "done", dt.datetime.now().isoformat(timespec="seconds"), ms, nb,
                         ["month", "week", "day"][level]))
                    self.wh.conn().commit()
                self.wh.log(cid, "month", f"{ym}", ms, nb, nv)
                self.status["done"] += 1
                self.status["vouchers"] += nv
            self.wh.kv_set(f"chunk_level:{cid}", level)
            if not self.stop_flag:
                self.wh.update_company(cid, books_from=info["books_from"], last_vch_date=info["last_vch_date"],
                                       alt_vch_id=start_alter, alt_mst_id=info["alt_mst_id"],
                                       last_sync=dt.datetime.now().isoformat(timespec="seconds"),
                                       last_full_sync=dt.datetime.now().isoformat(timespec="seconds"))

    # ---------------------------------------------- public: quick incremental
    def incremental(self, today=None, only=None):
        """One tiny request per company when nothing changed. Otherwise pull
        only vouchers whose AlterID is newer than what we already have."""
        today = today or dt.date.today()
        out = []
        for info in self._target_companies(only):
            cname = info["name"]
            cid = self.wh.company_id(cname)
            row = self.wh.q1("SELECT * FROM companies WHERE id=?", (cid,))
            if not row["last_full_sync"]:
                out.append((cname, "needs first full sync"))
                continue
            self._set(company=cname, phase="checking")
            changed_m = info["alt_mst_id"] != (row["alt_mst_id"] or 0)
            changed_v = info["alt_vch_id"] > (row["alt_vch_id"] or 0)
            if changed_m:
                self._say(f"{cname}: masters changed - refreshing ledgers")
                self._pull_masters(cid, cname, today, info)
            elif row["last_sync"] and row["last_sync"][:10] != today.isoformat():
                self._pull_masters(cid, cname, today, info)   # new day: refresh closing balances / bills
            n_new = 0
            if changed_v:
                lids = self.wh.ledger_ids(cid)
                last = row["alt_vch_id"] or 0
                a, b = self._months_for(info, today)
                touched = set()
                months = list(month_iter(a, b))
                have = self.wh.q1("SELECT COUNT(*) FROM vouchers WHERE company_id=?", (cid,))[0]
                if have <= int(self.cfg.get("sync_single_request_below", 50000)):
                    # small book: one request over the whole period is cheapest
                    self._set(phase="changes", total=1, done=0)
                    self._say(f"{cname}: pulling vouchers changed since AlterID {last}")
                    t0 = time.time()
                    xml = xml_vouchers(d2i(a), d2i(b + dt.timedelta(days=1)), f"$AlterID &gt; {last}", cname,
                                       items=self.items)
                    nv, ne, mo = self.client.with_retry(
                        lambda: self.wh.import_vouchers(cid, self.client.records(xml), lids=lids, items=self.items),
                        "changes")
                    n_new, touched, months = nv, set(mo), []
                    self.status["done"] = 1
                for y, m in months:
                    self._say(f"{cname}: changes in {dt.date(y, m, 1):%b %Y}")
                    nv, ne, mo, ms, nb, _ = self._pull_month(cid, cname, y, m, lids, 0,
                                                             extra_filter=f"$AlterID &gt; {last}", replace=False)
                    n_new += nv
                    touched |= mo
                    self.status["done"] += 1
                if touched:
                    self.wh.rebuild_summaries(cid, touched)
                self.wh.log(cid, "incremental", f"alter>{last}: {n_new} vouchers", 0, 0, n_new)
            self.wh.update_company(cid, alt_vch_id=info["alt_vch_id"], alt_mst_id=info["alt_mst_id"],
                                   last_vch_date=info["last_vch_date"],
                                   last_sync=dt.datetime.now().isoformat(timespec="seconds"))
            out.append((cname, f"{n_new} new/changed vouchers" if changed_v else "no change"))
        return out

    # ---------------------------------------------- public: deep check (deletions)
    def deep_check(self, today=None, only=None):
        """Month by month, compare Tally's voucher IDs (+AlterIDs) with ours;
        re-pull any month that differs (catches deleted vouchers)."""
        today = today or dt.date.today()
        report = []
        for info in self._target_companies(only):
            cname = info["name"]
            r0 = self.wh.q1("SELECT last_full_sync FROM companies WHERE name=?", (W.clean(cname),))
            if not (r0 and r0[0]):
                continue   # never fully synced: the first full sync (with masters) must run first
            cid = self.wh.company_id(cname)
            lids = self.wh.ledger_ids(cid)
            a, b = self._months_for(info, today)
            months = list(month_iter(a, b))
            self._set(company=cname, phase="deep check", total=len(months), done=0)
            repulled = []
            for y, m in months:
                if self.stop_flag:
                    break
                ma, mb = month_bounds(y, m)
                lo, hi = d2i(ma), d2i(mb)
                xml = xml_vouchers(lo, d2i(mb + dt.timedelta(days=1)), f"{NUMK} &gt;= {lo} AND {NUMK} &lt;= {hi}",
                                   cname, ids_only=True)
                theirs = {int(W.num(r.get("I"))): int(W.num(r.get("A"))) for r in
                          self.client.with_retry(lambda: list(self.client.records(xml)), "ids")}
                ours = {r[0]: r[1] for r in self.wh.q(
                    "SELECT master_id, alter_id FROM vouchers WHERE company_id=? AND date BETWEEN ? AND ?", (cid, lo, hi))}
                time.sleep(self.pause)
                if theirs != ours:
                    gone = len(set(ours) - set(theirs))
                    new = len(set(theirs) - set(ours))
                    alt = sum(1 for k in theirs if k in ours and theirs[k] != ours[k])
                    self._say(f"{cname}: {ma:%b %Y} differs (deleted {gone}, new {new}, altered {alt}) - re-pulling month")
                    level = int(self.wh.kv_get(f"chunk_level:{cid}", 0) or 0)
                    nv, ne, mo, ms, nb, _ = self._pull_month(cid, cname, y, m, lids, level)
                    self.wh.rebuild_summaries(cid, {y * 100 + m} | mo)
                    repulled.append((y * 100 + m, gone, new, alt))
                self.status["done"] += 1
            self.wh.update_company(cid, last_deep_sync=dt.datetime.now().isoformat(timespec="seconds"))
            self.wh.log(cid, "deep", json.dumps(repulled))
            report.append((cname, repulled))
        return report

    # ---------------------------------------------- public: billed item lines (one-time fill)
    def refill_items(self, today=None, only=None, force=False):
        """Fill billed item lines for months already stored, without touching any
        voucher, ledger line or balance: one lean items-only request per month
        (weeks / days if a month is slow), for months not yet read with items
        (force=True: every month again). Resumable, one company at a time."""
        if not self.items:
            return []
        today = today or dt.date.today()
        report = []
        for info in self._target_companies(only):
            cname = info["name"]
            r0 = self.wh.q1("SELECT id, last_full_sync FROM companies WHERE name=?", (W.clean(cname),))
            if not (r0 and r0[1]):
                continue   # the first full sync reads item lines itself
            cid = r0[0]
            a, b = self._months_for(info, today)
            have = set() if force else self.wh.inv_months(cid)
            todo = [(y, m) for y, m in month_iter(a, b) if (y * 100 + m) not in have]
            if not todo:
                continue
            self._set(company=cname, phase="item lines", total=len(todo), done=0)
            n_all = 0
            for y, m in todo:
                if self.stop_flag:
                    break
                self._say(f"{cname}: invoice item lines {dt.date(y, m, 1):%b %Y}")
                n_all += self._items_month(cid, cname, y, m)
                self.wh.mark_inv_months(cid, {y * 100 + m})
                self.status["done"] += 1
            self.wh.log(cid, "items", f"{len(todo)} months, {n_all} item lines")
            report.append((cname, len(todo), n_all))
        return report

    def _items_month(self, cid, cname, y, m):
        a, b = month_bounds(y, m)
        level = int(self.wh.kv_get(f"chunk_level:{cid}", 0) or 0)
        pieces, i, n = split(a, b, level), 0, 0
        while i < len(pieces):
            pa, pb = pieces[i]
            lo, hi = d2i(pa), d2i(pb)
            xml = xml_vouchers(lo, d2i(pb + dt.timedelta(days=1)), f"{NUMK} &gt;= {lo} AND {NUMK} &lt;= {hi}",
                               cname, items_only=True)
            try:
                n += self.client.with_retry(
                    lambda: self.wh.import_items(cid, self.client.records(xml), (lo, hi)), f"items {lo}-{hi}")
            except TallyError:
                if level < 2 and (pb - pa).days > 0:
                    level += 1
                    pieces = pieces[:i] + split(pa, pb, level) + pieces[i + 1:]
                    continue
                raise
            time.sleep(self.pause)
            i += 1
        return n

    # ---------------------------------------------- background runner
    def run_async(self, kind="auto", only=None, queue=False):
        """Start a background sync. only = list of Tally company names (fetch
        one company). If a sync is already running and queue=True the request
        waits its turn (companies are fetched strictly one by one)."""
        if not self.lock.acquire(blocking=False):
            if queue:
                with self._qlock:
                    if (kind, tuple(only or ())) not in self.queue:
                        self.queue.append((kind, tuple(only or ())))
                return "queued"
            return False

        def job():
            self.stop_flag = False
            label = ", ".join(only) if only else "all open companies"
            self._set(running=True, error="", started=dt.datetime.now().isoformat(timespec="seconds"),
                      finished=None, done=0, total=0, vouchers=0, kind=kind, target=label)
            try:
                k = kind
                if k == "auto":
                    # companies never fully synced get a first full sync (masters + all months);
                    # the rest only fetch what changed
                    self.backfill(only=only, new_only=True)
                    self.incremental(only=only)
                    self.refill_items(only=only)
                elif k == "items":
                    self.refill_items(only=only, force=True)
                elif k == "backfill":
                    self.backfill(only=only)
                elif k == "full":
                    self.backfill(force=True, only=only)
                elif k == "deep":
                    self.backfill(only=only, new_only=True)
                    self.deep_check(only=only)
                    self.incremental(only=only)
                    self.refill_items(only=only)
                else:
                    self.incremental(only=only)
                    self.refill_items(only=only)
                self._set(phase="done", detail=f"Sync complete ({label})")
            except Exception as e:
                self._set(phase="error", error=f"{type(e).__name__}: {e}",
                          detail="Could not reach Tally - is it open with the company loaded and port 9000 enabled?")
                traceback.print_exc()
            finally:
                self._set(running=False, finished=dt.datetime.now().isoformat(timespec="seconds"))
                self.lock.release()
                nxt = None
                with self._qlock:
                    if self.queue:
                        nxt = self.queue.pop(0)
                if nxt:
                    self.run_async(nxt[0], list(nxt[1]) or None, queue=True)
        threading.Thread(target=job, daemon=True, name="tally-sync").start()
        return True

    def tally_up(self):
        import urllib.parse
        u = urllib.parse.urlparse(self.client.url)
        try:
            with socket.create_connection((u.hostname, u.port or 9000), timeout=1.5):
                return True
        except OSError:
            return False

    def start_auto(self, minutes, deep_every_hours=24):
        """Background auto-sync every N minutes; a deep check (deleted vouchers)
        whenever the last one is older than deep_every_hours."""
        if not minutes or self._auto:
            return

        def loop():
            first = True
            while True:
                if not first:
                    time.sleep(max(60, minutes * 60))
                first = False
                if not self.tally_up():
                    continue   # Tally closed: keep showing stored data, try again later
                try:
                    cos = self.wh.companies()
                    stale = [c for c in cos if c.get("last_full_sync") and (not c.get("last_deep_sync") or
                             dt.datetime.now() - dt.datetime.fromisoformat(c["last_deep_sync"]) > dt.timedelta(hours=deep_every_hours))]
                    self.run_async("deep" if stale and deep_every_hours else "auto")
                except Exception:
                    traceback.print_exc()
        self._auto = threading.Thread(target=loop, daemon=True, name="tally-autosync")
        self._auto.start()
