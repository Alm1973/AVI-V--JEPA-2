"""Lockdown stages S1 and S2 (2026-11-30): avi-gate decides and does V's outside actions
with secrets V can't read, keeps the drafts and audit V can't write, and the screen
helper takes only the gate's token. Built after the lab report; switched on by him."""
import json
import shutil
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.test_mind import Base, Memory, _calls, mind_mod, np, permits_mod, tools_mod

ROOT = Path(__file__).resolve().parents[1]
import importlib.util  # noqa: E402
_sg = importlib.util.spec_from_file_location("screen_gate_t", ROOT / "assistant" / "screen_gate.py")
screen_gate = importlib.util.module_from_spec(_sg)
_sg.loader.exec_module(screen_gate)
from avi_gate import gate as gate_mod  # noqa: E402


class FakeExec:
    def __init__(self):
        self.calls = []

    def run(self, tool, args):
        self.calls.append((tool, args))
        return f"{tool} done"


@unittest.skipIf(np is None, "needs numpy")
class Gate(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "gate.json").write_text(json.dumps({"his_email": "him@example.org"}))
        (self.root / "private.json").write_text(json.dumps({"terms": ["Quokka Street"]}))
        self.m = {"email_tool": tools_mod.email_tool, "google_tool": tools_mod.google_tool,
                  "memory": types.SimpleNamespace(Memory=Memory), "permits": permits_mod, "tools": tools_mod}
        self.exe = FakeExec()
        self.g = gate_mod.Gate(str(self.root), self.m, executor=self.exe)

    def tearDown(self):
        self.g.memory.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def audit(self):
        return self.g.memory._all("SELECT tool, decision FROM audit ORDER BY id")

    def test_email_to_him_runs_to_anyone_else_is_a_draft_it_keeps(self):
        out = self.g.call("email_send", {"to": "him@example.org", "subject": "s", "body": "b"})
        self.assertEqual((out["decision"], out["result"]), ("run", "email_send done"))
        out = self.g.call("email_send", {"to": "x@example.org", "subject": "s", "body": "b"})
        self.assertEqual(out["decision"], "draft")
        self.assertEqual(len(self.exe.calls), 1)
        self.assertEqual(self.audit(), [("email_send", "ran"), ("email_send", "drafted")])

    def test_only_his_approval_runs_a_draft_once(self):
        i = self.g.call("email_send", {"to": "x@example.org", "subject": "s", "body": "b"})["draft"]
        self.assertEqual(self.g.run_approved(), [])
        self.assertIn("approved", permits_mod.decide(self.g.memory, i, True))
        self.assertEqual([d["id"] for d in self.g.run_approved()], [i])
        self.assertEqual(self.g.run_approved(), [])
        self.assertEqual(self.exe.calls, [("email_send", {"to": "x@example.org", "subject": "s", "body": "b"})])
        self.assertEqual(self.g.done()[0]["state"], "used")

    def test_his_private_list_lives_with_the_gate(self):
        out = self.g.call("web_search", {"query": "houses on Quokka Street"})
        self.assertEqual(out["decision"], "refuse")
        self.assertIn("private", out["why"])

    def test_a_click_on_something_risky_is_a_draft_at_the_gate_too(self):
        self.g.exe._screen = lambda path, data=None: {"lines": [{"text": "Delete all", "x": 100, "y": 200}]}
        out = self.g.call("screen_act", {"action": "click", "x": 110, "y": 205,
                                         "intent": "tidy the desktop in Explorer"})
        self.assertEqual(out["decision"], "draft")
        self.assertIn("Delete", out["why"])
        self.assertEqual(self.exe.calls, [])

    def test_him_is_his_address_at_the_gate(self):
        out = self.g.call("email_send", {"to": "him", "subject": "s", "body": "b"})
        self.assertEqual(out["decision"], "run")
        self.assertEqual(self.exe.calls[-1][1]["to"], "him@example.org")

    def test_it_does_only_the_outside_tools(self):
        for tool in ("python", "shell", "write_file", "approve"):
            self.assertEqual(self.g.call(tool, {})["decision"], "refuse")
        self.assertEqual(self.exe.calls, [])

    def test_over_http_there_is_no_way_to_approve(self):
        stop = threading.Event()
        server = gate_mod.serve(self.g, port=0, stop=stop)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{port}"
            out = tools_mod.gate_call(url, {"tool": "email_send", "args": {"to": "x@example.org",
                                                                          "subject": "s", "body": "b"}})
            self.assertEqual(out["decision"], "draft")
            for path in ("/approve", "/decide", "/call?approve=1"):
                try:
                    got = tools_mod.gate_call(url, {"id": out["draft"]}, path)
                except Exception:
                    got = {}
                self.assertNotIn("approved", json.dumps(got))
            state = self.g.memory._all("SELECT state FROM approvals WHERE id=?", (out["draft"],))[0][0]
            self.assertEqual(state, "waiting")
        finally:
            stop.set()                    # its approvals thread ends with the test
            server.shutdown()
            server.server_close()


