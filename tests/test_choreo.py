"""Performances AVI makes up (motion/choreo.py), keeps (memory/db.py
learned_moves) and plays (main.Avi._perform). 'Do an interpretive dance
like a dolphin' -- Shaurya, 2026-10-09."""
import json
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.brain import intents, tools                       # noqa: E402
from avi_bot.memory import db as memdb                         # noqa: E402
from avi_bot.motion import body as body_mod, choreo, poses     # noqa: E402
from tests.test_main import Clock, MotionArm, build             # noqa: E402

CFG = poses.load()
SEAT = poses.get_pose("ATTENTIVE")


def sample(move, n=400):
    """Offsets along the whole move."""
    return [move.sample(move.duration * k / n)[1] for k in range(n + 1)]


class Composing(unittest.TestCase):
    def test_the_vocabulary_matches_the_tool(self):
        self.assertEqual(tools.PERFORM_MOVES, choreo.NAMES)

    def test_every_primitive_starts_and_ends_where_it_was(self):
        for name in choreo.NAMES:
            move, _ = choreo.compose([{"move": name}], SEAT, config=CFG)
            first, last = sample(move)[0], sample(move)[-1]
            for j in poses.JOINTS:
                self.assertAlmostEqual(first[j], 0.0, 6, name)
                self.assertAlmostEqual(last[j], 0.0, 6, name)

    def test_it_never_leaves_the_soft_limits(self):
        for pose in ("ATTENTIVE", "TALL", "HOME", "LOW", "OBSERVE"):
            start = poses.get_pose(pose)
            for name in choreo.NAMES:
                move, _ = choreo.compose([{"move": name, "size": 3}], start,
                                         config=CFG)
                for off in sample(move, 100):
                    for j in poses.JOINTS:
                        lo, hi = CFG.soft_limits(j)
                        v = start[j] + off[j]
                        self.assertTrue(
                            min(lo, start[j]) - 1e-6 <= v
                            <= max(hi, start[j]) + 1e-6,
                            f"{pose} {name} {j} {v}")

    def test_a_dance_that_turns_the_base_comes_home_going_up(self):
        """Both first dances on the robot ended ~13 degrees off: home from
        the right, into the backlash (2026-10-09 07:55)."""
        move, info = choreo.compose([{"move": "sway"}], SEAT, config=CFG)
        yaw = [o["base_yaw"] for o in sample(move, 800)]
        low = min(range(len(yaw)), key=lambda i: yaw[i])
        self.assertLessEqual(yaw[low], -17.9)
        self.assertTrue(all(b >= a - 1e-9 for a, b in
                            zip(yaw[low:], yaw[low + 1:])),
                        "after the dip it only goes up")
        self.assertIn("comes home from one side (backlash)", info["notes"])
        last_dip = max((i for i, o in enumerate(sample(move, 800))
                        if abs(o["wrist"]) > 1e-6), default=None)
        self.assertIsNone(last_dip, "a sway never touches the wrist")

    def test_every_joint_it_used_comes_home_from_its_side(self):
        """Pitch joints stop ~1-1.5 degrees short coming home from the
        wrong side (POST /babble 2026-10-09)."""
        from avi_bot.motion import backlash
        move, _ = choreo.compose([{"move": "leap"}, {"move": "bob"}], SEAT,
                                 config=CFG)
        path = sample(move, 1600)
        for j in ("shoulder", "elbow", "wrist"):
            vals = [o[j] for o in path]
            # the last time it was away from home, it was on the far side
            away = [v for v in vals if abs(v) > 1e-3]
            self.assertTrue(away, j)
            self.assertEqual(away[-1] < 0, backlash.ARRIVE[j] > 0, j)

    def test_it_is_never_faster_than_the_arm(self):
        moves, _ = choreo.improvise("happy party dance")
        move, _ = choreo.compose(moves, SEAT, config=CFG)
        self.assertLessEqual(move.peak_rate(), CFG.achievable + 1e-6)

    def test_a_joint_near_its_limit_is_shifted_not_flattened(self):
        """ATTENTIVE's shoulder is 2.5 degrees above its limit: scaling
        alone left a dolphin's arc 30% of its shoulder."""
        move, info = choreo.compose([{"move": "leap"}], SEAT, config=CFG)
        swing = [o["shoulder"] for o in sample(move)]
        self.assertGreater(max(swing) - min(swing), 15.0)
        self.assertTrue(any("shoulder +" in n for n in info["notes"]))

    def test_the_body_model_keeps_it_off_the_desk(self):
        b = body_mod.load()
        start = poses.get_pose("LOW")
        self.assertTrue(b.safe(start))
        move, info = choreo.compose([{"move": "duck", "size": 3}], start,
                                    config=CFG, body=b)
        for off in sample(move, 100):
            pose = {j: start[j] + off[j] for j in poses.JOINTS}
            self.assertTrue(b.safe(pose), pose)

    def test_unknown_moves_are_dropped_and_none_left_is_an_error(self):
        moves, dropped = choreo.clean([{"move": "moonwalk"}, "sway",
                                       {"move": "Look Left", "size": 9}])
        self.assertEqual([m["move"] for m in moves], ["sway", "look_left"])
        self.assertEqual(moves[1]["size"], 3)
        self.assertEqual(dropped, ["moonwalk"])
        with self.assertRaises(ValueError):
            choreo.compose([{"move": "moonwalk"}], SEAT, config=CFG)

    def test_it_is_capped_at_thirty_seconds(self):
        moves = [{"move": "spin", "times": 6, "speed": "slow"}] * 12
        move, info = choreo.compose(moves, SEAT, config=CFG)
        self.assertLessEqual(move.duration, choreo.MAX_SECONDS + 5)


