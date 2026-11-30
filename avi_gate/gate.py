"""avi-gate: where V's actions outside the machine actually happen (lockdown stage S1,
2026-11-30). Runs as its own standard account, `avi-gate`, which V's account (`avi`)
can't become, on 127.0.0.1:8767.

Why: V's tools check every outside call (avi_home/permits.py), but that check runs as
`avi`, beside code `avi` can write, with secrets `avi` can read (bypass audit B1-B6 in
V_HANDOFF.md). Here the secrets (the email vault, the Google token, the screen helper's
token, his private list) live in C:\\Program Files\\AVI gate, readable by avi-gate and Administrators
only, and the same permits.py, from a read-only copy of V's code, decides. Drafts,
approvals and the audit live in this gate's own database, which `avi` can't write, so V
can't approve its own drafts or rewrite the audit (B5). He approves with
`gate.py approve <id>`; the gate runs the call once, exactly as drafted.

    gate.py serve [--root "C:\\Program Files\\AVI gate"]   the service (its scheduled task)
    gate.py approvals | approve <id> | deny <id> | audit [n] | blocked
The mind's side (avi_home/tools.py, gate mode) sends GATED calls here and nothing else.
If the gate is down, those calls fail closed; the mind keeps running.
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8767
GATED = ("web_search", "web_fetch", "email_send", "email_read", "google", "screen_read", "screen_act")
RUN_EVERY_S = 5.0
MAX_BODY = 256 * 1024


def default_root():
    # Not under C:\AVI: avi has full control there and could swap the folder.
    return os.environ.get("V_GATE_ROOT") or os.path.join(
        os.environ.get("ProgramFiles") or r"C:\Program Files", "AVI gate")


def load_code(code):
    """V's modules from the gate's read-only copy of avi_home."""
    if code not in sys.path:
        sys.path.insert(0, code)
    import email_tool
    import google_tool
    import memory as memory_mod
    import permits
    import tools
    return {"email_tool": email_tool, "google_tool": google_tool, "memory": memory_mod,
            "permits": permits, "tools": tools}


class Executor:
    """Does each gated call, with the gate's secrets. One method per tool."""

    def __init__(self, root, mods, screen_token=None):
        self.root, self.m = root, mods
        self.mail = mods["email_tool"].Mail(mods["email_tool"].vault_path(root))
        self.google = mods["google_tool"].Google(root)
        self.screen_token = screen_token

    def _screen(self, path, data=None):
        import urllib.request
        t = self.m["tools"]
        req = urllib.request.Request(t.SCREEN + path,
                                     data=None if data is None else json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json",
                                              "X-Gate-Token": self.screen_token or ""})
        with urllib.request.urlopen(req, timeout=self.m["permits"].TIMEOUTS["screen"]) as r:
            return json.load(r)

    def run(self, tool, args):
        t = self.m["tools"]
        if tool == "web_search":
            return t.search(args.get("query"))
        if tool == "web_fetch":
            return t.strip_html(t.fetch(args.get("url")))[int(args.get("offset") or 0):]
        if tool == "email_send":
            return self.mail.send(args.get("to"), args.get("subject"), args.get("body"))
        if tool == "email_read":
            return json.dumps(self.mail.read(args.get("limit", 10), args.get("unread_only", True)))
        if tool == "google":
            return _text(self.google.run(**args))
        if tool == "screen_read":
            return json.dumps(self._screen("/read"))
        if tool == "screen_act":
            return json.dumps(self._screen("/act", {k: args.get(k) for k in ("action", "x", "y", "text")}))
        return f"the gate doesn't do {tool}"


def _text(out):
    return out if isinstance(out, str) else json.dumps(out, default=str)


