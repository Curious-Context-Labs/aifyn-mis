# -*- coding: utf-8 -*-
"""
warehouse.py - the local accounting warehouse (SQLite, WAL mode)
================================================================
Every Tally voucher and every ledger line of every voucher is stored here,
on THIS computer only.  The dashboard and the Q&A never read Tally directly
and never load the whole book into memory: they run small, indexed SQL
queries against this file (mostly against the pre-aggregated monthly / daily
summary tables, which stay tiny even for very large companies).

Sign convention used everywhere in this database:
    amt  > 0  = DEBIT      amt < 0  = CREDIT
(Tally's own XML uses the opposite sign; we flip it once, at import.)

Schema is plain SQL (no SQLite-only tricks) so it can be moved to
PostgreSQL later without redesign.
"""
import os, re, sqlite3, codecs, time, threading, json, datetime as dt
import xml.etree.ElementTree as ET

MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


def migrate(c, folder=MIGRATIONS_DIR):
    """Apply migrations/NNNN_name.sql in number order, each exactly once (WORKPLAN P1-4).
    schema_version records what ran; each migration and its record commit together."""
    c.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
              "applied_at TEXT NOT NULL)")
    c.commit()
    done = {r[0] for r in c.execute("SELECT version FROM schema_version")}
    applied = []
    for f in sorted(os.listdir(folder)):
        if not f.endswith(".sql"):
            continue
        m = re.fullmatch(r"(\d{4})_([a-z0-9_]+)\.sql", f)
        if not m:
            raise ValueError(f"migration file name must look like 0003_lower_case_name.sql: {f}")
        if int(m.group(1)) in done:
            continue
        with open(os.path.join(folder, f), encoding="utf-8") as fh:
            sql = fh.read()
        try:
            c.executescript(f"BEGIN;\n{sql}\n;INSERT INTO schema_version VALUES ({int(m.group(1))}, '{m.group(2)}', "
                            f"datetime('now'));\nCOMMIT;")
        except sqlite3.Error:
            c.rollback()                 # a failed migration leaves the database as it was
            # another copy of the app opening the same file at the same moment may have just applied it
            if c.execute("SELECT 1 FROM schema_version WHERE version=?", (int(m.group(1)),)).fetchone():
                continue
            raise
        applied.append(int(m.group(1)))
    return applied


# ---------------------------------------------------------------- classification
# Tally's reserved ("primary") groups -> our category. Works for ANY company,
# because every user-created sub-group reports its reserved ancestor via
# $_PrimaryGroup (e.g. "Advances To Suppliers" -> Loans & Advances (Asset)).
PRIMARY_CATEGORY = {
    "bank accounts": "bank", "cash-in-hand": "cash", "bank od a/c": "od", "bank occ a/c": "od",
    "sundry debtors": "debtors", "sundry creditors": "creditors",
    "sales accounts": "sales", "purchase accounts": "purchase",
    "direct expenses": "dexp", "indirect expenses": "iexp",
    "direct incomes": "dinc", "indirect incomes": "iinc",
    "duties & taxes": "tax", "loans (liability)": "loans", "secured loans": "loans",
    "unsecured loans": "loans", "capital account": "capital", "reserves & surplus": "capital",
    "fixed assets": "fixed", "investments": "invest", "loans & advances (asset)": "adv",
    "deposits (asset)": "deposits", "stock-in-hand": "stock", "current assets": "cur_assets",
    "current liabilities": "cur_liab", "provisions": "cur_liab", "suspense a/c": "suspense",
    "misc. expenses (asset)": "misc_asset", "branch / divisions": "branch",
}
CASH_CATS = ("bank", "cash", "od")   # CC / OD accounts are bank money (net of the overdraft), as in Ind AS 7 para 8
# Loan accounts that a client has grouped under "Bank Accounts" in Tally (e.g. "PNB TL-4503...",
# "HDFC Term Loan", "Car Loan A/c") are borrowings, not money in the bank. Without this the
# cash balance goes hugely negative and the loan disbursal never shows as financing.
_LOAN_NAME = re.compile(r"(\bT\.?\s?L\b|term\s*loan|\bloan\b|\bW\.?C\.?T\.?L\b|\bGECL\b|\bECLGS\b|\bLAP\b)", re.I)


def loan_named(name):
    return bool(_LOAN_NAME.search(name or ""))


# A bank overdraft / cash-credit account that was put under a loans group ("ICICI Bank OD 2647...",
# "SBI Cash Credit A/c") works like a bank account: payments and receipts go through it daily.
_OD_NAME = re.compile(r"(\bO\.?D\b|overdraft|cash\s*credit|\bO?C\.?C\b|\bC/C\b)", re.I)
_BANKISH = re.compile(r"(bank|\bhdfc|\bicici|\bsbi\b|\baxis|\bkotak|\bpnb\b|\bboi\b|\bbob\b|\byes\b|\bidfc|\bindusind|\bcanara|\bunion\b|\bkvb|\brbl\b|\bfederal)", re.I)


_CRED_NAME = re.compile(r"sundry\s*creditor|trade\s*payable", re.I)
_DEBT_NAME = re.compile(r"sundry\s*debtor|trade\s*receivable", re.I)


def od_named(name):
    return bool(_OD_NAME.search(name or "") and _BANKISH.search(name or ""))


# ONE rule for "this bank ledger is a cash-credit / overdraft account" (used by the sync and every screen).
# Tally often needs a CC under "Bank Accounts" so that payments and receipts can pass through it; the
# name or the sub-group name then tells it apart. Word-boundary safe: "ACCOUNT" never matches "CC".
_CC_RX = re.compile(r"(cash\s*credit|over\s*draft|\bO\.?\s?C\.?\s?C\b|\bC\.\s?C\.?(?![\w])|\bCC(?![\w])|\bC/C\b|"
                    r"\bO\.\s?D\.?(?![\w])|\bOD(?![\w])|\bO/D\b|\bCC\s*(?:A/?C|limit|account)\b|\bOD\s*(?:A/?C|limit|account)\b)", re.I)


