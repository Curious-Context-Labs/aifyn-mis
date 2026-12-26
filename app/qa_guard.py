# -*- coding: utf-8 -*-
"""Runs AI-written SQL safely on the PC (WORKPLAN P4-3).

Only through: a separate read-only connection (mode=ro, PRAGMA query_only), a sqlite3 authorizer that allows
SELECT and reads of the P4-2 business views only (plus an allow-list of functions; no recursive CTEs), one
statement, at most 500 rows, a 2-second time limit, and parameters bound on the PC from the masker's map (the AI
writes :PARTY_1, :AMOUNT_1, :DATE_1_FROM / :DATE_1_TO, :TODAY and never sees the values). Optionally limited to the
companies the asker may see (each view is shadowed by a CTE filtered on company_id).

    rows = run(db_path, sql, mask_map, cids=[1], today=date)   ->  {"columns", "rows", "truncated"}
    raises Refused(why) for anything outside those rules.
"""
import calendar
import datetime as dt
import pathlib
import re
import sqlite3
import time

import qa_views

MAX_ROWS = 500
TIME_LIMIT_S = 2.0
VIEWS = frozenset(qa_views.VIEWS)
FUNCTIONS = frozenset("""abs avg count max min sum total round coalesce ifnull nullif iif lower upper length substr
substring trim ltrim rtrim replace instr date time datetime julianday strftime printf format group_concat sign
like
""".split())
BASE_TABLES = frozenset("""companies groups ledgers vouchers entries bills sum_month sum_day cash_day cash_month
party_day party_month bal_month cat_month chk_month month_state sync_log kv inv_lines inv_months closing_stock vtypes
schema_version""".split())

_STR = re.compile(r"'(?:[^']|'')*'")
_PARAM = re.compile(r"[:@$?]([A-Za-z_]\w*)?")
_CTE = re.compile(r"\b([A-Za-z_]\w*)\s*(?:\([^()]*\))?\s+AS\s+(?:NOT\s+)?(?:MATERIALIZED\s+)?\(", re.I)
_LIMIT = re.compile(r"\bLIMIT\b\s*([^\s,)]*)", re.I)
_LIMIT_END = re.compile(r"\s*(?:$|\)|OFFSET\s+\d+\s*(?:$|\)))", re.I)
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


class Refused(Exception):
    """The query breaks a guard rule; str() says which, in plain words (no data)."""


# ---------------------------------------------------------------- values from the mask map
def parse_amount(text):
    t = str(text).lower().replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", t)
    if not m:
        raise Refused("an amount could not be read")
    v = float(m.group())
    rest = t[m.end():]
    for words, mul in ((("crore", "cr"), 1e7), (("lakh", "lac", "l"), 1e5), (("million", "mn"), 1e6),
                       (("thousand", "k"), 1e3)):
        if re.match(r"\s*(?:%s)" % "|".join(words), rest):
            return v * mul
    return v


def parse_period(text, today):
    """(first day, last day) a masked date stands for."""
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(text).strip().lower()).replace(",", " ")
    t = re.sub(r"\s+", " ", t)
    try:
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
        if m:
            d = dt.date(int(m[1]), int(m[2]), int(m[3])); return d, d
        m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", t)
        if m:
            y = int(m[3]); y += 2000 if y < 100 else 0
            d = dt.date(y, int(m[2]), int(m[1])); return d, d
        m = re.fullmatch(r"(?:fy ?)?((?:19|20)\d{2}) ?[-/] ?(\d{2,4})", t)
        if m:
            y = int(m[1]); return dt.date(y, 4, 1), dt.date(y + 1, 3, 31)
        m = re.fullmatch(r"(?:19|20)\d{2}", t)
        if m:
            y = int(t); return dt.date(y, 1, 1), dt.date(y, 12, 31)
        m = re.fullmatch(r"(\d{1,2}) ([a-z]+)\.?(?: (\d{4}))?", t) or re.fullmatch(r"([a-z]+)\.? (\d{1,2})(?: (\d{4}))?", t)
        if m and not m[1].isdigit():
            mon, day, year = m[1], m[2], m[3]
        elif m:
            day, mon, year = m[1], m[2], m[3]
        if m and mon[:3] in _MONTHS:
            d = dt.date(int(year) if year else today.year, _MONTHS[mon[:3]], int(day)); return d, d
        m = re.fullmatch(r"([a-z]+)\.? ?'?(\d{2,4})", t)
        if m and m[1][:3] in _MONTHS:
            y = int(m[2]); y += 2000 if y < 100 else 0
            mo = _MONTHS[m[1][:3]]
            return dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
    except ValueError:
        pass
    raise Refused("a date could not be read")


def ymd(d):
    return d.year * 10000 + d.month * 100 + d.day


def bind(names, mask_map, today):
    """Values for the named parameters the SQL uses, from the mask map (never from the AI)."""
    out = {}
    for n in names:
        base = re.sub(r"_(FROM|TO)$", "", n)
        if n == "TODAY":
            out[n] = ymd(today)
        elif base not in mask_map:
            raise Refused(f"the query uses :{n}, which the question does not have")
        elif base.startswith("AMOUNT_"):
            if base != n:
                raise Refused(f"the query uses :{n}, which the question does not have")
            out[n] = parse_amount(mask_map[base])
        elif base.startswith("DATE_"):
            a, b = parse_period(mask_map[base], today)
            out[n] = ymd(b) if n.endswith("_TO") else ymd(a)
        elif base != n:
            raise Refused(f"the query uses :{n}, which the question does not have")
        else:
            out[n] = mask_map[base]
    return out


