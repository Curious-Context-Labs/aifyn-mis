# -*- coding: utf-8 -*-
"""P1-1: app/ is importable as a package and pyproject.toml names it aifyn-mis.
Run:  python _tests/test_package.py

The import check runs in a throw-away copy of app/ (without data/ and _tests/), because importing mis opens
data/mis_warehouse.db and the other local files next to it."""
import os, shutil, subprocess, sys, tempfile, unittest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(APP)


class TestPackage(unittest.TestCase):
    def test_pyproject(self):
        try:
            import tomllib
        except ImportError:                       # Python 3.10
            self.skipTest("tomllib needs Python 3.11+")
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            meta = tomllib.load(f)
        self.assertEqual(meta["project"]["name"], "aifyn-mis")
        self.assertEqual([d.split("==")[0] for d in meta["project"]["dependencies"]], ["fastapi", "uvicorn", "pydantic", "cryptography"])
        self.assertEqual(meta["tool"]["setuptools"]["packages"][0], "app")      # + its sub-packages (P1-6)

    def test_import_as_package(self):
        tmp = tempfile.mkdtemp()
        try:
            shutil.copytree(APP, os.path.join(tmp, "app"),
                            ignore=shutil.ignore_patterns("data", "_tests", "__pycache__", "models"))
            os.makedirs(os.path.join(tmp, "app", "data"))
            code = ("import threading, app, app.qa3, app.warehouse, app.mis\n"
                    "assert callable(app.mis.main) and app.qa3.HELP\n"
                    "assert threading.active_count() == 1, 'importing must not start threads'\n"
                    "print('ok')")
            env = dict(os.environ, PYTHONPATH="", PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, "-c", code], cwd=tmp, env=env, capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            self.assertIn("ok", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
