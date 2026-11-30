"""Skills V wrote for itself. Each one proves itself with its own test before
it's kept, and how well it works in real use is what decides whether it stays.

A skill is a folder: skill.py with `def run(args): ...`, test_skill.py, meta.json.
It runs in its own process, so a bad one can only hurt itself.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
RUNNER = """
import json, sys
sys.path.insert(0, sys.argv[1])
import skill
print("\\n@@RESULT@@" + json.dumps(skill.run(json.loads(sys.stdin.read())), default=str))
"""


def run_bounded(argv, timeout, cwd=None, stdin=None, env=None):
    """(returncode or None if it was stopped, stdout, stderr). Always comes back. Plain
    subprocess.run can wait forever if the command left something running that holds its
    output open, and on a timeout it only stops the first process, not what that started."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin is not None else None,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env,
                         text=True, encoding="utf-8", errors="replace",
                         start_new_session=os.name != "nt")    # its own group, to stop all of it
    try:
        out, err = p.communicate(input=stdin, timeout=float(timeout))
        return p.returncode, out or "", err or ""
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            # The whole group: killing only the shell left what it started running, holding
            # the output open for the 5 s below and then orphaned (2026-11-30).
            import signal
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        try:
            out, err = p.communicate(timeout=5.0)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return None, out or "", err or ""


class Skills:
    def __init__(self, folder, clock=time.time, python=None):
        self.folder = folder
        self.clock = clock
        self.python = python or sys.executable
        os.makedirs(folder, exist_ok=True)

    def _dir(self, name):
        return os.path.join(self.folder, name)

    def env(self):
        """Its home on the path, so a skill can use its body: from body import Body."""
        home = os.path.dirname(os.path.abspath(self.folder))
        return dict(os.environ, PYTHONPATH=os.pathsep.join(
            p for p in (home, os.environ.get("PYTHONPATH")) if p))

    def _meta(self, name):
        with open(os.path.join(self._dir(name), "meta.json")) as f:
            return json.load(f)

    def _save(self, name, meta):
        with open(os.path.join(self._dir(name), "meta.json"), "w") as f:
            json.dump(meta, f, indent=1)

    def names(self):
        return sorted(n for n in os.listdir(self.folder)
                      if os.path.isfile(os.path.join(self._dir(n), "meta.json")))

    def make(self, name, description, code, test, params=None, timeout=120.0):
        """Write it and run its test. Returns (kept?, what happened)."""
        if not NAME.match(name or ""):
            return False, "a skill name is lowercase letters, digits and underscores"
        d = self._dir(name)
        had = os.path.isfile(os.path.join(d, "meta.json"))
        trial = d + ".trial"
        shutil.rmtree(trial, ignore_errors=True)
        os.makedirs(trial)
        with open(os.path.join(trial, "skill.py"), "w", encoding="utf-8") as f:
            f.write(code)
        with open(os.path.join(trial, "test_skill.py"), "w", encoding="utf-8") as f:
            f.write(test)
        code_, out, err = run_bounded([self.python, "test_skill.py"], timeout, cwd=trial,
                                      env=self.env())
        if code_ is None:
            shutil.rmtree(trial, ignore_errors=True)
            return False, f"its test ran longer than {timeout:.0f} s"
        if code_ != 0:
            why = (err or out or "").strip()[-800:]
            shutil.rmtree(trial, ignore_errors=True)
            return False, f"its test failed, so it wasn't kept:\n{why}"
        old = self._meta(name) if had else {}
        shutil.rmtree(d, ignore_errors=True)
        os.replace(trial, d)
        self._save(name, {"name": name, "description": str(description)[:300],
                          "params": params or {}, "made": old.get("made", self.clock()),
                          "changed": self.clock(), "uses": old.get("uses", 0),
                          "worked": old.get("worked", 0), "failed": old.get("failed", 0)})
        return True, f"kept skill {name}: its test passed"

    def run(self, name, args=None, timeout=120.0):
        """(ok, result text)."""
        if name not in self.names():
            return False, f"no skill called {name}"
        meta = self._meta(name)
        meta["uses"] += 1
        meta["last_used"] = self.clock()
        code_, out, err = run_bounded([self.python, "-c", RUNNER, self._dir(name)], timeout,
                                      stdin=json.dumps(args or {}), env=self.env())
        if code_ is None:
            meta["failed"] += 1
            self._save(name, meta)
            return False, f"it ran longer than {timeout:.0f} s"
        marker = "@@RESULT@@"
        ok = code_ == 0 and marker in out
        meta["worked" if ok else "failed"] += 1
        self._save(name, meta)
        if not ok:
            return False, (err or out or "no output").strip()[-800:]
        return True, out.split(marker, 1)[1].strip()

    def drop(self, name):
        if name not in self.names():
            return False
        shutil.rmtree(self._dir(name), ignore_errors=True)
        return True

    def words(self):
        """One line each, with its record, for the mind to see."""
        out = []
        for name in self.names():
            m = self._meta(name)
            params = ", ".join(m.get("params") or {}) or "no args"
            out.append(f"{name}({params}): {m.get('description')} "
                       f"[worked {m.get('worked', 0)}, failed {m.get('failed', 0)}]")
        return out

    def stats(self):
        return [self._meta(n) for n in self.names()]