# ---------------------------------------------------------------- the checks
def check(sql):
    """Text rules; returns (sql without a trailing ';', parameter names). Raises Refused."""
    s = str(sql or "").strip()
    while s.endswith(";"):
        s = s[:-1].rstrip()
    bare = _STR.sub("''", s)
    if not s:
        raise Refused("empty query")
    if len(s) > 8000:
        raise Refused("query too long")
    if "--" in bare or "/*" in bare:
        raise Refused("comments are not allowed")
    if ";" in bare:
        raise Refused("only one statement is allowed")
    if re.search(r"[\"`\[\]]", bare) or "'" in _STR.sub("", s):
        raise Refused("quoted names are not allowed")
    if not re.match(r"(?is)(select|with)\b", bare):
        raise Refused("only SELECT is allowed")
    if re.search(r"(?i)\b(main|temp|temporary)\s*\.|\bsqlite_", bare):
        raise Refused("schema names are not allowed")
    named = {w.lower() for w in re.findall(r"(?:\bFROM|\bJOIN|,|\()\s*([A-Za-z_]\w*)", bare, re.I)} & BASE_TABLES
    if named:
        raise Refused(f"only the business views may be read (not {sorted(named)[0]})")
    for name in _CTE.findall(bare):
        if name.lower() in VIEWS | BASE_TABLES:
            raise Refused(f"a WITH name may not be a view or table name ({name})")
    for m in _LIMIT.finditer(bare):
        if not m.group(1).isdigit() or int(m.group(1)) > MAX_ROWS or not _LIMIT_END.match(bare, m.end()):
            raise Refused(f"LIMIT must be a number up to {MAX_ROWS}")
    names = []
    for m in _PARAM.finditer(bare):
        if m.group(0)[0] != ":" or not m.group(1):
            raise Refused("parameters must be named like :PARTY_1")
        if m.group(1) not in names:
            names.append(m.group(1))
    return s, names


def _authorizer(action, a1, a2, db, inner):
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if db == "main" and (a1 in VIEWS or inner in VIEWS):
            return sqlite3.SQLITE_OK          # a view, or a table read by one of the views' own definitions
        if db in ("main", None) and a2 == "" and a1 in BASE_TABLES:   # older SQLite (3.45) passes db=None here
            return sqlite3.SQLITE_OK          # a view's table touched for a row count only (SQLite reports no view
                                              # here when it flattens one); check() refuses base tables by name
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_OK if (a2 or "").lower() in FUNCTIONS else sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_DENY                # PRAGMA, ATTACH, writes, recursive CTEs, everything else


def _scoped(sql, cids):
    if cids is None:
        return sql
    ids = ",".join(str(int(c)) for c in cids) or "NULL"
    ctes = ", ".join(f"{v} AS (SELECT * FROM main.{v} WHERE company_id IN ({ids}))" for v in sorted(VIEWS))
    m = re.match(r"(?is)with\s+(recursive\s+)?", sql)
    if m:
        return f"WITH {m.group(1) or ''}{ctes}, {sql[m.end():]}"
    return f"WITH {ctes} {sql}"


def connect_ro(db_path):
    uri = pathlib.Path(db_path).resolve().as_uri() + "?mode=ro"
    c = sqlite3.connect(uri, uri=True, timeout=2, check_same_thread=False)
    c.execute("PRAGMA query_only=1")
    if hasattr(c, "setlimit"):                 # Python 3.11+: no giant strings (printf / replace bombs)
        c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
    c.set_authorizer(_authorizer)
    return c


def run(db_path, sql, mask_map=None, cids=None, today=None):
    """Run one AI-written SELECT under every guard rule. cids: limit to these companies (None = all)."""
    s, names = check(sql)
    params = bind(names, mask_map or {}, today or dt.date.today())
    c = connect_ro(db_path)
    deadline = time.monotonic() + TIME_LIMIT_S
    c.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
    try:
        cur = c.execute(_scoped(s, cids), params)
        rows = cur.fetchmany(MAX_ROWS + 1)
        cols = [d[0] for d in cur.description or ()]
    except sqlite3.DatabaseError as e:
        msg = str(e).lower()
        if "interrupt" in msg:
            raise Refused(f"the query took longer than {TIME_LIMIT_S:g} seconds")
        if "not authorized" in msg or "prohibited" in msg:
            raise Refused("the query reads something it may not (only the business views are allowed)")
        if "readonly" in msg or "read-only" in msg:
            raise Refused("the query tries to change the books")
        raise Refused("the query is not valid SQL")
    except (sqlite3.ProgrammingError, sqlite3.Warning):
        raise Refused("only one statement is allowed")
    finally:
        c.close()
    return {"columns": cols, "rows": [list(r) for r in rows[:MAX_ROWS]], "truncated": len(rows) > MAX_ROWS}