class Gate:
    def __init__(self, root, mods=None, executor=None, clock=time.time):
        self.root = root
        self.m = mods or load_code(os.path.join(root, "code"))
        self.clock = clock
        cfg = self._config()
        self.memory = self.m["memory"].Memory(os.path.join(root, "gate.db"), clock=clock)
        if cfg.get("his_email"):
            self.memory.put("his_email", cfg["his_email"])
        self.his_email = cfg.get("his_email") or ""
        self.exe = executor or Executor(root, self.m, cfg.get("screen_token"))
        # The words under a click come from the screen helper, through the gate's own
        # token. Without them every click looked safe (review, 2026-11-30).
        self.permits = self.m["permits"].Gate(self.memory, root, clock=clock,
                                              his_address=lambda: self.his_email,
                                              screen_lines=self._screen_lines)
        self.lock = threading.Lock()

    def _screen_lines(self):
        return (self.exe._screen("/read") or {}).get("lines", [])

    def _config(self):
        try:
            with open(os.path.join(self.root, "gate.json"), encoding="utf-8-sig") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def call(self, tool, args, woke=None, personal=False):
        """{decision, level, why, result?, draft?}: the authoritative check, then the call."""
        args = dict(args) if isinstance(args, dict) else {}
        if tool not in GATED:
            return {"decision": "refuse", "level": None, "why": f"the gate doesn't do {tool}"}
        if tool == "email_send" and str(args.get("to")).strip().lower() in ("him", "me", "shaurya", "his"):
            if not self.his_email:
                return {"decision": "refuse", "level": 4, "why": "the gate doesn't know his address"}
            args["to"] = self.his_email
        with self.lock:
            decision, lv, why = self.permits.check(tool, args, personal=bool(personal))
            if decision == "refuse":
                self.permits.audit(tool, lv, "refused", why, args, woke)
                return {"decision": "refuse", "level": lv, "why": why}
            if decision == "draft":
                i = self.permits.draft(tool, args, why, woke)
                self.permits.audit(tool, lv, "drafted", why, args, woke, i)
                return {"decision": "draft", "level": lv, "why": why, "draft": i}
            self.permits.audit(tool, lv, "ran", why, args, woke)
        try:
            return {"decision": "run", "level": lv, "why": why, "result": self.exe.run(tool, args)}
        except Exception as exc:
            return {"decision": "run", "level": lv, "why": why, "result": f"{tool} failed: {exc!r}"[:600]}

    def run_approved(self):
        """Drafts he approved: each runs once, exactly as drafted. Returns what happened."""
        out = []
        with self.lock:
            todo = self.permits.approved()
        for d in todo:
            try:
                got = _text(self.exe.run(d["tool"], d["args"]))
            except Exception as exc:
                got = f"{d['tool']} failed: {exc!r}"
            with self.lock:
                self.permits.result(d["id"], got)
                self.permits.audit(d["tool"], self.m["permits"].level(d["tool"], d["args"]), "ran",
                                   "he approved it", d["args"], "approved", d["id"])
            out.append({"id": d["id"], "tool": d["tool"], "result": got[:300]})
        return out

    def done(self, after=0):
        """What approved drafts came to, for the mind (read only)."""
        with self.lock:
            rows = self.memory._all("SELECT id, tool, state, result FROM approvals WHERE id > ? AND "
                                    "state IN ('used','denied','expired') ORDER BY id", (int(after),))
        return [{"id": i, "tool": t, "state": s, "result": (r or "")[:300]} for i, t, s, r in rows]

    def blocked(self, hours=24):
        with self.lock:
            return self.memory._all("SELECT ts, tool, reason FROM audit WHERE decision='refused' AND ts > ? "
                                "ORDER BY ts", (self.clock() - hours * 3600,))


def handler_for(gate):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            data = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/health":
                return self._send({"ok": True})
            if self.path.startswith("/done"):
                after = self.path.partition("after=")[2] or "0"
                return self._send({"done": gate.done(int(after) if after.isdigit() else 0)})
            self._send({"error": "no such thing"}, 404)

        def do_POST(self):
            # No approve here: whoever can reach this port (V included) can only ask.
            if self.path != "/call":
                return self._send({"error": "no such thing"}, 404)
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                return self._send({"error": "too big"}, 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send({"error": "not json"}, 400)
            self._send(gate.call(body.get("tool"), body.get("args"), body.get("woke"),
                                 body.get("personal")))
    return Handler


def serve(gate, port=PORT, stop=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_for(gate))

    def approvals():
        while not (stop and stop.is_set()):
            try:
                gate.run_approved()
            except Exception as exc:
                print(f"[gate] approved run failed: {exc!r}", flush=True)
            if stop:
                stop.wait(RUN_EVERY_S)
            else:
                time.sleep(RUN_EVERY_S)
    threading.Thread(target=approvals, daemon=True).start()
    print(f"[gate {time.strftime('%H:%M:%S')}] ready on 127.0.0.1:{port}", flush=True)
    return server


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = default_root()
    if "--root" in argv:
        i = argv.index("--root")
        root = argv[i + 1]
        del argv[i:i + 2]
    what = argv[0] if argv else ""
    if what == "serve":
        from avi_gate import proxy               # pip for V's account, PyPI only (S3)
        try:
            proxy.start()
        except OSError as exc:
            print(f"[gate] package proxy didn't start: {exc!r}", flush=True)
        serve(Gate(root)).serve_forever()
        return 0
    if what not in ("approvals", "approve", "deny", "audit", "blocked"):
        print("usage: gate.py [--root DIR] serve | approvals | approve <id> | deny <id> | audit [n] | blocked")
        return 2
    mods = load_code(os.path.join(root, "code"))
    memory = mods["memory"].Memory(os.path.join(root, "gate.db"))
    p = mods["permits"]
    if what == "approvals":
        out = p.listing(memory)
    elif what in ("approve", "deny"):
        out = p.decide(memory, int(argv[1]), what == "approve").replace("V runs it once, at its next tick",
                                                                         "the gate runs it once, within seconds")
    elif what == "audit":
        n = int(argv[1]) if len(argv) > 1 else 20
        out = memory._all("SELECT ts, tool, level, decision, reason FROM audit ORDER BY id DESC LIMIT ?", (n,))
    else:
        out = memory._all("SELECT ts, tool, reason FROM audit WHERE decision='refused' AND ts > ? ORDER BY ts",
                          (time.time() - 86400,))
    print(json.dumps(out, indent=1, default=str))
    memory.close()
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.exit(main())