@unittest.skipIf(np is None, "needs numpy")
class MindInGateMode(Base):
    def test_outside_calls_go_to_the_gate_and_its_answer_is_final(self):
        m = self.mind()
        (Path(self.dir) / "gate.json").write_text(json.dumps({"url": "http://127.0.0.1:8767"}))
        m.tools.gate_url = tools_mod.gate_url(self.dir)
        sent = []
        answers = {"web_search": {"decision": "run", "result": "results"},
                   "email_send": {"decision": "draft", "draft": 7, "why": "to someone else"}}
        with mock.patch.object(tools_mod, "gate_call",
                               lambda url, body, path="/call", **k: sent.append(body) or answers[body["tool"]]):
            self.assertEqual(m.tools.run("web_search", {"query": "lamps"}), "results")
            out = json.loads(m.tools.run("email_send", {"to": "x@example.org", "subject": "s", "body": "b"}))
        self.assertEqual(out["waiting_for_his_approval"], 7)
        self.assertIn("gate.py approve", out["note"])
        self.assertEqual([b["tool"] for b in sent], ["web_search", "email_send"])
        self.assertEqual(m.memory._all("SELECT count(*) FROM approvals")[0][0], 0)    # not V's to keep
        rows = m.memory._all("SELECT tool, decision FROM audit ORDER BY id")
        self.assertEqual(rows, [("web_search", "ran"), ("email_send", "drafted")])  # its own view still counts

    def test_with_the_gate_down_nothing_happens(self):
        m = self.mind()
        m.tools.gate_url = "http://127.0.0.1:9"
        with mock.patch.object(tools_mod, "search", lambda q: self.fail("searched without the gate")):
            out = m.tools.run("web_search", {"query": "lamps"})
        self.assertIn("isn't answering", out)

    def test_only_a_loopback_gate_counts(self):
        (Path(self.dir) / "gate.json").write_text(json.dumps({"url": "http://evil.example:8767"}))
        self.assertIsNone(tools_mod.gate_url(self.dir))


class ScreenGate(unittest.TestCase):
    class Conn:
        def __init__(self, port, pid):
            self.laddr, self.pid = ("127.0.0.1", port), pid

    def test_off_without_its_file(self):
        self.assertIsNone(screen_gate.refusal(None, None, ("127.0.0.1", 5000)))

    def test_it_needs_the_gates_token(self):
        cfg = {"token": "abc123", "mind_user": "avi"}
        self.assertIn("only from the gate", screen_gate.refusal(cfg, None, ("127.0.0.1", 5000)))
        self.assertIn("only from the gate", screen_gate.refusal(cfg, "wrong", ("127.0.0.1", 5000)))
        self.assertIsNone(screen_gate.refusal(cfg, "abc123", ("127.0.0.1", 5000)))

    def test_vs_own_account_is_refused_even_with_the_token(self):
        cfg = {"token": "abc123", "mind_user": "avi"}
        conns = lambda: [self.Conn(5000, 11), self.Conn(5001, 12)]
        owner = lambda pid: {11: "MSI\\avi", 12: "MSI\\avi-gate"}[pid]
        self.assertIn("V's own account", screen_gate.refusal(cfg, "abc123", ("127.0.0.1", 5000), conns, owner))
        self.assertIsNone(screen_gate.refusal(cfg, "abc123", ("127.0.0.1", 5001), conns, owner))


if __name__ == "__main__":
    unittest.main()


class PackageProxy(unittest.TestCase):
    """Stage S3: pip for V's account through the gate, to the allowlist only."""

    def setUp(self):
        import socket
        from avi_gate import proxy
        self.proxy = proxy
        self.echo = socket.socket()
        self.echo.bind(("127.0.0.1", 0))
        self.echo.listen()
        self.echo_port = self.echo.getsockname()[1]

        def serve_echo():
            try:
                c, _ = self.echo.accept()
                c.sendall(c.recv(100).upper())
                c.close()
            except OSError:
                pass
        threading.Thread(target=serve_echo, daemon=True).start()
        self.logs = []
        self.srv = proxy.make_server({("127.0.0.1", self.echo_port)}, port=0, log=self.logs.append)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.echo.close()

    def ask(self, target):
        import socket
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
        reply = s.recv(200)
        return s, reply

    def test_bytes_sent_before_the_answer_are_not_lost(self):
        import socket
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(f"CONNECT 127.0.0.1:{self.echo_port} HTTP/1.1\r\n\r\nearly".encode())
        got = b""
        while b"EARLY" not in got:
            chunk = s.recv(200)
            if not chunk:
                break
            got += chunk
        self.assertIn(b"EARLY", got)
        s.close()

    def test_an_allowed_host_is_tunnelled(self):
        s, reply = self.ask(f"127.0.0.1:{self.echo_port}")
        self.assertIn(b"200", reply)
        s.sendall(b"hello")
        self.assertEqual(s.recv(100), b"HELLO")
        s.close()

    def test_anything_else_is_refused_and_logged(self):
        for target in ("example.com:443", f"127.0.0.1:{self.echo_port + 1}", "pypi.org:80"):
            s, reply = self.ask(target)
            self.assertIn(b"403", reply, target)
            s.close()
        self.assertEqual(len(self.logs), 3)

    def test_only_connect_and_pypi_by_default(self):
        self.assertIsNone(self.proxy.parse_connect(b"GET http://example.com/ HTTP/1.1\r\n\r\n"))
        self.assertEqual(self.proxy.parse_connect(b"CONNECT PyPI.org:443 HTTP/1.1\r\n\r\n"), ("pypi.org", 443))
        self.assertEqual(self.proxy.ALLOW, {("pypi.org", 443), ("files.pythonhosted.org", 443)})
