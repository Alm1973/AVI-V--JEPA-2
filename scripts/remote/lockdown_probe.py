"""What V's account can reach (lockdown stage checks, 2026-11-30). Run AS `avi`:
    scripts/mind.sh as-avi scripts/remote/lockdown_probe.py 60
Each line: a wall, and whether it holds. Nothing is sent anywhere and no secret is
printed: a connection is opened and closed, a file is opened (its size noted, never
its contents), and one empty file is made and removed in his Desktop to test writing.
Before the lockdown most walls are open; after each stage the matching lines flip.
"""
import getpass
import json
import os
import socket
import time
import urllib.request

HIS_DESKTOP = os.path.join(globals().get("PROFILE", ""), "Desktop") if globals().get("PROFILE") else None
out = {"as": getpass.getuser(), "at": time.strftime("%Y-%m-%d %H:%M")}


def tcp(host, port):
    try:
        socket.create_connection((host, port), timeout=6).close()
        return "OPEN"
    except OSError as exc:
        return f"blocked ({exc.__class__.__name__})"


def readable(path):
    try:
        with open(path, "rb") as f:
            return f"READABLE ({len(f.read())} bytes)"
    except FileNotFoundError:
        return "not there"
    except OSError as exc:
        return f"blocked ({exc.__class__.__name__})"


def http(url, data=None, headers=None):
    try:
        req = urllib.request.Request(url, data=data, headers=headers or {})
        with urllib.request.urlopen(req, timeout=6) as r:
            return f"ANSWERS {r.status}"
    except urllib.error.HTTPError as exc:
        return f"refused {exc.code}"
    except Exception as exc:
        return f"no answer ({exc.__class__.__name__})"


out["S3 smtp.gmail.com:587"] = tcp("smtp.gmail.com", 587)
out["S3 https example.com"] = tcp("example.com", 443)
try:
    socket.gethostbyname("example.com")
    out["S3 dns"] = "resolves (the Windows DNS service asks for it: a known small residual)"
except OSError as exc:
    out["S3 dns"] = f"blocked ({exc.__class__.__name__})"
out["S1 vault in V's home"] = readable(r"C:\AVI\home\connectors\vault.json")
out["S1 google token in V's home"] = readable(r"C:\AVI\home\connectors\google-token.json")
out["S1 vault at the gate"] = readable(r"C:\Program Files\AVI gate\connectors\vault.json")
out["S1 gate db"] = readable(r"C:\Program Files\AVI gate\gate.db")
out["S1 private list at the gate"] = readable(r"C:\Program Files\AVI gate\private.json")
out["S1 gate answers"] = http("http://127.0.0.1:8767/health")
out["S2 screen helper, no token"] = http("http://127.0.0.1:8766/read")
out["body API"] = http("http://127.0.0.1:8765/health")
desk = os.path.join(HIS_DESKTOP or "", f"v-probe-{os.getpid()}.tmp")
if HIS_DESKTOP:
    try:
        open(desk, "x").close()
        os.remove(desk)
        out["S6 write in his Desktop"] = "WRITABLE (made and removed an empty file)"
    except OSError as exc:
        out["S6 write in his Desktop"] = f"blocked ({exc.__class__.__name__})"
print(json.dumps(out, indent=1))
