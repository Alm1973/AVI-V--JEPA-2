"""The brief: what's worth telling him when he says hi (avi_home/brief.py)."""
import json
import sys
import time
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "avi_home")]
import brief as B                                                   # noqa: E402
import tools as tools_mod                                           # noqa: E402


class Memory:
    def __init__(self):
        self.kv = {}

    def get(self, k, default=None):
        return self.kv.get(k, default)

    def put(self, k, v):
        self.kv[k] = json.loads(json.dumps(v))


class Google:
    def __init__(self, ready=True):
        self.ok = ready
        self.calls = []

    def ready(self):
        return self.ok

    def run(self, action, **kw):
        self.calls.append(action)
        if action == "calendar":
            return json.dumps([{"what": "Physics test", "start": "2026-11-09T09:00:00-06:00",
                                "where": "Room 12"}])
        return json.dumps([{"id": "m1", "from": "Coach Lee <lee@school.org>",
                            "subject": "Practice moved to 4"}])


NOW = time.mktime((2026, 11, 8, 17, 0, 0, 0, 0, -1))


class BriefTest(unittest.TestCase):
    def setUp(self):
        self.now = [NOW]
        self.m, self.g = Memory(), Google()
        self.b = B.Brief(self.m, self.g, clock=lambda: self.now[0])

    def test_it_keeps_his_next_event_and_new_mail(self):
        self.assertTrue(self.b.refresh())
        self.assertEqual(self.b.words(), ["Physics test (tomorrow 09:00) at Room 12",
                                          "email from Coach Lee: Practice moved to 4"])

    def test_it_refreshes_only_every_half_hour(self):
        self.b.refresh()
        self.assertFalse(self.b.refresh())
        self.now[0] += B.BRIEF_EVERY_S
        self.assertTrue(self.b.refresh())
        self.assertEqual(self.g.calls.count("calendar"), 2)

    def test_a_thing_is_offered_twice_then_rests(self):
        self.b.refresh()
        self.assertEqual(len(self.b.words()), 2)
        self.assertEqual(len(self.b.words()), 2)
        self.assertEqual(self.b.words(), [])
        self.now[0] += B.TOLD_FOR_S + 1
        self.assertEqual(len(self.b.words()), 2)

    def test_without_google_it_does_nothing(self):
        b = B.Brief(self.m, Google(ready=False), clock=lambda: NOW)
        self.assertFalse(b.refresh())
        self.assertEqual(b.words(), [])

    def test_greetings(self):
        for t in ("Hey", "hi V", "What's up", "I'm back", "Good morning", "how's it going?"):
            self.assertTrue(B.GREETING.search(t), t)
        for t in ("Look at my bed", "Can you wake me at 7", "Heyday is a word"):
            self.assertFalse(B.GREETING.search(t), t)


class NoGenericOffers(unittest.TestCase):
    def test_asking_what_he_needs_is_refused(self):
        for t in ("Hey! What can I do for you?", "Anything you want me to do this evening?",
                  "I'm here if you need anything.", "Did you need something?",
                  "Just keeping an eye on the desk. Anything you need?",
                  "Ah, okay. I'm here if you want anything."):
            self.assertTrue(tools_mod.GENERIC_OFFER.search(t), t)
        for t in ("Hey! Your physics test is tomorrow at 9.", "Hi, welcome back.",
                  "What's up?", "Do you need the lights on? I can't do that yet."):
            self.assertFalse(tools_mod.GENERIC_OFFER.search(t), t)


if __name__ == "__main__":
    unittest.main()