def cc_named(text):
    """True when a ledger or group name reads as a cash-credit / overdraft account."""
    return bool(_CC_RX.search(text or ""))


def cc_account(category, name, group_chain=()):
    """Central CC/OD test for a ledger: under Bank OD A/c (category 'od'), or under Bank Accounts
    (or a sub-group of it) with a CC / OD / overdraft / cash-credit style ledger or group name."""
    if category == "od":
        return True
    return category == "bank" and (cc_named(name) or any(cc_named(g) for g in group_chain))

# Voucher types that never touch the books of account (orders, delivery /
# receipt notes, stock journals, memoranda ...). Their lines are ignored, so
# every ledger balance equals Tally's own closing balance.
NON_ACCOUNTING_BASE = {
    "delivery note", "receipt note", "sales order", "purchase order", "rejections in", "rejections out",
    "stock journal", "physical stock", "material in", "material out", "job work in order",
    "job work out order", "memorandum", "reversing journal", "attendance", "memo"}
BASE_TYPES = {"contra", "payment", "receipt", "journal", "sales", "purchase", "credit note", "debit note",
              "payroll"} | NON_ACCOUNTING_BASE


def category_for(primary, is_revenue=None, is_debit=None, ledger_name=""):
    key = (primary or "").strip().lower()
    c = PRIMARY_CATEGORY.get(key)
    if c:
        return c
    # A reserved group the client renamed in Tally, e.g. "Sundry Creditors (Supplier)"
    base = re.sub(r"\s*[\(\[-].*$", "", key).strip()
    c = PRIMARY_CATEGORY.get(base)
    if c:
        return c
    if (ledger_name or "").strip().lower() in ("profit & loss a/c", "profit and loss a/c"):
        return "pl"
    if is_revenue:
        return "iexp" if is_debit else "iinc"
    if is_revenue is not None:
        return "cur_assets" if is_debit else "cur_liab"
    return "unknown"


# ---------------------------------------------------------------- robust XML streaming
def _fb(err):  # bytes that are not valid UTF-8 (Tally sometimes sends cp1252 'Ü')
    return (err.object[err.start:err.end].decode("cp1252", "replace"), err.end)


codecs.register_error("tallyfb", _fb)
_BAD_REF = re.compile(r"&#(x[0-9a-fA-F]+|\d+);")
_CTRL = {i: None for i in range(32) if i not in (9, 10, 13)}


def _fix_refs(s):
    def rep(m):
        v = m.group(1)
        n = int(v[1:], 16) if v[0] in "xX" else int(v)
        ok = n in (9, 10, 13) or 32 <= n <= 0xD7FF or 0xE000 <= n <= 0xFFFD or 0x10000 <= n <= 0x10FFFF
        if n in (10, 13):
            return " "
        return m.group(0) if ok else ""
    return _BAD_REF.sub(rep, s).translate(_CTRL)


def iter_chunks_file(path, size=1 << 16):
    with open(path, "rb") as f:
        while True:
            b = f.read(size)
            if not b:
                break
            yield b


def iter_records(byte_chunks):
    """Stream any Tally XML response and yield one dict per record (a direct
    child of the root).  Memory use is constant regardless of response size.
    Child elements become keys; repeated children (voucher lines 'E') become
    a list under that tag."""
    parser = ET.XMLPullParser(events=("start", "end"))
    dec = None
    carry = ""
    depth = 0
    root = None
    stats = {"bytes": 0}

    def feed(text):
        nonlocal depth, root
        parser.feed(text)
        for ev, el in parser.read_events():
            if ev == "start":
                depth += 1
                if depth == 1:
                    root = el
                continue
            depth -= 1
            if depth == 1:
                rec = {}
                for ch in el:
                    if len(ch):
                        rec.setdefault(ch.tag, []).append({g.tag: (g.text or "") for g in ch})
                    else:
                        rec[ch.tag] = ch.text or ""
                yield rec
                if root is not None:
                    try:
                        root.remove(el)
                    except ValueError:
                        pass

    for b in byte_chunks:
        stats["bytes"] += len(b)
        if dec is None:
            if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
                dec = codecs.getincrementaldecoder("utf-16")()
            else:
                dec = codecs.getincrementaldecoder("utf-8")(errors="tallyfb")
        s = carry + dec.decode(b)
        amp = s.rfind("&")
        if amp != -1 and ";" not in s[amp:] and len(s) - amp < 16:
            s, carry = s[:amp], s[amp:]
        else:
            carry = ""
        yield from feed(_fix_refs(s))
    tail = carry + (dec.decode(b"", final=True) if dec else "")
    if tail:
        yield from feed(_fix_refs(tail))
    try:
        parser.close()
    except ET.ParseError:
        pass
    iter_records.last_bytes = stats["bytes"]


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\x04", " ")).strip()


def num(s):
    s = (s or "").replace(",", "").strip()
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        m = re.search(r"-?\d+(\.\d+)?", s)
        return float(m.group(0)) if m else 0.0


def ymd(s):
    s = (s or "").strip()
    return int(s) if s.isdigit() and len(s) == 8 else None


# ---------------------------------------------------------------- billed item lines
ITEM_KIND = {"sales": ("S", 1), "credit note": ("S", -1), "purchase": ("P", 1), "debit note": ("P", -1)}
_QTY_RE = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z][A-Za-z0-9.\-/]*)?")


