"""The body's local API: everything V's mind can do to the outside of itself.

V's mind runs in its own Windows account and can rewrite anything in there.
The body (this process: camera, arm, mic, speakers, model keys) stays out of its
reach, and this API on 127.0.0.1 is the one door between them. Text and commands
cross it. Frames and raw audio never do; there is no endpoint that could.

What the door is for, plainly:

  - The off switch stays with him. Stop lives here, and the mind can't edit it.
  - Model keys stay here. A mind tricked by a web page has no keys to leak.
  - The goal stays here. The mind reads it on every thought and can't rewrite it.

Anything else it wants, it can build for itself in its own home.

Nothing here imports cv2 or torch. The body hands in plain functions, so all of
this is testable on a Mac.
"""
import inspect
import json
import os
import sys
import threading
import time
from collections import deque
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = 8765
# A connection silent this long is dropped. Each connection holds a thread, and
# a client that vanished without closing it would hold that thread for good.
HANDLER_TIMEOUT_S = 60.0
GOAL = ("Interact with Shaurya and help him in any way you can, "
        "without being annoying.")
# Thoughts held back so his own commands still work when the day runs out.
# His commands come first; this is the body's bookkeeping, not V's behaviour.
RESERVE_THOUGHTS = 20
SPENT_COOL_S = 120.0
MIND_STALE_S = 90.0       # no heartbeat this long = the mind isn't running
# Robot tools that only read something: not worth listing in what V did today.
QUIET_ROBOT = ("robot_status", "get_time", "list_timers", "what_do_you_know",
               "focus_status", "get_schedule")
# A thought's size, measured 2026-10-08, until real usage replaces it.
TOKENS_PER_THOUGHT = 2600
# Groq's free tier, per model (console.groq.com/docs/rate-limits, 2026-10-31).
TOKENS_PER_DAY = {"groq": 200000, "groq-120b": 200000, "groq-qwen": 200000}
# What he hears when he spoke and nothing could think of an answer: the mind out of
# models, or the quick rules finding nothing to do. It's said once per stretch of that,
# not for each sentence in it. The mind keeps its own copy of the words (avi_home/mind.py).
OUT_OF_THINKING = "I heard you, but I'm out of thinking for now."
OUT_OF_THINKING_EVERY_S = 600.0


class Bus:
    """What happened, in order. The mind reads from where it left off, so it
    can't miss an event by being busy, and a restart only loses what scrolled
    out of the window."""

    def __init__(self, keep=2000, clock=time.time):
        self.events = deque(maxlen=keep)
        self.seq = 0
        self.clock = clock
        self.lock = threading.Lock()

    def publish(self, kind, detail=None, ts=None):
        with self.lock:
            self.seq += 1
            ev = {"seq": self.seq, "ts": self.clock() if ts is None else ts,
                  "kind": kind, "detail": detail or {}}
            self.events.append(ev)
            return ev

    def after(self, seq, limit=200):
        with self.lock:
            out = [e for e in self.events if e["seq"] > seq]
            head = self.seq
        return out[:limit], head


