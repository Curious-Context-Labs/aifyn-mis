# -*- coding: utf-8 -*-
"""Copies the data of an older MIS install (29 Nov build: <folder>\\app\\data) into the new data folder
(WORKPLAN P2-8). Run by the installer after files are copied:

    python migrate_old.py "<new data folder>" [<extra folder to search> ...] [--only]
(--only: search just the folders given, not the usual places.)

Looks in the usual places (Desktop, Documents, Downloads, the user folder, top-level folders of each drive) up to
three levels deep for app\\data\\mis_warehouse.db and takes the most recently changed one. Copies only when the new
data folder has no warehouse yet. Never deletes or changes the old folder. Prints only counts and folder depth,
never file contents."""
import os
import shutil
import string
import sys

MARK = os.path.join("app", "data", "mis_warehouse.db")
SKIP = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "appdata",
        "node_modules", ".git", "system volume information"}


def candidates(roots, depth=3):
    """Folders whose app\\data\\mis_warehouse.db exists, searched up to `depth` levels under each root."""
    out, seen = [], set()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        stack = [(root, 0)]
        while stack:
            d, n = stack.pop()
            rd = os.path.normcase(os.path.realpath(d))
            if rd in seen:
                continue
            seen.add(rd)
            if os.path.isfile(os.path.join(d, MARK)):
                out.append(os.path.join(d, "app", "data"))
            if n >= depth:
                continue
            try:
                subs = [e for e in os.scandir(d) if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for e in subs:
                if e.name.lower() not in SKIP and not e.name.startswith("."):
                    stack.append((e.path, n + 1))
    return out


def default_roots():
    home = os.path.expanduser("~")
    roots = [os.path.join(home, x) for x in ("Desktop", "Documents", "Downloads", "OneDrive")] + [home]
    if os.name == "nt":
        roots += [f"{c}:\\" for c in string.ascii_uppercase if os.path.isdir(f"{c}:\\")]
    return roots


def migrate(new_data, roots):
    """Returns the old data folder copied from, or None."""
    if os.path.exists(os.path.join(new_data, "mis_warehouse.db")):
        return None                                   # already has books: never overwrite
    found = [c for c in candidates(roots) if os.path.normcase(os.path.realpath(c)) != os.path.normcase(os.path.realpath(new_data))]
    if not found:
        return None
    old = max(found, key=lambda c: os.path.getmtime(os.path.join(c, "mis_warehouse.db")))
    os.makedirs(new_data, exist_ok=True)
    for name in os.listdir(old):
        src, dst = os.path.join(old, name), os.path.join(new_data, name)
        if os.path.exists(dst):
            continue
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
    return old


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: migrate_old.py <new data folder> [folders to search ...]")
    extra = [a for a in sys.argv[2:] if a != "--only"]
    src = migrate(sys.argv[1], extra + ([] if "--only" in sys.argv else default_roots()))
    print("old data copied" if src else "no older install found (or the new data folder already has books)")
