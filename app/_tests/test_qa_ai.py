# -*- coding: utf-8 -*-
"""P4-5: AI help wired into Q&A. End to end in this process: the cloud app (uvicorn, in-memory store, a fake
Anthropic client) and the PC's qa3.answer with the AI fallback installed, on the synthetic books.
- "Who owes us more than 1 lakh for over 60 days?" (an "avoid in demo" question) is answered by the AI path with the
  right parties, labelled "Worked out by AI"; the cloud only ever saw the masked question;
- with no tick, no activated licence, or no reachable cloud the reply is exactly the rules' reply;
- a question the rules can't understand also goes to the AI; the bots' text carries the label.
Run:  python _tests/test_qa_ai.py"""
import base64, datetime as dt, json, os, re, shutil, socket, sys, tempfile, threading, time, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import analytics as A, consent, licence as LIC, qa3, qa_ai, warehouse as W  # noqa: E402

FP = "e" * 64
OWE_Q = "Who owes us more than 1 lakh for over 60 days?"
OWE_SQL = ("SELECT party, SUM(amount) AS outstanding FROM v_outstanding_bills WHERE party_type = 'customer' AND "
           "bill_ymd <= CAST(strftime('%Y%m%d', date(substr(:TODAY, 1, 4) || '-' || substr(:TODAY, 5, 2) || '-' || "
           "substr(:TODAY, 7, 2), '-60 days')) AS INTEGER) GROUP BY party HAVING SUM(amount) > :AMOUNT_1 "
           "ORDER BY outstanding DESC")
