"""What V remembers. Its own SQLite file, in its own home."""
import json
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
CREATE TABLE IF NOT EXISTS turns (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, convo INTEGER NOT NULL, who TEXT NOT NULL,
  text TEXT NOT NULL, via TEXT);
CREATE INDEX IF NOT EXISTS turns_ts ON turns(ts);
"""


class Memory:
    def __init__(self, path=":memory:", clock=time.time):
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30.0)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.clock = clock
        self.lock = threading.RLock()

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
        q = ("SELECT id, ts, kind, detail, situation, trigger, reaction, reward "
             "FROM actions WHERE ts >= ? ORDER BY ts")
        rows = self._all(q, (float(since),))
        rows = rows[-limit:] if limit else rows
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
