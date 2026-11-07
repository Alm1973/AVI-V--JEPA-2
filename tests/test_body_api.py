"""The door between AVI's mind and its body, with no hardware and no keys."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot import body_api as B                              # noqa: E402
from avi_bot.brain import providers as P                       # noqa: E402


def chain(send=None, per_day=1000):
    env = {"GROQ_API_KEY": "x"}
    return P.Chain(chain=[("groq", "u", "m", per_day, 30)],
                   send=send or (lambda *a: {"choices": [{"message": {"content": "ok"}}],
                                             "usage": {"total_tokens": 1000}}),
                   env=env)


class ThinkingTest(unittest.TestCase):
    def test_tokens_run_out_before_requests(self):
        c = chain()
        t = B.Thinking(c)
        full = t.left()["thoughts_left"]
        self.assertEqual(full, int(B.TOKENS_PER_DAY["groq"] / B.TOKENS_PER_THOUGHT))
        t.note("groq", 150000)
        self.assertLess(t.left()["thoughts_left"], full)

    def test_a_provider_with_no_key_counts_for_nothing(self):
        c = P.Chain(chain=[("groq", "u", "m", 1000, 30)], env={})
        self.assertEqual(B.Thinking(c).left()["thoughts_left"], 0)

    def test_a_new_day_resets_it(self):
        day = ["2026-10-31"]
        t = B.Thinking(chain(), today=lambda: day[0])
        t.note("groq", 200000)
        self.assertEqual(t.left()["thoughts_left"], 0)
        day[0] = "2026-11-01"
        self.assertGreater(t.left()["thoughts_left"], 0)

    def test_it_survives_a_restart_the_same_day(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.json")
            t = B.Thinking(chain(), path=path, today=lambda: "d")
            t.note("groq", 5000)
            again = B.Thinking(chain(), path=path, today=lambda: "d")
            self.assertEqual(again.tokens, {"groq": 5000})
            self.assertEqual(again.thoughts, 1)
            other = B.Thinking(chain(), path=path, today=lambda: "next")
            self.assertEqual(other.left()["used_today"], 0)

    def test_a_cooling_provider_counts_for_nothing(self):
        c = chain()
        c.cool_until["groq"] = 1e12
        self.assertEqual(B.Thinking(c).left()["thoughts_left"], 0)


class SayWithAMove(unittest.TestCase):
    def test_the_move_reaches_the_body(self):
        got = []
        api = B.API({"say": lambda text, move=None: got.append((text, move)) or {"said": True}})
        api.post("/say", {"text": "on it", "move": "nod"})
        api.post("/say", {"text": "hi"})
        self.assertEqual(got, [("on it", "nod"), ("hi", None)])


class ThinkTest(unittest.TestCase):
    def test_a_reply_with_no_answer_tries_the_next_model(self):
        c = P.Chain(chain=[("groq", "u", "m", 1000, 30), ("groq-qwen", "u", "m", 1000, 30)],
                    send=lambda name, *a: ({"error": {"message": "x"}} if name == "groq"
                                           else {"choices": [{"message": {"content": "ok"}}]}),
                    env={"GROQ_API_KEY": "x"})
        self.assertEqual(c.ask([{"role": "user", "content": "hi"}])[0], "groq-qwen")

    def test_a_thought_goes_through_and_is_counted(self):
        c = chain()
        t = B.Thinking(c)
        out = B.think(c, t, [{"role": "user", "content": "hi"}])
        self.assertEqual(out["provider"], "groq")
        self.assertEqual(t.left()["used_today"], 1)
        self.assertEqual(t.tokens["groq"], 1000)

    def test_his_commands_keep_the_last_thoughts(self):
        c = chain()
        t = B.Thinking(c)
        t.note("groq", B.TOKENS_PER_DAY["groq"]
               - B.RESERVE_THOUGHTS * B.TOKENS_PER_THOUGHT)
        out = B.think(c, t, [])
        self.assertEqual(out["error"], "budget")

    def test_a_dead_chain_is_an_answer_not_a_crash(self):
        def boom(*a):
            raise P.ProviderError("groq", "HTTP 500")
        c = chain(send=boom)
        out = B.think(c, B.Thinking(c), [])
        self.assertEqual(out["error"], "provider")

    def test_it_says_when_a_model_is_usable_again(self):
        def limited(*a):
            raise P.ProviderError("groq", "HTTP 429: try again in 45s")
        c = chain(send=limited)
        out = B.think(c, B.Thinking(c), [])
        self.assertAlmostEqual(out["retry_s"], 45.0, delta=1.0)

    def test_a_spent_day_counts_for_nothing_even_when_the_count_says_otherwise(self):
        def spent(*a):
            raise P.ProviderError("openrouter", "HTTP 429: free-models-per-day")
        noon = lambda: 1_790_000_000.0 // 86400 * 86400 + 43200   # not just before midnight UTC
        c = P.Chain(chain=[("openrouter", "u", "m", 50, 20)], send=spent,
                    env={"OPENROUTER_API_KEY": "x"}, clock=noon)
        t = B.Thinking(c, clock=noon)
        self.assertGreater(t.left()["thoughts_left"], 0)
        out = B.think(c, t, [])
        self.assertGreater(out["retry_s"], 0)
        self.assertEqual(t.left()["thoughts_left"], 0)
        self.assertEqual(t.left()["by_provider"], {"openrouter": 0})

    def test_keys_in_a_prompt_are_redacted_before_they_leave(self):
        seen = []

        def send(name, url, model, messages, tools):
            seen.append(messages)
            return {"choices": [], "usage": {}}
        c = chain(send=send)
        B.think(c, B.Thinking(c),
                [{"role": "user", "content": "my key is gsk_abcdefghijklmnop"}])
        self.assertNotIn("gsk_abcdefghijklmnop", seen[0][0]["content"])

    def test_plain_handles_both_clients(self):
        class Obj:
            def model_dump(self):
                return {"a": 1}
        self.assertEqual(B.plain(Obj()), {"a": 1})
        self.assertEqual(B.plain({"b": 2}), {"b": 2})


class BusTest(unittest.TestCase):
    def test_reads_from_where_it_left_off(self):
        bus = B.Bus()
        bus.publish("a")
        bus.publish("b", {"x": 1})
        events, head = bus.after(0)
        self.assertEqual([e["kind"] for e in events], ["a", "b"])
        self.assertEqual(head, 2)
        self.assertEqual(bus.after(head)[0], [])
        bus.publish("c")
        self.assertEqual([e["kind"] for e in bus.after(head)[0]], ["c"])

    def test_old_events_scroll_away(self):
        bus = B.Bus(keep=2)
        for k in "abc":
            bus.publish(k)
        self.assertEqual([e["kind"] for e in bus.after(0)[0]], ["b", "c"])


class FeedTest(unittest.TestCase):
    def test_kept_across_restarts(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "feed.jsonl")
            B.Feed(path).add("installed", "requests")
            self.assertEqual(B.Feed(path).latest()[0]["text"], "requests")


class MindTest(unittest.TestCase):
    def test_alive_only_while_it_beats(self):
        now = [100.0]
        m = B.Mind(clock=lambda: now[0])
        self.assertFalse(m.alive())
        self.assertEqual(m.beat(pid=7), {"enabled": True})
        self.assertTrue(m.alive())
        now[0] += B.MIND_STALE_S + 1
        self.assertFalse(m.alive())
        self.assertEqual(m.pid, 7)


class Conn:
    def __init__(self, ip, port, pid):
        self.laddr, self.pid = (ip, port), pid


class CallerTest(unittest.TestCase):
    def check(self, client, user="avi", owner=None):
        conns = [Conn("127.0.0.1", 5000, 11)]

        def username_of(pid):
            if owner is None:
                raise PermissionError
            return owner
        return B.caller_is_the_mind(client, user, lambda: conns, username_of)

    def test_nobody_is_blocked_before_there_is_an_avi_account(self):
        self.assertFalse(self.check(("127.0.0.1", 5000), user=None))

    def test_a_local_process_of_avis_account_is_the_mind(self):
        self.assertTrue(self.check(("127.0.0.1", 5000), owner="MSI\\avi"))
        self.assertTrue(self.check(("127.0.0.1", 5000), owner="MSI\\AVI"))

    def test_his_own_browser_is_not(self):
        self.assertFalse(self.check(("127.0.0.1", 5000), owner="MSI\\someone"))

    def test_an_owner_that_cant_be_read_counts_as_the_mind(self):
        self.assertTrue(self.check(("127.0.0.1", 5000), owner=None))

    def test_a_remote_client_cannot_be_the_mind(self):
        self.assertFalse(self.check(("100.64.0.9", 5000), owner="MSI\\avi"))


class ServeTest(unittest.TestCase):
    """The real HTTP door, on a free port."""

    def setUp(self):
        self.said, self.halted = [], []
        c = chain()
        self.api = B.API({
            "state": lambda: {"here": True},
            "say": lambda t: (self.said.append(t) or {"said": True}),
            "tool": lambda n, a: {"ran": n, "args": a},
            "tools": lambda: [{"name": "nudge"}],
            "look": lambda q: {"answer": "yes"},
            "vectors": lambda k, s, l: [[1.0, 2.0]],
            "chain": c, "thinking": B.Thinking(c),
        })
        self.srv = self.api.serve(port=0)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return json.load(r)

    def post(self, path, body=None):
        req = urllib.request.Request(self.base + path,
                                     data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    def test_the_goal_comes_from_the_body(self):
        self.assertEqual(self.get("/state")["goal"], B.GOAL)

    def test_speech_is_published_for_the_mind(self):
        self.post("/say", {"text": "hello"})
        events = self.get("/events?after=0")["events"]
        self.assertEqual(events[0]["kind"], "avi_said")
        self.assertEqual(self.said, ["hello"])
        self.assertTrue(self.api.mind.said_last)

    def test_a_tool(self):
        self.assertEqual(self.post("/tool", {"name": "nudge", "args": {"d": 1}}),
                         {"ran": "nudge", "args": {"d": 1}})

    def test_a_thought(self):
        self.assertEqual(self.post("/model", {"messages": []})["provider"], "groq")

    def test_the_heartbeat_says_whether_it_may_run(self):
        self.assertEqual(self.post("/heartbeat", {"pid": 5}), {"enabled": True})
        self.api.mind.enabled = False
        self.assertEqual(self.post("/heartbeat", {})["enabled"], False)

    def test_there_is_no_door_to_frames(self):
        for path in ("/frame", "/frame.jpg", "/stream", "/snapshot", "/audio"):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.get(path)
            self.assertEqual(cm.exception.code, 404)
            cm.exception.close()



class WhatAviDid(unittest.TestCase):
    def api(self, said=True):
        tools, saved = [], []
        return B.API({"say": lambda text: {"said": said},
                      "tool": lambda name, args: tools.append(name) or {"ok": True},
                      "save_curves": saved.append}), tools, saved

    def test_what_it_says_and_does_is_kept_for_him(self):
        api, tools, _ = self.api()
        api.post("/say", {"text": "hi"})
        api.post("/tool", {"name": "nudge", "args": {"direction": "up"}})
        got = [(i["kind"], i["text"]) for i in api.feed.latest()]
        self.assertEqual(got, [("said", "hi"), ("robot", 'nudge {"direction": "up"}')])
        self.assertEqual(tools, ["nudge"])

    def test_something_it_did_not_say_or_only_read_is_not(self):
        api, tools, _ = self.api(said=False)
        api.post("/say", {"text": "hi"})
        api.post("/tool", {"name": "get_time"})
        self.assertEqual(api.feed.latest(), [])
        self.assertEqual(tools, ["get_time"])

    def test_it_can_show_its_curves(self):
        api, _, saved = self.api()
        api.post("/curves", {"rows": [{"name": "acceptance", "value": 0.5}]})
        self.assertEqual(saved, [[{"name": "acceptance", "value": 0.5}]])


class Talking(unittest.TestCase):
    def run_talk(self, script):
        """script: (at second, kind, text), arriving as the clock passes it."""
        bus, feed, now = B.Bus(), B.Feed(), [100.0]
        feed.clock = lambda: now[0]

        def sleep(s):
            now[0] += s
            for item in [x for x in script if x[0] <= now[0] - 100.0]:
                feed.add(item[1], item[2])
                script.remove(item)
        out = B.talk(bus, feed, "hello", clock=lambda: now[0], sleep=sleep)
        return out, bus

    def test_his_words_reach_the_mind_and_its_answer_comes_back(self):
        out, bus = self.run_talk([(2.0, "said", "hi there")])
        self.assertEqual(out["say"], "hi there")
        self.assertEqual(bus.after(0)[0][0]["detail"], {"text": "hello", "typed": True})

    def test_doing_something_without_a_word_comes_back_too(self):
        out, _ = self.run_talk([(2.0, "robot", "nudge {}")])
        self.assertEqual((out["say"], out["did"]), ("", ["robot: nudge {}"]))

    def test_a_silent_mind_does_not_hang_the_page(self):
        out, _ = self.run_talk([])
        self.assertEqual((out["say"], out["did"]), ("", []))


class Preferring(unittest.TestCase):
    def test_every_openrouter_model_is_free(self):
        """A paid slug here would spend his money without anyone deciding to."""
        for name, url, model, _, _ in P.CHAIN:
            if name.startswith("openrouter"):
                self.assertTrue(model.endswith(":free") or P.PAID.get(name) == model, model)

    def test_the_mind_can_choose_which_model_goes_first(self):
        asked = []

        def send(name, url, model, messages, tools):
            asked.append(name)
            return {"choices": [{"message": {"content": "ok"}}]}
        c = P.Chain(chain=[("groq", "u", "a", 1000, 30), ("groq-120b", "u", "b", 1000, 30)],
                    env={"GROQ_API_KEY": "k"}, send=send)
        self.assertEqual(c.ask([{"role": "user", "content": "x"}], prefer=["groq-120b"])[0], "groq-120b")
        self.assertEqual(c.ask([{"role": "user", "content": "x"}])[0], "groq")


class HungConnections(unittest.TestCase):
    """HTTP/1.1 keeps a connection, and its thread, open until the client
    closes it. A client that vanished without closing held that thread forever."""

    def handlers(self):
        return sum(1 for t in threading.enumerate()
                   if "process_request_thread" in t.name
                   or "process_request_thread" in getattr(
                       getattr(t, "_target", None), "__name__", ""))

    def test_a_silent_connection_gives_its_thread_back(self):
        old, B.HANDLER_TIMEOUT_S = B.HANDLER_TIMEOUT_S, 0.3
        api = B.API({"state": lambda: {}, "thinking": mock_thinking()})
        srv = api.serve(port=0)
        socks = []
        try:
            before = self.handlers()
            for _ in range(5):
                s = socket.create_connection(("127.0.0.1", srv.server_address[1]))
                s.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
                self.assertIn(b"200", s.recv(4096))
                socks.append(s)            # kept open and never used again
            self.assertEqual(self.handlers() - before, 5)
            deadline = time.time() + 5
            while self.handlers() > before and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(self.handlers(), before)
        finally:
            B.HANDLER_TIMEOUT_S = old
            for s in socks:
                s.close()
            srv.shutdown()
            srv.server_close()

    def test_a_client_that_closes_leaves_nothing_behind(self):
        api = B.API({"state": lambda: {}, "thinking": mock_thinking()})
        srv = api.serve(port=0)
        try:
            before = self.handlers()
            for _ in range(20):
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{srv.server_address[1]}/health",
                        timeout=5) as r:
                    r.read()
            deadline = time.time() + 5
            while self.handlers() > before and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(self.handlers(), before)
        finally:
            srv.shutdown()
            srv.server_close()


def mock_thinking():
    return B.Thinking(chain())


if __name__ == "__main__":
    unittest.main()
