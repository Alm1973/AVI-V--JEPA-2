"""Does nightly reflection work on the real model? Runs as AVI's account through
run_once, on a copy of its memory, so nothing it concludes here is kept. One thought."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

HOME = Path(r"C:\AVI\home")
sys.path.insert(0, str(HOME))


def main():
    import mind as mind_mod
    from body import Body
    from memory import Memory
    scratch = Path(tempfile.mkdtemp(prefix="reflect-", dir=str(HOME)))
    try:
        shutil.copy(HOME / "prompt.md", scratch)
        shutil.copy(HOME / "mind.db", scratch / "mind.db")
        memory = Memory(str(scratch / "mind.db"))
        print("actions:", len(memory.actions(limit=1000)), "lessons before:", len(memory.lessons(limit=100)))
        m = mind_mod.Mind(Body(), memory, scratch, log=lambda s: print("  " + s[:400], flush=True))
        report = json.loads(m.reflect_now())
        print("lessons it wrote:", json.dumps(report.get("lessons"))[:700])
        print("goals it set:", json.dumps(report.get("goals"))[:400])
        print("errors:", {k: v for k, v in report.items() if k.endswith("error")})
        print("curves kept:", len(memory.curves(limit=400)))
        print("PASS" if report.get("lessons") else "FAIL  it wrote no lessons")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
