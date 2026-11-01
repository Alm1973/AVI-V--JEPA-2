#!/usr/bin/env python3
"""The off switch, timed: start a dance, press stop, see that motion ended.

Moves the arm, so it needs --yes-move. Usage: scripts/stop_check.py --yes-move
"""
import json
import sys
import threading
import time
import urllib.request

from msi_host import host as _host

HOST = _host()


def post(path, body=None, timeout=90):
    req = urllib.request.Request(HOST + path, data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def status():
    return json.load(urllib.request.urlopen(HOST + "/avi", timeout=10))


def main(argv):
    if "--yes-move" not in argv:
        print("This moves the arm. Add --yes-move.")
        return 2
    threading.Thread(target=lambda: post("/ask", {"text": "do a long dance"}), daemon=True).start()
    until = time.time() + 30
    while time.time() < until and not status()["moving"]:
        time.sleep(0.3)
    if not status()["moving"]:
        print("FAIL  the dance never started")
        return 1
    time.sleep(1.0)
    t0 = time.time()
    got = post("/halt")
    took = time.time() - t0
    time.sleep(1.0)
    still = status()["moving"]
    print(f"{'FAIL' if still else 'PASS'}  stop: the body took {got.get('ms')} ms, "
          f"{took:.2f} s round trip, still moving: {still}")
    return 1 if still else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