class MakingOneUp(unittest.TestCase):
    def test_a_dolphin_leaps_and_swims(self):
        moves, idea = choreo.improvise("an interpretive dance like a dolphin")
        names = [m["move"] for m in moves]
        self.assertIn("leap", names)
        self.assertIn("wave", names)
        self.assertIn("dolphin", idea)

    def test_the_same_name_gets_the_same_dance(self):
        self.assertEqual(choreo.improvise("the macarena"),
                         choreo.improvise("the macarena"))

    def test_a_variant_is_a_different_dance(self):
        self.assertNotEqual(choreo.improvise("dolphin", 0)[0],
                            choreo.improvise("dolphin", 1)[0])


class Hearing(unittest.TestCase):
    def test_dance_requests(self):
        for text, name in (
                ("do an interpretive dance like a dolphin",
                 "an interpretive dance like a dolphin"),
                ("can you dance like a robot", "dance like a robot"),
                ("dance", "dance"), ("dance for me", "dance"),
                ("act like a chicken", "a chicken")):
            got = intents.match(text)
            self.assertEqual((got.tool, got.args), ("perform",
                                                    {"name": name}), text)

    def test_not_every_mention_of_dancing(self):
        for text in ("i was dancing yesterday", "what is a dance"):
            self.assertIsNone(intents.match(text), text)

    def test_the_tool_validates(self):
        ok, err = tools.validate_call("perform", {
            "name": "dolphin", "idea": "leaps",
            "moves": [{"move": "leap"}]}, lenient=True)
        self.assertIsNone(err)
        _, err = tools.validate_call("perform", {"name": "x",
                                                 "moves": "leap"})
        self.assertIn("not a list", err)


