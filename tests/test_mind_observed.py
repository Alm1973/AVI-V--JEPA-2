"""Phase 4 (2026-11-11): what V observed reaches its thoughts with how it is known,
never as more certain than it is, and a reply still fits its size."""
import json
import unittest

import tests.test_mind as tm
from tests.test_mind import BASE, _calls, mind_mod, np, observed_mod

Base = tm.Base

MIN = 60.0


def thing(label, x, conf=0.7):
    side = "left" if x < 0.36 else "right" if x > 0.64 else "centre"
    return {"label": label, "where": side, "x": x, "y": 0.5, "conf": conf}


@unittest.skipIf(np is None, "needs numpy")
class Seeing(Base):
    def setUp(self):
        super().setUp()
        self.seq = 0

    def awake(self, replies=None):
        m = self.mind(replies or [])
        m.seen_bus = True
        m.next_think = self.now[0] + 86400
        return m

    def bus(self, kind, **detail):
        self.seq += 1
        self.body.events_out.append({"seq": self.seq, "ts": self.now[0], "kind": kind,
                                     "detail": detail})

    def glance(self, m, *seen, after=2 * MIN, dark=False):
        self.now[0] += after
        self.body.state_now["now"] = self.now[0]
        self.bus("scene", at=self.now[0], view="seat", seen=list(seen), dark=dark)
        return m.tick()

    def settle(self, m, *seen):
        self.glance(m, *seen)
        self.glance(m, *seen)
        self.now[0] += observed_mod.BASELINE_S

    def shown(self, m, spoken=None):
        """The context of its next thought."""
        m.pending = ([{"seq": 99, "ts": self.now[0], "kind": "reply", "detail": {"text": spoken}}]
                     if spoken else [])
        if spoken:
            self.memory.turn("him", spoken, ts=self.now[0])
        m.state = self.body.state()
        return m.context("test", {})

    def test_a_look_by_the_detector_is_recorded_and_costs_no_thought(self):
        m = self.awake()
        self.assertIsNone(self.glance(m, thing("laptop", 0.5)))
        self.assertIsNone(self.glance(m, thing("laptop", 0.5)))
        self.assertEqual(self.body.seen, [])                       # no model call
        self.assertEqual(m.observed.belief("seat", "laptop")["value"], "centre")
        self.assertEqual(self.memory.events(kinds=("scene",)), [])   # kept once, in its record

    def test_a_confirmed_change_wakes_it_and_is_shown_how_it_is_known(self):
        m = self.awake([_calls(("wait", {"minutes": 60}))])
        self.settle(m, thing("laptop", 0.5))
        self.assertIsNone(self.glance(m, thing("laptop", 0.5), thing("mug", 0.2)))   # one look: no thought
        self.assertEqual(self.glance(m, thing("laptop", 0.5), thing("mug", 0.2)), "thought")
        shown = self.body.seen[-1][-1]["content"]
        self.assertIn("saw_change", shown)
        self.assertIn("a mug turned up at the left of your view", shown)
        self.assertIn("seen in 2 separate looks", shown)

    def test_noise_costs_no_thought(self):
        m = self.awake()
        self.settle(m, thing("laptop", 0.5), thing("mug", 0.2))
        for seen in ([thing("laptop", 0.5)], [thing("laptop", 0.5), thing("mug", 0.2)],      # missed once
                     [thing("laptop", 0.5), thing("mug", 0.37)], [thing("laptop", 0.5), thing("mug", 0.37)],   # a nudge
                     [thing("laptop", 0.5), thing("mug", 0.37), thing("cup", 0.9, conf=0.3)],
                     [thing("laptop", 0.5), thing("mug", 0.37), thing("cup", 0.9, conf=0.3)]):  # weak, twice
            self.assertIsNone(self.glance(m, *seen))
        self.assertEqual(self.body.seen, [])

    def test_it_can_choose_not_to_be_woken_by_changes(self):
        m = self.awake()
        m.plan_wait(600, ignore=["saw_change"])
        self.settle(m, thing("laptop", 0.5))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2))
        self.assertIsNone(self.glance(m, thing("laptop", 0.5), thing("mug", 0.2)))
        self.assertIn("a mug turned up", self.shown(m))           # still in its record

    def test_while_he_is_mid_exchange_a_change_waits_for_the_lull(self):
        m = self.awake([_calls(("wait", {"minutes": 60}))])
        self.settle(m, thing("laptop", 0.5))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2))
        self.now[0] += 100
        self.memory.turn("him", "hey V, one second", ts=self.now[0])
        self.memory.turn("you", "Sure.", ts=self.now[0] + 5)
        self.assertIsNone(self.glance(m, thing("laptop", 0.5), thing("mug", 0.2), after=20))
        self.assertEqual([e["kind"] for e in m.pending], ["saw_change"])   # held, not lost

    def test_one_look_reaches_its_thoughts_as_a_maybe(self):
        m = self.awake()
        self.settle(m, thing("laptop", 0.5))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2, conf=0.97))
        text = self.shown(m)
        self.assertIn("What you've seen change", text)
        self.assertIn("- maybe a mug turned up at the left of your view", text)
        self.assertIn("1 of 2 looks, not confirmed", text)
        self.assertNotIn("mug at the left (seen", text)            # not among what it believes

    def test_seen_again_it_is_told_as_seen_and_believed(self):
        m = self.awake()
        self.settle(m, thing("laptop", 0.5))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2))
        text = self.shown(m)
        self.assertIn("- a mug turned up at the left of your view (just now; seen in 2 separate looks)", text)
        self.assertIn("What you believe is in view, from repeated looks and not a live picture", text)
        self.assertIn("mug at the left (seen just now)", text)

    def test_what_the_senses_reported_is_in_the_same_record(self):
        m = self.awake([_calls(("wait", {"minutes": 60}))] * 3)
        self.bus("left", minutes=30.0)
        m.tick()
        self.now[0] += 10 * MIN
        self.bus("lights_off")
        m.tick()
        text = self.shown(m)
        self.assertIn("- the lights went off (just now)", text)
        self.assertIn("- whoever was at the desk left (10 min ago)", text)
        self.assertEqual(len(self.memory.events(kinds=("left",))), 1)   # ordinary events are still kept

    def test_a_reply_is_not_shown_the_record_unless_he_asks(self):
        m = self.awake()
        self.settle(m, thing("laptop", 0.5))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2))
        self.glance(m, thing("laptop", 0.5), thing("mug", 0.2))
        self.assertNotIn("seen change", self.shown(m, "hey V, what's the time?"))
        for asks in ("hey V, did anything change while I was out?", "V, what did you see?",
                     "hey V where's my mug", "has something moved on my desk?"):
            self.assertIn("a mug turned up at the left", self.shown(m, asks), asks)

    def test_asked_with_nothing_seen_it_is_told_not_to_invent(self):
        m = self.awake()
        text = self.shown(m, "hey V, did anything change while I was out?")
        self.assertIn("You've seen nothing change lately. Don't make one up.", text)

    def test_a_look_through_the_vision_model_is_kept_as_one_look(self):
        m = self.awake()
        self.body.look = lambda q: {"answer": "A red mug, left of the laptop.", "at": self.now[0]}
        out = json.loads(m.tools.t_look("what is on the desk?"))
        self.assertIn("one picture, one look", out["basis"])
        (d,) = m.observed.observations(kind="description")
        self.assertEqual((d["source"], d["value"]), ("vlm", "A red mug, left of the laptop."))
        self.assertEqual(m.observed.beliefs(), [])

    def test_a_look_with_no_picture_passes_the_reason_on(self):
        m = self.awake()
        self.body.look = lambda q: {"error": "no new picture: the camera has stopped giving "
                                             "new pictures (42 s now)"}
        out = json.loads(m.tools.t_look("what is on the desk?"))
        self.assertIn("no new picture", out["error"])
        self.assertEqual(m.observed.observations(), [])


