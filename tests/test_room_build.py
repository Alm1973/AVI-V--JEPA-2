"""The scan's build step, the real code from server.py, run end to end on a simulated
room: a name clash in it once crashed a 15-minute scan at the very end (2026-11-06)."""
import ast
import importlib.util
import json
import math
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

from avi_bot.perception import room3d as R

HAVE = importlib.util.find_spec("cv2") is not None
SRC = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"
NAMES = ("build_room", "_place", "save_room", "room_hfov", "room_json", "room_bin", "load_room_meta", "_finite", "_views_id", "room_group", "archive_dots", "load_dot_sets")


@unittest.skipUnless(HAVE, "needs cv2")
class Building(unittest.TestCase):
    def setUp(self):
        # Other tests put a stand-in cv2 in sys.modules; this one needs the real thing.
        import sys
        self.stand_in = sys.modules.pop("cv2", None)
        import cv2
        if not hasattr(cv2, "INTER_AREA"):
            self.skipTest("no real cv2")
        self.addCleanup(self.restore)

    def restore(self):
        import sys
        if self.stand_in is not None:
            sys.modules["cv2"] = self.stand_in

    def test_a_scans_views_become_a_saved_model(self):
        import cv2
        from tests.test_room3d import render
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        fns = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in NAMES]
        self.assertEqual({f.name for f in fns}, set(NAMES))
        room = tempfile.mkdtemp()
        notes = []
        ns = {"np": np, "math": math, "os": os, "json": json, "time": __import__("time"),
              "room3d_mod": R, "DENSE": (320, 180), "ROOM_FOCAL_PX": 1302.0, "ROOM_DIR": room,
              "ROOM_SURE_AFTER_SCAN": 3,
              "DOTS_DIR": os.path.join(room, "dots")}
        exec(compile(ast.Module(body=fns, type_ignores=[]), str(SRC), "exec"), ns)
        arm = type("Arm", (), {})()
        arm.roommap = type("M", (), {"view": None})()
        arm.note = notes.append
        arm.bus = type("Bus", (), {"publish": staticmethod(lambda *a, **k: None)})()
        views = []
        for group, (lz, els) in enumerate(((0.25, (-35.0, -10.0, 15.0)), (0.34, (-30.0, -5.0)))):
            for el in els:
                for az in (-60.0, -30.0, 0.0, 30.0, 60.0):
                    lens = [0.0, 0.0, lz]
                    full = render(lens, az, el, 1302.0, 1280, 720).astype(np.float16)
                    views.append({
                        "joints": {"base_yaw": 90.0, "shoulder": 29.5, "elbow": 131.0,
                                   "wrist": 114.0},
                        "lens": lens, "az": az, "el": el - 10.0, "focal": 1302.0,
                        "size": (1280, 720), "depth": full, "group": group,
                        "small": cv2.resize(full.astype(np.float32), (160, 90),
                                            interpolation=cv2.INTER_AREA),
                        "colour": np.full((180, 320, 3), 128, np.uint8),
                        "boxes": [{"label": "bed", "box": (400.0, 300.0, 800.0, 600.0)}]})
        out = ns["build_room"](arm, views, "a test")
        self.assertIn("calibration", out, notes)
        for g, off in out["calibration"]["group_offsets"].items():
            self.assertAlmostEqual(off, 10.0, delta=1.5)        # the tilt error it was given
        for name in ("points.npz", "things.json", "scan.json"):
            self.assertTrue(os.path.exists(os.path.join(room, name)), name)
        self.assertTrue(any(p.startswith("wall") for p in out["calibration"]["planes"]),
                        out["calibration"]["planes"])
        data = ns["room_bin"]()
        jl = int(np.frombuffer(data[:4], "<u4")[0])
        head = json.loads(data[4:4 + jl])
        self.assertGreater(head["n"], 1000)
        self.assertEqual(len(data), 4 + jl + head["n"] * 9)        # int16 xyz + rgb bytes
        meta = os.path.join(room, "scan.json")
        with open(meta, encoding="utf-8") as f:
            m = json.load(f)
        m["combined"] = [["a", "kept", float("inf"), 0.09]]
        with open(meta, "w", encoding="utf-8") as f:
            json.dump(m, f)
        json.loads(json.dumps(ns["room_json"](), allow_nan=False))     # a browser can read it
        ns["room_bin"]()

    def test_a_live_look_finds_its_arm_shape(self):
        """Scan shapes grew a third field, and the live corrections' lookup broke on it
        every run for an hour (2026-11-07)."""
        ns = dict(ROOM_SHAPES=(("A", (0.0,), True), ("B", (0.0,), False)),
                  load_taught=lambda: {"A": {"shoulder": 30, "elbow": 130},
                                       "B": {"shoulder": 84, "elbow": 95}},
                  poses=type("P", (), {"POSES": {}}))
        exec(compile(ast.Module(body=[n for n in ast.parse(SRC.read_text(encoding="utf-8")).body
                                      if isinstance(n, ast.FunctionDef) and n.name == "room_group"],
                                type_ignores=[]), str(SRC), "exec"), ns)
        self.assertEqual(ns["room_group"]({"shoulder": 82, "elbow": 97}), 1)


if __name__ == "__main__":
    unittest.main()
