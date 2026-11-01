"""Can AVI grow? Runs as its account through run_once, in a scratch home: asked for
something it can't do yet, it has to build a skill that works, then reuse it. Up to
24 thoughts. Its voice and arm are recorded here, not used.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HOME = Path(r"C:\AVI\home")
sys.path.insert(0, str(HOME))
ASK = "what phase is the moon tonight? I'll ask you this a lot, so set yourself up to answer it quickly"
ASK_AGAIN = "what phase is the moon tonight?"


class Sandbox:
    def __init__(self, real, cap=24):
        self.real, self.cap, self.calls, self.said = real, cap, 0, []

    def model(self, messages, tools=None):
        self.calls += 1
        if self.calls > self.cap:
            return {"error": "the check's cap"}
        return self.real.model(messages, tools)

    def tools(self):
        return self.real.tools()

    def state(self):
        return {"now": time.time(), "time": time.strftime("%A %H:%M"), "here": True,
                "goal": self.real.state().get("goal"), "lights_on": True}

    def say(self, text):
        self.said.append(text)
        return {"said": True}

    def tool(self, name, args=None):
        return {"ok": True}

    def feed(self, kind, text):
        pass

    def look(self, question):
        return {"answer": "nothing unusual"}


def main():
    import mind as mind_mod
    import state as state_mod
    from body import Body
    from memory import Memory
    scratch = Path(tempfile.mkdtemp(prefix="growth-", dir=str(HOME)))
    (scratch / "prompt.md").write_text((HOME / "prompt.md").read_text(encoding="utf-8"), encoding="utf-8")
    box = Sandbox(Body())
    m = mind_mod.Mind(box, Memory(":memory:"), scratch, log=lambda s: print("  " + s[:150], flush=True))

    def ask(words):
        before = box.calls
        m.state = box.state()
        m.pending = [{"seq": 1, "ts": time.time(), "kind": "reply", "detail": {"text": words}}]
        m.think("reply", state_mod.features(m.state, m.memory_view()))
        return box.calls - before
    first = ask(ASK)
    made = m.skills.words()
    second = ask(ASK_AGAIN) if made else None
    print(f"first ask: {first} thoughts, skills made: {json.dumps(made)[:200]}")
    print(f"second ask: {second} thoughts")
    print(f"it said: {json.dumps(box.said)[:400]}")
    ok = bool(made) and second is not None and second < first
    print(f"{'PASS' if ok else 'FAIL'}  it built something and the second time took less")
    print("(Whether the answer was right isn't graded here: read it.)")
    shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    code = main() or 0
    sys.stdout.flush()
    os._exit(code)