@unittest.skipIf(np is None, "needs numpy")
class ReplySize(Base):
    def test_asked_what_changed_with_a_task_and_a_saved_thing_it_still_fits(self):
        helper = tm.SmallerThoughts("populate")
        helper.memory, helper.now = self.memory, self.now
        helper.populate()
        m = self.mind([_calls(("wait", {"minutes": 5}))])
        m.seen_bus = True
        self.body.state_now.update(thinking={"thoughts_left": 40})
        m.tasks.add("compare three desk lamps for him and find which shop has it " * 3,
                    why="his is flickering " * 5, stop_when="one is clearly best " * 5)
        m.tasks.checkpoint(1, "read two long reviews and a forum thread; next: prices " * 6)
        m.deferred.add("the bike shop near school has the part in stock " * 4, 0.7)
        o, t = m.observed, BASE - 3000
        names = ("stainless steel water bottle", "wireless game controller", "potted plant",
                 "desk lamp", "notebook")
        for look in range(2):
            o.scene({"at": t + look * 120, "view": "seat", "seen": [thing("laptop", 0.5)]}, t + look * 120)
        t += 1200
        for i, name in enumerate(names):
            for look in range(2):
                at = t + i * 300 + look * 120
                o.scene({"at": at, "view": "seat", "seen": [thing("laptop", 0.5)] + [
                    dict(thing(n, 0.05 + 0.18 * j), y=0.9) for j, n in enumerate(names[:i + 1])]}, at)
        calls = []
        model = self.body.model
        self.body.model = lambda msgs, tools=None, prefer=None, quick=False: (
            calls.append((json.loads(json.dumps(msgs)), tools)), model(msgs, tools, prefer))[1]
        self.body.events_out.append({"seq": 1, "ts": BASE, "kind": "reply",
                                     "detail": {"text": "hey V, did anything change while I was out?"}})
        m.tick()
        msgs, tools = calls[0]
        user = msgs[1]["content"]
        block = [b for b in user.split("\n\n") if b.startswith("What you've seen change")]
        self.assertEqual(len(block), 1)
        lines = block[0].splitlines()[1:]
        self.assertEqual(len(lines), 1)                            # the task and the saved thing took two
        self.assertIn("notebook", lines[0])                        # the newest
        self.assertLessEqual(max(len(l) for l in lines), mind_mod.TALK_LINE + 2)
        self.assertEqual(user.count("- belief_"), 1)               # each took one's place
        size = (len(msgs[0]["content"]) + len(user) + len(json.dumps(tools))) // 4
        self.assertLess(size, 2250)

    def test_asked_with_nothing_else_going_on_it_gets_three_in_place_of_three_beliefs(self):
        helper = tm.SmallerThoughts("populate")
        helper.memory, helper.now = self.memory, self.now
        helper.populate()
        m = self.mind([_calls(("wait", {"minutes": 5}))])
        m.seen_bus = True
        names = ("water bottle", "game controller", "potted plant", "desk lamp")
        for i in range(len(names) + 1):
            for look in range(2):
                at = BASE - 3000 + i * 400 + look * 120
                m.observed.scene({"at": at, "view": "seat", "seen": [
                    dict(thing(n, 0.05 + 0.2 * j), y=0.9) for j, n in enumerate(names[:i])]
                    + [thing("laptop", 0.5)]}, at)
        m.pending = [{"seq": 1, "ts": BASE, "kind": "reply",
                      "detail": {"text": "hey V, what did you see while I was out?"}}]
        self.memory.turn("him", "hey V, what did you see while I was out?", ts=BASE)
        m.state = self.body.state()
        user = m.context("reply", {})
        block = [b for b in user.split("\n\n") if b.startswith("What you've seen change")][0]
        self.assertEqual(len(block.splitlines()) - 1, mind_mod.SEEN_TALK)
        self.assertEqual(user.count("- belief_"), mind_mod.TALK_BELIEFS - mind_mod.SEEN_TALK)

    def test_an_ordinary_reply_is_no_bigger_than_before(self):
        helper = tm.SmallerThoughts("populate")
        helper.memory, helper.now = self.memory, self.now
        helper.populate()
        m = self.mind([_calls(("wait", {"minutes": 5}))])
        m.seen_bus = True
        for look in range(4):
            at = BASE - 600 + look * 120
            m.observed.scene({"at": at, "view": "seat", "seen": [thing("laptop", 0.5)]
                              + ([thing("mug", 0.2)] if look > 1 else [])}, at)
        m.pending = [{"seq": 1, "ts": BASE, "kind": "reply", "detail": {"text": "what are you up to?"}}]
        m.state = self.body.state()
        with_record = m.context("reply", {})
        self.memory._exec("DELETE FROM env_changes")
        self.memory._exec("DELETE FROM env_beliefs")
        self.assertEqual(with_record, m.context("reply", {}))


if __name__ == "__main__":
    unittest.main()
