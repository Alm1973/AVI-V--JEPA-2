#!/usr/bin/env python3
"""The room model on real latents: scripts/mind.sh check scripts/room_check.py"""
import json
import os
import sys
import time
from pathlib import Path

root = Path(os.environ["USERPROFILE"]) / "avi"
sys.path.insert(0, str(root))
from avi_bot.perception import room_model as R   # noqa: E402

t0 = time.time()
report, fitted = R.train(str(root / "assistant" / "latents-dev.db"))
print(json.dumps(report, indent=1))
print(R.words(report))
print(f"took {time.time() - t0:.0f} s, kept a model: {fitted is not None}")
