"""Phase 3 (2026-11-11): V's attention. What it's on, what he's doing, what an event is
worth, what speaking up would cost him, and when a moment is a good one. It informs V's
own judgement; nothing in it rations how often V speaks (his decision, 2026-11-10)."""
import json
import unittest

from tests.test_mind import BASE, Base, _calls, attention_mod, mind_mod, np


@unittest.skipIf(np is None, "needs numpy")
class Picture(Base):
    def setUp(self):
        super().setUp()
        self.att = attention_mod.Attention(self.memory, clock=lambda: self.now[0])

    def reply(self, text, ago=0.0):
        return {"kind": "reply", "ts": self.now[0] - ago, "detail": {"text": text}}

    def test_what_he_is_doing_is_read_from_the_room_and_the_talk(self):
        here = {"here": True, "here_since": BASE - 300}
        self.assertEqual(self.att.interaction(here, []), "present")
        self.assertEqual(self.att.interaction({"here": False}, []), "away")
        self.assertEqual(self.att.interaction(dict(here, lying=True), []), "asleep")
        self.assertEqual(self.att.interaction(dict(here, faces=2), []), "company")
        self.assertEqual(self.att.interaction(dict(here, voices_at=BASE - 30), []), "busy")
        self.assertEqual(self.att.interaction(here, [self.reply("hello")]), "talking")
        self.memory.turn("him", "what's the time", ts=BASE - 30)
        self.assertEqual(self.att.interaction(here, []), "talking")
        self.now[0] = BASE + 400                       # gone quiet, not over
        self.assertEqual(self.att.interaction(here, []), "conversation")
        self.assertEqual(self.att.interaction(dict(here, eyes_closed=True), []), "asleep")
        self.now[0] = BASE + 2000                      # over
        self.assertEqual(self.att.interaction(here, []), "present")

    def test_a_loud_sound_that_was_his_words_to_it_is_not_a_call(self):
        st = {"here": True, "voices_at": BASE - 30, "heard_at": BASE - 28}
        self.assertEqual(self.att.interaction(st, []), "present")

    def test_interrupting_costs_more_when_he_is_asleep_busy_or_asked_for_quiet(self):
        here = {"here": True, "here_since": BASE - 120}
        cost = lambda st, pending=(): self.att.cost(st, self.att.interaction(st, list(pending)))[0]
        self.assertLess(cost(here, [self.reply("hi")]), cost(here))
        self.assertLess(cost(here), cost(dict(here, here_since=BASE - 3600)))   # settled, working
        self.assertLess(cost(here), cost(dict(here, voices_at=BASE - 20)))
        self.assertLess(cost(dict(here, voices_at=BASE - 20)), cost(dict(here, lying=True)))
        self.assertGreaterEqual(cost(dict(here, muted=True)), 0.9)
        self.assertEqual(cost(dict(here, stopped_for_s=300)), 1.0)
        self.assertGreaterEqual(cost({"here": False, "lights_on": False}), 0.9)

    def test_a_cold_reception_raises_the_cost_and_is_shown_not_enforced(self):
        here = {"here": True, "here_since": BASE - 120}
        before = self.att.cost(here, "present")[0]
        self.now[0] = BASE - 600
        a = self.memory.action("say", json.dumps({"text": "Did you know..."}), trigger="your check-in")
        self.memory.react(a, "told_off", -1.0)
        self.now[0] = BASE
        value, why = self.att.cost(here, "present")
        self.assertGreater(value, before)
        self.assertIn("didn't welcome", why)

    def test_how_often_it_spoke_up_counts_only_what_nobody_asked_for(self):
        for i, trigger in enumerate(("reply", "your check-in", "arrived, reply", "job_ended")):
            self.now[0] = BASE - 1800 + i * 60
            self.memory.action("say", json.dumps({"text": f"line {i}"}), trigger=trigger)
        self.now[0] = BASE - 7200
        self.memory.action("say", json.dumps({"text": "long ago"}), trigger="your check-in")
        self.now[0] = BASE
        got = self.att.spoke_up()
        self.assertEqual(got["count"], 2)
        self.assertAlmostEqual(got["last_min"], 27.0)

    def test_his_words_and_his_stop_outrank_everything_and_failures_are_urgent(self):
        ranked = self.att.rank([{"kind": k, "ts": BASE} for k in
                                ("left", "mail", "reply", "job_ended", "serial_link_lost", "stopped")])
        kinds = [e["kind"] for e, _ in ranked]
        self.assertEqual(set(kinds[:2]), {"reply", "stopped"})
        self.assertEqual(kinds[2], "serial_link_lost")
        self.assertEqual(kinds[-1], "left")
        self.assertTrue(self.att.urgent({"kind": "serial_link_lost"}))
        self.assertTrue(self.att.urgent({"kind": "mail", "detail": {"urgent": True}}))
        self.assertFalse(self.att.urgent({"kind": "mail"}))

    def test_the_same_kind_again_and_again_is_less_novel(self):
        first = self.att.score({"kind": "room_surprise"})["novelty"]
        for i in range(4):
            self.memory.event({"seq": i + 1, "ts": BASE - 60 * i, "kind": "room_surprise"})
        self.assertEqual(first, 1.0)
        again = self.att.score({"kind": "room_surprise"})
        self.assertEqual(again["novelty"], 0.25)
        self.assertLess(again["priority"], self.att.score({"kind": "arrived"})["priority"])

    def test_a_good_moment_is_a_sit_down_a_greeting_a_question_or_a_lull(self):
        here = {"here": True}
        nb = lambda pending, st=here: self.att.natural_break(st, pending)
        self.assertIsNone(nb([]))
        self.assertIn("sat down", nb([{"kind": "sat_down", "ts": BASE}]))
        self.assertIn("asked", nb([self.reply("so what did you find?")]))
        self.assertIn("greeted", nb([self.reply("hey V, I'm back")]))
        self.assertIsNone(nb([self.reply("turn the light off")]))
        self.memory.turn("him", "thanks", ts=BASE - 90)
        self.assertIn("wound down", nb([]))
        self.assertIsNone(nb([], {"here": False}))
        self.assertIsNone(nb([], dict(here, muted=True)))            # he asked for quiet
        self.assertIsNone(nb([{"kind": "sat_down", "ts": BASE}], dict(here, stopped_for_s=60)))

    def test_its_focus_survives_a_restart_and_remembers_what_it_left(self):
        self.att.set_focus("task", "your task [2] compare three desk lamps", task=2)
        self.now[0] = BASE + 300
        self.att.set_focus("conversation", "talking with him")
        again = attention_mod.Attention(self.memory, clock=lambda: self.now[0]).focus()
        self.assertEqual(again["kind"], "conversation")
        self.assertEqual(again["before"]["task"], 2)
        self.assertEqual(again["since"], BASE + 300)
        self.att.set_focus("conversation", "talking with him")       # no change: `since` stays
        self.assertEqual(self.att.focus()["since"], BASE + 300)
        words = attention_mod.Attention.words(self.att.picture({"here": True}, []))
        self.assertIn("Before that: your task [2]", words)


