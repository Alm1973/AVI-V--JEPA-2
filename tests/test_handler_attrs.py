"""The HTTP Handler must not reach for the Arm's attributes on `self`.

`self.tune` in the MJPEG loop raised after the first frame of every stream,
so the camera feed looked frozen to everyone, for a day, with the log full of
tracebacks nobody read. The Handler gets the arm through the closure as `arm`;
`self` is the request handler. Read from source: server.py needs the MSI's
modules to import.
"""
import ast
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "avi_bot/dashboard/server.py"

# Attributes that live on Arm, never on the request handler.
ARM_ONLY = {"tune", "engine", "target", "roommap", "presence", "desk",
            "latents", "mood", "config", "detector", "paused", "lock"}


class Handler(unittest.TestCase):
    def test_no_arm_attributes_on_self(self):
        tree = ast.parse(SRC.read_text())
        bad = []
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and cls.name == "Handler":
                for node in ast.walk(cls):
                    if (isinstance(node, ast.Attribute)
                            and isinstance(node.value, ast.Name)
                            and node.value.id == "self"
                            and node.attr in ARM_ONLY):
                        bad.append(f"line {node.lineno}: self.{node.attr}")
        self.assertEqual(bad, [], "use `arm.` inside Handler")


def handler_class():
    for cls in ast.walk(ast.parse(SRC.read_text())):
        if isinstance(cls, ast.ClassDef) and cls.name == "Handler":
            return cls


def method(cls, name):
    return next(n for n in cls.body
                if isinstance(n, ast.FunctionDef) and n.name == name)


class Threads(unittest.TestCase):
    def test_a_silent_connection_times_out(self):
        """No timeout = a viewer that vanished holds its thread for good."""
        assigned = {t.id for n in handler_class().body
                    if isinstance(n, ast.Assign)
                    for t in n.targets if isinstance(t, ast.Name)}
        self.assertIn("timeout", assigned)

    def test_the_thread_count_is_behind_the_same_guard(self):
        get = method(handler_class(), "do_GET")
        first = get.body[0]
        self.assertIn("_refused", ast.dump(first))
        self.assertIn("/threads", ast.get_source_segment(SRC.read_text(), get))

    def test_a_stream_ends_on_any_dead_viewer(self):
        """Windows says aborted, not reset; a stalled peer says timed out."""
        stream = method(handler_class(), "stream")
        caught = [ast.unparse(h.type) for n in ast.walk(stream)
                  if isinstance(n, ast.ExceptHandler) for h in [n] if h.type]
        self.assertIn("OSError", caught)


if __name__ == "__main__":
    unittest.main()
