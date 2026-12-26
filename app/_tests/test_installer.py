# -*- coding: utf-8 -*-
"""P2-8: the parts of the Windows installer that can be checked on any OS.
Run:  python _tests/test_installer.py
(The installer itself is built and smoke-tested on windows-latest in CI: job "windows installer".)

- migrate_old.py finds a 29 Nov install's app/data, copies it (never deletes or changes it), never overwrites a
  data folder that already has books, and picks the newest when there are several;
- the launcher takes the data folder the installer wrote to install.json; `launcher.py --installed` (run by the
  installer) makes the new version current and, on an upgrade, keeps the old one as "previous" and the owner's
  update channel and pin;
- the app starts with no console (pythonw.exe, as the start-up task runs it: sys.stdout/stderr are None);
- the Inno Setup script keeps data on uninstall by default, starts at boot through the task script, and installs
  the app into versions/<version>."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, os.path.join(ROOT, "installer"))
import migrate_old as M  # noqa: E402


def old_install(base, name, mtime=None, extra=("access.db", "owner_settings.json")):
    d = os.path.join(base, name, "app", "data")
    os.makedirs(d)
    for f in ("mis_warehouse.db",) + tuple(extra):
        open(os.path.join(d, f), "w").write(name)
    if mtime:
        os.utime(os.path.join(d, "mis_warehouse.db"), (mtime, mtime))
    return d


class Migrate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="misinst_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.new = os.path.join(self.tmp, "ProgramData", "AiFyn", "MIS", "data")

    def test_copies_newest_and_keeps_old(self):
        a = old_install(os.path.join(self.home, "Desktop"), "MIS Tool", time.time() - 86400)
        b = old_install(os.path.join(self.home, "Documents", "Tools"), "MIS 1122", time.time())
        before = sorted(os.listdir(a)), sorted(os.listdir(b))
        self.assertEqual(M.migrate(self.new, [self.home]), b)
        self.assertEqual(open(os.path.join(self.new, "mis_warehouse.db")).read(), "MIS 1122")
        self.assertTrue(os.path.exists(os.path.join(self.new, "access.db")))
        self.assertEqual((sorted(os.listdir(a)), sorted(os.listdir(b))), before)       # old folders untouched

    def test_never_overwrites_existing_books(self):
        old_install(self.home, "MIS")
        os.makedirs(self.new)
        open(os.path.join(self.new, "mis_warehouse.db"), "w").write("current")
        self.assertIsNone(M.migrate(self.new, [self.home]))
        self.assertEqual(open(os.path.join(self.new, "mis_warehouse.db")).read(), "current")

    def test_nothing_found_and_depth_limit(self):
        self.assertIsNone(M.migrate(self.new, [self.home, os.path.join(self.tmp, "missing")]))
        old_install(os.path.join(self.home, "a", "b", "c", "d"), "deep")               # deeper than 3 levels
        self.assertIsNone(M.migrate(self.new, [self.home]))
        self.assertFalse(os.path.exists(self.new))

    def test_command_line(self):
        old_install(self.home, "MIS")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "installer", "migrate_old.py"), self.new, self.home, "--only"],
                           capture_output=True, text=True, env=dict(os.environ, HOME=self.home, USERPROFILE=self.home))
        self.assertEqual(r.returncode, 0)
        self.assertIn("old data copied", r.stdout)
        self.assertNotIn(self.home, r.stdout)                                           # prints no paths


class Launcher(unittest.TestCase):
    def test_data_dir_from_install_json(self):
        tmp = tempfile.mkdtemp(prefix="misinstl_")
        self.addCleanup(shutil.rmtree, tmp, True)
        root, data = os.path.join(tmp, "MIS"), os.path.join(tmp, "data")
        vd = os.path.join(root, "versions", "0.1.0")
        os.makedirs(vd)
        # a stand-in app that records the data folder it was given and exits normally
        open(os.path.join(vd, "mis.py"), "w").write(
            "import os, sys\nopen(os.path.join(os.environ['AIFYN_INSTALL_ROOT'], 'seen.txt'), 'w')"
            ".write(os.environ['AIFYN_DATA_DIR'])\nsys.exit(0)\n")
        json.dump({"data_dir": data}, open(os.path.join(root, "install.json"), "w"))
        json.dump({"current": "0.1.0"}, open(os.path.join(root, "current.json"), "w"))
        shutil.copy(os.path.join(APP, "launcher.py"), root)
        env = dict(os.environ)
        env.pop("AIFYN_DATA_DIR", None)
        env.pop("AIFYN_INSTALL_ROOT", None)
        r = subprocess.run([sys.executable, os.path.join(root, "launcher.py")], env=env, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(open(os.path.join(root, "seen.txt")).read(), data)
        self.assertTrue(os.path.isdir(data))

    def test_installed_fresh_and_upgrade(self):
        tmp = tempfile.mkdtemp(prefix="misinsti_")
        self.addCleanup(shutil.rmtree, tmp, True)
        root, data = os.path.join(tmp, "MIS"), os.path.join(tmp, "data")
        os.makedirs(root)
        shutil.copy(os.path.join(APP, "launcher.py"), root)
        env = dict(os.environ)
        env.pop("AIFYN_INSTALL_ROOT", None)

        def installed(v):
            r = subprocess.run([sys.executable, os.path.join(root, "launcher.py"), "--installed", v, data],
                               env=env, timeout=60)
            self.assertEqual(r.returncode, 0)
            return json.load(open(os.path.join(root, "current.json")))

        self.assertEqual(installed("0.1.0"), {"current": "0.1.0", "pending": None, "channel": "stable"})
        self.assertEqual(json.load(open(os.path.join(root, "install.json"))), {"data_dir": data})
        s = json.load(open(os.path.join(root, "current.json")))
        s.update(channel="pilot", pinned="0.1.0", pending="0.1.5")            # the owner's choices, an update waiting
        json.dump(s, open(os.path.join(root, "current.json"), "w"))
        self.assertEqual(installed("0.2.0"), {"current": "0.2.0", "previous": "0.1.0", "pending": None,
                                               "channel": "pilot", "pinned": "0.1.0"})
        self.assertEqual(installed("0.2.0")["previous"], "0.1.0")             # reinstalling the same version


class NoConsole(unittest.TestCase):
    def test_self_test_passes_without_stdout(self):
        # pythonw.exe gives the app sys.stdout = sys.stderr = None; uvicorn's log set-up used to fail on that, so the
        # installed MIS never answered /v2 and every update's self-test failed
        tmp = tempfile.mkdtemp(prefix="misnocon_")
        self.addCleanup(shutil.rmtree, tmp, True)
        code = ("import sys, runpy; sys.stdout = sys.stderr = None; sys.argv = ['mis.py', '--self-test']; "
                "runpy.run_path('mis.py', run_name='__main__')")
        env = dict(os.environ, AIFYN_DATA_DIR=tmp)
        r = subprocess.run([sys.executable, "-c", code], cwd=APP, env=env, timeout=120, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])


class InstalledData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="misdata_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_settings_survive_an_update(self):
        """A setting saved on an installed MIS goes to the data folder and beats the new version's config.json."""
        data = os.path.join(self.tmp, "data")
        os.makedirs(data)
        json.dump({"tally_default_port": 9123}, open(os.path.join(data, "config.json"), "w"))
        code = "import web_core as w; print(w.CFG['tally_default_port'], w.CFG['server_port'], w.USER_CONFIG)"
        r = subprocess.run([sys.executable, "-c", code], cwd=APP, env=dict(os.environ, AIFYN_DATA_DIR=data),
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.stdout.split(None, 2), ["9123", "8766", os.path.join(data, "config.json") + "\n"], r.stderr)

    def test_log_file(self):
        sys.path.insert(0, APP)
        import logfile
        f = logfile.LogFile(os.path.join(self.tmp, "logs"))
        self.addCleanup(lambda: f._f.close())
        print("[mis] ready on 8766, amount 12,34,567.50 phone 9876543210", file=f)
        text = open(f.path, encoding="utf-8").read()
        self.assertIn("ready on 8766", text)
        self.assertNotIn("567", text)
        self.assertNotIn("98765", text)
        old, logfile.MAX_BYTES = logfile.MAX_BYTES, 10
        try:
            print("next", file=f)
        finally:
            logfile.MAX_BYTES = old
        self.assertEqual(sorted(os.listdir(os.path.dirname(f.path))), ["mis.log", "mis.old.log"])


class Script(unittest.TestCase):
    def test_iss_essentials(self):
        s = open(os.path.join(ROOT, "installer", "aifyn-mis.iss"), encoding="utf-8").read()
        self.assertIn(r'DestDir: "{app}\versions\{#AppVersion}"', s)
        self.assertIn(r"{commonappdata}\AiFyn\MIS\data", s)
        self.assertIn("MB_DEFBUTTON2, IDNO", s)                 # remove-data question defaults to No / silent = keep
        self.assertIn("register-task.ps1", s)
        self.assertIn("migrate_old.py", s)
        self.assertIn("launcher.py\"\" --installed {#AppVersion}", s)
        self.assertLess(s.index("--installed"), s.index("register-task.ps1\"\" -AppDir"))   # before the MIS starts
        self.assertIn('Name: "{commondesktop}\\MIS Tool by AiFyn"', s)
        t = open(os.path.join(ROOT, "installer", "register-task.ps1"), encoding="utf-8").read()
        self.assertIn("-AtStartup", t)
        self.assertIn("-Hidden", t)
        self.assertIn("RestartCount", t)
        self.assertNotIn("/IM pythonw.exe", s + t)              # never kills other programs' Python


if __name__ == "__main__":
    unittest.main()
