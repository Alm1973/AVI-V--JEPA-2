#!/usr/bin/env python3
"""The long test, read back: scripts/mind.sh check scripts/soak_report.py [hours]

Up the whole time, memory steady, thoughts lasting, things logged. Exit status 0
only if it all held for at least the hours asked for (24 by default).
"""
import json
import os
import sys
from pathlib import Path

GAP_S = 900.0
GROWTH = 1.5          # later memory over earlier, past this looks like a leak


def judge(rows, hours=24.0):
    """Returns (ok, lines)."""
    if len(rows) < 2:
        return False, ["FAIL  no data yet"]
    rows = sorted(rows, key=lambda r: r["ts"])
    span = (rows[-1]["ts"] - rows[0]["ts"]) / 3600.0
    n = len(rows)
    lines = []

    def check(name, ok, detail):
        lines.append(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
        return ok
    good = check("long enough", span >= hours, f"{span:.1f} h of {hours:.0f}")
    gaps = sum(1 for a, b in zip(rows, rows[1:]) if b["ts"] - a["ts"] > GAP_S)
    good &= check("the watchdog kept logging", gaps == 0, f"{gaps} gaps over {GAP_S / 60:.0f} min")
    body = sum(bool(r.get("body")) for r in rows) / n
    good &= check("body up", body >= 0.99, f"{body:.1%} of samples")
    wanted = [r for r in rows if r.get("enabled", True)]
    mind = sum(bool(r.get("mind")) for r in wanted) / len(wanted) if wanted else 1.0
    good &= check("mind up", mind >= 0.95, f"{mind:.1%} of samples")
    for who in ("body", "mind"):
        mb = [r["mb"][who] for r in rows if who in (r.get("mb") or {})]
        if len(mb) >= 8:
            first, last = sum(mb[:len(mb) // 4]) / (len(mb) // 4), sum(mb[-(len(mb) // 4):]) / (len(mb) // 4)
            good &= check(f"{who} memory steady", last <= first * GROWTH, f"{first:.0f} to {last:.0f} MB")
    out = sum(1 for r in rows if r.get("thoughts_left", 99) <= 20)
    good &= check("thoughts lasted", out / n <= 0.1, f"out of thoughts in {out / n:.0%} of samples")
    return good, lines


def main(argv):
    hours = float(argv[0]) if argv else 24.0
    path = Path(os.environ["USERPROFILE"]) / "avi-remote" / "soak.jsonl"
    rows = []
    try:
        with open(path) as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except OSError:
        pass
    ok, lines = judge(rows, hours)
    print("\n".join(lines))
    print("RESULT: " + ("it held" if ok else "not yet"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