def parse_qty(s):
    """'10 Nos' -> (10.0, 'Nos'); ' 2.500 Kgs' -> (2.5, 'Kgs'); '1 Box of 10 Nos'
    -> (1.0, 'Box'); '' -> (0.0, ''). Tally prints the billed unit after the number."""
    m = _QTY_RE.search(s or "")
    if not m:
        return 0.0, ""
    try:
        q = float(m.group(1).replace(",", ""))
    except ValueError:
        q = 0.0
    return q, (m.group(2) or "").strip(".")


def item_kind(base, vtname=""):
    """Voucher base type -> ('S'|'P', +1|-1) for billed items, or None (not counted).
    Only Sales, Credit Note, Purchase and Debit Note count. Orders, delivery /
    receipt notes, stock journals, physical stock, material in/out never do."""
    b = (base or "").strip().lower()
    if b in ITEM_KIND:
        return ITEM_KIND[b]
    if b in NON_ACCOUNTING_BASE or b in BASE_TYPES:
        return None
    n = (vtname or "").strip().lower()   # type not in the voucher-type master: judge by name
    if any(n.startswith(x) for x in NON_ACCOUNTING_BASE):
        return None
    for k in ("credit note", "debit note", "sales", "purchase"):
        if n.startswith(k):
            return ITEM_KIND[k]
    return None


def item_rows(cid, mid, d, vt, party, kind_sign, lines):
    """Turn a voucher's inventory lines (dicts K=item, Q=billed qty, U=actual qty,
    M=amount in Tally's sign, Y=IsDeemedPositive) into signed inv_lines rows.
    Tally's XML amount is + for credit, - for debit: a sales line is a credit
    (+ = sold), a credit-note line a debit (- = returned); purchase lines are
    debits (+ bought after flipping), debit-note lines credits (- returned)."""
    kind, dflt = kind_sign
    out = []
    for e in lines or []:
        item = clean(e.get("K"))
        if not item:
            continue
        q, unit = parse_qty(e.get("Q"))
        if not q:
            q, unit2 = parse_qty(e.get("U"))
            unit = unit or unit2
        q = abs(q)
        a = num(e.get("M"))
        amt = a if kind == "S" else -a
        if amt:
            sg = 1 if amt > 0 else -1
        elif (e.get("Y") or "").strip() in ("Yes", "No"):
            inward = e.get("Y").strip() == "Yes"     # deemed positive = stock coming in
            sg = (-1 if inward else 1) if kind == "S" else (1 if inward else -1)
        else:
            sg = dflt
        if not q and not amt:
            continue
        out.append((cid, mid, d, kind, item, sg * q, unit, amt, party, vt))
    return out