@unittest.skipIf(np is None, "needs numpy")
class Holding(Base):
    """A low-urgency event waits for a lull while he is mid-exchange with V."""

    def setUp(self):
        super().setUp()
        self.att = attention_mod.Attention(self.memory, clock=lambda: self.now[0])
        self.mail = {"kind": "mail", "ts": BASE, "detail": {"from": "a shop"}}

    def test_nothing_is_held_when_nobody_is_talking(self):
        self.assertFalse(self.att.hold([self.mail]))
        self.assertFalse(self.att.hold([]))

    def test_it_waits_mid_exchange_and_comes_out_at_the_lull(self):
        self.memory.turn("him", "and then what happened", ts=BASE - 10)
        self.assertTrue(self.att.hold([self.mail]))
        self.now[0] = BASE + attention_mod.HOLD_LULL_S
        self.assertFalse(self.att.hold([self.mail]))

    def test_his_words_his_stop_and_anything_urgent_are_never_held(self):
        self.memory.turn("him", "and then what happened", ts=BASE - 10)
        for kind in ("reply", "stopped", "new_person", "plan_due", "arm_not_moving", "sat_down"):
            self.assertFalse(self.att.hold([self.mail, {"kind": kind, "ts": BASE}]), kind)

    def test_no_event_waits_longer_than_the_longest_hold(self):
        old = dict(self.mail, ts=BASE - attention_mod.HOLD_MAX_S - 1)
        self.memory.turn("him", "still talking", ts=BASE - 5)
        self.assertFalse(self.att.hold([old]))


