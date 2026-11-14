"""V's own projects (Phase 5.4-5.5, 2026-11-13): a folder of its own for each piece of
work that makes something, a record of every file it made there (with a hash, so a
changed file is a new version and a claimed one can be checked), and an evaluation it
can run: its own test, inside the folder, with a time limit and none of its secrets.

What plain code decides here: every path stays inside the project's folder; files and
projects are bounded in size and number; an evaluation runs with the folder as its
working directory, a bare environment and a timeout, and its result is recorded
whatever it is. What V decides: what to make, whether it's worth telling him, and
when a project is done. Anything with an effect outside the folder (sending,
publishing, installing, moving) is not a project action and still needs his yes.
"""
import hashlib
import os
import re
import sys
import time

from skills import run_bounded

ROOT = "projects"
MAX_OPEN = 5
MAX_FILES = 200             # recorded files in one project
MAX_FILE_BYTES = 200_000    # one file written through `project` write
MAX_PROJECT_BYTES = 20_000_000
EVAL_S = 60.0               # an evaluation runs this long at most
EVAL_KEEP = 1500            # characters of its output kept in the record
NOTES = "NOTES.md"
KINDS = ("notes", "code", "test", "data", "report", "other")
SLUG = re.compile(r"[^a-z0-9]+")
# Its environment for an evaluation: enough to start Python, and nothing else (no keys,
# no tokens, no paths to his things).
KEEP_ENV = ("PATH", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "LANG", "PYTHONIOENCODING")
FIELDS = ("id", "made", "updated", "name", "title", "why", "state", "question", "task",
          "result", "evaluation", "evals", "passed", "ended_why", "closed_at")
ART = ("id", "project", "ts", "path", "kind", "sha256", "bytes", "versions", "note", "by")


def slug(text):
    return SLUG.sub("-", str(text or "").lower()).strip("-")[:40]


def _clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _kind(path):
    name = os.path.basename(path).lower()
    if name.startswith("test_") or name.endswith("_test.py"):
        return "test"
    ext = os.path.splitext(name)[1]
    return {".py": "code", ".md": "notes", ".txt": "notes", ".json": "data", ".csv": "data",
            ".html": "report"}.get(ext, "other")


