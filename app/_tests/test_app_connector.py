# -*- coding: utf-8 -*-
"""P5-1: the app syncs through the connector contract. web_core.CONNECTOR is a TallyConnector whose engine is
web_core.ENGINE (same object: status, queue and background runner unchanged), and the Companies page lists the
books the connector discovers. Runs on a copy of the test books in a temporary data folder (AIFYN_DATA_DIR).
Run:  python _tests/test_app_connector.py"""
import os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402

TMP = tempfile.mkdtemp(prefix="misconn_")
os.makedirs(os.path.join(TMP, "data"))
shutil.copy2(books.DB, os.path.join(TMP, "data", "mis_warehouse.db"))
os.environ["AIFYN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ.pop("MIS_TELEGRAM_TOKEN", None)
import web_core, web_sync  # noqa: E402
from connectors.base import Connector  # noqa: E402
from connectors.tally import TallyConnector  # noqa: E402
from connectors.tally import sync as S  # noqa: E402


class AppConnector(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def test_engine_is_the_connectors(self):
        self.assertIsInstance(web_core.CONNECTOR, TallyConnector)
        self.assertIsInstance(web_core.CONNECTOR, Connector)
        self.assertIs(web_core.ENGINE, web_core.CONNECTOR.engine)
        self.assertIsInstance(web_core.ENGINE, S.SyncEngine)
        self.assertIs(web_sync.ENGINE, web_core.ENGINE)
        self.assertEqual(web_core.CONNECTOR.wh.path, os.path.join(TMP, "data", "mis_warehouse.db"))
        self.assertEqual(set(web_core.CONNECTOR.status()) >= {"running", "phase", "reachable"}, True)

    def test_companies_page_uses_discover(self):
        name = next(iter(books.NAMES))
        calls = []
        eng = web_core.CONNECTOR.engine
        old_list, old_reach = eng.companies_in_tally, web_sync.tally_reachable
        eng.companies_in_tally = lambda: calls.append(1) or [{"name": name, "books_from": 20240401}]
        web_sync.tally_reachable = lambda: True
        try:
            r = web_sync.tally_companies()
        finally:
            eng.companies_in_tally, web_sync.tally_reachable = old_list, old_reach
        self.assertEqual(calls, [1])
        live = [c for c in r["companies"] if c["open_in_tally"]]
        self.assertEqual([c["name"] for c in live], [name])
        self.assertEqual(live[0]["id"], books.NAMES[name])
        self.assertEqual(len(r["companies"]), len(books.NAMES))


if __name__ == "__main__":
    unittest.main(verbosity=1)
