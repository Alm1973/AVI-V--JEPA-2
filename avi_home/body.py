"""The door to the body: everything outside AVI's home goes through here."""
import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8765"
# The models it would rather think with, best first. Each has its own free allowance.
MODELS = ("openrouter-haiku", "openrouter", "openrouter-super", "groq-120b", "groq-qwen", "groq")
# When he's waiting for an answer. Super answers in 1-4 s where the big Nemotron took up to
# 14, and it has the daily room for a conversation, which Groq's small allowance doesn't.
# Measured on the robot 2026-11-03 with the real prompt: Haiku 0.98 s median, groq-qwen
# 0.37 s, Nemotron Super VL 3.25 s and up to 8.7 s. So the free fallback is Groq's.
FAST = ("openrouter-haiku", "groq-qwen", "groq", "groq-120b", "openrouter-super", "openrouter")


class BodyError(Exception):
    pass


class Body:
    def __init__(self, base=BASE, timeout=90.0):
        self.base = base
        self.timeout = timeout

    def _call(self, path, data=None, timeout=None):
        req = urllib.request.Request(
            self.base + path,
            data=None if data is None else json.dumps(data).encode(),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode(errors="replace")
            exc.close()
            raise BodyError(f"{path}: HTTP {exc.code} {detail}")
        except (OSError, ValueError) as exc:
            raise BodyError(f"{path}: {exc!r}")

    def events(self, after):
        return self._call(f"/events?after={int(after)}")

    def state(self):
        return self._call("/state")

    def tools(self):
        return self._call("/tools")["tools"]

    def budget(self):
        return self._call("/budget")

    def vectors(self, kind, since=0.0, limit=500):
        return self._call(f"/vectors?kind={kind}&since={since}&limit={int(limit)}")["vectors"]

    def heartbeat(self, pid, note=None):
        return self._call("/heartbeat", {"pid": pid, "note": note}, timeout=10.0)

    def ask_claude(self, request):
        return self._call("/code_request", {"request": request}, timeout=10.0)

    def say(self, text, move=None):
        return self._call("/say", {"text": text, "move": move} if move else {"text": text},
                          timeout=180.0)

    def tool(self, name, args=None):
        return self._call("/tool", {"name": name, "args": args or {}}, timeout=180.0)

    def look(self, question):
        return self._call("/look", {"question": question}, timeout=180.0)

    def curves(self, rows):
        return self._call("/curves", {"rows": rows}, timeout=10.0)

    def self_check(self):
        return self._call("/self_check", {}, timeout=180.0)

    def model(self, messages, tools=None, prefer=MODELS, quick=False):
        """`quick`: he's waiting, so the answer comes without hidden reasoning first."""
        return self._call("/model", {"messages": messages, "tools": tools,
                                     "prefer": list(prefer or ()),
                                     **({"quick": True} if quick else {})}, timeout=120.0)

    def feed(self, kind, text):
        return self._call("/feed", {"kind": kind, "text": text}, timeout=10.0)
