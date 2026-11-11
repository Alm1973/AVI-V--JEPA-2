"""Phase 4 (2026-11-11): one look by the detector, packed for the mind. Synthetic
detections only; then the same pack is fed to the mind's record, end to end."""
import unittest
from pathlib import Path

from avi_bot.perception import scene
from tests.test_mind import BASE, Base, np, observed_mod

ROOT = Path(__file__).resolve().parents[1]
OK = {"state": "ok", "ok": True}


def det(label, cx, cy, conf):
    return {"label": label, "cx": cx, "cy": cy, "conf": conf, "box": [0, 0, 1, 1]}


class Pack(unittest.TestCase):
    def test_labels_places_and_the_time_of_the_picture(self):
        out = scene.pack([det("mug", 128, 360, 0.71), det("laptop", 640, 600, 0.9)],
                         1280, 720, at=BASE + 0.123, view="seat", brightness=120.0)
        self.assertEqual(out["at"], round(BASE + 0.123, 2))
        self.assertEqual(out["view"], "seat")
        self.assertEqual(out["seen"], [
            {"label": "laptop", "where": "bottom centre", "x": 0.5, "y": 0.833, "conf": 0.9},
            {"label": "mug", "where": "left", "x": 0.1, "y": 0.5, "conf": 0.71}])
        self.assertFalse(out["dark"])
        self.assertEqual(sorted(out), ["at", "dark", "frames", "light", "seen", "view"])

    def test_a_person_is_not_packed(self):
        out = scene.pack([det("person", 600, 300, 0.95), det("mug", 128, 360, 0.7)],
                         1280, 720, BASE, "seat", 120.0)
        self.assertEqual([d["label"] for d in out["seen"]], ["mug"])

    def test_a_dark_picture_says_so(self):
        self.assertTrue(scene.pack([], 1280, 720, BASE, "seat", 12.0)["dark"])

    def test_only_the_surest_dozen(self):
        many = [det(f"thing{i}", 10 * i, 10, 0.3 + 0.01 * i) for i in range(30)]
        out = scene.pack(many, 1280, 720, BASE, "seat", 120.0)
        self.assertEqual(len(out["seen"]), scene.MOST)
        self.assertEqual(out["seen"][0]["label"], "thing29")


class WhenToLook(unittest.TestCase):
    def test_only_from_a_live_camera_holding_still(self):
        self.assertEqual(scene.may_glance(OK, "seat"), (True, None))
        self.assertFalse(scene.may_glance({"state": "stalled", "ok": False}, "seat")[0])
        self.assertFalse(scene.may_glance(OK, None)[0])
        self.assertFalse(scene.may_glance(OK, "seat", scanning=True)[0])
        self.assertFalse(scene.may_glance(None, "seat")[0])

    def test_the_period_can_be_set_or_turned_off_and_is_never_tiny(self):
        self.assertEqual(scene.period({}), scene.GLANCE_S)
        self.assertEqual(scene.period({"V_GLANCE_S": "0"}), 0.0)
        self.assertEqual(scene.period({"V_GLANCE_S": "5"}), 20.0)
        self.assertEqual(scene.period({"V_GLANCE_S": "300"}), 300.0)
        self.assertEqual(scene.period({"V_GLANCE_S": "soon"}), scene.GLANCE_S)

    def test_the_shortest_period_is_still_a_separate_look_for_the_mind(self):
        self.assertGreaterEqual(scene.period({"V_GLANCE_S": "1"}), observed_mod.APART_S)


@unittest.skipIf(np is None, "needs numpy")
class EndToEnd(Base):
    """The body's pack, as the mind's record takes it."""

    def test_a_mug_put_down_is_a_maybe_then_believed_then_gone_takes_two_looks(self):
        o = observed_mod.Observed(self.memory, clock=lambda: self.now[0])
        laptop, mug = det("laptop", 640, 600, 0.9), det("mug", 128, 360, 0.71)

        def look(*dets, light=120.0):
            self.now[0] += scene.GLANCE_S
            return o.scene(scene.pack(list(dets), 1280, 720, self.now[0], "seat", light))
        look(laptop)
        look(laptop)
        self.now[0] += observed_mod.BASELINE_S
        self.assertEqual(look(laptop, mug)["confirmed"], [])
        self.assertTrue(o.words()[0].startswith("maybe a mug turned up at the left"))
        self.assertEqual(len(look(laptop, mug)["confirmed"]), 1)
        self.assertEqual(look(laptop, light=10.0)["confirmed"], [])      # lights off: says nothing
        self.assertEqual(len(o.words()), 1)
        self.assertEqual(look(laptop)["confirmed"], [])
        (gone,) = look(laptop)["confirmed"]
        self.assertEqual((gone["subject"], gone["new"]), ("mug", "gone"))


class BodyWiring(unittest.TestCase):
    def setUp(self):
        self.src = (ROOT / "avi_bot" / "dashboard" / "server.py").read_text()

    def test_a_look_is_published_with_its_frame_time_and_view(self):
        body = self.src.split("def scene_look(self):")[1].split("\n    def ")[0]
        for needed in ("scene_mod.may_glance(self.sight(), view, self.scanning)",
                       'getattr(latest, "at", None)', 'self.bus.publish("scene", scene)',
                       "the camera moved during the look"):
            self.assertIn(needed, body)

    def test_the_glance_runs_on_its_own_long_lived_thread_and_can_be_turned_off(self):
        self.assertIn("target=arm.glance_loop", self.src)
        self.assertIn("scene_mod.period(os.environ)", self.src)

    def test_the_mind_can_ask_for_a_look_even_while_stopped(self):
        body = self.src.split("def body_tool(self, name, args):")[1]
        self.assertLess(body.index('name == "observe"'), body.index("self.engine.held()"))


if __name__ == "__main__":
    unittest.main()