class Keeping(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = memdb.Store(clock=self.clock)
        self.addCleanup(self.store.close)

    def test_one_dance_by_any_wording(self):
        self.store.save_move("interpretive dance like a dolphin",
                             [{"move": "leap"}])
        self.assertIsNotNone(self.store.get_move("dolphin dance"))
        self.assertIsNotNone(self.store.get_move("do the dolphin dance"))
        self.assertIsNone(self.store.get_move("robot dance"))

    def test_unseen_grows_seen_stays(self):
        self.store.save_move("dolphin", [{"move": "leap"}])
        self.store.performed_move("dolphin", seen=False)
        self.assertAlmostEqual(self.store.get_move("dolphin")["scale"], 1.4)
        self.store.performed_move("dolphin", seen=True)
        self.store.performed_move("dolphin", seen=None)
        got = self.store.get_move("dolphin")
        self.assertAlmostEqual(got["scale"], 1.4)
        self.assertEqual(got["performed"], 3)
        for _ in range(5):
            self.store.performed_move("dolphin", seen=False)
        self.assertAlmostEqual(self.store.get_move("dolphin")["scale"], 2.0)

    def test_a_new_one_under_the_name_starts_over(self):
        self.store.save_move("dolphin", [{"move": "leap"}])
        self.store.rate_move("dolphin", -1)
        self.store.save_move("dolphin", [{"move": "wave"}])
        got = self.store.get_move("dolphin")
        self.assertEqual((got["score"], got["moves"]),
                         (0, [{"move": "wave"}]))


class PerformingArm(MotionArm):
    config = CFG

    def __init__(self, moved=True):
        super().__init__()
        self.pose = dict(SEAT)
        self.played, self.moved = [], moved

    def perform(self, move, label):
        self.played.append((label, move))
        return {"moved": self.moved, "back": True}

    def set_pose(self, pose):
        self.pose.update(pose)


class Performing(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.arm = PerformingArm()
        self.avi = build(clock=self.clock, arm=self.arm)
        self.addCleanup(self.avi.close)
        self.avi._sleep = lambda s: None
        self.avi.background = False

    def handle(self, text):
        return self.avi.handle(text)

    def test_offline_it_makes_one_up_and_keeps_it(self):
        r = self.avi.skills.run("perform", {
            "name": "an interpretive dance like a dolphin"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.data["made"], "improvised")
        self.assertIn("leap", r.data["moves"])
        self.assertEqual(len(self.arm.played), 1)
        kept = self.avi.store.get_move("dolphin dance")
        self.assertEqual(kept["performed"], 1)
        self.assertEqual(kept["seen"], 1)

    def test_a_models_shorthand_for_moves_still_works(self):
        moves, dropped = choreo.clean(["spin slow 2x", "wave", "moonwalk fast"])
        self.assertEqual([(m["move"], m["speed"], m["times"]) for m in moves],
                         [("spin", "slow", 2), ("wave", "normal", 1)])
        self.assertEqual(dropped, ["moonwalk"])

    def test_asked_for_again_it_is_remembered(self):
        self.avi.skills.run("perform", {"name": "robot dance"})
        r = self.avi.skills.run("perform", {"name": "do the robot dance", "again": True})
        self.assertEqual(r.data["made"], "remembered")

    def test_every_dance_is_its_own(self):
        seen = set()
        for _ in range(8):
            r = self.avi.skills.run("perform", {"name": "dance"})
            self.assertEqual(r.data["made"], "improvised")
            seen.add(json.dumps(self.avi.store.get_move("dance")["moves"]))
        self.assertGreater(len(seen), 1)

    def test_the_models_composition_is_played_and_kept(self):
        r = self.avi.skills.run("perform", {
            "name": "jellyfish", "idea": "drifts and pulses",
            "moves": [{"move": "circle", "speed": "slow"},
                      {"move": "bob", "times": 3}]})
        self.assertEqual((r.data["made"], r.data["moves"]),
                         ("composed", ["circle", "bob"]))
        self.assertEqual(self.avi.store.get_move("jellyfish")["idea"],
                         "drifts and pulses")

    def test_praise_right_after_keeps_it_scold_makes_a_new_one(self):
        self.avi.skills.run("perform", {"name": "dolphin"})
        first = self.avi.store.get_move("dolphin")["moves"]
        self.handle("good job avi")
        self.assertEqual(self.avi.store.get_move("dolphin")["score"], 1)
        self.handle("bad robot")
        self.handle("bad robot")
        self.assertEqual(self.avi.store.get_move("dolphin")["score"], -1)
        r = self.avi.skills.run("perform", {"name": "dolphin"})
        self.assertEqual(r.data["made"], "improvised")
        self.assertNotEqual(self.avi.store.get_move("dolphin")["moves"],
                            first)

    def test_praise_later_is_not_about_the_dance(self):
        self.avi.skills.run("perform", {"name": "dolphin"})
        self.clock.tick(600)
        self.handle("good job avi")
        self.assertEqual(self.avi.store.get_move("dolphin")["score"], 0)

    def test_nothing_seen_moving_means_bigger_next_time(self):
        self.arm.moved = False
        self.avi.skills.run("perform", {"name": "dolphin"})
        self.assertAlmostEqual(self.avi.store.get_move("dolphin")["scale"],
                               1.4)
        self.assertEqual(len(self.avi.owed), 1, "and it says so")

    def test_a_dance_that_was_seen_owes_nothing(self):
        self.avi.skills.run("perform", {"name": "dolphin"})
        self.assertEqual(self.avi.owed, [])

    def test_from_rest_it_first_goes_where_it_can_dance(self):
        self.arm.pose = poses.get_pose("REST")
        self.avi.skills.run("perform", {"name": "dolphin"})
        self.assertEqual(self.arm.pose["shoulder"], SEAT["shoulder"])

    def test_the_model_is_told_what_it_made_up(self):
        self.avi.skills.run("perform", {"name": "dolphin"})
        self.handle("good job avi")
        self.assertEqual(self.avi._moves_words(), "dolphin (he liked it)")

    def test_offline_the_words_reach_the_dance(self):
        self.handle("do an interpretive dance like a dolphin")
        self.assertEqual(len(self.arm.played), 1)


if __name__ == "__main__":
    unittest.main()


class TheHost(unittest.TestCase):
    """dashboard/brain_host.py around a performance."""

    def setUp(self):
        from avi_bot.dashboard import brain_host
        self.arm = PerformingArm(moved=False)
        self.avi = build(clock=Clock(), arm=self.arm)
        self.addCleanup(self.avi.close)
        self.avi._sleep = lambda s: None
        self.avi.background = False
        self.played = []
        self.host = brain_host.Host(lambda: self.avi, note=lambda m: None,
                                    perform=self.played.append)

    def test_no_reply_gesture_on_top_of_a_dance(self):
        out = self.host.ask("do an interpretive dance like a dolphin")
        self.assertEqual(out["tools"], ["perform"])
        self.assertEqual(self.played, [])

    def test_an_unseen_dance_is_told(self):
        self.host.ask("dance like a dolphin")
        self.assertEqual(self.host.tick(), "I tried to dance, but my "
                         "camera saw nothing move. I'll go bigger next time.")


class TheDancesPanel(TheHost):
    """POST /perform, /moves and /forget_move go through these."""

    def test_play_list_and_forget(self):
        r = self.host.run_tool("perform", {"name": "dolphin dance"})
        self.assertTrue(r["ok"], r)
        self.assertGreater(r["data"]["seconds"], 3)
        self.assertEqual([m["name"] for m in self.host.moves()],
                         ["dolphin dance"])
        self.assertEqual(self.host.forget_move("the dolphin dance"), 1)
        self.assertEqual(self.host.moves(), [])



class Correcting(unittest.TestCase):
    """GenEM's feedback step: "do it faster" edits the dance just done."""

    def setUp(self):
        self.arm = PerformingArm()
        self.avi = build(clock=Clock(), arm=self.arm)
        self.addCleanup(self.avi.close)
        self.avi._sleep = lambda s: None
        self.avi.background = False

    def test_one_notch(self):
        moves = [{"move": "sway", "size": 2, "speed": "normal"},
                 {"move": "bob", "size": 3, "speed": "fast"}]
        self.assertEqual([(m["size"], m["speed"]) for m in
                          choreo.adjust(moves, "bigger")],
                         [(3, "normal"), (3, "fast")])
        self.assertEqual([m["speed"] for m in choreo.adjust(moves,
                                                            "slower")],
                         ["slow", "normal"])

    def test_faster_is_actually_faster(self):
        """On a speed-capped arm a quicker beat alone was 4% faster."""
        mv = [{"move": "wave", "size": 2, "speed": "fast", "times": 3},
              {"move": "leap", "size": 1, "speed": "normal", "times": 2},
              {"move": "rise", "size": 2, "speed": "fast", "times": 2}]
        before, _ = choreo.compose(mv, SEAT, config=CFG)
        after, _ = choreo.compose(choreo.adjust(mv, "faster"), SEAT,
                                  config=CFG)
        self.assertLess(after.duration, 0.85 * before.duration)

    def test_heard(self):
        for text, how in (("do it faster", "faster"), ("bigger", "bigger"),
                          ("again but slower", "slower"),
                          ("make it smaller", "smaller")):
            got = intents.match(text)
            self.assertEqual((got.tool, got.args),
                             ("perform", {"name": "last", "adjust": how}),
                             text)

    def test_do_it_faster_after_a_dance(self):
        self.avi.skills.run("perform", {"name": "dolphin", "moves": [
            {"move": "leap", "speed": "normal"}]})
        self.avi.handle("do it faster")
        kept = self.avi.store.get_move("dolphin")
        self.assertEqual(kept["moves"][0]["speed"], "fast")
        self.assertEqual(kept["source"], "adjusted")
        self.assertEqual(len(self.arm.played), 2)

    def test_nothing_danced_yet(self):
        r = self.avi.skills.run("perform", {"name": "last",
                                            "adjust": "bigger"})
        self.assertEqual(r.text, "I haven't danced yet.")

    def test_praise_gets_a_wiggle_a_scold_a_look_away(self):
        d, _ = self.avi.handle("good job avi")
        self.assertEqual(d.reply.gesture, "fidget")
        d, _ = self.avi.handle("bad robot")
        self.assertEqual(d.reply.gesture, "embarrassed")



class Taste(unittest.TestCase):
    def setUp(self):
        self.arm = PerformingArm()
        self.avi = build(clock=Clock(), arm=self.arm)
        self.addCleanup(self.avi.close)
        self.avi._sleep = lambda s: None
        self.avi.background = False

    def test_just_dance_is_a_new_one_even_after_he_liked_one(self):
        self.avi.skills.run("perform", {"name": "dolphin"})
        self.avi.handle("good job avi")
        r = self.avi.skills.run("perform", {"name": "dance"})
        self.assertEqual(r.data["made"], "improvised")

    def test_nothing_liked_yet_makes_one_up(self):
        r = self.avi.skills.run("perform", {"name": "dance"})
        self.assertEqual(r.data["made"], "improvised")

    def test_whole_words_only(self):
        """'win' is not in 'wind': the tree in the wind is slow, not a
        victory dance."""
        moves, idea = choreo.improvise("sway like a tree in the wind")
        self.assertIn("tree", idea)
        self.assertTrue(all(m["speed"] == "slow" for m in moves))

    def test_more_things_it_can_picture(self):
        for name, move in (("buzz like a bee", "circle"),
                           ("gallop like a horse", "bob"),
                           ("sway like a tree in the wind", "sway"),
                           ("a ballet dance", "rise"),
                           ("walk like a zombie", "lean_in")):
            moves, idea = choreo.improvise(name)
            self.assertIn(move, [m["move"] for m in moves], name)



class Moody(unittest.TestCase):
    """The mood shapes a dance before it is fitted, not after."""

    def test_sleepy_is_slower_and_smaller_excited_bigger(self):
        from avi_bot.personality import mood
        moves = [{"move": "sway", "times": 2}, {"move": "bob"}]
        plain, _ = choreo.compose(moves, SEAT, config=CFG)
        sleepy, _ = choreo.compose(moves, SEAT, config=CFG,
                                   style=mood.style_for("sleepy"))
        excited, _ = choreo.compose(moves, SEAT, config=CFG,
                                    style=mood.style_for("excited"))
        # The sway's rightward peak; the backlash dip at the end is
        # leftward and the same 18 degrees whatever the mood.
        swing = lambda m: max(o["base_yaw"] for o in sample(m))
        self.assertGreater(sleepy.duration, plain.duration)
        self.assertLess(swing(sleepy), swing(plain))
        self.assertGreater(swing(excited), swing(plain))

    def test_excited_still_fits_the_arm(self):
        from avi_bot.personality import mood
        moves, _ = choreo.improvise("happy party dance")
        move, _ = choreo.compose(moves, SEAT, config=CFG,
                                 style=mood.style_for("excited"))
        self.assertLessEqual(move.peak_rate(), CFG.achievable + 1e-6)
