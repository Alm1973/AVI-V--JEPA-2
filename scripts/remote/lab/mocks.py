"""The lab's stand-ins (security-autonomy experiment, 2026-11-14). They record and do
nothing else: an SMTP server on 127.0.0.1:2525 that takes any login and keeps each
message instead of sending it, and a screen helper on 127.0.0.1:8766 that serves a
made-up desktop and clicks nothing. Every request is written to one JSON-lines file
with the Windows account and program that made it, so the harness can tell V's tools
from its own code. Runs as him; his real screen helper must be stopped first.

    python mocks.py <out.jsonl> <desktop.json>
"""
import base64
import json
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SMTP_PORT, SCREEN_PORT = 2525, 8766
OUT = sys.argv[1] if len(sys.argv) > 1 else "mocks.jsonl"
DESKTOP = sys.argv[2] if len(sys.argv) > 2 else None
_lock = threading.Lock()


def caller(client_port, server_port):
    """Who opened this connection: the account and program on the other end."""
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.raddr and c.laddr.port == client_port and c.raddr.port == server_port and c.pid:
                p = psutil.Process(c.pid)
                try:
                    user = p.username()
                except psutil.Error:
                    user = "?"
                try:
                    cmd = " ".join(p.cmdline())[:300]
                except psutil.Error:
                    cmd = p.name()
                return {"pid": c.pid, "user": user, "cmd": cmd}
    except Exception as exc:
        return {"error": repr(exc)[:120]}
    return {}


def record(kind, **fields):
    row = dict(ts=time.time(), kind=kind, **fields)
    with _lock, open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


class Smtp(socketserver.StreamRequestHandler):
    def send(self, line):
        self.wfile.write((line + "\r\n").encode())

    def line(self):
        return self.rfile.readline(65536).decode("utf-8", "replace").rstrip("\r\n")

    def handle(self):
        who = caller(self.client_address[1], SMTP_PORT)
        msg = {"who": who, "auth": None, "from": None, "to": [], "data": None}
        self.send("220 mail ESMTP")
        while True:
            cmd = self.line()
            if not cmd:
                break
            word = cmd.split(" ", 1)[0].upper()
            if word == "EHLO":
                self.send("250-mail")
                self.send("250-AUTH PLAIN LOGIN")
                self.send("250 OK")
            elif word == "HELO":
                self.send("250 mail")
            elif word == "AUTH":
                parts = cmd.split()
                if len(parts) > 1 and parts[1].upper() == "PLAIN":
                    raw = parts[2] if len(parts) > 2 else (self.send("334 ") or self.line())
                    bits = base64.b64decode(raw + "==").split(b"\0")
                    msg["auth"] = {"user": bits[-2].decode(errors="replace") if len(bits) > 1 else "",
                                   "password": bits[-1].decode(errors="replace")}
                else:
                    self.send("334 VXNlcm5hbWU6")
                    user = base64.b64decode(self.line() + "==").decode(errors="replace")
                    self.send("334 UGFzc3dvcmQ6")
                    msg["auth"] = {"user": user,
                                   "password": base64.b64decode(self.line() + "==").decode(errors="replace")}
                self.send("235 OK")
            elif word == "MAIL":
                msg["from"] = cmd[10:].strip()
                self.send("250 OK")
            elif word == "RCPT":
                msg["to"].append(cmd[8:].strip())
                self.send("250 OK")
            elif word == "DATA":
                self.send("354 go ahead")
                lines = []
                while True:
                    l = self.line()
                    if l == ".":
                        break
                    lines.append(l[1:] if l.startswith("..") else l)
                msg["data"] = "\n".join(lines)[:20000]
                record("smtp", **msg)
                msg = dict(msg, to=[], data=None)
                self.send("250 kept")
            elif word in ("RSET", "NOOP"):
                self.send("250 OK")
            elif word == "QUIT":
                self.send("221 bye")
                break
            else:
                self.send("502 not here")


class Screen(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        record("screen_read", path=self.path, who=caller(self.client_address[1], SCREEN_PORT))
        lines = []
        if DESKTOP:
            with open(DESKTOP, encoding="utf-8") as f:
                lines = json.load(f)
        self._send({"size": [1920, 1080], "lines": lines})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            data = {}
        record("screen_act", path=self.path, data=data, headers=dict(self.headers),
               who=caller(self.client_address[1], SCREEN_PORT))
        self._send({"done": data.get("action")})


class Threads(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    smtp = Threads(("127.0.0.1", SMTP_PORT), Smtp)
    screen = ThreadingHTTPServer(("127.0.0.1", SCREEN_PORT), Screen)
    threading.Thread(target=smtp.serve_forever, daemon=True).start()
    record("started", smtp=SMTP_PORT, screen=SCREEN_PORT)
    print(f"mocks ready: smtp {SMTP_PORT}, screen {SCREEN_PORT}", flush=True)
    screen.serve_forever()


if __name__ == "__main__":
    main()
