#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Management MIS v3 - local server
================================
Start with "OPEN MIS.bat" in the folder above (or:  python mis.py).  Opens http://127.0.0.1:8766/

* Data lives in data/mis_warehouse.db (SQLite) on this PC only.
* A background thread keeps it in sync with Tally (read-only, port 9000).
* The dashboard asks small JSON questions (/api/...) - no data is embedded
  in the page and nothing leaves this computer.
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for _n in ("stdout", "stderr"):       # pythonw.exe (the installed start-up task) has no console, so these are None,
    if getattr(sys, _n) is None:      # which breaks uvicorn's log set-up: write them to nowhere instead (P2-8)
        setattr(sys, _n, open(os.devnull, "w", encoding="utf-8"))
import lan
import telegram_bot as TGB
from web_core import AN, APP_ID, CFG, ENGINE, WH, tally_reachable
from web_dashboard import aging_api, attention, meta, overview
from web_mgmt import mgmt_api, mgmt_forecast, mgmt_ratios
from web_people import CHANNEL, TUNNEL, WA_SET
from web_telegram import HEARTBEAT, OWNER, TG, UPDATER
from web_owner import consent_startup
from web_handler import Handler
try:                                  # FastAPI + uvicorn (WORKPLAN P1-3); the old server stays behind --legacy-server
    from web_app import FastServer
except ImportError:
    FastServer = None


def warm_up_loop():
    """Pre-computes the default screen in the background - at start-up and
    again after every sync - so opening the dashboard is instant."""
    seen = None
    while True:
        try:
            v = AN.version()
            if v != seen and not ENGINE.status.get("running"):
                seen = v
                t0 = time.time()
                for c in [[c["id"] for c in WH.companies()]] + [[c["id"]] for c in WH.companies()]:
                    q = {"c": [",".join(map(str, c))], "lite": ["1"]}
                    overview(q); aging_api(q); attention(q)
                    mgmt_api(q); mgmt_forecast(q); mgmt_ratios(q)
                meta()
                print(f"[mis] dashboard ready ({int((time.time() - t0) * 1000)} ms to pre-compute)", flush=True)
        except Exception as ex:
            print("[mis] warm-up skipped:", ex, flush=True)
        time.sleep(5)


