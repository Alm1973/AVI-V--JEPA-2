"""V's own plans and good moments (he asked, 2026-11-05): things saved to tell him when
he sits down, not as he walks out; plans at a time, like a reminder before his test;
the start of his day, for its plan for him; and what keeps going wrong for it, so it can
offer to have it fixed."""
import json
import unittest

from tests.test_mind import BASE, Base, _calls, mind_mod, np


@unittest.skipIf(np is None, "needs numpy")
class Plans(Base):
    def test_a_plan_at_a_time_wakes_it_then_once(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))])
        m.tick()
        at = mind_mod.time.strftime("%Y-%m-%d %H:%M", mind_mod.time.localtime(BASE + 3600))
        out = json.loads(m.tools.run("plan", {"text": "remind him about the history test",
                                              "at": at}))
        self.assertTrue(out["planned"])
        self.now[0] = BASE + 3700
        self.body.replies.append(_calls(("wait", {"minutes": 600})))
        m.tick()
        self.assertIn("remind him about the history test", self.body.seen[-1][1]["content"])
        self.assertEqual(m.plans.words(), [])                   # taken off once due

    def test_what_it_saved_comes_out_when_he_sits_down(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))])
        m.tick()
        m.tools.run("plan", {"text": "his Purdue essay is 80 words over",
                             "when_he_sits_down": True})
        self.body.state_now.update(faces=1, here_since=BASE)
        self.body.replies.append(_calls(("wait", {"minutes": 600})))
        m.tick()                                   # sat down only just now: not yet
        self.now[0] = BASE + mind_mod.SAT_DOWN_S + 1
        m.tick()
        user = self.body.seen[-1][1]["content"]
        self.assertIn("sat_down", user)
        self.assertIn("80 words over", user)

    def test_lying_in_bed_isnt_sitting_down(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))])
        m.tick()
        m.tools.run("plan", {"text": "x", "when_he_sits_down": True})
        self.body.state_now.update(faces=1, here_since=BASE, lying=True)
        seen = len(self.body.seen)
        for dt in (1, mind_mod.SAT_DOWN_S + 5, mind_mod.SAT_DOWN_S + 60):
            self.now[0] = BASE + dt
            m.tick()
        self.assertEqual(len(self.body.seen), seen)

    def test_a_plan_needs_a_time_or_his_desk(self):
        m = self.mind()
        self.assertIn("error", json.loads(m.tools.run("plan", {"text": "x"})))
        self.assertIn("error", json.loads(m.tools.run("plan", {"text": "x", "at": "friday"})))
        pid = json.loads(m.tools.run("plan", {"text": "x", "when_he_sits_down": True}))["id"]
        self.assertTrue(json.loads(m.tools.run("plan", {"done": pid}))["done"])
        self.assertEqual(m.plans.words(), [])


@unittest.skipIf(np is None, "needs numpy")
class HisDay(Base):
    def test_his_day_starts_when_he_is_up_after_a_night(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 3)
        self.body.state_now.update(faces=1, here_since=BASE)
        m.tick()                                         # first sight ever: no new_day
        self.assertFalse(any(e["kind"] == "new_day" for e in m.pending))
        self.now[0] = BASE + 9 * 3600                    # a night later
        self.body.state_now.update(here_since=self.now[0])
        m.tick()
        self.assertTrue(any("new_day" in str(s[1]["content"]) for s in self.body.seen))

    def test_up_late_at_the_desk_isnt_a_new_day(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 10)
        self.body.state_now.update(faces=1, here_since=BASE)
        for minute in range(0, 300, 5):                   # five hours without a break
            self.now[0] = BASE + minute * 60
            m.tick()
        self.assertFalse(any("new_day" in str(s[1]["content"]) for s in self.body.seen))


