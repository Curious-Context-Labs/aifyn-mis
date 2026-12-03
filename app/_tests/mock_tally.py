# -*- coding: utf-8 -*-
"""
mock_tally.py - a stand-in for Tally's port 9000, for testing the sync engine
without touching a live Tally. It answers the SAME lean TDL requests the sync
engine sends, from either
  * a folder of real responses captured from Tally (vch_YYYYMM.xml, ledgers_lean.xml ...), or
  * a synthetic company of any size (--synthetic N vouchers per month), generated on the fly.
It can also simulate edits (alter / delete / add) to test incremental + deep sync.
"""
import re, sys, os, glob, random, threading, datetime as dt, argparse, html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import warehouse as W


class Book:
    def __init__(self):
        self.v = {}          # master_id -> dict(D,T,N,I,A,P,C,O,E=[(L,M)],J=[(K,Q,U,M,Y)])
        self.max_alter = 0
        self.company = "MOCK CO"
        self.masters = {}    # kind -> xml text
        self.books_from = 20250401
        self.stock = {}      # YYYYMMDD -> closing stock value (+ = asset) for the Stock-in-Hand group
        self.lock = threading.Lock()
        self.requests = []

    def load_folder(self, d):
        for f in sorted(glob.glob(os.path.join(d, "vch_*.xml"))):
            for r in W.iter_records(W.iter_chunks_file(f)):
                mid = int(r["I"])
                r["E"] = [(e.get("L", ""), e.get("M", "0")) for e in r.get("E", [])]
                r["J"] = [tuple(j.get(t, "") for t in "KQUMY") for j in r.get("J", [])]
                self.v[mid] = r
                self.max_alter = max(self.max_alter, int(r["A"]))
        for kind, fn in (("Ledger", "ledgers_lean.xml"), ("Group", "groups_lean.xml"), ("Bills", "bills.xml")):
            p = os.path.join(d, fn)
            if os.path.exists(p):
                self.masters[kind] = open(p, "rb").read()
        cx = open(os.path.join(d, "company.xml"), "rb").read().decode("utf-8", "replace") if os.path.exists(os.path.join(d, "company.xml")) else ""
        m = re.search(r'COMPANY NAME="([^"]+)"', cx)
        if m:
            self.company = m.group(1)
        m = re.search(r"<ALTMSTID[^>]*>\s*(\d+)", cx)
        self.alt_mst = int(m.group(1)) if m else 1

    def company_elem(self):
        last = max((int(v["D"]) for v in self.v.values()), default=self.books_from)
        return (f'<COMPANY NAME="{escape(self.company)}">'
                f'<LASTVOUCHERDATE TYPE="Date">{last}</LASTVOUCHERDATE><BOOKSFROM TYPE="Date">{self.books_from}</BOOKSFROM>'
                f'<ALTVCHID TYPE="Number"> {self.max_alter}</ALTVCHID><ALTMSTID TYPE="Number"> {getattr(self, "alt_mst", 1)}</ALTMSTID>'
                f'</COMPANY>')

    def company_xml(self):
        return f'<ENVELOPE><BODY><DATA><COLLECTION>{self.company_elem()}</COLLECTION></DATA></BODY></ENVELOPE>'.encode()

    def stock_xml(self, d8):
        """Stock-in-Hand group closing balance as at d8, in Tally's sign (debit = negative)."""
        if d8 not in self.stock:
            return b"<MISDATA></MISDATA>"
        d = dt.date(d8 // 10000, d8 // 100 % 100, d8 % 100)
        return (f"<MISDATA><R><N>Stock-in-Hand</N><C>{-self.stock[d8]:.2f}</C>"
                f"<PT>{d.day}-{d:%b}-{d:%y}</PT></R></MISDATA>").encode()

    # simulated user edits in Tally
    def alter(self, mid, factor=2):
        with self.lock:
            v = self.v[mid]; self.max_alter += 1; v["A"] = str(self.max_alter)
            v["E"] = [(l, f"{float(m) * factor:.2f}") for l, m in v["E"]]

    def delete(self, mid):
        with self.lock:
            self.v.pop(mid); self.max_alter += 1

    def add(self, date, ledger_dr, ledger_cr, amt, vtype="Receipt"):
        with self.lock:
            self.max_alter += 1
            mid = max(self.v) + 1
            self.v[mid] = {"D": str(date), "T": vtype, "N": "M1", "I": str(mid), "A": str(self.max_alter),
                           "P": ledger_cr, "C": "No", "O": "No",
                           "E": [(ledger_dr, f"-{amt:.2f}"), (ledger_cr, f"{amt:.2f}")]}
            return mid

    def vouchers_xml(self, lo, hi, alter_gt, ids_only, ledgers=True, items=False, number=True):
        """ledgers/items/number mirror the request: ledger lines <E> only when it explodes
        MisEntPart, inventory lines <J> only when it explodes MisInvPart, <N> only when asked."""
        yield b"<MISDATA>\r\n"
        buf = []
        for v in self.v.values():
            d = int(v["D"])
            if d < lo or d > hi or int(v["A"]) <= alter_gt:
                continue
            if ids_only:
                buf.append(f" <V>\r\n  <D>{d}</D>\r\n  <I>{v['I']}</I>\r\n  <A>{v['A']}</A>\r\n </V>\r\n")
            else:
                e = "".join(f"  <E>\r\n   <L>{escape(l)}</L>\r\n   <M>{m}</M>\r\n  </E>\r\n" for l, m in v["E"]) if ledgers else ""
                if items:
                    e += "".join(f"  <J>\r\n   <K>{escape(k)}</K>\r\n   <Q>{escape(q)}</Q>\r\n   <U>{escape(u)}</U>\r\n"
                                 f"   <M>{m}</M>\r\n   <Y>{y}</Y>\r\n  </J>\r\n" for k, q, u, m, y in v.get("J", []))
                n = f"  <N>{escape(v['N'])}</N>\r\n" if number else ""
                buf.append(f" <V>\r\n  <D>{d}</D>\r\n  <T>{escape(v['T'])}</T>\r\n{n}  <I>{v['I']}</I>\r\n"
                           f"  <A>{v['A']}</A>\r\n  <P>{escape(v['P'])}</P>\r\n  <C>{v['C']}</C>\r\n  <O>{v['O']}</O>\r\n{e} </V>\r\n")
            if len(buf) > 2000:
                yield "".join(buf).encode("utf-8"); buf = []
        if buf:
            yield "".join(buf).encode("utf-8")
        yield b"</MISDATA>\r\n"


class MultiBook:
    """Several companies open in one mock Tally. The company list shows them all; every other
    request is answered by the Book named in the request's SVCURRENTCOMPANY."""
    def __init__(self, books):
        self.books = {b.company: b for b in books}
        self.requests = []

    def company_xml(self):
        return ("<ENVELOPE><BODY><DATA><COLLECTION>" + "".join(b.company_elem() for b in self.books.values())
                + "</COLLECTION></DATA></BODY></ENVELOPE>").encode()

    def pick(self, body):
        m = re.search(r"<SVCURRENTCOMPANY>(.*?)</SVCURRENTCOMPANY>", body)
        return self.books.get(html.unescape(m.group(1))) if m else None


def make_handler(book):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        def log_message(self, *a): pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace")
            book.requests.append(body[:200])
            # safety: the mock refuses anything that is not an Export, like we expect Tally to never receive
            if "<TALLYREQUEST>Export</TALLYREQUEST>" not in body:
                self.send_response(400); self.end_headers(); return
            if "<ID>MisCo</ID>" in body:
                self.send_response(200); self.send_header("Content-Type", "text/xml"); self.end_headers()
                self.wfile.write(book.company_xml()); return
            b = book.pick(body) if isinstance(book, MultiBook) else book
            if b is None:
                self.send_response(400); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Type", "text/xml"); self.end_headers()
            if "<ID>MisStkRpt</ID>" in body:
                self.wfile.write(b.stock_xml(int(re.search(r"<SVTODATE>(\d{8})</SVTODATE>", body).group(1)))); return
            if "<ID>MisMRpt</ID>" in body:
                kind = re.search(r"<COLLECTION NAME=\"MisMColl\"><TYPE>(\w+)</TYPE>", body).group(1)
                self.wfile.write(b.masters.get(kind, b"<MISDATA></MISDATA>")); return
            lo = re.search(r"&gt;= (\d{8})", body); hi = re.search(r"&lt;= (\d{8})", body)
            ag = re.search(r"\$AlterID &gt; (\d+)", body)
            lo = int(lo.group(1)) if lo else 0; hi = int(hi.group(1)) if hi else 99999999
            ids_only = "MvT" not in body
            for chunk in b.vouchers_xml(lo, hi, int(ag.group(1)) if ag else -1, ids_only,
                                           ledgers="MisEntPart" in body, items="MisInvPart" in body,
                                           number="MvN" in body):
                self.wfile.write(chunk)
    return H


def serve(book, port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(book))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder"); ap.add_argument("--port", type=int, default=9900)
    a = ap.parse_args()
    b = Book(); b.load_folder(a.folder)
    print(f"mock Tally on {a.port}: {len(b.v)} vouchers, company {b.company}")
    serve(b, a.port)
    threading.Event().wait()
