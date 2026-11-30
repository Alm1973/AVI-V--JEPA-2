"""What V remembers. Its own SQLite file, in its own home.

The file has a schema version (Phase 2.4, 2026-11-10). Opening an older file brings
it up to date one step at a time: a verified copy is taken first, each step runs in
one transaction that is undone if it fails, and a file that comes out damaged is
put back from the copy. A step is never edited once released; a change is a new one.
"""
import json
import re
import os
import shutil
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER, ts REAL NOT NULL, kind TEXT NOT NULL, detail TEXT);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, detail TEXT,
  situation TEXT, trigger TEXT, reaction TEXT, reaction_ts REAL, reward REAL);
CREATE INDEX IF NOT EXISTS actions_ts ON actions(ts);
CREATE TABLE IF NOT EXISTS decisions (
  ts REAL NOT NULL, trigger TEXT, features TEXT, acted INTEGER, by TEXT);
CREATE TABLE IF NOT EXISTS beliefs (
  key TEXT PRIMARY KEY, value TEXT, confidence REAL, evidence TEXT,
  updated REAL, asked_at REAL);
CREATE TABLE IF NOT EXISTS lessons (ts REAL NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS goals (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, text TEXT NOT NULL, done REAL);
CREATE TABLE IF NOT EXISTS thoughts (
  ts REAL NOT NULL, trigger TEXT, steps INTEGER, ended TEXT);
CREATE TABLE IF NOT EXISTS curves (
  ts REAL NOT NULL, name TEXT NOT NULL, value REAL, baseline REAL, note TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""          # version 1: everything before 2026-11-10

# One entry per step, keyed by the version it starts from. Plain statements only, so a
# step runs inside one transaction.
MIGRATIONS = {
    1: ("the conversation as it was said", [
        "CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, ts REAL NOT NULL, "
        "convo INTEGER NOT NULL, who TEXT NOT NULL, text TEXT NOT NULL, via TEXT)",
        "CREATE INDEX IF NOT EXISTS turns_ts ON turns(ts)"]),
    2: ("who V is, and its own history", [
        "CREATE TABLE IF NOT EXISTS identity_log (ts REAL NOT NULL, field TEXT NOT NULL, "
        "old TEXT, new TEXT, why TEXT, by TEXT)",
        "CREATE TABLE IF NOT EXISTS history (ts REAL NOT NULL, day TEXT NOT NULL, text TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS history_day ON history(day)"]),
    3: ("what V found that can wait for a good moment", [
        "CREATE TABLE IF NOT EXISTS deferred (id INTEGER PRIMARY KEY, ts REAL NOT NULL, "
        "text TEXT NOT NULL, source TEXT, importance REAL NOT NULL, state TEXT NOT NULL, "
        "offered INTEGER NOT NULL DEFAULT 0, offered_at REAL, closed_at REAL, outcome TEXT)",
        "CREATE INDEX IF NOT EXISTS deferred_state ON deferred(state)"]),
    4: ("work that resumes: tasks with checkpoints and limits", [
        "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, made REAL NOT NULL, "
        "updated REAL NOT NULL, text TEXT NOT NULL, why TEXT, state TEXT NOT NULL, "
        "checkpoint TEXT, steps INTEGER NOT NULL DEFAULT 0, max_steps INTEGER NOT NULL, "
        "stop_when TEXT, stop_at REAL, next_at REAL, blank INTEGER NOT NULL DEFAULT 0, "
        "same INTEGER NOT NULL DEFAULT 0, ended_why TEXT, result TEXT)",
        "CREATE INDEX IF NOT EXISTS tasks_state ON tasks(state)"]),
    5: ("what V has observed: reports, changes it may have seen, and what it believes is there", [
        "CREATE TABLE IF NOT EXISTS observations (id INTEGER PRIMARY KEY, ts REAL NOT NULL, "
        "kind TEXT NOT NULL, subject TEXT, value TEXT, confidence REAL NOT NULL, "
        "source TEXT NOT NULL, view TEXT, detail TEXT)",
        "CREATE INDEX IF NOT EXISTS observations_ts ON observations(ts)",
        "CREATE TABLE IF NOT EXISTS env_changes (id INTEGER PRIMARY KEY, view TEXT NOT NULL, "
        "subject TEXT NOT NULL, old TEXT, new TEXT NOT NULL, state TEXT NOT NULL, "
        "looks INTEGER NOT NULL DEFAULT 1, first_ts REAL NOT NULL, last_ts REAL NOT NULL, "
        "confidence REAL NOT NULL, source TEXT NOT NULL, baseline INTEGER NOT NULL DEFAULT 0, "
        "detail TEXT)",
        "CREATE INDEX IF NOT EXISTS env_changes_state ON env_changes(state)",
        "CREATE TABLE IF NOT EXISTS env_beliefs (view TEXT NOT NULL, subject TEXT NOT NULL, "
        "value TEXT NOT NULL, confidence REAL NOT NULL, source TEXT NOT NULL, "
        "first_seen REAL NOT NULL, last_seen REAL NOT NULL, looks INTEGER NOT NULL DEFAULT 1, "
        "detail TEXT, PRIMARY KEY (view, subject))"]),
    6: ("what V wonders about: each question, where it came from, its score, how it ended", [
        "CREATE TABLE IF NOT EXISTS curiosities (id INTEGER PRIMARY KEY, made REAL NOT NULL, "
        "updated REAL NOT NULL, question TEXT NOT NULL, source TEXT NOT NULL, trigger TEXT, "
        "why TEXT, evidence TEXT, next_step TEXT, novelty REAL NOT NULL, usefulness REAL NOT NULL, "
        "gain REAL NOT NULL, cost_steps INTEGER NOT NULL, interrupt REAL NOT NULL, "
        "risk TEXT NOT NULL, privacy TEXT NOT NULL, score REAL NOT NULL, state TEXT NOT NULL, "
        "task INTEGER, tries INTEGER NOT NULL DEFAULT 0, again_of INTEGER, outcome TEXT, "
        "ended_why TEXT, closed_at REAL, steps_used INTEGER)",
        "CREATE INDEX IF NOT EXISTS curiosities_state ON curiosities(state)"]),
    7: ("V's projects and what it made in them; model calls counted per task and question", [
        "CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY, made REAL NOT NULL, "
        "updated REAL NOT NULL, name TEXT NOT NULL UNIQUE, title TEXT NOT NULL, why TEXT, "
        "state TEXT NOT NULL, question INTEGER, task INTEGER, result TEXT, evaluation TEXT, "
        "evals INTEGER NOT NULL DEFAULT 0, passed INTEGER NOT NULL DEFAULT 0, ended_why TEXT, "
        "closed_at REAL)",
        "CREATE TABLE IF NOT EXISTS artifacts (id INTEGER PRIMARY KEY, project INTEGER NOT NULL, "
        "ts REAL NOT NULL, path TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL, "
        "bytes INTEGER NOT NULL, versions INTEGER NOT NULL DEFAULT 1, note TEXT, by TEXT, "
        "UNIQUE (project, path))",
        "ALTER TABLE tasks ADD COLUMN calls INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE curiosities ADD COLUMN calls_used INTEGER"]),
    8: ("permission levels: every outside call audited; drafts waiting for his approval", [
        "CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, ts REAL NOT NULL, "
        "tool TEXT NOT NULL, level INTEGER NOT NULL, decision TEXT NOT NULL, reason TEXT, "
        "args_hash TEXT, woke TEXT, approval INTEGER)",
        "CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts)",
        "CREATE TABLE IF NOT EXISTS approvals (id INTEGER PRIMARY KEY, made REAL NOT NULL, "
        "tool TEXT NOT NULL, args TEXT NOT NULL, why TEXT, state TEXT NOT NULL, "
        "expires REAL NOT NULL, closed REAL, woke TEXT, result TEXT)"]),
    9: ("V's proposals to improve its own software, and what became of each (Phase 7)", [
        "CREATE TABLE IF NOT EXISTS proposals (id INTEGER PRIMARY KEY, made REAL NOT NULL, "
        "updated REAL NOT NULL, problem TEXT NOT NULL, evidence TEXT NOT NULL, gain TEXT, "
        "metric TEXT NOT NULL, risk TEXT, rollback TEXT, kind TEXT NOT NULL, state TEXT NOT NULL, "
        "reason TEXT, candidate TEXT, report TEXT, decided_by TEXT)",
        "CREATE INDEX IF NOT EXISTS proposals_state ON proposals(state)"]),
    10: ("indexes for what a thought reads every time, as the memory grows (2026-11-30)", [
        "CREATE INDEX IF NOT EXISTS turns_convo ON turns(convo, ts)",
        "CREATE INDEX IF NOT EXISTS thoughts_ts ON thoughts(ts)",
        "CREATE INDEX IF NOT EXISTS lessons_ts ON lessons(ts)"]),
}
SCHEMA_VERSION = max(MIGRATIONS) + 1
_ADD_COLUMN = re.compile(r"^ALTER TABLE (\w+) ADD COLUMN (\w+)", re.I)


def _has_column(db, sql):
    """An ADD COLUMN whose column is already there (a file that was set back to an older
    version) is skipped, so a step can be run again: SQLite has no IF NOT EXISTS for it."""
    m = _ADD_COLUMN.match(sql.strip())
    return bool(m) and any(r[1] == m.group(2) for r in db.execute(f"PRAGMA table_info({m.group(1)})"))
KEEP_PRE_COPIES = 2


class MigrationError(Exception):
    pass


def _counts(con):
    names = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return {n: con.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0] for n in names}


def _copy_verified(db, dest):
    """A whole copy of an open database (WAL included), checked before it counts."""
    part = dest + ".part"
    out = sqlite3.connect(part)
    try:
        db.backup(out)
        out.execute("PRAGMA journal_mode=DELETE")
        out.commit()
        ok = out.execute("PRAGMA integrity_check").fetchone()[0]
        same = _counts(out) == _counts(db)
    finally:
        out.close()
    if ok != "ok" or not same:
        os.remove(part)
        raise MigrationError(f"the copy before migrating didn't verify ({ok})")
    os.replace(part, dest)
    return dest


class Memory:
    def __init__(self, path=":memory:", clock=time.time):
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30.0)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.clock = clock
        self.lock = threading.RLock()
        self.path = path
        self.migrated = self._migrate()

    def schema_version(self):
        row = self.db.execute("SELECT value FROM kv WHERE key='schema_version'").fetchone()
        return int(json.loads(row[0])) if row else 1

    def _migrate(self):
        """Bring the file to SCHEMA_VERSION. Returns the steps taken, as
        [(from, to, what)]. Raises MigrationError and leaves the file as it was."""
        have = self.schema_version()
        if have > SCHEMA_VERSION:
            raise MigrationError(f"this memory is version {have}; this code knows up to "
                                 f"{SCHEMA_VERSION}. Not opening it with older code.")
        if have == SCHEMA_VERSION:
            return []
        on_disk = self.path not in (":memory:", "") and not str(self.path).startswith("file:")
        empty = not any(_counts(self.db).values())
        copy = None
        if on_disk and not empty:
            copy = _copy_verified(self.db, f"{self.path}.pre-v{SCHEMA_VERSION}")
            old = sorted((f for f in os.listdir(os.path.dirname(os.path.abspath(self.path)))
                          if f.startswith(os.path.basename(self.path) + ".pre-v")
                          and not f.endswith(".part")),
                         key=lambda f: int(f.rsplit("v", 1)[1]))
            for f in old[:-KEEP_PRE_COPIES]:
                os.remove(os.path.join(os.path.dirname(os.path.abspath(self.path)), f))
        steps = []
        for v in range(have, SCHEMA_VERSION):
            what, statements = MIGRATIONS[v]
            self.db.commit()
            try:
                self.db.execute("BEGIN IMMEDIATE")
                for sql in statements:
                    if not _has_column(self.db, sql):
                        self.db.execute(sql)
                self.db.execute("INSERT OR REPLACE INTO kv VALUES ('schema_version', ?)",
                                (json.dumps(v + 1),))
                self.db.commit()
            except Exception as exc:
                self.db.rollback()
                raise MigrationError(f"step {v} -> {v + 1} ({what}) failed and was undone: "
                                     f"{exc!r}") from exc
            steps.append((v, v + 1, what))
        ok = self.db.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            if copy:
                self.db.close()
                for ext in ("", "-wal", "-shm"):
                    if os.path.exists(self.path + ext):
                        os.remove(self.path + ext)
                shutil.copyfile(copy, self.path)
            raise MigrationError(f"the memory failed its check after migrating ({ok})"
                                 + ("; put back from the copy taken before" if copy else ""))
        log = self.get("migrations", []) or []
        log.append({"ts": time.time(), "from": have, "to": SCHEMA_VERSION,
                    "copy": os.path.basename(copy) if copy else None})
        self.put("migrations", log[-20:])
        return steps

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def close(self):
        self.db.close()

    # --- small values -----------------------------------------------------
    def get(self, key, default=None):
        rows = self._all("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(rows[0][0]) if rows else default

    def put(self, key, value):
        self._exec("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value)))

    # --- the conversation, as it was said (Phase 2, 2026-11-10) -------------
    def turn(self, who, text, via="voice", ts=None, gap_s=900.0):
        """One line of talk: who is "him" or "you". Lines closer than gap_s belong to
        the same conversation; a longer silence starts a new one. Returns the
        conversation's id, or None for an empty line or the same line twice."""
        text = (text or "").strip()
        if not text:
            return None
        ts = self.clock() if ts is None else float(ts)
        with self.lock:
            last = self._all("SELECT ts, convo, who, text FROM turns ORDER BY ts DESC, id DESC LIMIT 1")
            if last and last[0][2] == who and last[0][3] == text and abs(ts - last[0][0]) < 3.0:
                return None
            convo = 1 if not last else last[0][1] + (1 if ts - last[0][0] > gap_s else 0)
            self._exec("INSERT INTO turns (ts, convo, who, text, via) VALUES (?,?,?,?,?)",
                       (ts, convo, who, text, via))
            return convo

    def conversation(self, now=None, gap_s=900.0):
        """The conversation still going at `now` (its last line under gap_s ago), oldest
        first, as dicts; [] when there is none."""
        now = self.clock() if now is None else float(now)
        last = self._all("SELECT ts, convo FROM turns WHERE ts <= ? ORDER BY ts DESC, id DESC LIMIT 1",
                         (now,))
        if not last or now - last[0][0] > gap_s:
            return []
        rows = self._all("SELECT ts, who, text, via FROM turns WHERE convo = ? AND ts <= ? "
                         "ORDER BY ts, id", (last[0][1], now))
        return [{"ts": ts, "who": who, "text": text, "via": via} for ts, who, text, via in rows]

    def turns(self, limit=2000):
        """The newest `limit` lines of every conversation, newest first."""
        rows = self._all("SELECT ts, convo, who, text FROM turns ORDER BY ts DESC, id DESC LIMIT ?",
                         (int(limit),))
        return [{"ts": ts, "convo": c, "who": who, "text": text} for ts, c, who, text in rows]

    # --- events -----------------------------------------------------------
    def event(self, ev):
        self._exec("INSERT INTO events VALUES (?,?,?,?)",
                   (ev.get("seq"), ev["ts"], ev["kind"],
                    json.dumps(ev.get("detail") or {})))

    def events(self, since=0.0, kinds=None):
        rows = self._all("SELECT ts, kind, detail FROM events WHERE ts >= ? ORDER BY ts",
                         (float(since),))
        return [(ts, k, json.loads(d or "{}")) for ts, k, d in rows
                if kinds is None or k in kinds]

    def last_event(self, kinds, since=0.0):
        """When the newest event of these kinds happened, or None."""
        marks = ",".join("?" * len(kinds))
        rows = self._all(f"SELECT MAX(ts) FROM events WHERE ts >= ? AND kind IN ({marks})",
                         (float(since), *kinds))
        return rows[0][0] if rows else None

    # --- actions and how he reacted ----------------------------------------
    def action(self, kind, detail, situation=None, trigger=None):
        cur = self._exec(
            "INSERT INTO actions (ts, kind, detail, situation, trigger) VALUES (?,?,?,?,?)",
            (self.clock(), kind, str(detail)[:500], json.dumps(situation or {}), trigger))
        return cur.lastrowid

    def react(self, action_id, reaction, reward):
        self._exec("UPDATE actions SET reaction=?, reaction_ts=?, reward=? WHERE id=?",
                   (reaction, self.clock(), reward, action_id))

    def open_actions(self):
        return self._all("SELECT id, ts, kind FROM actions WHERE reaction IS NULL ORDER BY ts")

    def actions(self, since=0.0, limit=None):
        cols = "id, ts, kind, detail, situation, trigger, reaction, reward"
        if limit:
            # Only the newest `limit` from the database (it read them all and kept the
            # last few: 70 ms a thought on two years of memory, and growing; 2026-11-30).
            rows = self._all(f"SELECT {cols} FROM actions WHERE ts >= ? ORDER BY ts DESC, id DESC "
                             "LIMIT ?", (float(since), int(limit)))[::-1]
        else:
            rows = self._all(f"SELECT {cols} FROM actions WHERE ts >= ? ORDER BY ts", (float(since),))
        return [{"id": r[0], "ts": r[1], "kind": r[2], "detail": r[3],
                 "situation": json.loads(r[4] or "{}"), "trigger": r[5],
                 "reaction": r[6], "reward": r[7]} for r in rows]

    # --- decisions (what the decision copy learns from) --------------------
    def decision(self, trigger, features, acted, by="mind"):
        self._exec("INSERT INTO decisions VALUES (?,?,?,?,?)",
                   (self.clock(), trigger, json.dumps(features), int(bool(acted)), by))

    def decisions(self, by="mind"):
        rows = self._all("SELECT ts, trigger, features, acted FROM decisions "
                         "WHERE by = ? ORDER BY ts", (by,))
        return [(ts, t, json.loads(f), bool(a)) for ts, t, f, a in rows]

    # --- beliefs ----------------------------------------------------------
    def believe(self, key, value, confidence=0.5, evidence=""):
        confidence = max(0.0, min(1.0, float(confidence)))
        self._exec(
            "INSERT INTO beliefs (key, value, confidence, evidence, updated) VALUES (?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "confidence=excluded.confidence, evidence=excluded.evidence, updated=excluded.updated",
            (key, str(value), confidence, str(evidence)[:300], self.clock()))

    def asked(self, key):
        self._exec("UPDATE beliefs SET asked_at=? WHERE key=?", (self.clock(), key))

    def forget(self, key):
        return self._exec("DELETE FROM beliefs WHERE key=?", (key,)).rowcount

    def beliefs(self, query=None, limit=30):
        rows = self._all("SELECT key, value, confidence, evidence, updated, asked_at "
                         "FROM beliefs ORDER BY updated DESC")
        out = [{"key": k, "value": v, "confidence": c, "evidence": e,
                "updated": u, "asked_at": a} for k, v, c, e, u, a in rows]
        if query:
            q = query.lower()
            out = [b for b in out if q in b["key"].lower() or q in b["value"].lower()]
        return out[:limit]

    # --- lessons, goals, thoughts, curves ----------------------------------
    def lesson(self, text):
        self._exec("INSERT INTO lessons VALUES (?,?)", (self.clock(), str(text)[:500]))

    def lessons(self, limit=12):
        rows = self._all("SELECT text FROM lessons ORDER BY ts DESC LIMIT ?", (limit,))
        return [r[0] for r in rows]

    def replace_lessons(self, texts):
        """A reviewed set in place of everything written before. The old ones move to
        old_lessons rather than vanish, so a bad review can be looked back on."""
        texts = [str(t)[:500] for t in texts if str(t).strip()]
        if not texts:
            return 0
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS old_lessons "
                            "(ts REAL NOT NULL, text TEXT NOT NULL, retired REAL)")
            now = self.clock()
            self.db.execute("INSERT INTO old_lessons SELECT ts, text, ? FROM lessons", (now,))
            self.db.execute("DELETE FROM lessons")
            # Oldest first, so lessons() still lists the first one first after a review.
            for i, text in enumerate(reversed(texts)):
                self.db.execute("INSERT INTO lessons VALUES (?,?)", (now + i * 1e-3, text))
            self.db.commit()
        return len(texts)

    def goal(self, text):
        return self._exec("INSERT INTO goals (ts, text) VALUES (?,?)",
                          (self.clock(), str(text)[:300])).lastrowid

    def finish_goal(self, goal_id):
        self._exec("UPDATE goals SET done=? WHERE id=?", (self.clock(), goal_id))

    def goals(self):
        return [{"id": i, "text": t} for i, t in self._all(
            "SELECT id, text FROM goals WHERE done IS NULL ORDER BY ts")]

    def thought(self, trigger, steps, ended):
        self._exec("INSERT INTO thoughts VALUES (?,?,?,?)",
                   (self.clock(), trigger, steps, ended))

    def curve(self, name, value, baseline=None, note=None):
        self._exec("INSERT INTO curves VALUES (?,?,?,?,?)",
                   (self.clock(), name, value, baseline, note))

    def curves(self, name=None, limit=200):
        q = "SELECT ts, name, value, baseline, note FROM curves"
        args = ()
        if name:
            q, args = q + " WHERE name = ?", (name,)
        rows = self._all(q + " ORDER BY ts DESC LIMIT ?", args + (limit,))
        return [{"ts": t, "name": n, "value": v, "baseline": b, "note": x}
                for t, n, v, b, x in reversed(rows)]