@unittest.skipIf(np is None, "needs numpy")
class WhatWentWrong(Base):
    def test_it_sees_what_keeps_failing(self):
        m = self.mind()
        for _ in range(3):
            m.note_trouble("robot", {"name": "look_at", "args": {"target": "Shaurya"}},
                           'ok {"target": "Shaurya", "looked": false}')
        m.note_trouble("say", {"text": "hi"}, "not said: you just spoke")   # not a failure
        lines = m.troubles(5)
        self.assertEqual(len(lines), 1)
        self.assertIn("robot look_at", lines[0])
        self.assertIn("3 times", lines[0])

    def test_and_forgets_it_after_a_while(self):
        m = self.mind()
        m.note_trouble("look", {"question": "q"}, "failed: no frame")
        self.now[0] = BASE + mind_mod.TROUBLE_S + 1
        self.assertEqual(m.troubles(5), [])


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(np is None, "needs numpy")
class EmailingHim(Base):
    def test_an_address_heard_aloud_is_never_used(self):
        # "Jordan S. Example 42 at gmail" went to Gmail as an address (2026-11-05).
        m = self.mind()
        out = m.tools.run("email_send", {"to": "Jordan S. Example 42@gmail.com",
                                         "subject": "s", "body": "b"})
        self.assertTrue(out.startswith("not sent"), out)

    def test_him_means_his_own_gmail(self):
        m = self.mind()
        sent = []
        m.tools.google.run = lambda action, **kw: "shaurya@example.com" if action == "me" else ""
        m.tools.mail.send = lambda to, subject, body: sent.append(to) or "sent"
        m.tools.run("email_send", {"to": "him", "subject": "s", "body": "b"})
        self.assertEqual(sent, ["shaurya@example.com"])

    def test_the_address_he_gave_comes_first(self):
        m = self.mind()
        sent = []
        self.memory.put("his_email", "his@example.com")
        m.tools.google.run = lambda action, **kw: "avi@example.com"
        m.tools.mail.send = lambda to, subject, body: sent.append(to) or "sent"
        m.tools.run("email_send", {"to": "him", "subject": "s", "body": "b"})
        self.assertEqual(sent, ["his@example.com"])


@unittest.skipIf(np is None, "needs numpy")
class Talking(Base):
    def test_it_looks_before_it_says_it_cant_see(self):
        # "I looked, and the camera doesn't show your bed from here", without turning
        # (2026-11-05). He was very angry.
        m = self.mind()
        out = m.tools.run("say", {"text": "The camera doesn't show your bed from here."})
        self.assertTrue(out.startswith("not said"), out)
        self.assertEqual(self.body.said, [])
        m.tools.run("robot", {"name": "look_at", "args": {"target": "bed"}})
        m.tools.run("say", {"text": "I looked all round and I can't see your bed."})
        self.assertEqual(len(self.body.said), 1)

    def test_it_talks_in_a_sentence_or_two(self):
        m = self.mind()
        out = m.tools.run("say", {"text": " ".join(["word"] * 60)})
        self.assertTrue(out.startswith("not said"), out)
        m.tools.run("say", {"text": "Sure, I'll do that now."})
        self.assertEqual(self.body.said, ["Sure, I'll do that now."])


@unittest.skipIf(np is None, "needs numpy")
class NotAboutItself(Base):
    def test_it_doesnt_go_on_about_its_own_lines(self):
        m = self.mind()
        for line in ("Sorry, my last few lines got cut off.", "My lines came out garbled earlier.",
                     "Sorry about that last line, it didn't fit what you said.",
                     "I cut myself off there.", "Sorry my last lines came out tangled.",
                     "Sorry about the odd messages earlier, I got a bit muddled.",
                     "Sorry, I've been rambling this morning.",
                     "I've been bouncing between asleep and awake."):
            self.assertTrue(m.tools.run("say", {"text": line}).startswith("not said"), line)
        for line in ("You got cut off, could you say that again?", "I lost that, say it again?",
                     "Your essay's last line is great.", "That's an odd one, what's it for?"):
            self.assertFalse(m.tools.run("say", {"text": line}).startswith("not said"), line)
