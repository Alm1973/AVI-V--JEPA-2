#!/usr/bin/env python3
"""Does AVI come back? The off switch, the mind switch, and a broken self-edit.

No motion and no speech, but it does stop the mind for a few minutes.
Usage: scripts/recovery_check.py
"""
import base64
import json
import subprocess
import sys
import time
import urllib.request

from msi_host import host as _host

HOST = _host()
BROKEN = "this line is broken on purpose by recovery_check"


def post(path, body=None):
    req = urllib.request.Request(HOST + path, data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def status():
    return json.load(urllib.request.urlopen(HOST + "/avi", timeout=15))


def on_msi(code):
    enc = base64.b64encode(("$ProgressPreference='SilentlyContinue'; " + code).encode("utf-16-le")).decode()
    return subprocess.run(["ssh", "msi", f"powershell -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand {enc}"],
                          capture_output=True, text=True, timeout=60).stdout


def wait_for(want, seconds, old_pid=None):
    t0 = time.time()
    while time.time() - t0 < seconds:
        mind = status()["mind"]
        if mind["alive"] == want and (old_pid is None or mind["pid"] != old_pid):
            return time.time() - t0
        time.sleep(5)
    return None


def main():
    fails = 0

    def check(name, took):
        nonlocal fails
        ok = took is not None
        fails += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f": {took:.0f} s" if ok else ": timed out"), flush=True)
    first = status()["mind"]
    print(f"mind alive: {first['alive']}, pid {first['pid']}", flush=True)
    got = post("/halt")
    print(f"halt took {got.get('ms')} ms, mind stopped: {got.get('mind')}", flush=True)
    check("after stop, the watchdog brings it back", wait_for(True, 180, old_pid=first["pid"]))
    post("/mind", {"on": False})
    check("the switch turns it off", wait_for(False, 60))
    time.sleep(100)
    mind = status()["mind"]
    check("and it stays off", None if mind["alive"] else 100.0)
    post("/mind", {"on": True})
    check("the switch brings it back", wait_for(True, 180))
    before = status()["mind"]["pid"]
    on_msi(f'Add-Content C:\\AVI\\home\\mind.py "{BROKEN}"; '
           'Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*C:\\AVI\\home\\mind.py*" -and $_.Name -eq "python.exe" } | '
           'ForEach-Object { Stop-Process -Id $_.ProcessId -Force }')
    check("a broken self-edit is rolled back and it runs again", wait_for(True, 420, old_pid=before))
    left = on_msi(f'(Select-String -Path C:\\AVI\\home\\mind.py -Pattern "{BROKEN}" | Measure-Object).Count').strip()
    check("the broken line is gone", 0.0 if left == "0" else None)
    print(on_msi('Get-Content "$env:USERPROFILE\\avi-remote\\AVI_watchdog.log" -Tail 8'))
    print(f"RESULT: {'it all came back' if not fails else str(fails) + ' failed'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
