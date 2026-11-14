"""Milestone 4 (2026-11-09): hearing stays alive. It used to end for good on any
failure, and the worker could die silently while /health said "ok"."""
import ast
import os
import sys
import threading
import time
import types
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from avi_bot.hearing import ear as ear_mod, listener as listener_mod   # noqa: E402

SRC = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"


def arm_class(*names, **consts):
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    arm = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Arm")
    picked = [n for n in arm.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in picked} == set(names)
    space = {"os": os, "time": time, "threading": threading, "ear_mod": ear_mod,
             "listener_mod": listener_mod,
             "settings_mod": types.SimpleNamespace(hearing_debug=lambda p: False, path=lambda: ""),
             "HEAR_RETRY_S": 0.05, "HEAR_RETRY_MAX_S": 0.2, "HEAR_HEALTHY_S": 60.0,
             "HEAR_STALL_S": 0.4}
    space.update(consts)
    exec(compile(ast.Module(body=picked, type_ignores=[]), str(SRC), "exec"), space)
    cls = type("FakeArm", (), {n: space[n] for n in names})
    cls.hearing_restarts = cls.hearing_errors = cls.hearing_dropped = 0
    cls.hearing_commands = 0
    # No voice model here: hearing runs as it does without one (hearing/voice_id.py).
    cls.voices = lambda self: (None, "not in this test")
    cls.his_face_in_view = cls.guest_in_view = lambda self: False
    return cls


class Stream:
    """sounddevice.InputStream: a thread calling back with frames. Loud bursts make
    utterances; deliver=False is a stream that opened and then went silent."""
    deliver = True

    def __init__(self, callback=None, **kw):
        self.cb, self.alive = callback, False

    def _run(self):
        loud = (np.random.default_rng(0).normal(0, 6000, ear_mod.FRAME)).astype(np.int16)
        quiet = np.zeros(ear_mod.FRAME, np.int16)
        k = 0
        while self.alive:
            if self.deliver:
                f = loud if (k % 30) < 10 else quiet
                self.cb(f.reshape(-1, 1), ear_mod.FRAME, None, None)
            k += 1
            time.sleep(0.002)

    def __enter__(self):
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.alive = False


def fake_sd(stream_cls):
    return types.SimpleNamespace(InputStream=stream_cls,
                                 query_devices=lambda i: {"max_input_channels": 1, "name": "fake mic"})


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = (ear_mod.pick_device, ear_mod.load_asr, sys.modules.get("sounddevice"))
        ear_mod.pick_device = lambda sd, kind: 0
        ear_mod.load_asr = lambda model, hint=None: (lambda samples, rate=16000: "hey V hello there")

    def tearDown(self):
        ear_mod.pick_device, ear_mod.load_asr, sd = self.saved
        if sd is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = sd

    def arm(self, names=("hear_loop", "_hear_once")):
        a = arm_class(*names)()
        a.hearing, a.notes = {}, []
        a.note = a.notes.append
        a.listen_on = lambda: True
        a.he_starts_talking = lambda h: None
        a.voices_at = 0.0
        return a


class WorkerSurvives(Base):
    def test_a_line_that_fails_does_not_end_hearing(self):
        sys.modules["sounddevice"] = fake_sd(Stream)
        a = self.arm()
        calls = []

        def heard(hearing, samples, began=None):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("the bus fell over")
        a._heard = heard
        threading.Thread(target=a._hear_once, args=(time.time() + 2.0,), daemon=True).start()
        end = time.time() + 3.0
        while len(calls) < 3 and time.time() < end:
            time.sleep(0.05)
        self.assertGreaterEqual(len(calls), 3, "words after the failure must still be handled")
        self.assertEqual(a.hearing_errors, 1)
        self.assertTrue(any("handling words failed" in n for n in a.notes))


class StallAndRestart(Base):
    def test_a_silent_stream_is_reported_and_restarted(self):
        class Silent(Stream):
            deliver = False
        sys.modules["sounddevice"] = fake_sd(Silent)
        a = self.arm()
        a._heard = lambda *x, **k: None
        a.hear_loop(time.time() + 1.6)
        self.assertGreaterEqual(a.hearing_restarts, 1)
        self.assertTrue(any("no sound from the mic" in n for n in a.notes), a.notes)

    def test_no_mic_at_start_is_retried_not_final(self):
        ear_mod.pick_device = lambda sd, kind: None
        sys.modules["sounddevice"] = fake_sd(Stream)
        a = self.arm()
        a.hear_loop(time.time() + 0.5)
        self.assertGreaterEqual(a.hearing_restarts, 2)
        self.assertEqual(a.hearing["state"], "off")

    def test_the_pause_grows_while_it_keeps_failing(self):
        a = self.arm(("hear_loop",))
        runs = []

        def once(deadline):
            runs.append(time.time())
            a.hearing = {"state": "broken", "why": "model failed"}
        a._hear_once = once
        a.hear_loop(time.time() + 0.9)
        gaps = [b - x for x, b in zip(runs, runs[1:])]
        self.assertGreater(len(gaps), 2)
        self.assertLess(gaps[0], gaps[2])            # 0.05, 0.1, 0.2: backing off
        self.assertLessEqual(max(gaps), 0.2 + 0.1)   # capped


class StatusTellsTheTruth(Base):
    def test_status_carries_errors_drops_and_restarts(self):
        sys.modules["sounddevice"] = fake_sd(Stream)
        a = self.arm()
        a._heard = lambda *x, **k: None
        threading.Thread(target=a._hear_once, args=(time.time() + 0.6,), daemon=True).start()
        time.sleep(0.3)
        for k in ("errors", "dropped", "restarts"):
            self.assertIn(k, a.hearing)
        self.assertEqual(a.hearing["state"], "ok")


if __name__ == "__main__":
    unittest.main()
