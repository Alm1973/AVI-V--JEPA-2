"""The wake-up alarm he asked for (2026-11-03): at 6:30 it says the reminder, shakes and
keeps at it until the camera sees him get up, as a background job, and he can end it
by voice or gesture. Alarms are kept in memory so a restart overnight can't lose one."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.test_mind import BASE, FakeBody, Memory, Skills, mind_mod, np, state_mod

HOME = Path(__file__).resolve().parent.parent / "avi_home"
SKILL = HOME / "skills" / "wake_alarm"
# Imported in isolation, like test_mind: AVI's home has top-level names (memory, skill)
# that other parts of the repo use too.
_OURS = ("alarms", "skill")
_saved = {k: sys.modules.pop(k) for k in _OURS if k in sys.modules}
sys.path[:0] = [str(HOME), str(SKILL)]
try:
    import alarms as alarms_mod
    import skill as wake
finally:
    sys.path.remove(str(HOME))
    sys.path.remove(str(SKILL))
    for _k in _OURS:
        sys.modules.pop(_k, None)
    sys.modules.update(_saved)

LYING = {"faces": 1, "last_seen": 0, "lying": True, "view": "elsewhere", "now": 0}
UP = dict(LYING, lying=False)
SEATED = {"faces": 1, "last_seen": 0, "lying": False, "view": "his chair", "now": 0}
EMPTY = {"faces": 0, "last_seen": None, "lying": False, "view": "his chair", "now": 0}
MOVING = dict(EMPTY, view="moving")


class Body:
    def __init__(self, states, events=(), said_ok=True):
        self.states, self.evs, self.said, self.moves = list(states), list(events), [], []
        self.said_ok = said_ok
        self.reads = 0

    def events(self, after):
        evs = [e for e in self.evs if e["seq"] > after]
        return {"events": evs, "head": max([after] + [e["seq"] for e in self.evs])}

    def say(self, text):
        self.said.append(text)
        return {"said": self.said_ok}

    def tool(self, name, args=None):
        self.moves.append((name, args))
        return {"ok": True}

    def state(self):
        self.reads += 1
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


def ring(body, **args):
    t = [0.0]

    def sleep(s):
        t[0] += s

    args.setdefault("text", "time to get up")
    return wake.alarm(body, args, clock=lambda: t[0], sleep=sleep)


class Watching(unittest.TestCase):
    def test_lying_then_upright_is_up(self):
        w = wake.Watch(upright_s=3)
        self.assertIsNone(w.look(LYING, 1))
        self.assertIsNone(w.look(UP, 1))
        self.assertIsNone(w.look(UP, 1))
        self.assertEqual(w.look(UP, 1), "the camera saw him get up")

    def test_a_turn_over_in_bed_is_not_up(self):
        w = wake.Watch(upright_s=3)
        for s in (LYING, UP, LYING, UP, LYING):
            self.assertIsNone(w.look(s, 1))

    def test_seated_at_the_desk_then_gone_is_up(self):
        w = wake.Watch(gone_s=20)
        self.assertIsNone(w.look(SEATED, 1))
        for _ in range(19):
            self.assertIsNone(w.look(EMPTY, 1))
        self.assertEqual(w.look(EMPTY, 1), "the camera saw him leave")

    def test_a_face_lost_in_bed_takes_longer_to_count_as_gone(self):
        """Seen lying, then no face: in the dark or in a pillow that is far more often a
        missed face than him getting up, and ending early is the worst mistake."""
        w = wake.Watch(gone_s=20, gone_lying_s=60)
        self.assertIsNone(w.look(LYING, 1))
        for _ in range(59):
            self.assertIsNone(w.look(EMPTY, 1))
        self.assertEqual(w.look(EMPTY, 1), "the camera saw him leave")

    def test_lying_by_default_waits_a_minute(self):
        w = wake.Watch()
        w.look(LYING, 1)
        for _ in range(int(wake.GONE_LYING_S) - 1):
            self.assertIsNone(w.look(EMPTY, 1))
        self.assertGreater(wake.GONE_LYING_S, wake.GONE_S)

    def test_nobody_ever_seen_is_never_up(self):
        """In the dark, or the camera pointed away, nothing it sees means he got up."""
        w = wake.Watch(gone_s=20)
        for _ in range(100):
            self.assertIsNone(w.look(EMPTY, 1))

    def test_a_moving_camera_says_nothing(self):
        w = wake.Watch(gone_s=2)
        w.look(SEATED, 1)
        for _ in range(10):
            self.assertIsNone(w.look(MOVING, 1))
        self.assertEqual(w.unseen_s, 0.0)

    def test_last_seen_counts_when_no_face(self):
        w = wake.Watch(gone_s=2)
        w.look(dict(EMPTY, now=100, last_seen=99.5), 1)
        self.assertTrue(w.seen_ever)


class Ringing(unittest.TestCase):
    def test_says_the_reminder_then_keeps_shaking_until_he_is_up(self):
        b = Body([LYING] * 30 + [UP])
        out = ring(b, watch_s=10)
        self.assertEqual(out["why"], "the camera saw him get up")
        self.assertEqual(b.moves[0], ("wake", None))     # asleep mode would mute it
        self.assertEqual(b.said[0], "Reminder: time to get up.")
        self.assertGreaterEqual(out["rounds"], 3)
        moves = [a["name"] for n, a in b.moves if n == "play_emotion"]
        self.assertEqual(len(moves), out["rounds"])
        self.assertEqual(set(moves), {"shake", "excited_wiggle"})
        self.assertEqual(b.said[-1], "Good, you're up. Have a good day.")

    def test_leaving_the_desk_ends_it(self):
        b = Body([SEATED] * 5 + [EMPTY])
        self.assertEqual(ring(b, watch_s=10, gone_s=20)["why"], "the camera saw him leave")

    def test_his_words_end_it(self):
        b = Body([LYING])
        orig, calls = b.events, [0]

        def events(after):
            calls[0] += 1
            if calls[0] == 4:
                b.evs.append({"seq": 9, "kind": "reply", "detail": {"text": "Okay, I'm up"}})
            return orig(after)
        b.events = events
        out = ring(b)
        self.assertIn("I'm up", out["why"])
        self.assertNotIn("Good, you're up. Have a good day.", b.said)

    def test_open_palm_or_thumbs_up_ends_it(self):
        for name in ("Open_Palm", "Thumb_Up"):
            b = Body([LYING])
            orig, calls = b.events, [0]

            def events(after, b=b, orig=orig, calls=calls, name=name):
                calls[0] += 1
                if calls[0] == 3:
                    b.evs.append({"seq": 1, "kind": "gesture", "detail": {"name": name}})
                return orig(after)
            b.events = events
            self.assertEqual(ring(b)["why"], f"he showed {name}")

    def test_his_stop_ends_it(self):
        b = Body([LYING])
        orig, calls = b.events, [0]

        def events(after):
            calls[0] += 1
            if calls[0] == 2:
                b.evs.append({"seq": 1, "kind": "stopped", "detail": {"why": "stop word"}})
            return orig(after)
        b.events = events
        self.assertEqual(ring(b)["why"], "he stopped it")

    def test_events_from_before_it_rang_dont_end_it(self):
        b = Body([LYING] * 3 + [UP],
                 events=[{"seq": 3, "kind": "reply", "detail": {"text": "stop"}}])
        self.assertEqual(ring(b, watch_s=10)["why"], "the camera saw him get up")

    def test_its_own_words_dont_end_it(self):
        for words in wake.NUDGES + ("Reminder: time to get up.",):
            self.assertIsNone(wake.ENDS.search(words), words)

    def test_gives_up_after_max_min_if_it_never_sees_him(self):
        b = Body([EMPTY])
        out = ring(b, max_min=2)
        self.assertEqual(out["why"], "ran out of time without seeing him get up")
        self.assertFalse(out["seen_him"])
        self.assertGreater(out["rounds"], 3)

    def test_every_s_starts_a_round_on_the_clock(self):
        b = Body([EMPTY])
        t = [0.0]
        starts = []
        say = b.say

        def timed(text):
            starts.append(t[0])
            t[0] += 4.0                         # speaking takes time too
            return say(text)
        b.say = timed

        def sleep(s):
            t[0] += s
        wake.alarm(b, {"say": "up", "every_s": 30, "max_min": 3},
                   clock=lambda: t[0], sleep=sleep)
        gaps = [round(y - x) for x, y in zip(starts, starts[1:])]
        self.assertEqual(set(gaps), {30})
        self.assertEqual(set(b.said), {"up"})

    def test_blind_min_only_counts_when_it_never_saw_him(self):
        out = ring(Body([SEATED]), blind_min=1, max_min=3, every_s=30)
        self.assertEqual(out["why"], "ran out of time without seeing him get up")
        self.assertTrue(out["seen_him"])
        out = ring(Body([EMPTY]), blind_min=1, max_min=3, every_s=30)
        self.assertIn("never saw him", out["why"])
        self.assertEqual(out["rounds"], 2)

    def test_without_the_new_args_it_rings_as_before(self):
        b = Body([EMPTY])
        ring(b, max_min=1)
        self.assertEqual(b.said[0], "Reminder: time to get up.")
        self.assertEqual(b.said[1], wake.NUDGES[0])

    def test_counts_rounds_it_couldnt_say(self):
        b = Body([EMPTY], said_ok=False)
        self.assertGreater(ring(b, max_min=1)["unheard"], 0)


class ShippedSkill(unittest.TestCase):
    def test_it_passes_its_own_test_as_a_skill(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copy(HOME / "body.py", d)
            s = Skills(os.path.join(d, "skills"))
            ok, why = s.make("wake_alarm", "x", (SKILL / "skill.py").read_text(),
                             (SKILL / "test_skill.py").read_text())
            self.assertTrue(ok, why)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_it_runs_as_a_real_job_against_the_body(self):
        """The whole path: its own process, the body's HTTP door, his camera state."""
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlparse
        sys.path.insert(0, str(HOME))
        try:
            import jobs as jobs_mod
        finally:
            sys.path.remove(str(HOME))
        seen = {"said": [], "tools": [], "reads": 0}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                u = urlparse(self.path)
                if u.path == "/events":
                    return self._send({"events": [], "head": int(parse_qs(u.query)["after"][0])})
                seen["reads"] += 1
                st = LYING if seen["reads"] < 3 else UP
                self._send(dict(st, now=time.time(), last_seen=time.time()))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/say":
                    seen["said"].append(body["text"])
                    return self._send({"said": True})
                seen["tools"].append(body["name"])
                self._send({"ok": True})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        d = tempfile.mkdtemp()
        try:
            shutil.copy(HOME / "body.py", d)
            shutil.copytree(SKILL, os.path.join(d, "skills", "wake_alarm"))
            jobs = jobs_mod.Jobs(os.path.join(d, "jobs"), Skills(os.path.join(d, "skills")), d)
            ok, out = jobs.start("wake_alarm", {
                "text": "time to get up", "watch_s": 1, "upright_s": 1, "max_min": 1,
                "body": f"http://127.0.0.1:{server.server_address[1]}"})
            self.assertTrue(ok, out)
            done, end = [], time.time() + 30
            while not done and time.time() < end:
                done = jobs.take_ended()
                time.sleep(0.1)
            self.assertTrue(done and done[0]["ok"], done)
            self.assertIn("the camera saw him get up", done[0]["said"])
            self.assertEqual(seen["said"][0], "Reminder: time to get up.")
            self.assertEqual(seen["tools"][:2], ["wake", "play_emotion"])
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(d, ignore_errors=True)

    def test_its_home_lists_it(self):
        s = Skills(str(HOME / "skills"))
        self.assertIn("wake_alarm", s.names())