class Thinking:
    """How much the mind can still think today, across the provider chain.

    The chain counts requests. A free tier also runs out of TOKENS, and a shell
    full of output costs far more than a chat turn, so real usage is counted
    too, per day, and survives a restart.
    """

    def __init__(self, chain, path=None, today=None, clock=time.time):
        self.chain = chain
        self.path = path
        self.today = today or (lambda: date.today().isoformat())
        self.clock = clock
        self.lock = threading.Lock()
        self.day = None
        self.tokens = {}
        self.thoughts = 0
        self.avg = TOKENS_PER_THOUGHT
        self._load()

    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path) as f:
                got = json.load(f)
            if got.get("day") == self.today():
                self.day = got["day"]
                self.tokens = got.get("tokens", {})
                self.thoughts = got.get("thoughts", 0)
                self.avg = got.get("avg", self.avg)
        except (OSError, ValueError):
            pass

    def _save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"day": self.day, "tokens": self.tokens,
                       "thoughts": self.thoughts, "avg": self.avg}, f)
        os.replace(tmp, self.path)

    def _roll(self):
        today = self.today()
        if self.day != today:
            self.day, self.tokens, self.thoughts = today, {}, 0

    def note(self, provider, used):
        with self.lock:
            self._roll()
            used = int(used or 0)
            self.tokens[provider] = self.tokens.get(provider, 0) + used
            self.thoughts += 1
            if used:
                self.avg = 0.95 * self.avg + 0.05 * used
            self._save()

    def left(self):
        """Roughly how many thoughts are left today, provider by provider."""
        with self.lock:
            self._roll()
            avg = max(1.0, self.avg)
            total, per = 0, {}
            for name, url, model, per_day, _ in self.chain.chain:
                if per_day is None or not self.chain.have_key(name):
                    continue
                allows = self.chain.budget.allows(name, per_day)
                by_requests = max(0, int(per_day * 0.8)
                                  - self.chain.budget.used(name))
                n = by_requests if allows else 0
                cap = TOKENS_PER_DAY.get(name)
                if cap:
                    n = min(n, max(0, int((cap - self.tokens.get(name, 0)) / avg)))
                # A wait of minutes means the day's tokens are gone. A few seconds
                # is the per-minute limit, and shouldn't read as being out of thought.
                if self.chain.cool_until.get(name, 0.0) > self.clock() + SPENT_COOL_S:
                    n = 0
                per[name] = n
                total += n
            return {"thoughts_left": total, "by_provider": per,
                    "used_today": self.thoughts, "tokens_per_thought": round(avg),
                    "reserved_for_commands": RESERVE_THOUGHTS}


def plain(result):
    """A chain result as a plain dict, whichever client produced it."""
    if isinstance(result, dict):
        return result
    if hasattr(result, "model_dump"):
        return result.model_dump()
    raise ValueError(f"unknown model result: {type(result).__name__}")


def think(chain, thinking, messages, tools=None, prefer=None, quick=False):
    """One model call for the mind, through the same chain and keys as his
    commands. Refuses at the reserve, so the mind can't spend his last thoughts."""
    left = thinking.left()["thoughts_left"]
    if left <= RESERVE_THOUGHTS:
        return {"error": "budget", "left": left}
    from avi_bot.brain.providers import ProviderError
    try:
        name, result = chain.ask(messages, tools=tools or None,
                                 **({"prefer": prefer} if prefer else {}),
                                 **({"quick": True} if quick else {}))
    except ProviderError as exc:
        out = {"error": "provider", "why": str(exc)[:300]}
        if hasattr(exc, "retry_s"):
            # Seconds until some provider is usable again, or None if none is today.
            out["retry_s"] = exc.retry_s
        return out
    out = plain(result)
    used = ((out.get("usage") or {}).get("total_tokens")
            if isinstance(out, dict) else 0)
    thinking.note(name, used)
    return {"provider": name, "result": out}


class Outage:
    """Has he been told it can't think? The mind and the body's own fallback both say
    the line through the same door, so between them it comes out once, not twice."""

    def __init__(self, every_s=OUT_OF_THINKING_EVERY_S, clock=time.time):
        self.every_s = every_s
        self.clock = clock
        self.told_at = None

    def due(self):
        return self.told_at is None or self.clock() - self.told_at >= self.every_s

    def told(self):
        self.told_at = self.clock()


def came_to_nothing(out):
    """Did the command brain leave him with nothing: no words and no action?"""
    out = out or {}
    return not (out.get("say") or out.get("tools"))


