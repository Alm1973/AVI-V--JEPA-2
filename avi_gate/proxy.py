"""The gate's package proxy (lockdown stage S3, 2026-11-30): with V's account cut off
from the network, pip still works through here. HTTPS CONNECT only, to an allowlist
(PyPI by his decision: pypi.org and files.pythonhosted.org, port 443). Everything else
is refused and logged. Runs inside the gate's process, as avi-gate, on 127.0.0.1:8768.
pip finds it through avi's pip.ini (lockdown.ps1 -Apply -Stage 3 writes it).

The tunnel is opaque TLS: this sees which host V's pip asks for, never what it sends.
"""
import select
import socket
import socketserver
import threading
import time

PORT = 8768
ALLOW = {("pypi.org", 443), ("files.pythonhosted.org", 443)}
IDLE_S = 120
HEAD_MAX = 8192


def parse_connect(head):
    """('host', port) from a CONNECT request line, or None."""
    try:
        line = head.split(b"\r\n", 1)[0].decode("ascii")
        method, target, _ = line.split(" ", 2)
        if method.upper() != "CONNECT":
            return None
        host, _, port = target.rpartition(":")
        return host.strip("[]").lower(), int(port)
    except (ValueError, UnicodeDecodeError):
        return None


def make_server(allow=None, port=PORT, log=print, connect=socket.create_connection):
    allow = set(allow if allow is not None else ALLOW)

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            c = self.request
            c.settimeout(15)
            head = b""
            try:
                while b"\r\n\r\n" not in head and len(head) < HEAD_MAX:
                    got = c.recv(1024)
                    if not got:
                        return
                    head += got
            except OSError:
                return
            target = parse_connect(head)
            if target is None or target not in allow:
                log(f"[proxy {time.strftime('%H:%M:%S')}] refused {target or head[:60]!r}")
                c.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            try:
                up = connect(target, timeout=15)
            except OSError:
                c.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            early = head.split(b"\r\n\r\n", 1)[1]     # anything sent before our answer
            if early:
                up.sendall(early)
            pipe(c, up)

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server(("127.0.0.1", port), Handler)


def pipe(a, b):
    a.settimeout(None)
    b.settimeout(None)
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], IDLE_S)
            if not r:
                return
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        return
    finally:
        for s in (a, b):
            try:
                s.close()
            except OSError:
                pass


def start(allow=None, port=PORT, log=print):
    srv = make_server(allow, port, log)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