class Projects:
    def __init__(self, memory, home, clock=time.time):
        self.memory = memory
        self.root = os.path.realpath(os.path.join(home, ROOT))
        self.clock = clock

    # --- rows ------------------------------------------------------------------
    def _rows(self, where, args=()):
        rows = self.memory._all(f"SELECT {', '.join(FIELDS)} FROM projects WHERE {where}", args)
        return [dict(zip(FIELDS, r)) for r in rows]

    def _set(self, pid, **fields):
        fields["updated"] = self.clock()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.memory._exec(f"UPDATE projects SET {cols} WHERE id=?", (*fields.values(), int(pid)))

    def get(self, ref):
        """By id or by name."""
        try:
            rows = self._rows("id=?", (int(ref),))
        except (TypeError, ValueError):
            rows = self._rows("name=?", (slug(ref),))
        return rows[0] if rows else None

    def open(self):
        return self._rows("state='active' ORDER BY id")

    def files(self, pid):
        rows = self.memory._all(f"SELECT {', '.join(ART)} FROM artifacts WHERE project=? "
                                "ORDER BY path", (int(pid),))
        return [dict(zip(ART, r)) for r in rows]

    def folder(self, p):
        return os.path.join(self.root, p["name"])

    def inside(self, p, rel):
        """The real path of `rel` in the project's folder, or None if it would leave it
        (an absolute path, '..', a link pointing out)."""
        rel = str(rel or "").replace("\\", "/").strip()
        if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            return None
        base = os.path.realpath(self.folder(p))
        full = os.path.realpath(os.path.join(base, rel))
        return full if full.startswith(base + os.sep) else None

    # --- starting and ending -----------------------------------------------------
    def start(self, name, title=None, why=None, question=None, task=None):
        name = slug(name or title)
        if not name:
            return {"error": "give it a short name"}
        if self.get(name) is not None:
            return {"error": f"there's already a project called {name}"}
        if len(self.open()) >= MAX_OPEN:
            return {"error": f"you have {MAX_OPEN} projects open: finish or stop one first"}
        now = self.clock()
        title, why = _clean(title, 160) or name, _clean(why, 300) or None
        cur = self.memory._exec(
            "INSERT INTO projects (made, updated, name, title, why, state, question, task, "
            "evals, passed) VALUES (?,?,?,?,?, 'active', ?,?, 0, 0)",
            (now, now, name, title, why, question, task))
        p = self.get(cur.lastrowid)
        os.makedirs(self.folder(p), exist_ok=True)
        self.write(p["id"], NOTES, f"# {title}\n\nWhy: {why or '-'}\n\nStarted "
                   f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(now))}.\n", kind="notes",
                   note="started")
        return {"id": p["id"], "name": name, "folder": self.folder(p)}

    def _end(self, ref, state, **fields):
        p = self.get(ref)
        if p is None or p["state"] != "active":
            return {"error": f"no open project {ref}"}
        self.sync(p["id"])
        self._set(p["id"], state=state, closed_at=self.clock(), **fields)
        return {"id": p["id"], state: True, "files": len(self.files(p["id"]))}

    def finish(self, ref, result, untested=None):
        """Done only with its own test passing last time, or with why it's untested
        (Phase 6.1): a project isn't called working on its word alone."""
        result = _clean(result, 500)
        if not result:
            return {"error": "what did it come to? say what you made and whether it works"}
        p = self.get(ref)
        if p is None or p["state"] != "active":
            return {"error": f"no open project {ref}"}
        untested = _clean(untested, 200)
        if str(p["evaluation"] or "").startswith("passed"):
            return self._end(ref, "done", result=result, ended_why="finished, its test passed")
        if not untested:
            last = p["evaluation"] or "never evaluated"
            return {"error": f"its tests haven't passed (last: {last}). Write a test and "
                             "`evaluate` it, or give `untested` with why it can't be tested"}
        return self._end(ref, "done", result=f"{result} [untested: {untested}]"[:600],
                         ended_why="finished untested")

    def stop(self, ref, why):
        return self._end(ref, "stopped", ended_why=_clean(why, 200) or "stopped")

    # --- files ---------------------------------------------------------------------
    def _record(self, p, full, kind=None, note=None, by="you"):
        rel = os.path.relpath(full, os.path.realpath(self.folder(p))).replace(os.sep, "/")
        sha, size, now = digest(full), os.path.getsize(full), self.clock()
        row = self.memory._all("SELECT id, sha256 FROM artifacts WHERE project=? AND path=?",
                               (p["id"], rel))
        if row and row[0][1] == sha:
            return None
        if row:
            self.memory._exec("UPDATE artifacts SET ts=?, sha256=?, bytes=?, versions=versions+1, "
                              "note=COALESCE(?, note), by=? WHERE id=?",
                              (now, sha, size, _clean(note, 160) or None, by, row[0][0]))
        else:
            self.memory._exec(
                "INSERT INTO artifacts (project, ts, path, kind, sha256, bytes, versions, note, by) "
                "VALUES (?,?,?,?,?,?, 1, ?,?)",
                (p["id"], now, rel, kind if kind in KINDS else _kind(rel), sha, size,
                 _clean(note, 160) or None, by))
        self._set(p["id"])
        return rel

    def write(self, ref, path, text, kind=None, note=None):
        p = self.get(ref)
        if p is None or p["state"] != "active":
            return {"error": f"no open project {ref}"}
        full = self.inside(p, path)
        if full is None:
            return {"error": "that path leaves the project's folder: give one inside it"}
        data = str(text if text is not None else "").encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            return {"error": f"over {MAX_FILE_BYTES // 1000} KB: split it"}
        if not os.path.exists(full) and len(self.files(p["id"])) >= MAX_FILES:
            return {"error": f"{MAX_FILES} files already: tidy the project first"}
        if self.size(p) + len(data) > MAX_PROJECT_BYTES:
            return {"error": "the project folder is full"}
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        rel = self._record(p, full, kind, note)
        return {"id": p["id"], "wrote": os.path.relpath(full, self.folder(p)).replace(os.sep, "/"),
                "bytes": len(data), "changed": rel is not None}

    def read(self, ref, path, limit=6000):
        p = self.get(ref)
        full = self.inside(p, path) if p else None
        if full is None or not os.path.isfile(full):
            return {"error": f"no file {path} in that project"}
        with open(full, encoding="utf-8", errors="replace") as f:
            return {"path": path, "text": f.read(limit)}

    def size(self, p):
        total = 0
        for base, _, names in os.walk(self.folder(p)):
            total += sum(os.path.getsize(os.path.join(base, n)) for n in names
                         if os.path.isfile(os.path.join(base, n)))
        return total

    def sync(self, ref):
        """Files it made in the folder some other way (python, shell) are recorded too:
        new or changed ones, by hash. Returns their paths."""
        p = self.get(ref)
        if p is None or not os.path.isdir(self.folder(p)):
            return []
        got = []
        for base, dirs, names in os.walk(self.folder(p)):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".pytest_cache")]
            for n in sorted(names):
                full = os.path.realpath(os.path.join(base, n))
                if not full.startswith(os.path.realpath(self.folder(p)) + os.sep):
                    continue                       # a link out of the folder: never recorded
                if len(self.files(p["id"])) >= MAX_FILES:
                    return got
                rel = self._record(p, full, note=None, by="found")
                if rel:
                    got.append(rel)
        return got

    # --- evaluating -------------------------------------------------------------------
    def evaluate(self, ref, test="test_*.py"):
        """Run its own test in the folder: `python -I -B -m unittest` (or one test file;
        -B: a file rewritten within the same second at the same size must not run its old
        compiled copy, seen in tests 2026-11-14),
        the folder as working directory, a bare environment, EVAL_S at most. The result
        is recorded, pass or fail, and kept as a report file."""
        p = self.get(ref)
        if p is None or p["state"] != "active":
            return {"error": f"no open project {ref}"}
        test = str(test or "test_*.py").strip()
        if "*" in test:
            argv = [sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", ".", "-p", test]
        else:
            if self.inside(p, test) is None or not os.path.isfile(self.inside(p, test)):
                return {"error": f"no test file {test} in the project"}
            argv = [sys.executable, "-I", "-B", "-m", "unittest", test[:-3].replace("/", ".")
                    if test.endswith(".py") else test]
        env = {k: v for k, v in os.environ.items() if k in KEEP_ENV}
        started = self.clock()
        code, out, err = run_bounded(argv, EVAL_S, cwd=self.folder(p), env=env)
        text = (out + ("\n" + err if err else "")).strip()
        ran = re.search(r"Ran (\d+) tests?", text)
        n = int(ran.group(1)) if ran else 0
        ok = code == 0 and n > 0
        verdict = ("passed" if ok else "timed out" if code is None
                   else "no tests ran" if n == 0 else "failed")
        summary = f"{verdict}: {n} tests, exit {code}"
        self.memory._exec("UPDATE projects SET evals=evals+1, passed=passed+?, evaluation=? "
                          "WHERE id=?", (1 if ok else 0, summary, p["id"]))
        report = (f"# Evaluation {p['evals'] + 1}\n\n{time.strftime('%Y-%m-%d %H:%M', time.localtime(started))}"
                  f": {summary}\n\n```\n{text[-EVAL_KEEP:]}\n```\n")
        os.makedirs(os.path.join(self.folder(p), "evaluations"), exist_ok=True)
        with open(os.path.join(self.folder(p), "evaluations", f"{p['evals'] + 1:03d}.md"), "w",
                  encoding="utf-8") as f:
            f.write(report)
        self.sync(p["id"])
        return {"id": p["id"], "passed": ok, "verdict": verdict, "tests": n,
                "output": text[-600:]}

    # --- telling V ----------------------------------------------------------------------
    def line(self, p):
        files = self.files(p["id"])
        out = f"[{p['id']}] {p['name']}: {p['title']} ({len(files)} files"
        if p["evals"]:
            out += f"; tested {p['evals']} times, last: {p['evaluation']}"
        return out + ")"

    def words(self, now=None):
        rows = self.open()
        now = self.clock() if now is None else now
        ended = self._rows("state IN ('done','stopped') AND closed_at >= ? ORDER BY closed_at DESC "
                           "LIMIT 2", (now - 2 * 86400.0,))
        out = []
        if rows:
            out.append("Your projects (`project` write / read / evaluate / done; each has its own "
                       "folder, and only what's in it is the project's):\n"
                       + "\n".join("- " + self.line(p) for p in rows))
        if ended:
            out.append("Projects that ended lately: " + "; ".join(
                f"[{p['id']}] {p['name']} {p['state']}: {(p['result'] or p['ended_why'] or '')[:120]}"
                for p in ended))
        return out
