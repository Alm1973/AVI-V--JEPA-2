"""Skills AVI runs in the background, for anything that goes on over time: an alarm
that keeps at it until he's up, watching for something, following him. A thought
takes seconds and a skill run ends after two minutes, so before these it could only
promise such things (2026-11-01: "I'll keep an eye on you", and nothing did).

A job is a skill's run(args), in its own process, with no time limit up to MAX_S. Its
code reaches the body the way the mind does (from body import Body). When it ends, the
mind hears about it. His off switch ends them all.
"""
import json
import os
import subprocess
import sys
import time

MAX_S = 24 * 3600.0
MARK = "--avi-job"        # on every job's command line, so the body's stop can find them
MAX_JOBS = 4
TAIL = 600
RUNNER = """
import json, os, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import skill
out = skill.run(json.loads(sys.stdin.read()))
print("\\n@@RESULT@@" + json.dumps(out, default=str), flush=True)
"""


class Jobs:
    def __init__(self, folder, skills, home, clock=time.time, python=None, popen=None):
        self.folder = folder
        self.skills = skills
        self.home = str(home)
        self.clock = clock
        self.python = python or sys.executable
        self.popen = popen or subprocess.Popen
        self.running = {}                 # id -> {"name", "args", "started", "proc", "log"}
        self.seq = 0
        os.makedirs(folder, exist_ok=True)
        self._ended = self._end_leftovers()

    def _pids_path(self):
        return os.path.join(self.folder, "running.json")

    def _remember(self):
        try:
            with open(self._pids_path(), "w") as f:
                json.dump({job: {"pid": j["proc"].pid, "name": j["name"]}
                           for job, j in self.running.items()}, f)
        except OSError:
            pass

    def _end_leftovers(self):
        """Jobs from before a restart are nobody's now, so nothing could stop them: they
        end, and the mind hears which, to start again if they still matter."""
        try:
            with open(self._pids_path()) as f:
                old = json.load(f)
        except (OSError, ValueError):
            return []
        out = []
        for job, j in old.items():
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(j["pid"]))],
                               capture_output=True)
            out.append({"job": job, "name": j.get("name"), "why": "ended by my restart",
                        "ok": False, "said": "", "ran_s": None})
        try:
            os.remove(self._pids_path())
        except OSError:
            pass
        return out

    def start(self, name, args=None):
        if name not in self.skills.names():
            return False, f"no skill called {name}: make it first"
        self.poll_quietly()
        if len(self.running) >= MAX_JOBS:
            return False, f"{MAX_JOBS} jobs are running already; stop one first"
        self.seq += 1
        job = f"{name}-{int(self.clock())}-{self.seq}"
        log = os.path.join(self.folder, job + ".log")
        with open(log, "w", encoding="utf-8") as out:
            proc = self.popen([self.python, "-u", "-c", RUNNER, self.skills._dir(name), self.home,
                               MARK],
                              stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
                              cwd=self.home, text=True, encoding="utf-8", errors="replace")
        try:
            proc.stdin.write(json.dumps(args or {}))
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        self.running[job] = {"name": name, "args": args or {}, "started": self.clock(),
                             "proc": proc, "log": log}
        self._remember()
        return True, f"started job {job}"

    def _tail(self, log):
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return ""
        if "@@RESULT@@" in text:
            return text.split("@@RESULT@@", 1)[1].strip()[:TAIL]
        return text.strip()[-TAIL:]

    def _end(self, job, why):
        j = self.running.pop(job)
        self._remember()
        p = j["proc"]
        if p.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            else:
                p.kill()
            try:
                p.wait(timeout=5.0)
            except Exception:
                pass
        code = p.poll()
        return {"job": job, "name": j["name"], "why": why,
                "ok": why == "finished" and code == 0, "said": self._tail(j["log"]),
                "ran_s": round(self.clock() - j["started"])}

    def poll(self):
        """The jobs that ended since last time, as event details for the mind."""
        done = []
        for job, j in list(self.running.items()):
            if j["proc"].poll() is not None:
                done.append(self._end(job, "finished"))
            elif self.clock() - j["started"] > MAX_S:
                done.append(self._end(job, f"ran past {MAX_S / 3600:.0f} h"))
        return done

    def poll_quietly(self):
        self._ended = getattr(self, "_ended", []) + self.poll()

    def take_ended(self):
        out = getattr(self, "_ended", []) + self.poll()
        self._ended = []
        return out

    def stop(self, job=None, why="stopped"):
        """One job, or all of them when job is None."""
        names = list(self.running) if job is None else [job] if job in self.running else []
        out = [self._end(j, why) for j in names]
        self._ended = getattr(self, "_ended", []) + out
        return out

    def words(self):
        now = self.clock()
        return [f"{job}: {j['name']}({json.dumps(j['args'])[:80]}), running "
                f"{(now - j['started']) / 60:.0f} min" for job, j in self.running.items()]
