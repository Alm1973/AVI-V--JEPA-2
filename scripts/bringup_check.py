#!/usr/bin/env python3
"""After a deploy: is what's running the code just pushed? Runs on the MSI."""
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("USERPROFILE", ".")) / "avi"
ear = (ROOT / "avi_bot" / "hearing" / "ear.py").read_text(encoding="utf-8")
print("listening window cap:", "yes" if "FOLLOW_CAP_S = 45.0" in ear else "MISSING")
print("mind has jobs:", "yes" if Path(r"C:\AVI\home\jobs.py").exists() else "MISSING")
for _ in range(30):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/state", timeout=5) as r:
            print("body answers: yes")
            break
    except OSError:
        time.sleep(5)
else:
    print("body answers: NO after 150 s")
    sys.exit(1)
