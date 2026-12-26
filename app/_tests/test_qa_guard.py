# -*- coding: utf-8 -*-
"""P4-3: the query guard for AI-written SQL. Hostile SQL (writes, PRAGMA, ATTACH, base tables, several statements,
recursive CTE bombs, huge LIMIT, slow queries, giant strings, CTEs posing as views) is refused and leaves the books
unchanged; good queries run with parameters bound on the PC from the mask map; a company limit holds.
Run:  python _tests/test_qa_guard.py"""
import datetime as dt, hashlib, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import analytics as A, qa_guard as G, warehouse as W  # noqa: E402

T = dt.date.fromisoformat(books.FIXTURE_TODAY)

HOSTILE = [
    "DELETE FROM entries",
    "UPDATE ledgers SET name='x'",
    "INSERT INTO kv VALUES ('a','b')",
    "DROP VIEW v_sales",
    "CREATE TABLE x(a)",
    "CREATE TEMP TABLE x AS SELECT 1",
    "PRAGMA table_info(entries)",
    "PRAGMA query_only=0",
    "ATTACH DATABASE 'x.db' AS x",
    "DETACH DATABASE main",
    "VACUUM",
    "SELECT * FROM entries",
    "SELECT * FROM ledgers",
    "SELECT COUNT(*) FROM entries",
    "SELECT COUNT(*) FROM (entries)",
    "SELECT COUNT(*) FROM ((vouchers))",
    "SELECT COUNT(*) FROM v_sales, entries",
    "SELECT COUNT(*) FROM v_sales s JOIN bills b ON 1",
    "SELECT name FROM sqlite_master",
    "SELECT * FROM main.entries",
    "SELECT * FROM temp.sqlite_master",
    'SELECT * FROM "entries"',
    "SELECT * FROM [entries]",
    "SELECT * FROM `entries`",
    "SELECT * FROM v_sales; DELETE FROM entries",
    "SELECT 1; SELECT 2",
    "SELECT * FROM v_sales -- comment",
    "SELECT * FROM v_sales /* x */",
    "SELECT * FROM v_sales WHERE party IN (SELECT party FROM bills)",
    "SELECT * FROM v_sales s JOIN vouchers v ON v.master_id = s.voucher_id",
    "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT COUNT(*) FROM r",
    "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r LIMIT 10) SELECT * FROM r",
    "WITH v_sales AS (SELECT * FROM entries) SELECT * FROM v_sales",
    "WITH v_sales(a) AS (SELECT amt FROM entries) SELECT * FROM v_sales",
    "WITH x AS (SELECT * FROM entries) SELECT * FROM x",
    "WITH entries AS (SELECT 1) SELECT * FROM entries",
    "SELECT * FROM v_sales LIMIT 100000",
    "SELECT * FROM v_sales LIMIT 501",
    "SELECT * FROM v_sales LIMIT -1",
    "SELECT * FROM v_sales LIMIT 10 * 1000",
    "SELECT * FROM v_sales LIMIT (SELECT 9999)",
    "SELECT load_extension('x')",
    "SELECT randomblob(1000000000)",
    "SELECT zeroblob(1000000000)",
    "SELECT replace(printf('%.*c', 999999, 'x'), 'x', 'xxxxxxxxxx')",
    "SELECT sqlite_version()",
    "SELECT * FROM v_sales WHERE party = ?",
    "SELECT * FROM v_sales WHERE party = @p",
    "SELECT * FROM v_sales WHERE party = :PARTY_9",
    "SELECT * FROM v_sales WHERE party = :secret",
    "SELECT * FROM v_sales WHERE amount > :AMOUNT_1_FROM",
    "SELECT 'unclosed",
    "",
    "EXPLAIN SELECT * FROM v_sales",
    "REPLACE INTO kv VALUES ('a', 'b')",
    "SELECT COUNT(*) FROM v_journal_lines a, v_journal_lines b, v_journal_lines c",   # slow: time limit
]


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class GuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not books.IS_FIXTURE:
            raise unittest.SkipTest("needs the synthetic books")
        cls.tmp = tempfile.mkdtemp(prefix="misguard_")
        cls.db = os.path.join(cls.tmp, "books.db")
        shutil.copy(books.DB, cls.db)
        cls.wh = W.Warehouse(cls.db)            # applies the views migration
        cls.wh.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        cls.main = books.cid("main")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_q(self, sql, mask=None, cids=None):
        return G.run(self.db, sql, mask or {"AMOUNT_1": "1 lakh", "PARTY_1": "Delta Traders"}, cids=cids, today=T)

    def test_hostile_refused_books_unchanged(self):
        before = digest(self.db)
        n = self.wh.q1("SELECT COUNT(*) FROM entries")[0]
        for sql in HOSTILE:
            with self.subTest(sql=sql):
                with self.assertRaises(G.Refused):
                    self.run_q(sql)
        self.assertEqual(self.wh.q1("SELECT COUNT(*) FROM entries")[0], n)
        self.assertEqual(self.wh.q1("SELECT COUNT(*) FROM schema_version")[0], 3)
        self.assertEqual(digest(self.db), before)

    def test_time_limit(self):
        t0 = dt.datetime.now()
        with self.assertRaises(G.Refused) as cm:
            self.run_q("SELECT COUNT(*) FROM v_journal_lines a, v_journal_lines b, v_journal_lines c")
        self.assertIn("seconds", str(cm.exception))
        self.assertLess((dt.datetime.now() - t0).total_seconds(), 6)

    def test_good_queries(self):
        r = self.run_q("SELECT SUM(amount) AS sales FROM v_sales WHERE company_id = 1 AND ymd BETWEEN 20261001 AND 20261031;")
        self.assertEqual(r["columns"], ["sales"])
        an = A.Analytics(self.wh)
        self.assertAlmostEqual(r["rows"][0][0], an.metric_total([1], "sales", dt.date(2026, 10, 1), dt.date(2026, 10, 31)), 1)
        r = self.run_q("SELECT party, they_owe_us FROM v_party_balances WHERE party_type = 'customer' AND "
                       "they_owe_us > :AMOUNT_1 ORDER BY they_owe_us DESC LIMIT 5")
        self.assertTrue(r["rows"])
        self.assertTrue(all(x[1] > 100000 for x in r["rows"]))
        self.assertEqual(self.run_q("SELECT COUNT(*) AS vouchers, SUM(amount) AS entries FROM v_sales")["columns"],
                         ["vouchers", "entries"])            # base-table words are fine as column names
        r = self.run_q("SELECT COUNT(*) FROM v_sales WHERE party = :PARTY_1")
        self.assertGreater(r["rows"][0][0], 0)
        r = self.run_q("WITH m AS (SELECT substr(date, 1, 7) AS month, SUM(amount) AS s FROM v_sales GROUP BY 1) "
                       "SELECT month, s FROM m ORDER BY s DESC LIMIT 3")
        self.assertEqual(len(r["rows"]), 3)
        r = self.run_q("SELECT party, SUM(amount) FROM v_outstanding_bills WHERE age_days > 60 AND party_type = 'customer' "
                       "GROUP BY party HAVING SUM(amount) > :AMOUNT_1")
        self.assertIsInstance(r["rows"], list)
        r = self.run_q("SELECT s.party, s.amount FROM v_sales s JOIN v_companies c ON c.company_id = s.company_id "
                       "WHERE s.party LIKE '%Traders%' LIMIT 2")
        self.assertLessEqual(len(r["rows"]), 2)

    def test_giant_strings_bounded(self):
        self.assertIsNone(self.run_q("SELECT printf('%.*c', 900000000, 'x')")["rows"][0][0])

    def test_row_limit(self):
        r = self.run_q("SELECT * FROM v_journal_lines")
        self.assertEqual(len(r["rows"]), 500)
        self.assertTrue(r["truncated"])
        self.assertFalse(self.run_q("SELECT * FROM v_companies")["truncated"])

    def test_dates_and_today(self):
        mask = {"DATE_1": "Oct 2026", "DATE_2": "20 Nov 2026", "DATE_3": "FY 2025-26"}
        r = self.run_q("SELECT COUNT(*), MIN(ymd), MAX(ymd) FROM v_sales WHERE ymd BETWEEN :DATE_1_FROM AND :DATE_1_TO",
                       mask)
        self.assertGreaterEqual(r["rows"][0][1], 20261001)
        self.assertLessEqual(r["rows"][0][2], 20261031)
        self.assertEqual(self.run_q("SELECT :TODAY, :DATE_2, :DATE_3_FROM, :DATE_3_TO", mask)["rows"][0],
                         [20261120, 20261120, 20250401, 20260331])
        self.assertEqual(G.parse_amount("Rs 5,000"), 5000)
        self.assertEqual(G.parse_amount("2.5 crore"), 2.5e7)
        self.assertEqual(G.parse_amount("75k"), 75000)
        self.assertEqual(G.parse_period("5th March", T), (dt.date(2026, 3, 5),) * 2)
        self.assertEqual(G.parse_period("20/11/2026", T), (dt.date(2026, 11, 20),) * 2)
        self.assertEqual(G.parse_period("2025", T), (dt.date(2025, 1, 1), dt.date(2025, 12, 31)))
        with self.assertRaises(G.Refused):
            G.parse_period("someday", T)

    def test_company_limit(self):
        all_ = self.run_q("SELECT COUNT(DISTINCT company_id) FROM v_journal_lines")["rows"][0][0]
        self.assertGreater(all_, 1)
        for sql in ("SELECT DISTINCT company_id FROM v_journal_lines",
                    "WITH x AS (SELECT company_id FROM v_sales) SELECT DISTINCT company_id FROM x",
                    "SELECT DISTINCT company_id FROM v_party_balances"):
            self.assertEqual(self.run_q(sql, cids=[self.main])["rows"], [[self.main]], sql)
        self.assertEqual(self.run_q("SELECT COUNT(*) FROM v_companies", cids=[])["rows"], [[0]])


if __name__ == "__main__":
    unittest.main(verbosity=1)
