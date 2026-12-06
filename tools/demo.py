#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/demo.py - run the MIS Tool by AiFyn on SYNTHETIC books, for demos (no Tally, no client data needed)
=====================================================================================================
Builds the made-up companies from tools/make_fixture_db.py (Acme Trading, Alpha Plywood, Beta Infra; placeholder
names, figures generated with a fixed seed), puts them in a throw-away copy of the app under demo/ (git-ignored), and
starts it with "today" fixed at 20 Nov 2026 so every screen has data. Tally is never contacted.

    python tools/demo.py              # build if needed, start, open the browser at /v2
    python tools/demo.py --rebuild    # rebuild the demo copy from scratch first
    python tools/demo.py --no-browser # start without opening a browser
    python tools/demo.py --dir D      # keep the demo copy in folder D instead of demo/
    python tools/demo.py --build-only # build the demo copy and stop
Stop it with Ctrl+C. The demo listens on http://127.0.0.1:8790 (the real MIS uses 8766, so both can run).
"""
import json, os, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
DEMO = os.path.join(ROOT, "demo", "app")
if "--dir" in sys.argv:                   # python tools/demo.py --dir <folder>: put the demo copy there instead
    DEMO = os.path.join(os.path.abspath(sys.argv[sys.argv.index("--dir") + 1]), "app")
PORT = int(os.environ.get("AIFYN_DEMO_PORT", "8790"))


def build():
    if os.path.isdir(os.path.dirname(DEMO)):
        shutil.rmtree(os.path.dirname(DEMO))
    shutil.copytree(APP, DEMO, ignore=shutil.ignore_patterns("data", "_tests", "__pycache__", "models", "_backup*",
                                                             "tally_exports", "_misc", "*.log"))
    data = os.path.join(DEMO, "data")
    os.makedirs(data)
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import make_fixture_db as F
    print("[demo] building the synthetic books...", flush=True)
    F.build(os.path.join(data, "mis_warehouse.db"), quiet=True)
    cfg_path = os.path.join(DEMO, "config.json")
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    cfg.update({"today_override": F.TODAY.isoformat(), "server_port": PORT, "auto_sync_minutes": 0,
                "deep_check_every_hours": 0, "ollama": "off", "voice": "off",
                "tally_default_port": 9})             # nothing listens on port 9: Tally is never reached
    json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), indent=1)
    json.dump({"owner_names": ["Owner Person"]}, open(os.path.join(data, "owner_settings.json"), "w", encoding="utf-8"))


def main():
    if "--rebuild" in sys.argv or not os.path.exists(os.path.join(DEMO, "data", "mis_warehouse.db")):
        build()
    if "--build-only" in sys.argv:
        print("[demo] built", DEMO)
        return 0
    args = [sys.executable, "mis.py", "--no-sync", "--new"]
    if "--no-browser" in sys.argv:
        args.append("--no-browser")
    print(f"[demo] synthetic books - open http://127.0.0.1:{PORT}/v2  (Ctrl+C to stop)", flush=True)
    try:
        return subprocess.call(args, cwd=DEMO)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
