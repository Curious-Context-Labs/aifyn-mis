import os, shutil, sqlite3, zipfile, datetime
SRC = r"C:\Users\owner\Desktop\CLIENT\TOOLS FOR CLIENT GROUP\NEW CASH FLOW TOOL v3"
HERE = os.path.dirname(os.path.abspath(__file__))
stamp = datetime.datetime.now().strftime("%Y-%m-%d")
OUT = os.path.join(os.path.expanduser("~"), "Desktop", f"Client MIS v3 with new dashboard - developer handover {stamp}.zip")
SKIP_DIRS = {"_backup", "__pycache__", "_handover_kit"}
SKIP_FILES = {"mis_warehouse.db", "mis_warehouse.db-shm", "mis_warehouse.db-wal", "access.db", "access.db-shm", "access.db-wal"}
tmp = os.path.join(HERE, "_dbcopy"); os.makedirs(tmp, exist_ok=True)
def snap(name):
    src = os.path.join(SRC, "app", "data", name)
    if not os.path.exists(src): return None
    dst = os.path.join(tmp, name)
    if os.path.exists(dst): os.remove(dst)
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True); b = sqlite3.connect(dst)
    a.backup(b); b.close(); a.close()
    return dst
root = "Client MIS v3"
n = 0
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    for d, dirs, files in os.walk(SRC):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            if f in SKIP_FILES and os.path.basename(d) == "data": continue
            p = os.path.join(d, f)
            z.write(p, os.path.join(root, os.path.relpath(p, SRC))); n += 1
    for name in ("mis_warehouse.db", "access.db"):
        s = snap(name)
        if s: z.write(s, os.path.join(root, "app", "data", name)); n += 1
    for extra in ("test_ask_period.py", "test_item_sales.py"):
        p = os.path.join(HERE, extra)
        if os.path.exists(p) and not os.path.exists(os.path.join(SRC, "app", "_tests", extra)):
            z.write(p, os.path.join(root, "app", "_tests", extra)); n += 1

shutil.rmtree(tmp, ignore_errors=True)
with zipfile.ZipFile(OUT) as z:
    bad = z.testzip()
    c = sqlite3.connect(":memory:")
print("OUT", OUT, "files", n, "size_mb", round(os.path.getsize(OUT)/1e6, 2), "zip_ok", bad is None)