class AlarmList(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.now = [1000.0]
        self.memory = Memory(":memory:", clock=lambda: self.now[0])

    def tearDown(self):
        self.memory.close()
        shutil.rmtree(self.home, ignore_errors=True)

    def alarms(self):
        return alarms_mod.Alarms(self.home, self.memory, clock=lambda: self.now[0])

    def seed(self, rows):
        with open(os.path.join(self.home, alarms_mod.FILE), "w") as f:
            json.dump(rows, f)

    def test_tomorrows_alarm_is_set_for_630(self):
        rows = json.loads((HOME / alarms_mod.FILE).read_text())
        wake_row = [r for r in rows if r["skill"] == "wake_alarm"][0]
        t = time.localtime(alarms_mod.when(wake_row["at"]))
        self.assertEqual((t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min),
                         (2026, 11, 5, 6, 30))
        a = wake_row["args"]
        self.assertEqual(a["say"], "Wake up, Shaurya. It's 6:30.")
        self.assertEqual(a["moves"], ["wave"])
        self.assertEqual((a["every_s"], a["blind_min"]), (30, 20))

    def test_thursdays_alarm_as_set_yells_every_30s_and_stops_blind_at_20_min(self):
        """2026-11-04: "keep yelling at me to wake up until I get out of my bed"."""
        rows = json.loads((HOME / alarms_mod.FILE).read_text())
        args = dict([r for r in rows if r["skill"] == "wake_alarm"][0]["args"])
        b = Body([EMPTY])                     # the camera can't see the bed
        out = ring(b, **args)
        self.assertEqual(out["why"], "never saw him on camera, so it stopped after its set repeats")
        self.assertEqual(out["rounds"], 40)   # 20 minutes, one every 30 s
        self.assertEqual(set(b.said), {"Wake up, Shaurya. It's 6:30."})
        self.assertEqual({a["name"] for n, a in b.moves if n == "play_emotion"}, {"wave"})
        self.assertIsNone(wake.ENDS.search(args["say"]))
        # Seen in bed, it keeps going past 20 minutes until he gets up.
        b = Body([LYING] * 1800 + [UP])
        out = ring(b, **args)
        self.assertEqual(out["why"], "the camera saw him get up")
        self.assertGreater(out["rounds"], 40)
        self.assertEqual(b.said[-1], "Good, you're up. Have a good day.")

    def test_a_seeded_alarm_rings_once_even_if_pushed_again(self):
        self.seed([{"id": "a", "at": 2000, "args": {"text": "up"}}])
        a = self.alarms()
        self.assertEqual(a.take_due(), [])
        self.now[0] = 2001
        due = a.take_due()
        self.assertEqual([(x["id"], x["skill"], late) for x, late in due],
                         [("a", "wake_alarm", False)])
        self.assertEqual(self.alarms().take_due(), [])      # a restart reads the file again

    def test_late_alarms_are_flagged_not_rung(self):
        self.seed([{"id": "a", "at": 2000}])
        a = self.alarms()
        self.now[0] = 2000 + alarms_mod.LATE_S + 1
        self.assertTrue(a.take_due()[0][1])

    def test_add_and_cancel(self):
        a = self.alarms()
        alarm = a.add(5000, "wake_alarm", {"text": "x"})
        self.assertEqual(len(a.words()), 1)
        self.assertEqual(a.cancel(alarm["id"]), 1)
        a.add(5000)
        a.add(6000)
        self.assertEqual(a.cancel(), 2)

    def test_a_bad_file_is_ignored(self):
        with open(os.path.join(self.home, alarms_mod.FILE), "w") as f:
            f.write("not json")
        self.assertEqual(self.alarms().words(), [])


@unittest.skipIf(np is None, "needs numpy")
class MindRingsIt(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        shutil.copy(HOME / "prompt.md", self.dir)
        shutil.copytree(SKILL, os.path.join(self.dir, "skills", "wake_alarm"))
        self.now = [BASE]
        self.memory = Memory(":memory:", clock=lambda: self.now[0])
        self.body = FakeBody()
        self.m = mind_mod.Mind(self.body, self.memory, self.dir, clock=lambda: self.now[0],
                               sleep=lambda s: None, log=lambda m: None)
        self.started = []
        self.m.jobs.start = lambda name, args=None: (self.started.append((name, args)) or
                                                     (True, f"started job {name}"))

    def tearDown(self):
        self.memory.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_job_starts_on_time_without_a_thought(self):
        self.m.alarms.add(BASE + 60, "wake_alarm", {"text": "get up"})
        self.m.ring_alarms(self.now[0])
        self.assertEqual(self.started, [])
        self.now[0] = BASE + 61
        self.m.ring_alarms(self.now[0])
        self.assertEqual(self.started, [("wake_alarm", {"text": "get up"})])
        self.assertEqual(self.m.pending, [])
        self.m.ring_alarms(self.now[0])
        self.assertEqual(len(self.started), 1)

    def test_it_survives_a_restart(self):
        self.m.alarms.add(BASE + 60, "wake_alarm", {"text": "get up"})
        again = mind_mod.Mind(self.body, self.memory, self.dir, clock=lambda: self.now[0],
                              sleep=lambda s: None, log=lambda m: None)
        self.assertEqual(len(again.alarms.words()), 1)

    def test_set_alarm_tool(self):
        out = self.m.tools.t_set_alarm(at="2026-11-04 06:30", args={"text": "up"})
        self.assertTrue(out.startswith("set wake_alarm-"), out)
        self.assertIn("2026-11-04 06:30", self.m.alarms.words()[0])
        self.assertIn("no skill", self.m.tools.t_set_alarm(at="2026-11-04 06:30", skill="nope"))
        self.assertIn("YYYY", self.m.tools.t_set_alarm(at="tomorrow"))
        self.assertEqual(self.m.tools.t_set_alarm(), "cancelled 1")

    def test_a_failed_start_wakes_a_thought(self):
        self.m.jobs.start = lambda name, args=None: (False, "4 jobs are running already")
        self.m.alarms.add(BASE - 1)
        self.m.ring_alarms(self.now[0])
        self.assertEqual(self.m.pending[0]["kind"], "alarm_failed")

    def test_the_alarm_shows_in_its_context(self):
        self.m.alarms.add(BASE + 3600, "wake_alarm", {"text": "get up"})
        self.m.state = self.body.state()
        text = self.m.context("your check-in",
                              state_mod.features(self.m.state, self.m.memory_view()))
        self.assertIn("Alarms set", text if isinstance(text, str) else json.dumps(text))


if __name__ == "__main__":
    unittest.main()
