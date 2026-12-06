# -*- coding: utf-8 -*-
"""P1-4 / P1-5: numbered warehouse migrations (app/migrations/NNNN_name.sql) and the schema_version table.
Run:  python _tests/test_migrations.py

Checks that a fresh database gets every migration, that a database built by the 29 Nov 2026 code (schema created
directly, no schema_version) upgrades in place with its data intact and ends with the same schema as a fresh one,
that reopening applies nothing, and that a failing migration leaves the database unchanged."""
import os, re, shutil, sqlite3, sys, tempfile, unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import warehouse as W

MIG = os.path.join(APP, "migrations")


def versions():
    return sorted(int(f[:4]) for f in os.listdir(MIG) if re.fullmatch(r"\d{4}_[a-z0-9_]+\.sql", f))


def schema(path):
    with sqlite3.connect(path) as c:
        return sorted((t, n, re.sub(r"\s+", " ", s or "")) for t, n, s in
                      c.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))


class TestMigrations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mig_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_numbering(self):
        v = versions()
        self.assertEqual(v, list(range(1, len(v) + 1)), "migrations must be numbered 0001, 0002, ... without gaps")

    def test_fresh(self):
        p = os.path.join(self.tmp, "fresh.db")
        wh = W.Warehouse(p)
        self.assertEqual([r[0] for r in wh.q("SELECT version FROM schema_version ORDER BY version")], versions())
        self.assertEqual(W.migrate(wh.conn()), [], "reopening must apply nothing")

    def test_old_database_upgrades_in_place(self):
        old = os.path.join(self.tmp, "old.db")
        with open(os.path.join(MIG, "0001_initial.sql"), encoding="utf-8") as f:
            sql = f.read()
        c = sqlite3.connect(old)
        c.executescript(sql)                     # exactly what the 29 Nov code did: executescript(SCHEMA)
        c.execute("INSERT INTO companies(name, short) VALUES ('Acme Trading Private Limited', 'Acme Trading')")
        c.execute("INSERT INTO vouchers(company_id, master_id, alter_id, date, vtype) VALUES (1, 7, 7, 20261101, 'Sales')")
        c.execute("INSERT INTO kv VALUES ('chk_month_built', '1')")
        c.commit(); c.close()
        wh = W.Warehouse(old)
        self.assertEqual([r[0] for r in wh.q("SELECT version FROM schema_version ORDER BY version")], versions())
        self.assertEqual(wh.q1("SELECT name FROM companies")[0], "Acme Trading Private Limited")
        self.assertEqual(wh.q1("SELECT COUNT(*) FROM vouchers")[0], 1)
        # P1-5: existing books are Tally books with accounts, documents and items, enabled
        self.assertEqual(tuple(wh.q1("SELECT source, source_ref, capabilities, enabled FROM companies")),
                         ("tally", "Acme Trading Private Limited", "accounts,documents,items", 1))
        fresh = os.path.join(self.tmp, "fresh.db")
        W.Warehouse(fresh)
        self.assertEqual(schema(old), schema(fresh), "an upgraded database must equal a fresh one")

    def test_failed_migration_rolls_back(self):
        folder = os.path.join(self.tmp, "m")
        os.makedirs(folder)
        with open(os.path.join(folder, "0001_good.sql"), "w") as f:
            f.write("CREATE TABLE t (a INTEGER);")
        with open(os.path.join(folder, "0002_bad.sql"), "w") as f:
            f.write("CREATE TABLE u (a INTEGER); INSERT INTO nowhere VALUES (1);")
        c = sqlite3.connect(os.path.join(self.tmp, "f.db"))
        with self.assertRaises(sqlite3.Error):
            W.migrate(c, folder)
        self.assertEqual([r[0] for r in c.execute("SELECT version FROM schema_version")], [1])
        self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='u'").fetchone())

    def test_bad_file_name_is_an_error(self):
        folder = os.path.join(self.tmp, "m")
        os.makedirs(folder)
        with open(os.path.join(folder, "0001_Add-Index.sql"), "w") as f:
            f.write("CREATE TABLE t (a INTEGER);")
        with self.assertRaises(ValueError):
            W.migrate(sqlite3.connect(os.path.join(self.tmp, "b.db")), folder)

    def test_two_copies_opening_at_once(self):
        """A second copy of the app that saw an old schema_version must not crash when the first copy has just
        applied a (non-repeatable) migration."""
        p = os.path.join(self.tmp, "race.db")
        W.Warehouse(p)                                   # copy 1 applied everything

        class Stale(sqlite3.Connection):                 # copy 2 read schema_version just before that
            first = True
            def execute(self, sql, *a):
                if sql == "SELECT version FROM schema_version" and Stale.first:
                    Stale.first = False
                    return [(1,)]
                return super().execute(sql, *a)
        c = sqlite3.connect(p, factory=Stale)
        self.assertEqual(W.migrate(c), [])
        self.assertEqual([r[0] for r in c.execute("SELECT version FROM schema_version ORDER BY version")], versions())


if __name__ == "__main__":
    unittest.main()