# ---------------------------------------------------------------- the warehouse
class Warehouse:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._local = threading.local()
        self.write_lock = threading.RLock()
        c = self.conn()
        migrate(c)
        # one-time upgrade of a v3.0 database: build the newer summary tables
        try:
            need = [r[0] for r in c.execute("SELECT DISTINCT company_id FROM sum_month WHERE company_id NOT IN "
                                            "(SELECT DISTINCT company_id FROM cat_month)").fetchall()]
            if not need and c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='chk_month'").fetchone()[0] and \
                    not c.execute("SELECT 1 FROM kv WHERE k='chk_month_built'").fetchone():
                need = [r[0] for r in c.execute("SELECT id FROM companies").fetchall()]
            c.execute("INSERT OR REPLACE INTO kv VALUES ('chk_month_built', '1')"); c.commit()
            for cid in need:
                self.rebuild_summaries(cid, None)
        except sqlite3.Error:
            pass
        try:   # an index from a v3.1 test build that misled the query planner
            c.execute("DROP INDEX IF EXISTS ix_e_cov"); c.commit()
        except sqlite3.Error:
            pass

    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=60, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA temp_store=MEMORY")
            c.execute("PRAGMA cache_size=-65536")   # 64 MB page cache
            c.execute("PRAGMA mmap_size=268435456")
            self._local.c = c
        return c

    def q(self, sql, args=()):
        return self.conn().execute(sql, args).fetchall()

    def q1(self, sql, args=()):
        return self.conn().execute(sql, args).fetchone()

    # -------------------------------------------------- companies / kv
    def company_id(self, name, create=True):
        name = clean(name)
        r = self.q1("SELECT id FROM companies WHERE name=?", (name,))
        if r:
            return r[0]
        if not create:
            return None
        with self.write_lock:
            c = self.conn()
            short = re.sub(r"\s*-\s*\(from.*$", "", name).strip() or name
            cur = c.execute("INSERT INTO companies(name, short, source_ref) VALUES (?,?,?)", (name, short, name))
            c.commit()
            return cur.lastrowid

    def companies(self):
        return [dict(r) for r in self.q("SELECT * FROM companies ORDER BY short")]

    def update_company(self, cid, **kw):
        if not kw:
            return
        with self.write_lock:
            c = self.conn()
            c.execute("UPDATE companies SET " + ",".join(f"{k}=?" for k in kw) + " WHERE id=?",
                      list(kw.values()) + [cid])
            c.commit()

    # -------------------------------------------------- remove a company (MIS copy only - Tally is never touched)
    def excluded(self):
        """Exact Tally names the owner removed with "Remove and stop syncing": auto-sync skips them."""
        try:
            return [x for x in json.loads(self.kv_get("excluded_companies", "[]") or "[]") if x]
        except Exception:
            return []

    def set_excluded(self, names):
        self.kv_set("excluded_companies", json.dumps(sorted({clean(x) for x in names if x})))

    def remove_company(self, cid, backup_dir, stop_sync=False):
        """Delete ONE company's rows from this MIS warehouse (vouchers, entries, ledgers, groups, stock,
        item lines, summaries, sync log, the company row). A full copy of the database is written to
        backup_dir first. Returns {"name", "backup", "rows": {table: n}}."""
        co = self.q1("SELECT id, name FROM companies WHERE id=?", (int(cid),))
        if not co:
            raise ValueError("no such company")
        name = co["name"]
        os.makedirs(backup_dir, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")[:40] or f"company{cid}"
        bpath = os.path.join(backup_dir, f"db_before_remove_{safe}_{time.strftime('%Y%m%d_%H%M%S')}.db")
        with self.write_lock:
            c = self.conn()
            c.commit()
            dst = sqlite3.connect(bpath)
            try:
                c.backup(dst)                       # consistent copy, safe while the MIS is running
            finally:
                dst.close()
            rows = {}
            tabs = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for t in tabs:
                cols = [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]
                if "company_id" in cols:
                    rows[t] = c.execute(f'DELETE FROM "{t}" WHERE company_id=?', (int(cid),)).rowcount
            c.execute("DELETE FROM kv WHERE k=?", (f"chunk_level:{int(cid)}",))
            rows["companies"] = c.execute("DELETE FROM companies WHERE id=?", (int(cid),)).rowcount
            c.commit()
        if stop_sync:
            self.set_excluded(self.excluded() + [name])
        self.bump_data_version()      # every cached answer is dropped
        return {"name": name, "backup": bpath, "rows": rows}

    def kv_get(self, k, default=None):
        r = self.q1("SELECT v FROM kv WHERE k=?", (k,))
        return r[0] if r else default

    def kv_set(self, k, v):
        with self.write_lock:
            self.conn().execute("INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)", (k, str(v)))
            self.conn().commit()

    def bump_data_version(self):
        """Give the data a new version so every cached answer is dropped. The time alone can repeat
        (the Windows clock moves in ~15 ms steps), so a repeat gets a counter added: the version always changes."""
        with self.write_lock:
            old = self.kv_get("data_version", "")
            v = repr(time.time())
            if old == v or old.startswith(v + "#"):
                v += "#" + str(int(old.partition("#")[2] or 0) + 1)
            self.kv_set("data_version", v)

    # -------------------------------------------------- closing stock store
    def stock_rows(self, cids):
        q = ",".join("?" * len(cids)) or "NULL"
        return [dict(r) for r in self.q(f"SELECT company_id, as_of, source, value, note, updated_at FROM closing_stock "
                                         f"WHERE company_id IN ({q}) ORDER BY company_id, as_of, source", tuple(cids))]

    def stock_set(self, cid, as_of, value, source="manual", note=""):
        """as_of = YYYYMMDD int; value None deletes that source's value for the date."""
        if source not in ("manual", "tally"):
            raise ValueError("source must be manual or tally")
        with self.write_lock:
            c = self.conn()
            if value is None:
                c.execute("DELETE FROM closing_stock WHERE company_id=? AND as_of=? AND source=?", (cid, as_of, source))
            else:
                c.execute("INSERT OR REPLACE INTO closing_stock(company_id, as_of, source, value, note, updated_at) VALUES (?,?,?,?,?,?)",
                          (cid, as_of, source, float(value), note or "", dt.datetime.now().isoformat(timespec="seconds")))
            c.commit()
        self.bump_data_version()   # every P&L / balance sheet figure may change

    def log(self, cid, kind, detail="", ms=0, nbytes=0, vouchers=0):
        with self.write_lock:
            self.conn().execute(
                "INSERT INTO sync_log(company_id, ts, kind, detail, ms, bytes, vouchers) VALUES (?,?,?,?,?,?,?)",
                (cid, dt.datetime.now().isoformat(timespec="seconds"), kind, detail, ms, nbytes, vouchers))
            self.conn().commit()

    # -------------------------------------------------- masters
    def import_groups(self, cid, records):
        rows = []
        for r in records:
            n = clean(r.get("N"))
            if not n:
                continue
            par = clean(r.get("P"))
            if par.lower() == "primary":
                par = ""
            rows.append((cid, n, par, clean(r.get("PG") or r.get("R")),
                         1 if r.get("Y") == "Yes" else 0, 1 if r.get("DB") == "Yes" else 0))
        with self.write_lock:
            c = self.conn()
            c.execute("DELETE FROM groups WHERE company_id=?", (cid,))
            c.executemany("INSERT OR REPLACE INTO groups VALUES (?,?,?,?,?,?)", rows)
            c.commit()
        self.reclassify(cid)
        return len(rows)

    def import_ledgers(self, cid, records, closing_date=None):
        """Upsert ledger masters. Tally sign is flipped (+ = debit)."""
        rows = []
        for r in records:
            n = clean(r.get("N"))
            if not n:
                continue
            par = clean(r.get("P"))
            if par.lower() == "primary":
                par = ""
            rows.append((cid, n, par, -num(r.get("O")),
                         (-num(r.get("C"))) if r.get("C") is not None else None, closing_date,
                         int(num(r.get("I"))) or None, int(num(r.get("A"))) or None))
        with self.write_lock:
            c = self.conn()
            # a ledger renamed in Tally (same MasterID, new name - even only the case, "Cash in Hand" ->
            # "CASH IN HAND") keeps its row, so its entries and balance are not counted twice
            for r in rows:
                if r[6] and not c.execute("SELECT 1 FROM ledgers WHERE company_id=? AND name=?", (cid, r[1])).fetchone():
                    c.execute("UPDATE ledgers SET name=? WHERE company_id=? AND master_id=? AND name<>? AND id=("
                              "SELECT id FROM ledgers WHERE company_id=? AND master_id=? ORDER BY id LIMIT 1)",
                              (r[1], cid, r[6], r[1], cid, r[6]))
            c.executemany(
                "INSERT INTO ledgers(company_id,name,parent,opening,tally_closing,tally_closing_date,master_id,alter_id) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(company_id,name) DO UPDATE SET parent=excluded.parent, "
                "opening=excluded.opening, tally_closing=excluded.tally_closing, "
                "tally_closing_date=excluded.tally_closing_date, master_id=excluded.master_id, alter_id=excluded.alter_id",
                rows)
            c.commit()
        self.dedupe_ledgers(cid)
        changed = self.reclassify(cid)
        self.bump_data_version()   # opening balances feed every balance: drop cached answers
        return len(rows), changed

    def dedupe_ledgers(self, cid):
        """Merge rows that are one Tally ledger (same MasterID) stored under two names by an older sync.
        The newest name is kept (it is the current name in Tally); every entry moves onto one row.
        Returns the number of rows merged."""
        with self.write_lock:
            c = self.conn()
            dup = c.execute("SELECT master_id FROM ledgers WHERE company_id=? AND master_id IS NOT NULL "
                            "GROUP BY master_id HAVING COUNT(*)>1", (cid,)).fetchall()
            n = 0
            for (mid,) in dup:
                ids = [r[0] for r in c.execute("SELECT id FROM ledgers WHERE company_id=? AND master_id=? ORDER BY id", (cid, mid))]
                keep, newest = ids[0], ids[-1]
                name = c.execute("SELECT name FROM ledgers WHERE id=?", (newest,)).fetchone()[0]
                src = c.execute("SELECT parent,opening,tally_closing,tally_closing_date,alter_id FROM ledgers WHERE id=?", (newest,)).fetchone()
                for old in ids[1:]:
                    c.execute("UPDATE entries SET ledger_id=? WHERE company_id=? AND ledger_id=?", (keep, cid, old))
                    c.execute("DELETE FROM ledgers WHERE id=?", (old,))
                    n += 1
                c.execute("UPDATE ledgers SET name=?, parent=?, opening=?, tally_closing=?, tally_closing_date=?, alter_id=? WHERE id=?",
                          (name,) + tuple(src) + (keep,))
            c.commit()
        if n:
            self.rebuild_summaries(cid, None)
        return n

    def import_bills(self, cid, records):
        rows = [(cid, clean(r.get("P")), clean(r.get("N")), ymd(r.get("D")), -num(r.get("B")),
                 clean(r.get("CP"))) for r in records if clean(r.get("P"))]
        with self.write_lock:
            c = self.conn()
            c.execute("DELETE FROM bills WHERE company_id=?", (cid,))
            c.executemany("INSERT INTO bills VALUES (?,?,?,?,?,?)", rows)
            c.commit()
        return len(rows)

    def reclassify(self, cid):
        """Assign every ledger a category from its group's reserved ancestor.
        Returns True if the set of cash/bank ledgers changed (then the cash-flow
        summary is rebuilt for every month)."""
        groups = {r["name"]: r for r in self.q("SELECT * FROM groups WHERE company_id=?", (cid,))}
        with self.write_lock:
            c = self.conn()
            before = {r[0] for r in c.execute("SELECT id FROM ledgers WHERE company_id=? AND is_cash=1", (cid,))}
            PARTY_CATS = ("sales", "purchase", "debtors", "creditors", "cash", "bank")
            cat_before = {r[0]: r[1] for r in c.execute("SELECT id, category FROM ledgers WHERE company_id=?", (cid,))}
            ups = []
            for lid, name, parent in c.execute("SELECT id, name, parent FROM ledgers WHERE company_id=?", (cid,)):
                g = groups.get(parent or "")
                if g:
                    pg = g["primary_group"] or parent
                    cat = category_for(pg, g["is_revenue"], g["is_debit"], name)
                else:
                    pg = parent or ""
                    cat = category_for(pg, None, None, name)
                # a sub-group the client named "Sundry Creditors (Expenses)" / "Sundry Debtors - Export"
                # under Current Liabilities / Assets still holds parties
                if cat in ("cur_liab", "cur_assets", "unknown"):
                    x, seen = parent or "", set()
                    while x and x not in seen:
                        seen.add(x)
                        gx = groups.get(x)
                        if _CRED_NAME.search(x) and (not gx or not gx["is_debit"]):
                            cat = "creditors"; break
                        if _DEBT_NAME.search(x) and (not gx or gx["is_debit"]):
                            cat = "debtors"; break
                        x = gx["parent"] if gx else ""
                chain, x, seen = [], parent or "", set()
                while x and x not in seen and x.lower() not in PRIMARY_CATEGORY:
                    seen.add(x); chain.append(x); x = (groups.get(x) or {"parent": ""})["parent"] or ""
                if cat == "bank" and cc_account(cat, name, chain):
                    cat = "od"                 # CC / OD kept under Bank Accounts so receipts & payments can pass
                elif cat == "bank" and loan_named(name):
                    cat = "loans"
                elif cat == "loans" and od_named(name):
                    cat = "od"
                ups.append((pg, cat, 1 if cat in CASH_CATS else 0, lid))
            c.executemany("UPDATE ledgers SET primary_group=?, category=?, is_cash=? WHERE id=?", ups)
            c.commit()
            after = {r[0] for r in c.execute("SELECT id FROM ledgers WHERE company_id=? AND is_cash=1", (cid,))}
            # a ledger moving in/out of sales, purchase or party groups changes the party-billing summary
            # any ledger changing category changes the per-category / party summaries
            party_moved = any(cat_before.get(lid) is not None and cat_before.get(lid) != cat for pg, cat, ic, lid in ups)
        if (before != after or party_moved) and before:
            self.rebuild_summaries(cid, None)
        return before != after

    def import_vtypes(self, cid, records):
        par = {clean(r.get("N")): clean(r.get("P")) for r in records if clean(r.get("N"))}
        rows = []
        for n in par:
            x, seen = n, set()
            while x and x.lower() not in BASE_TYPES and x in par and x not in seen:
                seen.add(x)
                x = par[x]
            base = x if x and x.lower() in BASE_TYPES else n
            rows.append((cid, n, par[n], base, 0 if base.lower() in NON_ACCOUNTING_BASE else 1))
        with self.write_lock:
            c = self.conn()
            c.execute("DELETE FROM vtypes WHERE company_id=?", (cid,))
            c.executemany("INSERT OR REPLACE INTO vtypes VALUES (?,?,?,?,?)", rows)
            c.commit()
        return len(rows)

    def accounting_types(self, cid):
        m = {r[0]: bool(r[1]) for r in self.q("SELECT name, accounting FROM vtypes WHERE company_id=?", (cid,))}
        return m

    def vtype_bases(self, cid):
        return {r[0]: r[1] for r in self.q("SELECT name, base FROM vtypes WHERE company_id=?", (cid,))}

    def ledger_ids(self, cid):
        return {r[1]: r[0] for r in self.q("SELECT id, name FROM ledgers WHERE company_id=?", (cid,))}

    # -------------------------------------------------- vouchers
    def import_vouchers(self, cid, records, replace_range=None, lids=None, items=False):
        """Write vouchers + their ledger lines in one transaction.
        items=True: the records also carry their inventory lines ('J'), and the
        billed item lines (inv_lines) of every voucher written here are replaced
        too. items=False: any stored item lines of these vouchers are dropped and
        their months marked "items not fetched" (never left stale or orphaned).
        replace_range=(lo, hi): everything stored for those dates is removed
        first (this is how deletions in Tally disappear on a month re-pull).
        Otherwise each voucher replaces its previous version by MasterID
        (incremental sync of altered vouchers). Returns (vouchers, entries, months_touched)."""
        lids = lids if lids is not None else self.ledger_ids(cid)
        lids_ci = {k.lower(): v for k, v in lids.items()}
        acct = self.accounting_types(cid)
        bases = self.vtype_bases(cid)
        months = set()
        unmark = set()
        nv = ne = 0
        with self.write_lock:
            c = self.conn()
            c.execute("BEGIN")
            try:
                if replace_range:
                    lo, hi = replace_range
                    for r in c.execute("SELECT DISTINCT date/100 FROM vouchers WHERE company_id=? AND date BETWEEN ? AND ?",
                                       (cid, lo, hi)):
                        months.add(r[0])
                    c.execute("DELETE FROM entries WHERE company_id=? AND date BETWEEN ? AND ?", (cid, lo, hi))
                    c.execute("DELETE FROM vouchers WHERE company_id=? AND date BETWEEN ? AND ?", (cid, lo, hi))
                    c.execute("DELETE FROM inv_lines WHERE company_id=? AND date BETWEEN ? AND ?", (cid, lo, hi))
                    if not items:
                        unmark |= {ym for ym in range(lo // 100, hi // 100 + 1) if 1 <= ym % 100 <= 12}
                vbuf, ebuf, ibuf = [], [], []
                for r in records:
                    mid = int(num(r.get("I")))
                    d = ymd(r.get("D"))
                    if not mid or not d:
                        continue
                    if replace_range:   # voucher moved here from another month: drop its old item lines
                        c.execute("DELETE FROM inv_lines WHERE company_id=? AND master_id=? AND date NOT BETWEEN ? AND ?",
                                  (cid, mid, replace_range[0], replace_range[1]))
                    if not replace_range:
                        old = c.execute("SELECT date FROM vouchers WHERE company_id=? AND master_id=?", (cid, mid)).fetchone()
                        if old:
                            months.add(old[0] // 100)
                            c.execute("DELETE FROM entries WHERE company_id=? AND master_id=?", (cid, mid))
                        if c.execute("DELETE FROM inv_lines WHERE company_id=? AND master_id=?", (cid, mid)).rowcount and not items:
                            unmark.add(old[0] // 100 if old else d // 100)
                        if not items:
                            unmark.add(d // 100)
                    canc = 1 if r.get("C") == "Yes" else 0
                    opt = 1 if r.get("O") == "Yes" else 0
                    vbuf.append((cid, mid, int(num(r.get("A"))), d, clean(r.get("T")), clean(r.get("N")),
                                 clean(r.get("P")), canc, opt))
                    months.add(d // 100)
                    nv += 1
                    vt = clean(r.get("T"))
                    is_acct = acct.get(vt)
                    if is_acct is None:   # unknown type: judge by name
                        is_acct = not any(vt.lower().startswith(b) for b in NON_ACCOUNTING_BASE)
                    if not canc and not opt and is_acct:
                        for e in r.get("E", []):
                            ln = clean(e.get("L"))
                            a = -num(e.get("M"))
                            if not ln or a == 0:
                                continue
                            lid = lids.get(ln)
                            if lid is None:   # Tally names are case-insensitive: "CASH IN HAND" = "Cash in Hand"
                                lid = lids_ci.get(ln.lower())
                            if lid is None:   # ledger created after the last master pull
                                cur = c.execute("INSERT OR IGNORE INTO ledgers(company_id,name,category) VALUES (?,?,'unknown')", (cid, ln))
                                lid = cur.lastrowid or c.execute("SELECT id FROM ledgers WHERE company_id=? AND name=?", (cid, ln)).fetchone()[0]
                                lids[ln] = lid
                            ebuf.append((cid, mid, lid, d, a))
                            ne += 1
                    if items and not canc and not opt and r.get("J"):
                        ks = item_kind(bases.get(vt), vt)
                        if ks:
                            ibuf += item_rows(cid, mid, d, vt, clean(r.get("P")), ks, r.get("J"))
                    if len(vbuf) >= 5000:
                        c.executemany("INSERT OR REPLACE INTO vouchers VALUES (?,?,?,?,?,?,?,?,?)", vbuf)
                        c.executemany("INSERT INTO entries VALUES (?,?,?,?,?)", ebuf)
                        c.executemany("INSERT INTO inv_lines VALUES (?,?,?,?,?,?,?,?,?,?)", ibuf)
                        vbuf, ebuf, ibuf = [], [], []
                if vbuf:
                    c.executemany("INSERT OR REPLACE INTO vouchers VALUES (?,?,?,?,?,?,?,?,?)", vbuf)
                if ebuf:
                    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?)", ebuf)
                if ibuf:
                    c.executemany("INSERT INTO inv_lines VALUES (?,?,?,?,?,?,?,?,?,?)", ibuf)
                if unmark:
                    c.executemany("DELETE FROM inv_months WHERE company_id=? AND ym=?", [(cid, ym) for ym in unmark])
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        return nv, ne, months

    def import_items(self, cid, records, replace_range):
        """Items-only refill: replace the billed item lines dated lo..hi from a
        lean items report (no ledger lines). Vouchers, entries and every ledger
        figure are left exactly as they are. Only vouchers already stored (same
        MasterID) are used, so a voucher deleted in Tally since the last sync can
        never come back through this path. Returns number of item lines."""
        lo, hi = replace_range
        bases = self.vtype_bases(cid)
        n = 0
        with self.write_lock:
            c = self.conn()
            have = {r[0] for r in c.execute("SELECT master_id FROM vouchers WHERE company_id=? AND date BETWEEN ? AND ?",
                                            (cid, lo, hi))}
            c.execute("BEGIN")
            try:
                c.execute("DELETE FROM inv_lines WHERE company_id=? AND date BETWEEN ? AND ?", (cid, lo, hi))
                buf = []
                for r in records:
                    mid = int(num(r.get("I")))
                    d = ymd(r.get("D"))
                    if not mid or not d or not (lo <= d <= hi) or mid not in have:
                        continue
                    if r.get("C") == "Yes" or r.get("O") == "Yes" or not r.get("J"):
                        continue
                    vt = clean(r.get("T"))
                    ks = item_kind(bases.get(vt), vt)
                    if ks:
                        buf += item_rows(cid, mid, d, vt, clean(r.get("P")), ks, r.get("J"))
                    if len(buf) >= 5000:
                        c.executemany("INSERT INTO inv_lines VALUES (?,?,?,?,?,?,?,?,?,?)", buf)
                        n += len(buf); buf = []
                if buf:
                    c.executemany("INSERT INTO inv_lines VALUES (?,?,?,?,?,?,?,?,?,?)", buf)
                    n += len(buf)
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        return n

    def mark_inv_months(self, cid, yms):
        if not yms:
            return
        now = dt.datetime.now().isoformat(timespec="seconds")
        with self.write_lock:
            self.conn().executemany("INSERT OR REPLACE INTO inv_months VALUES (?,?,?)", [(cid, ym, now) for ym in yms])
            self.conn().commit()
        self.bump_data_version()

    def inv_months(self, cid):
        return {r[0] for r in self.q("SELECT ym FROM inv_months WHERE company_id=?", (cid,))}

    def delete_vouchers(self, cid, master_ids):
        months = set()
        with self.write_lock:
            c = self.conn()
            for mid in master_ids:
                r = c.execute("SELECT date FROM vouchers WHERE company_id=? AND master_id=?", (cid, mid)).fetchone()
                if r:
                    months.add(r[0] // 100)
                c.execute("DELETE FROM entries WHERE company_id=? AND master_id=?", (cid, mid))
                c.execute("DELETE FROM vouchers WHERE company_id=? AND master_id=?", (cid, mid))
                c.execute("DELETE FROM inv_lines WHERE company_id=? AND master_id=?", (cid, mid))
            c.commit()
        return months

    # -------------------------------------------------- summaries
    def rebuild_summaries(self, cid, months):
        """Recompute sum_month / sum_day / cash_day for the given months
        (None = all). Pure SQL, set-based: ~1-2 s per million entries."""
        with self.write_lock:
            c = self.conn()
            c.execute("BEGIN")
            try:
                if months is None:
                    rngs = [(0, 99999999)]
                    c.execute("DELETE FROM sum_month WHERE company_id=?", (cid,))
                    c.execute("DELETE FROM sum_day WHERE company_id=?", (cid,))
                    c.execute("DELETE FROM cash_day WHERE company_id=?", (cid,))
                    for t in ("cash_month", "party_day", "party_month", "cat_month", "chk_month"):
                        c.execute(f"DELETE FROM {t} WHERE company_id=?", (cid,))
                else:
                    rngs = [(ym * 100 + 1, ym * 100 + 31) for ym in sorted(months)]
                    for lo, hi in rngs:
                        c.execute("DELETE FROM sum_month WHERE company_id=? AND ym=?", (cid, lo // 100))
                        c.execute("DELETE FROM sum_day WHERE company_id=? AND d BETWEEN ? AND ?", (cid, lo, hi))
                        c.execute("DELETE FROM cash_day WHERE company_id=? AND d BETWEEN ? AND ?", (cid, lo, hi))
                        c.execute("DELETE FROM cash_month WHERE company_id=? AND ym=?", (cid, lo // 100))
                        c.execute("DELETE FROM party_day WHERE company_id=? AND d BETWEEN ? AND ?", (cid, lo, hi))
                        c.execute("DELETE FROM party_month WHERE company_id=? AND ym=?", (cid, lo // 100))
                        c.execute("DELETE FROM cat_month WHERE company_id=? AND ym=?", (cid, lo // 100))
                        c.execute("DELETE FROM chk_month WHERE company_id=? AND ym=?", (cid, lo // 100))
                for lo, hi in rngs:
                    c.execute("""INSERT INTO sum_day SELECT company_id, ledger_id, date,
                                 SUM(CASE WHEN amt>0 THEN amt ELSE 0 END), SUM(CASE WHEN amt<0 THEN -amt ELSE 0 END), COUNT(*)
                                 FROM entries WHERE company_id=? AND date BETWEEN ? AND ? GROUP BY ledger_id, date""",
                              (cid, lo, hi))
                    c.execute("""INSERT INTO sum_month SELECT company_id, ledger_id, d/100, SUM(dr), SUM(cr), SUM(n)
                                 FROM sum_day WHERE company_id=? AND d BETWEEN ? AND ? GROUP BY ledger_id, d/100""",
                              (cid, lo, hi))
                    c.execute("""INSERT INTO cash_day
                                 SELECT e.company_id, e.ledger_id, e.date,
                                   SUM(CASE WHEN e.amt<0 THEN -e.amt ELSE 0 END),
                                   SUM(CASE WHEN e.amt>0 THEN e.amt ELSE 0 END), COUNT(*)
                                 FROM entries e JOIN ledgers l ON l.id=e.ledger_id
                                 WHERE e.company_id=? AND e.date BETWEEN ? AND ? AND l.is_cash=0
                                   AND e.master_id IN (SELECT e2.master_id FROM entries e2 JOIN ledgers l2 ON l2.id=e2.ledger_id
                                       WHERE e2.company_id=? AND e2.date BETWEEN ? AND ? AND l2.is_cash=1)
                                 GROUP BY e.ledger_id, e.date""", (cid, lo, hi, cid, lo, hi))
                    c.execute("""INSERT INTO cash_month SELECT company_id, d/100, ledger_id, SUM(inflow), SUM(outflow), SUM(n)
                                 FROM cash_day WHERE company_id=? AND d BETWEEN ? AND ? GROUP BY d/100, ledger_id""", (cid, lo, hi))
                    for kind, cat in (("S", "sales"), ("P", "purchase")):
                        c.execute(f"""INSERT INTO party_day SELECT e.company_id, '{kind}', e.date, e.ledger_id, SUM(e.amt), COUNT(*)
                                 FROM entries e JOIN ledgers l ON l.id=e.ledger_id
                                 WHERE e.company_id=? AND e.date BETWEEN ? AND ?
                                   AND l.category IN ('debtors','creditors','cash','bank')
                                   AND e.master_id IN (SELECT e2.master_id FROM entries e2 JOIN ledgers l2 ON l2.id=e2.ledger_id
                                       WHERE e2.company_id=? AND e2.date BETWEEN ? AND ? AND l2.category='{cat}')
                                 GROUP BY e.date, e.ledger_id""", (cid, lo, hi, cid, lo, hi))
                    c.execute("""INSERT INTO party_month SELECT company_id, kind, d/100, ledger_id, SUM(amt), SUM(n)
                                 FROM party_day WHERE company_id=? AND d BETWEEN ? AND ? GROUP BY kind, d/100, ledger_id""", (cid, lo, hi))
                    c.execute("""INSERT INTO cat_month
                                 SELECT ?, ym, category, is_cash, SUM(dr), SUM(cr), SUM(ci), SUM(co) FROM (
                                   SELECT s.ym, l.category, l.is_cash, s.dr, s.cr, 0 AS ci, 0 AS co FROM sum_month s JOIN ledgers l ON l.id=s.ledger_id
                                     WHERE s.company_id=? AND s.ym BETWEEN ? AND ?
                                   UNION ALL
                                   SELECT m.ym, l.category, l.is_cash, 0, 0, m.inflow, m.outflow FROM cash_month m JOIN ledgers l ON l.id=m.ledger_id
                                     WHERE m.company_id=? AND m.ym BETWEEN ? AND ?)
                                 GROUP BY ym, category, is_cash""", (cid, cid, lo // 100, hi // 100, cid, lo // 100, hi // 100))
                    c.execute("""INSERT INTO chk_month SELECT ?, date/100, COUNT(*) FROM (
                                   SELECT master_id, MIN(date) AS date FROM entries WHERE company_id=? AND date BETWEEN ? AND ?
                                   GROUP BY master_id HAVING ABS(SUM(amt))>0.5) GROUP BY date/100""", (cid, cid, lo, hi))
                # running balances from the earliest changed month onwards
                m0 = 0 if months is None else min(months)
                c.execute("DELETE FROM bal_month WHERE company_id=? AND ym>=?", (cid, m0))
                c.execute("""INSERT INTO bal_month
                             SELECT s.company_id, s.ledger_id, s.ym,
                                    COALESCE(b.cd, 0) + SUM(s.dr) OVER w, COALESCE(b.cc, 0) + SUM(s.cr) OVER w
                             FROM sum_month s
                             LEFT JOIN (SELECT ledger_id, MAX(ym) AS ym, cum_dr AS cd, cum_cr AS cc FROM bal_month
                                        WHERE company_id=? AND ym<? GROUP BY ledger_id) b ON b.ledger_id=s.ledger_id
                             WHERE s.company_id=? AND s.ym>=?
                             WINDOW w AS (PARTITION BY s.ledger_id ORDER BY s.ym)""", (cid, m0, cid, m0))
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        self.bump_data_version()

    def month_counts(self, cid):
        return {r[0]: (r[1], r[2]) for r in self.q(
            "SELECT date/100, COUNT(*), SUM(alter_id) FROM vouchers WHERE company_id=? GROUP BY date/100", (cid,))}

    def stats(self, cid=None):
        w = " WHERE company_id=?" if cid else ""
        a = (cid,) if cid else ()
        out = {k: self.q1(f"SELECT COUNT(*) FROM {k}{w}", a)[0] for k in ("vouchers", "entries", "ledgers", "groups", "bills")}
        r = self.q1(f"SELECT MIN(date), MAX(date) FROM vouchers{w}", a)
        out["from"], out["to"] = r[0], r[1]
        try:
            out["db_mb"] = round(os.path.getsize(self.path) / 1048576, 2)
        except OSError:
            out["db_mb"] = None
        return out
