"""Phase 4 (2026-11-11): what V has observed. Detections, events, descriptions,
maybe-changes and beliefs are kept apart, and one look is never certainty.
All synthetic: labels and positions made up here, no picture anywhere."""
import os
import shutil
import tempfile
import unittest

from tests.test_mind import BASE, Base, Memory, np, observed_mod

MIN = 60.0


def thing(label, x, y=0.5, conf=0.7):
    side = "left" if x < 0.36 else "right" if x > 0.64 else "centre"
    return {"label": label, "where": side, "x": x, "y": y, "conf": conf}


@unittest.skipIf(np is None, "needs numpy")
class Record(Base):
    def setUp(self):
        super().setUp()
        self.o = observed_mod.Observed(self.memory, clock=lambda: self.now[0])

    def glance(self, *seen, view="seat", dark=False, after=2 * MIN):
        """One look by the detector, `after` seconds after the last."""
        self.now[0] += after
        return self.o.scene({"at": self.now[0], "view": view, "seen": list(seen), "dark": dark})

    def settle(self, *seen, view="seat"):
        """Two looks at the room as it is, then past the time a first sight of a view
        counts as how the room already was."""
        self.glance(*seen, view=view)
        self.glance(*seen, view=view)
        self.now[0] += observed_mod.BASELINE_S


