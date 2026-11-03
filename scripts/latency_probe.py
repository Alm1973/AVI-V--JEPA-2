#!/usr/bin/env python3
"""The real delays in a reply, measured on the robot: a model call with AVI's real prompt
while he's waiting, for each fast model, and the voice's first sentence. These replace
the assumed numbers in scripts/conversation_sim.py.

Runs on the MSI: scripts/mind.sh check scripts/latency_probe.py [calls per model]
Costs a few thoughts: Haiku at about $0.0005 each, the free ones nothing.
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(os.environ.get("USERPROFILE", ".")) / "avi"
sys.path[:0] = [str(ROOT), str(ROOT / "avi_home"), str(ROOT / "scripts")]
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def models(n):
    from avi_bot import env as env_mod
    from avi_bot.brain import providers as P
    import mind_check as C
    import mind as mind_mod
    import state as state_mod
    import tools as tools_mod
    from body import FAST
    from memory import Memory
    env_mod.load()
    home = tempfile.mkdtemp(prefix="avi-latency-")
    Path(home, "prompt.md").write_text((ROOT / "avi_home" / "prompt.md").read_text(
        encoding="utf-8"), encoding="utf-8")
    now = time.time()
    case = next(c for c in C.situations(now) if c[0] == "he asks it to look up")
    _, _, state, events = case

    class Real:
        def tools(self):
            from body import Body
            return Body().tools()

    m = mind_mod.Mind(C.Recorder(Real(), state), Memory(":memory:"), home, log=lambda s: None)
    m.state, m.pending = state, list(events)
    msgs = [{"role": "system", "content": m.system(True)},
            {"role": "user", "content": m.context("reply", state_mod.features(state, m.memory_view()))}]
    chain = P.Chain()
    out = {}
    for name in FAST[:3]:
        took = []
        for _ in range(n):
            t0 = time.perf_counter()
            try:
                got, _ = chain.ask(msgs, tools=tools_mod.TALK, prefer=(name,))
            except P.ProviderError as exc:
                print(f"{name}: {str(exc)[:160]}")
                break
            if got == name:
                took.append(time.perf_counter() - t0)
            time.sleep(1.0)
        if took:
            out[name] = took
            print(f"{name:18s} median {statistics.median(took):.2f}s  "
                  f"min {min(took):.2f}s  max {max(took):.2f}s  ({len(took)} calls)")
    return out


def voice():
    from avi_bot.voice import tts as tts_mod
    from avi_bot.dashboard import settings as settings_mod
    s = settings_mod.load(settings_mod.path())
    name = os.path.basename(str(s.get("voice") or "en_US-ryan-high"))
    model = str(ROOT / "assistant" / (name if name.endswith(".onnx") else name + ".onnx"))
    v = tts_mod.Voice(backends=[tts_mod.Piper(
        model=lambda: model,
        tuning=lambda: {"speed": s.get("voice_speed", 1.0), "pitch": s.get("voice_pitch", 1.0)})])
    v.say("Warming up.")
    took = []
    for text in ("Alarm set for 11:45.", "I'm here.",
                 "I'm AVI, the robot arm on your desk."):
        t0 = time.perf_counter()
        v.say(text)
        took.append(time.perf_counter() - t0)
    print(f"voice, first sentence ready: median {statistics.median(took):.2f}s "
          f"max {max(took):.2f}s")
    return took


def main(argv):
    n = int(argv[0]) if argv else 5
    result = {"models": models(n)}
    try:
        result["voice"] = voice()
    except Exception as exc:
        print(f"voice: couldn't time it: {exc!r}")
    print(json.dumps({k: v for k, v in result.items()}, default=lambda x: round(x, 3)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
