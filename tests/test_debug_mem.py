"""The body's memory diagnostic: off until started, then allocations by line."""
import ast
import tracemalloc
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"


class DebugMem(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "debug_mem")
                 or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_MEM_BASE")]
        self.ns = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SRC), "exec"), self.ns)

    def tearDown(self):
        tracemalloc.stop()

    def test_off_until_started_then_lists_where_memory_went(self):
        out = self.ns["debug_mem"]()
        self.assertFalse(out["tracing"])
        self.assertNotIn("top", out)
        out = self.ns["debug_mem"](start=True)
        kept = [bytearray(100000) for _ in range(20)]
        out = self.ns["debug_mem"]()
        self.assertTrue(out["tracing"])
        self.assertTrue(out["top"])
        self.assertGreaterEqual(out["traced_mb"], 1.9)
        del kept


if __name__ == "__main__":
    unittest.main()


class MemoryWatch(unittest.TestCase):
    """The nightly self-restart is gone (2026-11-10): the body warns, never exits."""

    def setUp(self):
        self.src = SRC.read_text(encoding="utf-8")
        tree = ast.parse(self.src)
        nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "too_big")
                 or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MEMORY_WARN_GB")]
        self.ns = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SRC), "exec"), self.ns)

    def test_warns_only_above_a_warm_bodys_size(self):
        f = self.ns["too_big"]
        self.assertFalse(f(9.6))                   # a warm body after talking
        self.assertTrue(f(12.5))

    def test_it_never_exits_itself(self):
        i = self.src.index("    def refresh_loop(self, deadline):")
        body = self.src[i:self.src.index("\n    def ", i + 10)]
        self.assertNotIn("os._exit", body)
        self.assertNotIn("should_refresh", self.src)
