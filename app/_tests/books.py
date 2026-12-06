# -*- coding: utf-8 -*-
"""Which books the tests run on, and a throw-away dashboard on them (test helper).

Books, in this order:
  1. MIS_TEST_DB (a path), if set;
  2. app/data/mis_warehouse.db, if present (the real books on the owner's PC);
  3. the synthetic books app/data/fixture_books.db, built by tools/make_fixture_db.py when missing.

Tests that hard-code companies of the real books ask for them by role instead:
    books.cid("main", real=5)    -> 5 on the real books, the fixture company that plays that role otherwise
    books.pick(real, fixture)    -> a value that is a fact of the real books vs the synthetic ones
Real-book behaviour is unchanged: on real books every call returns exactly the old value.

books.url() returns the dashboard to test against: MIS_URL if set, else 127.0.0.1:8766 if a dashboard is running
there (as before), else a throw-away copy of the app on a free port with a copy of the test books (stopped at exit)."""
import atexit, datetime as dt, json, os, shutil, socket, sqlite3, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
REAL = os.path.join(APP, "data", "mis_warehouse.db")
FIXTURE = os.path.join(APP, "data", "fixture_books.db")
FIXTURE_TODAY = "2026-11-20"                    # = TODAY in tools/make_fixture_db.py
# role -> company name in the synthetic books
FIXTURE_ROLES = {
    "main": "Acme Trading Private Limited",     # full books from 1 Apr 2024: CC/OD, two banks, FD, loans, stock
    "new_fy": "Alpha Plywood",                  # books start this FY (1 Apr 2026)
    "stale": "Beta Infra",                      # last entry 14 Aug 2026
}
FIXTURE_NAMES = set(FIXTURE_ROLES.values())


def _build_fixture():
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_fixture_db.py"), FIXTURE],
                   check=True, stdout=subprocess.DEVNULL)


def db():
    """Path of the books the tests use (builds the synthetic books if nothing else is there)."""
    p = os.environ.get("MIS_TEST_DB")
    if p:
        return p
    if os.path.exists(REAL):
        return REAL
    if not os.path.exists(FIXTURE):
        _build_fixture()
    return FIXTURE


def _names(path):
    with sqlite3.connect(path) as c:
        return {n: i for i, n in c.execute("SELECT id, name FROM companies")}


DB = db()
NAMES = _names(DB) if os.path.exists(DB) else {}
IS_FIXTURE = set(NAMES) == FIXTURE_NAMES


def cid(role, real=None):
    """Company id for a role: the real-books id on real books, the synthetic company that plays the role otherwise."""
    return NAMES[FIXTURE_ROLES[role]] if IS_FIXTURE else real


def pick(real, fixture):
    return fixture if IS_FIXTURE else real


def today():
    """'Today' for tests that would use the wall clock: fixed for the synthetic books."""
    return dt.date.fromisoformat(FIXTURE_TODAY) if IS_FIXTURE else dt.date.today()


def config_extra():
    """Config keys a copy of the app needs to run on these books."""
    return {"today_override": FIXTURE_TODAY} if IS_FIXTURE else {}


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _up(u):
    try:
        urllib.request.urlopen(u + "/api/meta", timeout=3).read(); return True
    except Exception:
        return False


_SERVER = {}


def url():
    """Dashboard to test against (see module doc). Starts the throw-away copy at most once per process."""
    if os.environ.get("MIS_URL"):
        return os.environ["MIS_URL"]
    if "url" in _SERVER:
        return _SERVER["url"]
    if _up("http://127.0.0.1:8766"):
        _SERVER["url"] = "http://127.0.0.1:8766"
        return _SERVER["url"]
    work = tempfile.mkdtemp(prefix="mistest_")
    copy = os.path.join(work, "app")
    shutil.copytree(APP, copy, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports", "__pycache__", "_tests", "*.log"))
    os.makedirs(os.path.join(copy, "data"))
    dbc = os.path.join(copy, "data", "mis_warehouse.db")
    shutil.copy2(DB, dbc)
    port = free_port()
    cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
    cfg.update(server_port=port, db_path=dbc, auto_sync_minutes=0, **config_extra())
    json.dump(cfg, open(os.path.join(copy, "config.json"), "w", encoding="utf-8"), indent=1)
    env = dict(os.environ)
    env.pop("MIS_TELEGRAM_TOKEN", None)
    log = open(os.path.join(work, "mis.log"), "w")
    proc = subprocess.Popen([sys.executable, "mis.py", "--no-sync", "--no-browser"], cwd=copy, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    u = f"http://127.0.0.1:{port}"

    def stop():
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()
        log.close()
        shutil.rmtree(work, ignore_errors=True)
    atexit.register(stop)
    for _ in range(240):
        if _up(u):
            break
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    _SERVER["url"] = u
    return u
