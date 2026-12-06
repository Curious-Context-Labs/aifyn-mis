# -*- coding: utf-8 -*-
"""P1-6: the connector contract (_tests/connector_contract.py) passes for the Tally connector (against the mock
Tally, synthetic books) AND for a tiny fake source written here, which proves the contract is source-neutral.
Run:  python _tests/test_connectors.py"""
import datetime as dt, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tools"))
import warehouse as W, mock_tally as M, make_fixture_db as F, connector_contract as CC
import tally_sync
from connectors.base import Connector
from connectors.tally import TallyConnector, sync as S


# ------------------------------------------------------------------ Tally (mock Tally on a synthetic company)
class TallyHarness(CC.Harness):
    def __init__(self, tmp):
        self.book = F.Gen(F.COMPANIES[1]).run()          # Alpha Plywood: books from 1 Apr 2026, placeholder names
        self.srv = M.serve(self.book, 0)
        port = self.srv.server_address[1]
        self.wh = W.Warehouse(os.path.join(tmp, "tally.db"))
        self.connector = TallyConnector(self.wh, {"tally_default_port": port, "sync_pause_s": 0},
                                        client=S.TallyClient("127.0.0.1", port), log=lambda m: None)
        self.today = F.TODAY
        first = self.book.v[min(self.book.v)]["E"]
        self.dr, self.cr = first[0][0], first[1][0]

    def add(self):
        return self.book.add(20261105, self.dr, self.cr, 4321.0)

    def delete(self, vid):
        self.book.delete(vid)

    def source_writes(self):
        return sum(1 for r in self.book.requests if "<TALLYREQUEST>Export</TALLYREQUEST>" not in r)

    def close(self):
        self.srv.shutdown()


# ------------------------------------------------------------------ a fake source (not Tally in any way)
class FakeConnector(Connector):
    """Books held in a dict. Writes straight into the warehouse tables, as any non-Tally connector would."""
    source = "fake"
    capabilities = ("accounts",)

    def __init__(self, wh, books):
        super().__init__(wh)
        self.books = books           # name -> {"ref", "ledgers": {name: (primary_group, category, is_cash)},
                                     #          "vouchers": {id: dict(date, vtype, no, party, alter, lines)}}

    def discover(self):
        return [{"name": n, "source_ref": b["ref"]} for n, b in self.books.items()]

    def _cid(self, name, b):
        cid = self.wh.company_id(name)
        self.wh.update_company(cid, source=self.source, source_ref=b["ref"], capabilities=",".join(self.capabilities))
        with self.wh.write_lock:
            c = self.wh.conn()
            for ln, (grp, cat, cash) in b["ledgers"].items():
                c.execute("INSERT OR IGNORE INTO ledgers(company_id, name, parent, primary_group, category, is_cash) "
                          "VALUES (?,?,?,?,?,?)", (cid, ln, grp, grp, cat, cash))
            c.commit()
        return cid

    def _write(self, cid, vouchers):
        lids = self.wh.ledger_ids(cid)
        months = self.wh.delete_vouchers(cid, list(vouchers))
        with self.wh.write_lock:
            c = self.wh.conn()
            for vid, v in vouchers.items():
                c.execute("INSERT INTO vouchers(company_id, master_id, alter_id, date, vtype, vno, party) "
                          "VALUES (?,?,?,?,?,?,?)", (cid, vid, v["alter"], v["date"], v["vtype"], v["no"], v["party"]))
                c.executemany("INSERT INTO entries VALUES (?,?,?,?,?)",
                              [(cid, vid, lids[ln], v["date"], amt) for ln, amt in v["lines"]])
                months.add(v["date"] // 100)
            c.commit()
        if months:
            self.wh.rebuild_summaries(cid, months)

    def full(self, only=None, today=None):
        for name, b in self.books.items():
            if only and name not in only:
                continue
            cid = self._cid(name, b)
            self._write(cid, b["vouchers"])
            self.wh.kv_set(f"fake_cursor:{cid}", max((v["alter"] for v in b["vouchers"].values()), default=0))
            self.wh.update_company(cid, last_sync=dt.datetime.now().isoformat(timespec="seconds"))

    def incremental(self, only=None, today=None):
        out = []
        for name, b in self.books.items():
            cid = self._cid(name, b)
            cur = int(self.wh.kv_get(f"fake_cursor:{cid}", 0) or 0)
            new = {k: v for k, v in b["vouchers"].items() if v["alter"] > cur}
            self._write(cid, new)
            self.wh.kv_set(f"fake_cursor:{cid}", max([cur] + [v["alter"] for v in new.values()]))
            out.append((name, f"{len(new)} new/changed vouchers"))
        return out

    def reconcile(self, only=None, today=None):
        out = []
        for name, b in self.books.items():
            cid = self._cid(name, b)
            ours = {r[0] for r in self.wh.q("SELECT master_id FROM vouchers WHERE company_id=?", (cid,))}
            gone = ours - set(b["vouchers"])
            months = self.wh.delete_vouchers(cid, list(gone))
            if months:
                self.wh.rebuild_summaries(cid, months)
            out.append((name, sorted(gone)))
        return out

    def status(self):
        return {"reachable": True, "running": False, "phase": "idle", "detail": "", "error": ""}


class FakeHarness(CC.Harness):
    def __init__(self, tmp):
        self.wh = W.Warehouse(os.path.join(tmp, "fake.db"))
        self.today = dt.date(2026, 11, 20)
        self.writes = 0
        led = {"Cash": ("Cash-in-Hand", "cash", 1), "Sales": ("Sales Accounts", "sales", 0),
               "Omega Foods": ("Sundry Debtors", "debtors", 0), "Rent": ("Indirect Expenses", "iexp", 0)}
        self.vouchers = {
            1: dict(date=20261102, vtype="Sales", no="S-1", party="Omega Foods", alter=1,
                    lines=[("Omega Foods", 11800.0), ("Sales", -11800.0)]),
            2: dict(date=20261110, vtype="Receipt", no="R-1", party="Omega Foods", alter=2,
                    lines=[("Cash", 5000.0), ("Omega Foods", -5000.0)]),
            3: dict(date=20261015, vtype="Payment", no="P-1", party="Rent", alter=3,
                    lines=[("Rent", 2500.0), ("Cash", -2500.0)]),
        }
        self.connector = FakeConnector(self.wh, {"Zeta Fake Books": {"ref": "ZFB-001", "ledgers": led,
                                                                     "vouchers": self.vouchers}})

    def add(self):
        vid = max(self.vouchers) + 1
        self.vouchers[vid] = dict(date=20261118, vtype="Sales", no=f"S-{vid}", party="Omega Foods", alter=vid,
                                  lines=[("Omega Foods", 999.0), ("Sales", -999.0)])
        return vid

    def delete(self, vid):
        self.vouchers.pop(vid)

    def source_writes(self):
        return self.writes

    def close(self):
        pass


class TestConnectorContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="conn_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, harness_cls):
        h = harness_cls(self.tmp)
        try:
            CC.run(self, h)
        finally:
            h.close()

    def test_tally_connector(self):
        self._run(TallyHarness)

    def test_fake_connector(self):
        self._run(FakeHarness)

    def test_old_module_name_is_the_moved_module(self):
        self.assertIs(tally_sync, S)
        self.assertIs(tally_sync.SyncEngine, S.SyncEngine)


if __name__ == "__main__":
    unittest.main()