class MisServer(ThreadingHTTPServer):
    # Windows quirk: Python's default SO_REUSEADDR lets a SECOND program bind the
    # same port, and the browser then reaches whichever one Windows picks (this is
    # how an old version kept showing up). Bind the port exclusively instead.
    allow_reuse_address = os.name != "nt"   # Linux/Mac: normal; Windows: exclusive bind below
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def who_is_on(port):
    """'v3' if this MIS (any copy) answers on the port, 'other' if something else, None if free."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=2) as r:
            return "v3" if json.loads(r.read().decode("utf-8")).get("app") == APP_ID else "other"
    except urllib.error.HTTPError:
        return "other"
    except Exception:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return "other"
        except OSError:
            return None


def stop_old_versions():
    """Stop the OLD cash-flow tools (mis.py from any other 'NEW CASH FLOW TOOL...'
    folder, and the old connector_panel.py from any folder - v3 has its own
    Companies page instead) so they cannot answer in place of v3.
    Only Python processes running those two files from a different folder are
    touched; the old folders themselves are left untouched."""
    if os.name != "nt" or not CFG.get("stop_old_versions", True):
        return []
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?(\\.exe)?$|^py(w)?\\.exe$' -and "
          "$_.CommandLine -match '(mis|connector_panel)\\.py' } | ForEach-Object { '{0}|{1}' -f $_.ProcessId,$_.CommandLine }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30).stdout
    except Exception as ex:
        print("[mis] could not check for old versions:", ex, flush=True)
        return []
    here = os.path.normcase(HERE)
    killed = []
    for line in out.splitlines():
        if "|" not in line:
            continue
        pid, cmd = line.split("|", 1)
        if not pid.strip().isdigit() or int(pid) == os.getpid():
            continue
        if here in os.path.normcase(cmd) and "mis.py" in cmd.lower():
            continue   # another copy of THIS MIS - handled by the single-instance check
        if "cash flow tool" not in cmd.lower() and "cashflow" not in cmd.lower():
            continue
        subprocess.run(["taskkill", "/PID", pid.strip(), "/T", "/F"], capture_output=True)
        killed.append(cmd.strip())
    # An old copy started with a relative path ("py mis.py") has no folder in its
    # command line: find it by the port it holds instead (8766 = old MIS, 8765 = old panel).
    base = int(CFG.get("server_port", 8766))
    if who_is_on(base) == "other" or who_is_on(8765) == "other":
        ps2 = ("Get-NetTCPConnection -State Listen -EA 0 | Where-Object { $_.LocalPort -in %d,8765 } | ForEach-Object { "
               "$p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess); "
               "'{0}|{1}|{2}' -f $p.ProcessId,$p.Name,$p.CommandLine }") % base
        try:
            out2 = subprocess.run(["powershell", "-NoProfile", "-Command", ps2], capture_output=True, text=True, timeout=30).stdout
        except Exception:
            out2 = ""
        for line in out2.splitlines():
            parts = line.split("|", 2)
            if len(parts) < 3 or not parts[0].strip().isdigit() or int(parts[0]) == os.getpid():
                continue
            pid, name, cmd = parts
            if not name.lower().startswith(("python", "py")) or not re.search(r"(mis|connector_panel)\.py", cmd, re.I):
                continue   # not one of our tools - leave it alone and use the next free port
            if who_is_on(base) == "v3" and "connector_panel" not in cmd.lower():
                continue
            subprocess.run(["taskkill", "/PID", pid.strip(), "/T", "/F"], capture_output=True)
            killed.append(cmd.strip())
    for k in killed:
        print("[mis] stopped an OLD version that was still running:", k, flush=True)
    if killed:
        time.sleep(1.5)
    return killed


def self_test():
    """P2-7 start-up check of this version (run by the launcher before switching to it): importing web_core opened
    and migrated the warehouse; now the server must answer /v2. Exit code 0 = good."""
    try:
        srv = FastServer(0) if FastServer is not None else MisServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        WH.q1("SELECT COUNT(*) FROM schema_version")
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/v2", timeout=10) as r:
                    return 0 if r.status == 200 and b"<html" in r.read(4000).lower() else 1
            except OSError:
                time.sleep(0.1)
        return 1
    except Exception as ex:
        print("[mis] self-test failed:", type(ex).__name__, flush=True)
        return 1


def update_loop():
    """P2-7: checks for a signed update every 6 hours (only with the owner's tick); when one is unpacked and it is a
    quiet time (night, no sync running) the app exits with code 75 and the launcher switches versions."""
    import launcher
    last_check = 0
    while True:
        try:
            if time.time() - last_check > 6 * 3600:
                last_check = time.time()
                v = UPDATER.check_and_stage()
                if v:
                    print(f"[mis] update {v} downloaded and checked; it is installed at the next quiet time", flush=True)
            if UPDATER.state().get("pending") and UPDATER.quiet(ENGINE.status.get("running")):
                print("[mis] restarting to switch version (launcher)", flush=True)
                os._exit(launcher.EXIT_RESTART)
        except Exception as ex:
            print("[mis] update check skipped:", type(ex).__name__, flush=True)
        time.sleep(600)


def licence_refresh_loop():
    """P2-5: renew the AiFyn licence file once a day while the cloud is reachable (does nothing if not activated)."""
    time.sleep(60)
    while True:
        try:
            OWNER.issued.refresh()
        except Exception as ex:
            print("[mis] licence renewal skipped:", type(ex).__name__, flush=True)
        time.sleep(24 * 3600)


def main():
    if "--self-test" in sys.argv:              # P2-7: the launcher's start-up check of a new version
        sys.exit(self_test())
    base = int(CFG.get("server_port", 8766))
    page = "companies" if "--companies" in sys.argv else ""
    if "--new" in sys.argv:          # "OPEN MIS NEW.bat": open the new design (/v2) instead
        page = "v2"
    stop_old_versions()
    if who_is_on(base) == "v3":
        url = f"http://127.0.0.1:{base}/{page}"
        print("[mis] The MIS is already running - opening it in the browser:", url, flush=True)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return "already"
    legacy = "--legacy-server" in sys.argv or FastServer is None
    if FastServer is None and "--legacy-server" not in sys.argv:
        print("[mis] FastAPI / uvicorn not installed - using the built-in server", flush=True)
    httpd, port = None, base
    for p in range(base, base + 12):
        try:
            httpd = MisServer(("127.0.0.1", p), Handler) if legacy else \
                FastServer(p, "0.0.0.0" if lan.enabled(CFG) else "127.0.0.1")     # P5-2: off by default
            port = p
            break
        except OSError:
            continue
    if httpd is None:
        print("[mis] no free port"); return
    if port != base:
        print(f"[mis] port {base} is used by another program - using {port} instead", flush=True)
    url = f"http://127.0.0.1:{port}/{page}"
    print("[mis] Management MIS v3 ready at", url, flush=True)
    if lan.enabled(CFG):
        print("[mis] office-network access is ON:" + (" not available with the built-in server" if legacy else
              f" other computers open http://<this computer's address>:{port}/login"), flush=True)
    print("[mis] database:", WH.path, WH.stats(), flush=True)
    if CFG.get("auto_sync_minutes") and "--no-sync" not in sys.argv:
        if tally_reachable():
            print("[mis] Tally found - background sync starts now, then every", CFG["auto_sync_minutes"], "min", flush=True)
        else:
            print("[mis] Tally not reachable right now - showing the last synced data; will retry automatically", flush=True)
        ENGINE.start_auto(float(CFG["auto_sync_minutes"]), float(CFG.get("deep_check_every_hours") or 0))
    if "--full-resync" in sys.argv:
        if tally_reachable():
            print("[mis] full re-sync requested - pulling every month again from Tally (read-only)", flush=True)
            ENGINE.run_async("full")
        else:
            print("[mis] full re-sync requested but Tally is not reachable on port", CFG["tally_default_port"], flush=True)
    try:
        consent_startup()                      # P2-2: features already on before consent existed keep working
    except Exception as ex:
        print("[mis] consent check:", ex, flush=True)
    try:
        wcfg = WA_SET.load()
        wp = CHANNEL.start(int(wcfg.get("webhook_port") or 8767))
        if wcfg.get("enabled") and wcfg.get("auto_tunnel") and TUNNEL.exe():
            threading.Thread(target=lambda: TUNNEL.start(wp, wcfg.get("tunnel_token") or ""), daemon=True).start()
            print("[mis] WhatsApp link starting (Cloudflare tunnel)", flush=True)
    except Exception as ex:
        print("[mis] WhatsApp channel not started:", ex, flush=True)
    try:
        if TG.configured():
            TG.start()
            print("[mis] Telegram bot starting (long polling - no open ports)", flush=True)
    except Exception as ex:
        print("[mis] Telegram bot not started:", TGB.scrub(ex), flush=True)
    try:
        n = OWNER.prune()                      # activity log retention (90+ days; rows waiting for the Sheet are kept)
        if n:
            print(f"[mis] activity log: {n} old row(s) removed (older than {OWNER.retention_days()} days)", flush=True)
        OWNER.start()                          # Google Sheet backup (does nothing until set up on /owner-setup)
    except Exception as ex:
        print("[mis] owner tools not started:", ex, flush=True)
    threading.Thread(target=warm_up_loop, daemon=True).start()
    threading.Thread(target=licence_refresh_loop, daemon=True).start()
    HEARTBEAT.start()                          # P2-6: sends nothing unless ticked and the licence is activated
    if UPDATER.enabled():                      # P2-7: installer-managed installs only (AIFYN_INSTALL_ROOT)
        threading.Thread(target=update_loop, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    if main() == "already":
        time.sleep(3)
