"""Changes to V's own code that Shaurya asks for out loud, handed to Claude on his Mac.

He says "reduce your latency" or "find the bug in your dances"; the mind passes it on
with `ask_claude`, and says it's working on it. The body keeps the request with his own
words as the ear heard them, not the mind's retelling: only something he said can start
a change, never a web page, an email or the mind's own idea. The Mac's worker
(scripts/claude_worker.py) takes it, has Claude make and test the change there, deploys
it, and reports back, and the mind tells him how it went.
"""
import json
import os
import threading
import time

HIS_WORDS_S = 180.0       # his request must be this recent
KEEP = 50


class CodeRequests:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def _save(self, rows):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rows[-KEEP:], f, indent=1)
        os.replace(tmp, self.path)

    def add(self, request, his_words):
        """his_words: [(ts, text)] the ear heard from him lately. None of them, no change."""
        now = self.clock()
        said = [t for ts, t in his_words if now - ts <= HIS_WORDS_S and t.strip()]
        request = str(request or "").strip()
        if not request:
            return {"error": "what should change?"}
        if not said:
            return {"error": "only Shaurya can ask for changes to your code, out loud, "
                             "and he hasn't said anything just now"}
        with self._lock:
            rows = self._load()
            rec = {"id": f"c{int(now)}-{len(rows) + 1}", "at": now, "status": "waiting",
                   "request": request[:1000], "his_words": said[-4:]}
            rows.append(rec)
            self._save(rows)
        return {"id": rec["id"], "queued": True}

    def waiting(self):
        return [r for r in self._load() if r["status"] == "waiting"]

    def working(self):
        return [r for r in self._load() if r["status"] == "working"]

    def claim(self, rid):
        with self._lock:
            rows = self._load()
            for r in rows:
                if r["id"] == rid and r["status"] == "waiting":
                    r.update(status="working", started=self.clock())
                    self._save(rows)
                    return r
        return None

    def finish(self, rid, ok, summary):
        with self._lock:
            rows = self._load()
            for r in rows:
                if r["id"] == rid and r["status"] == "working":
                    r.update(status="done" if ok else "failed", ended=self.clock(),
                             summary=str(summary or "")[:1500])
                    self._save(rows)
                    return r
        return None