@unittest.skipIf(np is None, "needs numpy")
class InTheMind(Base):
    def test_its_own_time_shows_the_picture_and_leaves_the_call_to_it(self):
        m = self.mind([_calls(("wait", {"minutes": 30}))])
        self.now[0] = BASE - 900
        self.memory.action("say", json.dumps({"text": "The parcel came."}), trigger="your check-in")
        self.now[0] = BASE
        m.tick()
        user = self.body.seen[0][1]["content"]
        self.assertIn("Your attention: your own time", user)
        self.assertIn("would cost him", user)
        self.assertIn("spoken up on your own 1 time in the past hour", user)
        self.assertIn("is your call", user)

    def test_speaking_up_again_and_again_is_never_refused(self):
        """No cap, quota or minimum gap: ten unprompted lines in ten thoughts all go out."""
        m = self.mind([_calls(("say", {"text": f"Thing number {i} you might like."}))
                       for i in range(10)])
        for i in range(10):
            self.now[0] = BASE + i * 5
            m.next_think = 0
            self.assertEqual(m.tick(), "thought")
        self.assertEqual(len(self.body.said), 10)

    def test_a_mail_mid_exchange_waits_then_wakes_it(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 3)
        m.tick()
        m.seen_bus = True
        self.memory.turn("him", "tell me about your day", ts=BASE + 5)
        self.memory.turn("you", "Quiet. I read a little.", ts=BASE + 8)
        self.now[0] = BASE + 12
        m.pending.append({"kind": "mail", "ts": self.now[0], "detail": {"from": "a shop"}})
        self.assertIsNone(m.tick())
        self.assertEqual(len(m.pending), 1)                  # kept, not dropped
        self.now[0] = BASE + 8 + attention_mod.HOLD_LULL_S + 1
        self.assertEqual(m.tick(), "thought")
        self.assertIn("mail", self.body.seen[-1][1]["content"])

    def test_his_stop_is_thought_about_at_once_even_mid_exchange(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 3)
        m.tick()
        self.memory.turn("him", "tell me about your day", ts=BASE + 5)
        self.now[0] = BASE + 8
        m.pending += [{"kind": "mail", "ts": self.now[0], "detail": {}},
                      {"kind": "stopped", "ts": self.now[0], "detail": {}}]
        self.assertEqual(m.tick(), "thought")

    def test_while_he_talks_the_most_pressing_events_are_the_ones_shown(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 2)
        m.tick()
        m.seen_bus = True
        self.now[0] = BASE + 10
        m.pending += [{"kind": "new_person", "ts": self.now[0], "detail": {"person": "face_9",
                                                                         "introduced": True}}]
        m.pending += [{"kind": "room_scanned", "ts": self.now[0], "detail": {"n": i}} for i in range(5)]
        m.pending.append({"kind": "reply", "ts": self.now[0], "detail": {"text": "who is that?"}})
        m.tick()
        user = self.body.seen[-1][1]["content"]
        self.assertIn("new_person", user)
        self.assertEqual(user.count("room_scanned"), mind_mod.TALK_EVENTS - 1)

    def test_its_focus_follows_the_conversation_and_comes_back(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 3)
        m.tick()
        self.assertEqual(m.attention.focus()["kind"], "own")
        m.seen_bus = True
        self.body.events_out.append({"seq": 1, "ts": BASE + 5, "kind": "reply",
                                     "detail": {"text": "hello V"}})
        self.now[0] = BASE + 6
        m.tick()
        self.assertEqual(m.attention.focus()["kind"], "conversation")
        self.now[0] = BASE + 6 + mind_mod.CONVO_GAP_S + 60
        m.next_think = 0
        m.tick()
        self.assertEqual(m.attention.focus()["kind"], "own")


if __name__ == "__main__":
    unittest.main()
