"""Phase 8 check on the MSI (read-only for V's home): bundle C:\\AVI\\home with a new key,
restore it into an empty folder, and compare. V is off. Nothing in the home is written:
the memory is read through SQLite's backup API. Output: avi-remote\\p8\\."""
import json, os, sys, time, hashlib
R = os.path.join(os.environ["USERPROFILE"], "avi-remote")
P8 = os.path.join(R, "p8")
sys.path.insert(0, P8)                       # avi_bot/portable.py + backup.py copied here
from avi_bot import portable
HOME = r"C:\AVI\home"
def tree_hash(root):
    h = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            if f in ("mind.db-wal", "mind.db-shm"):   # SQLite's own, while the snapshot reads it
                continue
            p = os.path.join(d, f)
            try:
                h[os.path.relpath(p, root)] = os.path.getsize(p)
            except OSError:
                pass
    return h
before = tree_hash(HOME)
key_path = os.path.join(R, "backup.key")
if not os.path.exists(key_path):
    portable.new_key(key_path)
key = portable.load_key(key_path)
dev = portable.device(os.path.join(R, "device.json"))
stamp = time.strftime("%Y%m%d-%H%M%S")
out = os.path.join(P8, f"v-{stamp}.vbundle")
t = time.time()
m = portable.make_bundle(HOME, out, key, dev)
print("bundle:", round(time.time() - t, 1), "s,", m["bytes"] // 1024, "KB,", sum(m["rows"].values()), "rows,",
      len(m["files"]), "files")
print("left out:", [l["path"] for l in m["left_out"]][:12])
print("models listed:", [(x["path"], x["bytes"] // 1048576) for x in m["models"]][:8])
target = os.path.join(P8, f"restored-{stamp}")
t = time.time()
r = portable.restore_bundle(out, key, target)
print("restore:", round(time.time() - t, 1), "s, rows", r["rows"], "files", r["files"], "standby", r["standby"])
sys.path.insert(0, target)
from memory import Memory
mem = Memory(os.path.join(target, "mind.db"))
print("identity name:", (mem.get("identity") or {}).get("name"), "| born set:", mem.get("born") is not None,
      "| lease:", mem.get("lease"))
mem.close()
after = tree_hash(HOME)
print("V's home unchanged:", before == after, len(before), "files")
