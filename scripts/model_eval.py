#!/usr/bin/env python3
"""Which free model thinks best with AVI's real prompt? Records, never acts.

Runs on the MSI: scripts/mind.sh check scripts/model_eval.py openrouter/model:free ...
Costs one request per model per situation. Free slugs only: it refuses anything else.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(os.environ["USERPROFILE"]) / "avi"
sys.path[:0] = [str(ROOT), str(ROOT / "avi_home"), str(ROOT / "scripts")]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main(models):
    from avi_bot import env as env_mod
    from avi_bot.brain import providers as P
    import mind_check as C
    import mind as mind_mod
    import state as state_mod
    import tools as tools_mod
    from memory import Memory
    env_mod.load()
    home = tempfile.mkdtemp(prefix="avi-eval-")
    (Path(home) / "prompt.md").write_text((ROOT / "avi_home" / "prompt.md").read_text(encoding="utf-8"), encoding="utf-8")
    want = ("3 AM, asleep, lights off", "he asks it to look up", "he asks for a dance", "a complex request")
    cases = [c for c in C.situations(time.time()) if c[0] in want]

    class Real:
        def tools(self):
            return json.load(open(Path(home) / "tools.json"))

    from body import Body
    Path(home, "tools.json").write_text(json.dumps(Body().tools()))
    for slug in models:
        if not slug.endswith(":free"):
            print(f"REFUSED, not a free model: {slug}")
            continue
        print(f"--- {slug}")
        chain = P.Chain(chain=[("openrouter", "https://openrouter.ai/api/v1", slug, 50, 20)])
        passed = 0
        for name, expect, state, events in cases:
            time.sleep(4)
            m = mind_mod.Mind(C.Recorder(Real(), state), Memory(":memory:"), home, log=lambda s: None)
            m.state, m.pending = state, list(events)
            msgs = [{"role": "system", "content": m.system()},
                    {"role": "user", "content": m.context("x", state_mod.features(state, m.memory_view()))}]
            t0 = time.time()
            try:
                _, result = chain.ask(msgs, tools=tools_mod.CORE)
                result = result if isinstance(result, dict) else result.model_dump()
                calls, text = C.calls_of({"result": result})
                ok = C.judge(expect, calls)
                passed += bool(ok)
                used = (result.get("usage") or {}).get("total_tokens")
                print(f"{'PASS' if ok else 'FAIL'} {name} {time.time() - t0:.1f}s {used} tok: "
                      f"{json.dumps(calls)[:190]} {text[:60]}")
            except P.ProviderError as exc:
                print(f"ERROR {name}: {str(exc)[:220]}")
        print(f"{passed} of {len(cases)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