ODD_Q = "zxqv blorf wibble"


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class AiQa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not books.IS_FIXTURE:
            raise unittest.SkipTest("needs the synthetic books")
        try:
            import uvicorn
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            sys.path.insert(0, os.path.join(ROOT, "cloud"))
            sys.path.insert(0, os.path.join(ROOT, "cloud", "tests"))
            from aifyn_cloud.main import create_app
            from aifyn_cloud.store import MemoryStore
            from fakes import FakeAnthropic
        except ImportError as ex:
            raise unittest.SkipTest(f"cloud packages missing: {ex}")
        k = Ed25519PrivateKey.generate()
        os.environ["AIFYN_LICENCE_SIGNING_KEY"] = base64.b64encode(k.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode()
        cls.pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                               serialization.PublicFormat.Raw)).decode()
        os.environ["AIFYN_ADMIN_TOKEN"] = "admin-token-for-tests"

        def answer(kw):
            q = kw["messages"][0]["content"]
            if "owes us more than AMOUNT_1" in q:
                return {"sql": OWE_SQL, "params": ["TODAY", "AMOUNT_1"],
                        "explanation": "Customers whose bills older than sixty days add up to more than the amount."}
            return {"sql": "SELECT COUNT(*) AS vouchers FROM v_sales", "params": [], "explanation": "Counts sales vouchers."}
        cls.fake = FakeAnthropic(answer=answer)
        cls.port = _free_port()
        cls.srv = uvicorn.Server(uvicorn.Config(create_app(MemoryStore(), ai_client=cls.fake), host="127.0.0.1",
                                                port=cls.port, log_level="warning", lifespan="off"))
        threading.Thread(target=cls.srv.run, daemon=True).start()
        for _ in range(100):
            if cls.srv.started:
                break
            time.sleep(0.05)
        cls.url = f"http://127.0.0.1:{cls.port}"
        cls.tmp = tempfile.mkdtemp(prefix="misai_")
        db = os.path.join(cls.tmp, "books.db")
        shutil.copy(books.DB, db)
        cls.wh = W.Warehouse(db)
        cls.an = A.Analytics(cls.wh)
        cls.cids = [c["id"] for c in cls.wh.companies()]
        cls.main = books.cid("main")
        cls.today = dt.date.fromisoformat(books.FIXTURE_TODAY)
        cls.lic = LIC.IssuedLicence(os.path.join(cls.tmp, "licence.json"), cloud_url=lambda: cls.url,
                                    public_key=cls.pub, fp=lambda: FP)
        req = urllib.request.Request(cls.url + "/api/admin/licences", data=json.dumps(
            {"client_label": "Acme Trading", "expires": "2099-01-01"}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer admin-token-for-tests"})
        cls.lic.activate(json.loads(urllib.request.urlopen(req, timeout=10).read())["licence_key"])

    @classmethod
    def tearDownClass(cls):
        cls.srv.should_exit = True
        qa3.AI_FALLBACK = None
        for k in ("AIFYN_LICENCE_SIGNING_KEY", "AIFYN_ADMIN_TOKEN"):
            os.environ.pop(k, None)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.c = consent.use(os.path.join(self.tmp, "consent.json"))
        self.c.set({"ai": True})
        self.addCleanup(consent.use, os.path.join(APP, "data", "consent.json"))
        self.addCleanup(setattr, qa3, "AI_FALLBACK", None)
        self.ai = qa_ai.Fallback(self.lic, lambda: self.url, people=lambda: ["Owner Person"], money=qa3._fmt)

    def ask(self, q, ai=True, cids=None):
        qa3.AI_FALLBACK = self.ai if ai else None
        return qa3.answer(q, self.an, cids or [self.main], self.today, {})

    def expected_owe(self, cid):
        cut = int((self.today - dt.timedelta(days=60)).strftime("%Y%m%d"))
        tot = {}
        for party, amt in self.wh.q("""SELECT b.party, b.amount FROM bills b JOIN ledgers l ON l.company_id=b.company_id
                                       AND l.name=b.party WHERE b.company_id=? AND l.category='debtors' AND b.bill_date<=?""",
                                    (cid, cut)):
            tot[party] = tot.get(party, 0) + amt
        return sorted(((p, v) for p, v in tot.items() if v > 100000), key=lambda x: -x[1])

    def test_avoid_in_demo_question_answered_by_ai(self):
        rules = self.ask(OWE_Q, ai=False)
        self.assertTrue(rules.get("ok"))                    # the rules give an answer, ignoring the filters
        n0 = len(self.fake.calls)
        r = self.ask(OWE_Q)
        self.assertEqual(r["intent"], "ai", r)
        self.assertTrue(r["note"].startswith("Worked out by AI"))
        want = self.expected_owe(self.main)
        self.assertTrue(want, "the synthetic books should have such customers")
        self.assertEqual([x["label"] for x in r["rows"]], [p for p, v in want])
        self.assertEqual(r["rows"][0]["fmt"], qa3._fmt(want[0][1]))
        # what reached the AI: masked, no names, no digits outside placeholders
        sent = self.fake.calls[n0]["messages"][0]["content"]
        self.assertEqual(sent, "who owes us more than AMOUNT_1 for over sixty days")
        self.assertIn("Worked out by AI", qa3.to_text(r))
        # asked again: served from the cloud's cache, no second AI call
        self.ask(OWE_Q)
        self.assertEqual(len(self.fake.calls), n0 + 1)

    def test_rules_reply_when_anything_is_missing(self):
        want = self.ask(OWE_Q, ai=False)
        self.c.set({"ai": False})                                         # no tick
        self.assertEqual(self.ask(OWE_Q), want)
        self.assertEqual(self.ai.last, "not ticked")
        self.c.set({"ai": True})
        no_lic = LIC.IssuedLicence(os.path.join(self.tmp, "none.json"), cloud_url=lambda: self.url)
        self.ai = qa_ai.Fallback(no_lic, lambda: self.url)                # licence not activated
        self.assertEqual(self.ask(OWE_Q), want)
        self.ai = qa_ai.Fallback(self.lic, lambda: f"http://127.0.0.1:{_free_port()}")   # cloud unreachable
        self.assertEqual(self.ask(OWE_Q), want)
        self.ai = qa_ai.Fallback(self.lic, lambda: "")                    # no cloud address
        self.assertEqual(self.ask(OWE_Q), want)
        self.assertEqual(self.ask("Sales this month"), self.ask("Sales this month", ai=False))   # rules answer it

    def test_not_understood_goes_to_ai(self):
        self.assertFalse(self.ask(ODD_Q, ai=False)["ok"])
        r = self.ask(ODD_Q)
        self.assertEqual(r["intent"], "ai", (r, self.ai.last))
        self.assertEqual(r["headline"], f"Vouchers: {self.wh.q1('SELECT COUNT(*) FROM v_sales WHERE company_id=?', (self.main,))[0]:,}")

    def test_company_limit_holds(self):
        r = self.ask(ODD_Q, cids=[self.main])
        total = self.wh.q1("SELECT COUNT(*) FROM v_sales")[0]
        self.assertNotEqual(r["headline"], f"Vouchers: {total:,}")

    def test_wants_ai(self):
        for q in ("parties owing above 50000", "bills over 90 days", "1 lakh se zyada kisne dena hai"):
            self.assertTrue(qa_ai.wants_ai(q, {"ok": True, "intent": "receivables"}), q)
        for q in ("Sales this month", "top 10 customers", "cash in bank", ""):
            self.assertFalse(qa_ai.wants_ai(q, {"ok": True, "intent": "sales"}), q)


if __name__ == "__main__":
    unittest.main(verbosity=1)
