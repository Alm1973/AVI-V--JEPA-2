"""What wakes V and what never does (2026-11-11). Its own line finishing (`avi_said`)
cost the dev mind a model call after every reply, because a saved `ignore` list from
before `avi_said` existed never picked up the newer quiet defaults."""
import unittest

from tests.test_mind import BASE, Base, _calls, mind_mod, np

OLD_LIST = ["away", "eyes_closed", "eyes_opened", "learned_decoy", "mind_note", "yawn"]


@unittest.skipIf(np is None, "needs numpy")
class OwnEcho(Base):
    def woken(self, m, kind, seq=1, **detail):
        self.body.events_out.append({"seq": seq, "ts": self.now[0], "kind": kind, "detail": detail})
        return m.tick()

    def old_mind(self, replies=()):
        """A mind whose saved list predates avi_said, as the dev mind's did."""
        self.memory.put("ignore", OLD_LIST)
        m = self.mind([_calls(("wait", {"minutes": 600}))] + list(replies))
        m.tick()
        m.seen_bus = True
        return m

    def test_its_own_line_finishing_costs_no_thought_even_with_an_old_saved_list(self):
        m = self.old_mind()
        self.assertNotIn("avi_said", m.ignore)                # the old list really lacks it
        self.now[0] = BASE + 100
        self.assertIsNone(self.woken(m, "avi_said", text="Half past nine."))
        self.assertEqual(m.pending, [])
        self.assertEqual(len(self.body.seen), 1)              # no model call

    def test_the_line_is_still_kept_as_a_turn_of_the_conversation(self):
        m = self.old_mind()
        self.now[0] = BASE + 100
        self.woken(m, "avi_said", text="Half past nine.")
        turns = self.memory.conversation(self.now[0])
        self.assertEqual([(t["who"], t["text"]) for t in turns], [("you", "Half past nine.")])

    def test_it_cannot_be_turned_back_into_a_wake(self):
        m = self.old_mind()
        m.plan_wait(600, notice=["avi_said", "arrived"])
        self.assertNotIn("arrived", m.ignore)
        self.now[0] = BASE + 100
        self.assertIsNone(self.woken(m, "avi_said", text="Half past nine."))

    def test_the_wakes_that_matter_still_wake_it(self):
        m = self.old_mind([_calls(("wait", {"minutes": 600}))] * 6)
        for i, (kind, detail) in enumerate((
                ("avi_unsaid", {"text": "Half past nine.", "why": "not played"}),   # a line that failed
                ("reply", {"text": "what time is it?"}),
                ("stopped", {}),
                ("new_person", {"person": "face_4", "introduced": True}),
                ("arrived", {}),
                ("looked_at_avi", {}))):                       # V's own list decides this one
            self.now[0] = BASE + 1000 * (i + 1)
            self.assertEqual(self.woken(m, kind, seq=i + 1, **detail), "thought", kind)

    def test_what_it_chose_to_ignore_is_still_ignored(self):
        m = self.old_mind()
        self.now[0] = BASE + 100
        self.assertIsNone(self.woken(m, "yawn"))


@unittest.skipIf(np is None, "needs numpy")
class NewDefaults(Base):
    def test_a_new_memory_starts_from_the_defaults_and_remembers_which(self):
        m = self.mind()
        self.assertEqual(m.ignore, set(mind_mod.QUIET_EVENTS))
        self.assertEqual(self.memory.get("quiet_known"), sorted(mind_mod.QUIET_EVENTS))

    def test_an_old_memory_keeps_its_own_list_the_first_time(self):
        """What V chose to notice can't be told from what merely predates a default, so
        nothing is forced on it; only avi_said is handled, by never waking."""
        self.memory.put("ignore", OLD_LIST)
        m = self.mind()
        self.assertEqual(m.ignore, set(OLD_LIST))
        self.assertEqual(self.memory.get("quiet_known"), sorted(mind_mod.QUIET_EVENTS))

    def test_a_default_added_later_is_applied_once_and_can_then_be_noticed(self):
        self.memory.put("ignore", OLD_LIST)
        self.memory.put("quiet_known", [e for e in mind_mod.QUIET_EVENTS if e != "room_darker"])
        m = self.mind()
        self.assertIn("room_darker", m.ignore)
        self.assertNotIn("looked_at_avi", m.ignore)            # an older one: left as V had it
        m.plan_wait(60, notice=["room_darker"])
        again = self.mind()
        self.assertNotIn("room_darker", again.ignore)          # V's choice outlasts a restart


if __name__ == "__main__":
    unittest.main()