class OneLookIsNotCertainty(Record):
    def test_one_look_makes_a_maybe_and_no_belief(self):
        self.settle(thing("laptop", 0.5))
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.2, conf=0.95))
        self.assertEqual(out["confirmed"], [])
        self.assertIsNone(self.o.belief("seat", "mug"))
        (line,) = self.o.words()
        self.assertTrue(line.startswith("maybe a mug turned up at the left of your view"))
        self.assertIn("1 of 2 looks, not confirmed", line)

    def test_however_sure_the_detector_was(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2, conf=0.99))
        (c,) = self.o.changes()
        self.assertEqual(c["state"], "maybe")
        self.assertLessEqual(c["confidence"], observed_mod.SOURCES["detector"])

    def test_seen_again_it_becomes_a_belief_with_both_looks_counted(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.21))
        self.assertEqual([c["subject"] for c in out["confirmed"]], ["mug"])
        b = self.o.belief("seat", "mug")
        self.assertEqual((b["value"], b["looks"], b["source"]), ("left", 2, "detector"))
        self.assertGreater(b["confidence"], 0.7)
        self.assertEqual(b["first_seen"], self.now[0] - 2 * MIN)
        (line,) = self.o.words()
        self.assertIn("a mug turned up at the left of your view", line)
        self.assertIn("seen in 2 separate looks", line)
        self.assertNotIn("maybe", line)

    def test_the_same_frame_read_twice_is_one_look(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.2), after=1.0)
        self.assertEqual(out["confirmed"], [])
        self.assertIsNone(self.o.belief("seat", "mug"))
        self.assertEqual(self.o.changes()[0]["looks"], 1)

    def test_a_look_that_disagrees_dismisses_the_maybe(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(thing("laptop", 0.5))                 # no mug this time
        self.assertEqual(self.o.words(), [])
        self.assertIsNone(self.o.belief("seat", "mug"))

    def test_a_flickering_thing_needs_more_looks_not_fewer(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(thing("laptop", 0.5))
        self.assertEqual(self.o.need("seat", "mug"), 3)
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertEqual(out["confirmed"], [])
        self.assertIn("2 of 3 looks", self.o.words()[0])
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertEqual(len(out["confirmed"]), 1)

    def test_a_maybe_nobody_checked_lapses(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.now[0] += observed_mod.WINDOW_S + 1
        self.assertEqual(self.o.words(), [])
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertEqual(out["confirmed"], [])            # that starts a new maybe
        self.assertEqual(self.o.changes()[0]["looks"], 1)


class Changes(Record):
    def test_gone_needs_two_looks_that_do_not_find_it(self):
        self.settle(thing("laptop", 0.5), thing("mug", 0.2))
        out = self.glance(thing("laptop", 0.5))
        self.assertEqual(out["confirmed"], [])
        self.assertEqual(self.o.belief("seat", "mug")["value"], "left")
        self.assertIn("maybe the mug is gone from the left of your view", self.o.words()[0])
        out = self.glance(thing("laptop", 0.5))
        self.assertEqual([(c["subject"], c["old"], c["new"]) for c in out["confirmed"]],
                         [("mug", "left", "gone")])
        self.assertEqual(self.o.belief("seat", "mug")["value"], "gone")
        self.assertNotIn("mug", " ".join(self.o.believed()))

    def test_missed_once_then_found_again_is_no_change(self):
        self.settle(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertEqual(self.o.words(), [])
        self.assertEqual(self.o.belief("seat", "mug")["value"], "left")

    def test_in_the_dark_not_finding_a_thing_says_nothing(self):
        self.settle(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(dark=True)
        self.glance(dark=True)
        self.assertEqual(self.o.words(), [])
        self.assertEqual(self.o.belief("seat", "mug")["value"], "left")

    def test_moved_is_a_real_distance_not_a_wobble_across_a_line(self):
        self.settle(thing("mug", 0.35))                   # "left", right at the line
        self.glance(thing("mug", 0.37))                   # "centre" by 2% of the picture
        self.glance(thing("mug", 0.37))
        self.assertEqual(self.o.words(), [])
        self.glance(thing("mug", 0.8))
        out = self.glance(thing("mug", 0.8))
        (c,) = out["confirmed"]
        self.assertEqual((c["old"], c["new"]), ("left", "right"))
        self.assertIn("the mug moved from the left to the right of your view", self.o.words()[0])

    def test_back_again(self):
        self.settle(thing("mug", 0.2))
        self.glance()
        self.glance()
        self.glance(thing("mug", 0.5))
        self.glance(thing("mug", 0.5))
        self.assertIn("the mug is back, at the centre of your view", self.o.words()[0])

    def test_the_room_as_first_found_is_not_a_change(self):
        self.glance(thing("laptop", 0.5), thing("lamp", 0.9))
        out = self.glance(thing("laptop", 0.5), thing("lamp", 0.9))
        self.assertEqual(out["confirmed"], [])
        self.assertEqual(self.o.words(), [])
        self.assertEqual(len(self.o.believed()), 2)       # it does believe they're there

    def test_another_view_has_its_own_beliefs(self):
        self.settle(thing("mug", 0.2))
        self.settle(thing("lamp", 0.5), view="9-4-12-9-0")
        self.assertEqual(self.o.words(), [])              # the mug isn't "gone": other view
        self.assertEqual(self.o.belief("seat", "mug")["value"], "left")

    def test_a_person_is_the_senses_to_report_not_the_detector(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("person", 0.5, conf=0.95))
        self.glance(thing("laptop", 0.5), thing("person", 0.5, conf=0.95))
        self.assertIsNone(self.o.belief("seat", "person"))
        self.assertEqual(self.o.words(), [])

    def test_an_old_picture_or_a_moving_camera_is_not_used(self):
        self.settle(thing("mug", 0.2))
        self.now[0] += 300
        old = self.o.scene({"at": self.now[0] - 200, "view": "seat", "seen": []})
        moving = self.o.scene({"at": self.now[0], "view": None, "seen": []})
        self.assertEqual((old["used"], moving["used"]), (False, False))
        self.assertEqual(self.o.words(), [])


class Layers(Record):
    def test_each_layer_is_its_own_rows_with_source_time_and_confidence(self):
        self.settle(thing("laptop", 0.5))
        at = self.now[0] + 2 * MIN
        self.glance(thing("laptop", 0.5), thing("mug", 0.2, conf=0.66))
        self.o.event({"kind": "left", "ts": at + 5, "detail": {"minutes": 42.0}})
        self.o.described("is the lamp on?", "Yes, the lamp looks on.", at + 9)
        kinds = {o["kind"]: o for o in self.o.observations(since=at)}
        self.assertEqual(set(kinds), {"detection", "event", "description"})
        d, e, v = kinds["detection"], kinds["event"], kinds["description"]
        self.assertEqual((d["source"], d["ts"], d["confidence"], d["view"]),
                         ("detector", at, 0.66, "seat"))
        self.assertEqual((e["source"], e["subject"], e["value"], e["confidence"]),
                         ("senses", "someone at the desk", "no", 0.9))
        self.assertEqual((v["source"], v["value"], v["confidence"]),
                         ("vlm", "Yes, the lamp looks on.", 0.4))

    def test_a_description_never_becomes_a_belief(self):
        for i in range(5):
            self.now[0] += 2 * MIN
            self.o.described("what's on the desk?", "A red mug on the left.")
        self.assertEqual(self.o.beliefs(), [])
        self.assertEqual(self.o.changes(), [])

    def test_a_senses_event_is_believed_at_once(self):
        got = self.o.event({"kind": "arrived", "ts": self.now[0]})
        self.assertEqual(got["state"], "confirmed")
        self.now[0] += 40 * MIN
        self.o.event({"kind": "left", "ts": self.now[0], "detail": {"minutes": 40.0}})
        self.now[0] += 5 * MIN
        self.o.event({"kind": "lights_off", "ts": self.now[0]})
        self.assertEqual(self.o.words(), ["the lights went off (just now)",
                                          "whoever was at the desk left (5 min ago)",
                                          "someone came to the desk (45 min ago)"])

    def test_the_camera_going_and_coming_back_are_changes_it_can_tell(self):
        self.o.event({"kind": "camera_lost", "ts": self.now[0], "detail": {"state": "stalled"}})
        self.now[0] += 300
        self.o.event({"kind": "camera_back", "ts": self.now[0], "detail": {"blind_s": 300}})
        self.assertEqual(self.o.words(), ["your camera came back (just now)",
                                          "your camera stopped giving pictures (5 min ago)"])

    def test_other_events_are_not_its_business(self):
        self.assertIsNone(self.o.event({"kind": "yawn", "ts": self.now[0]}))
        self.assertEqual(self.o.observations(), [])


class Wording(Record):
    def test_a_belief_not_looked_at_fades_into_the_past_tense(self):
        self.settle(thing("lamp", 0.9))
        self.assertTrue(self.o.believed()[0].startswith("lamp at the right (seen "))
        self.now[0] += 4 * 3600
        self.assertTrue(self.o.believed()[0].startswith("lamp probably still at the right"))
        self.now[0] += 20 * 3600
        self.assertTrue(self.o.believed()[0].startswith(
            "lamp was at the right when you last looked"))

    def test_looking_again_keeps_it_current(self):
        self.settle(thing("lamp", 0.9))
        self.now[0] += 20 * 3600
        self.glance(thing("lamp", 0.9))
        self.assertTrue(self.o.believed()[0].startswith("lamp at the right (seen "))
        self.assertEqual(self.o.belief("seat", "lamp")["looks"], 3)

    def test_old_changes_stop_being_told(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertEqual(len(self.o.words()), 1)
        self.now[0] += observed_mod.CHANGES_S + 1
        self.assertEqual(self.o.words(), [])

    def test_only_a_few_and_the_newest_first(self):
        self.settle(thing("laptop", 0.5))
        for i, name in enumerate(("mug", "book", "phone", "bottle", "plate")):
            seen = [thing("laptop", 0.5)] + [thing(n, 0.1 + 0.2 * j, y=0.9)
                                             for j, n in enumerate(("mug", "book", "phone", "bottle", "plate")[:i + 1])]
            self.glance(*seen)
            self.glance(*seen)
        lines = self.o.words(limit=3)
        self.assertEqual(len(lines), 3)
        self.assertIn("plate", lines[0])


class WorthWaking(Record):
    """His decision (2026-11-12): a confirmed, meaningful change wakes V; noise doesn't."""

    def confirm(self, *seen):
        self.glance(*seen)
        return self.glance(*seen)["confirmed"]

    def test_a_thing_turning_up_or_going_is_worth_a_thought(self):
        self.settle(thing("laptop", 0.5))
        (c,) = self.confirm(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertIsNone(self.o.minor(c))
        self.assertEqual(self.o.wake([c]), [c])
        self.now[0] += observed_mod.WAKE_SUBJECT_S + 1
        (gone,) = self.confirm(thing("laptop", 0.5))
        self.assertEqual(self.o.wake([gone]), [gone])

    def test_one_look_never_wakes_it(self):
        self.settle(thing("laptop", 0.5))
        out = self.glance(thing("laptop", 0.5), thing("mug", 0.2, conf=0.99))
        self.assertEqual(self.o.wake(out["confirmed"]), [])
        (maybe,) = self.o.changes()
        self.assertEqual(self.o.minor(maybe), "not a confirmed change")

    def test_a_weak_detection_seen_twice_is_believed_but_not_worth_waking_for(self):
        self.settle(thing("laptop", 0.5))
        (c,) = self.confirm(thing("laptop", 0.5), thing("mug", 0.2, conf=0.32))
        self.assertEqual(self.o.minor(c), "not sure enough")
        self.assertEqual(self.o.wake([c]), [])
        self.assertEqual(self.o.belief("seat", "mug")["value"], "left")     # still in its record

    def test_a_nudge_is_not_news_and_a_real_move_is(self):
        self.settle(thing("mug", 0.2))
        (nudge,) = self.confirm(thing("mug", 0.4))                # 20% of the picture
        self.assertEqual(self.o.minor(nudge), "a small move")
        self.assertEqual(self.o.wake([nudge]), [])
        self.now[0] += 3600
        (move,) = self.confirm(thing("mug", 0.85))                # across the picture
        self.assertIsNone(self.o.minor(move))

    def test_a_flickering_thing_does_not_wake_it(self):
        self.settle(thing("laptop", 0.5))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(thing("laptop", 0.5))                         # contradicted once
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(thing("laptop", 0.5), thing("mug", 0.2))
        (c,) = self.glance(thing("laptop", 0.5), thing("mug", 0.2))["confirmed"]
        self.assertEqual(self.o.minor(c), "it has been flickering")
        self.assertEqual(self.o.wake([c]), [])

    def test_the_room_as_first_found_and_the_senses_events_do_not_wake_it_here(self):
        first = self.glance(thing("laptop", 0.5))
        again = self.glance(thing("laptop", 0.5))
        self.assertEqual(self.o.wake(first["confirmed"] + again["confirmed"]), [])
        got = self.o.event({"kind": "left", "ts": self.now[0]})
        self.assertEqual(self.o.minor(got["change"]), "the body already reported it as an event")

    def test_the_same_thing_cannot_wake_it_again_soon(self):
        self.settle(thing("laptop", 0.5))
        (c,) = self.confirm(thing("laptop", 0.5), thing("mug", 0.2))
        self.assertEqual(len(self.o.wake([c])), 1)
        (gone,) = self.confirm(thing("laptop", 0.5))
        self.assertEqual(self.o.wake([gone]), [])                 # 4 minutes later: waits
        self.assertIn("the mug is gone", self.o.words()[0])       # but it is in the record

    def test_a_busy_desk_cannot_wake_it_more_than_a_few_times_an_hour(self):
        self.settle(thing("laptop", 0.5))
        names, woke = ("mug", "book", "phone", "bottle", "plate", "lamp"), 0
        for i in range(len(names)):
            seen = [thing("laptop", 0.5)] + [thing(n, 0.05 + 0.15 * j, y=0.9)
                                             for j, n in enumerate(names[:i + 1])]
            woke += len(self.o.wake(self.confirm(*seen)))
        self.assertEqual(woke, observed_mod.WAKE_HOUR)


@unittest.skipIf(np is None, "needs numpy")
class Kept(unittest.TestCase):
    def test_it_survives_a_restart_and_old_reports_are_dropped(self):
        d = tempfile.mkdtemp()
        try:
            now = [BASE]
            path = os.path.join(d, "mind.db")
            m = Memory(path, clock=lambda: now[0])
            o = observed_mod.Observed(m, clock=lambda: now[0])
            for _ in range(2):
                now[0] += 120
                o.scene({"at": now[0], "view": "seat", "seen": [thing("lamp", 0.9)]})
            now[0] += 900
            o.scene({"at": now[0], "view": "seat", "seen": [thing("lamp", 0.9), thing("mug", 0.2)]})
            m.close()
            m = Memory(path, clock=lambda: now[0])
            o = observed_mod.Observed(m, clock=lambda: now[0])
            self.assertEqual(o.belief("seat", "lamp")["value"], "right")
            now[0] += 120
            out = o.scene({"at": now[0], "view": "seat",
                           "seen": [thing("lamp", 0.9), thing("mug", 0.2)]})
            self.assertEqual([c["subject"] for c in out["confirmed"]], ["mug"])   # look 1 was before the restart
            now[0] += observed_mod.KEEP_S + 1
            o.prune()
            self.assertEqual(o.observations(), [])
            self.assertEqual(o.belief("seat", "mug")["value"], "left")            # beliefs are kept
            m.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_an_older_memory_gains_the_tables_and_keeps_its_rows(self):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "mind.db")
            m = Memory(path)
            m.believe("likes", "tea", 0.8, "he said so")
            m.db.execute("DROP TABLE observations")
            m.db.execute("DROP TABLE env_changes")
            m.db.execute("DROP TABLE env_beliefs")
            m.put("schema_version", 5)
            m.close()
            m = Memory(path)
            self.assertEqual([(a, b) for a, b, _ in m.migrated][:1], [(5, 6)])   # later steps follow it
            self.assertEqual(m.beliefs()[0]["value"], "tea")
            observed_mod.Observed(m).event({"kind": "arrived", "ts": 5.0})
            # The verified copy before migrating (named for the newest version reached).
            self.assertTrue([f for f in os.listdir(d) if f.startswith("mind.db.pre-v")])
            m.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
