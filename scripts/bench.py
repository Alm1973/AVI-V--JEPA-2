#!/usr/bin/env python3
"""Measurements a candidate of V's code is compared on (Phase 7, 2026-11-29). Run from
the root of a tree (the current code or a candidate), inside scripts/sandboxed.sh:

    .venv/bin/python scripts/bench.py        # prints one JSON line

reply_tokens: a first step while he's talking (the size guard's measure, under 2250).
own_tokens: the first step of a thought in its own time.
memory_ms: 200 typical memory reads and writes on a fresh file.
Each is the median of a few runs, so one slow moment doesn't decide anything.
"""
import json
import os
import statistics
import sys
import tempfile
import time
import unittest

ROOT = os.getcwd()
sys.path.insert(0, ROOT)


def prompt_tokens():
    from tests import test_mind
    out = {}
    for name, spoken in (("reply_tokens", "what are you up to?"), ("own_tokens", None)):
        case = test_mind.SmallerThoughts("test_a_first_step_for_a_reply_is_under_about_two_thousand_tokens")
        case.setUp()
        try:
            msgs, tools = case.thought([test_mind._calls(("wait", {"minutes": 5}))], spoken)
            # Measured here, the size guard's way, not by the candidate's own helper.
            out[name] = (sum(len(m["content"]) for m in msgs[:2]) + len(json.dumps(tools))) // 4
        finally:
            case.tearDown()
            case.doCleanups()
    return out


def memory_ms():
    sys.path.insert(0, os.path.join(ROOT, "avi_home"))
    from memory import Memory
    times = []
    for _ in range(3):
        with tempfile.TemporaryDirectory() as d:
            m = Memory(os.path.join(d, "mind.db"))
            t = time.perf_counter()
            for i in range(50):
                m.believe(f"k{i % 10}", "value " * 5, 0.5, "seen")
                m.put("focus", {"i": i})
                m.get("focus")
                m.events(since=0)
            times.append((time.perf_counter() - t) * 1000.0)
            m.close()
    return round(statistics.median(times), 1)


def main():
    unittest.TestCase.maxDiff = None
    out = {}
    try:
        out.update(prompt_tokens())
    except Exception as exc:                 # a candidate that breaks this is reported
        out["prompt_error"] = repr(exc)[:200]
    try:
        out["memory_ms"] = memory_ms()
    except Exception as exc:
        out["memory_error"] = repr(exc)[:200]
    print(json.dumps(out))


if __name__ == "__main__":
    main()