class Mind:
    """What the body knows about the mind: is it alive, and is it allowed on."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.pid = None
        self.note = None
        self.beat_at = None
        self.enabled = True
        self.said_last = False       # the last thing spoken was the mind's
        self.lock = threading.Lock()

    def beat(self, pid=None, note=None):
        with self.lock:
            self.pid = pid or self.pid
            self.note = note
            self.beat_at = self.clock()
        return {"enabled": self.enabled}

    def alive(self):
        return (self.beat_at is not None
                and self.clock() - self.beat_at < MIND_STALE_S)

    def status(self):
        return {"alive": self.alive(), "enabled": self.enabled, "pid": self.pid,
                "note": self.note,
                "beat_s": None if self.beat_at is None
                else round(self.clock() - self.beat_at)}


def talk(bus, feed, text, clock=time.time, sleep=time.sleep, wait_s=45.0, settle_s=6.0):
    """His typed words to the mind, and what it did about them, for the page. Waits
    for it to speak, or to go quiet after doing something, and gives up after wait_s."""
    t0 = clock()
    bus.publish("reply", {"text": text, "typed": True})
    seen, changed_at = [], None
    while clock() - t0 < wait_s:
        new = [i for i in feed.latest(50) if i["ts"] >= t0]
        if len(new) != len(seen):
            seen, changed_at = new, clock()
        if any(i["kind"] == "said" for i in seen):
            break
        if changed_at is not None and clock() - changed_at >= settle_s:
            break
        sleep(0.5)
    return {"to_mind": True, "say": " ".join(i["text"] for i in seen if i["kind"] == "said"),
            "did": [f"{i['kind']}: {i['text']}" for i in seen if i["kind"] != "said"]}


class Feed:
    """Everything V installed, connected or changed, for him to read.
    Written by the body from what the mind reports. It blocks nothing."""

    def __init__(self, path=None, keep=500, clock=time.time):
        self.path = path
        self.items = deque(maxlen=keep)
        self.clock = clock
        self.lock = threading.Lock()
        if path:
            try:
                with open(path) as f:
                    for line in f:
                        self.items.append(json.loads(line))
            except (OSError, ValueError):
                pass

    def add(self, kind, text):
        item = {"ts": self.clock(), "kind": str(kind)[:40], "text": str(text)[:500]}
        with self.lock:
            self.items.append(item)
            if self.path:
                with open(self.path, "a") as f:
                    f.write(json.dumps(item) + "\n")
        return item

    def latest(self, n=50):
        with self.lock:
            return list(self.items)[-n:]


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # The mind hanging up mid-call is normal, as when it's stopped or restarted.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


class API:
    """The door. `body` is a dict of plain functions the dashboard hands in:

    state() -> dict, say(text) -> dict, tool(name, args) -> dict, tools() -> list,
    look(question) -> dict, vectors(kind, since, limit) -> list,
    chain, thinking, halt(why) -> None
    """

    def __init__(self, body, bus=None, mind=None, feed=None, goal=GOAL, outage=None):
        self.body = body
        self.bus = bus or Bus()
        self.mind = mind or Mind()
        self.feed = feed or Feed()
        self.goal = goal
        self.outage = outage or Outage()
        # Bypass B7 (2026-11-30): only the Mac's worker (his account, over ssh) claims his
        # code requests and reports on them. Set by the body: client -> is it V's account?
        self.is_mind = None

    # --- GET -----------------------------------------------------------
    def get(self, path, query):
        if path == "/health":
            return {"ok": True, "mind": self.mind.status()}
        if path == "/events":
            after = int(query.get("after", ["0"])[0])
            events, head = self.bus.after(after)
            return {"events": events, "head": head}
        if path == "/state":
            out = dict(self.body["state"]())
            out["goal"] = self.goal
            out["thinking"] = self.body["thinking"].left()
            return out
        if path == "/tools":
            return {"tools": self.body["tools"]()}
        if path == "/budget":
            return self.body["thinking"].left()
        if path == "/code_requests" and "code" in self.body:
            return {"waiting": self.body["code"].waiting()}
        if path == "/vectors":
            return {"vectors": self.body["vectors"](
                query.get("kind", ["face_id"])[0],
                float(query.get("since", ["0"])[0]),
                int(query.get("limit", ["500"])[0]))}
        return None

    # --- POST ----------------------------------------------------------
    def post(self, path, body):
        if path == "/heartbeat":
            return self.mind.beat(body.get("pid"), body.get("note"))
        if path == "/say":
            text = str(body.get("text") or "").strip()
            if not text:
                return {"error": "say what?"}
            apology = text == OUT_OF_THINKING
            if apology and not self.outage.due():
                return {"said": False, "why": "he was told that a moment ago"}
            move = body.get("move")

            def delivered(ok, why=None):
                """The sound finished (or didn't): only now is it said."""
                if ok:
                    if apology:
                        self.outage.told()
                    self.mind.said_last = True
                    self.bus.publish("avi_said", {"text": text})
                    self.feed.add("said", text)
                else:
                    self.bus.publish("avi_unsaid", {"text": text, "why": why or "not played"})
            say = self.body["say"]
            try:
                tracked = "delivered" in inspect.signature(say).parameters
            except (TypeError, ValueError):
                tracked = False
            if tracked:
                out = say(text, move, delivered=delivered)
            else:                                 # a body without delivery reports
                out = say(text, move) if move else say(text)
            if not tracked and out.get("said"):
                delivered(True)
            return out
        if path == "/tool":
            name = str(body.get("name") or "")
            if name not in QUIET_ROBOT:
                self.feed.add("robot", f"{name} {json.dumps(body.get('args') or {})}")
            return self.body["tool"](name, body.get("args") or {})
        if path == "/curves":
            self.body["save_curves"](body.get("rows") or [])
            return {"ok": True}
        if path == "/look":
            return self.body["look"](str(body.get("question") or ""))
        if path == "/self_check":
            return self.body["self_check"]()
        if path == "/model":
            return think(self.body["chain"], self.body["thinking"],
                         body.get("messages") or [], body.get("tools"),
                         body.get("prefer"), bool(body.get("quick")))
        if path == "/code_request" and "code" in self.body:
            out = self.body["code"].add(body.get("request"), self.body["his_words"]())
            if out.get("queued"):
                self.feed.add("claude", f"asked Claude: {str(body.get('request'))[:160]}")
            return out
        if path == "/code_claim" and "code" in self.body:
            claimed = self.body["code"].claim(str(body.get("id") or ""))
            if claimed is not None and "working" in self.body:
                self.body["working"]("a change through Claude", True)
            return {"claimed": claimed}
        if path == "/code_result" and "code" in self.body:
            rec = self.body["code"].finish(str(body.get("id") or ""), bool(body.get("ok")),
                                           body.get("summary"))
            if rec is not None and "working" in self.body and not self.body["code"].working():
                self.body["working"]("a change through Claude", False)
            if rec is not None:
                # The mind hears how its change went, and tells him.
                self.bus.publish("code_done", {"request": rec["request"][:300],
                                               "ok": rec["status"] == "done",
                                               "summary": rec.get("summary", "")[:600]})
            return {"recorded": rec is not None}
        if path == "/feed":
            self.feed.add(body.get("kind") or "note", body.get("text") or "")
            return {"ok": True}
        if path == "/publish":
            ev = self.bus.publish("mind_" + str(body.get("kind") or "note")[:30],
                                  body.get("detail") or {})
            return {"seq": ev["seq"]}
        return None

    WORKER_ONLY = ("/code_claim", "/code_result")

    def refuses(self, path, client):
        """True if V's own account calls what only his worker may. A failed check refuses."""
        if urlparse(path).path not in self.WORKER_ONLY or self.is_mind is None:
            return False
        try:
            return bool(self.is_mind(client))
        except Exception:
            return True

    def serve(self, host="127.0.0.1", port=PORT):
        api = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = HANDLER_TIMEOUT_S

            def log_message(self, fmt, *a):
                pass

            def _send(self, obj, code=200):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _run(self, fn):
                try:
                    out = fn()
                except Exception as exc:
                    return self._send({"error": repr(exc)[:300]}, 500)
                if out is None:
                    return self._send({"error": "no such thing"}, 404)
                self._send(out)

            def do_GET(self):
                u = urlparse(self.path)
                self._run(lambda: api.get(u.path, parse_qs(u.query)))

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                except ValueError:
                    return self._send({"error": "bad json"}, 400)
                if api.refuses(self.path, self.client_address):
                    return self._send({"error": "not for V's own account"}, 403)
                self._run(lambda: api.post(self.path, body))

        srv = QuietServer((host, port), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, name="body-api",
                         daemon=True).start()
        return srv


def caller_is_the_mind(client, mind_user, connections, username_of):
    """Is this request to the dashboard coming from V's own account?

    The dashboard shows the camera. His browser on the MSI may use it, and so
    may his Mac; V's mind must not, or "frames stay on the MSI" would be a
    wish. Remote clients can't be the mind. A local client is looked up by the
    socket it connected from, and one whose owner can't be read counts as the
    mind: the dashboard runs elevated, so it can read everyone's but a stranger's.
    """
    if not mind_user:
        return False
    ip, port = client[0], client[1]
    for conn in connections():
        if conn.laddr and conn.laddr[1] == port and conn.laddr[0] == ip:
            try:
                owner = username_of(conn.pid)
            except Exception:
                return True
            return str(owner).split("\\")[-1].lower() == mind_user.lower()
    return False
