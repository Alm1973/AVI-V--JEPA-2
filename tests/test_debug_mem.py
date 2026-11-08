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


class NightlyRefresh(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        names = ("REFRESH_HOURS", "REFRESH_GB")
        nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name == "should_refresh")
                 or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in names)]
        self.ns = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SRC), "exec"), self.ns)

    def test_only_at_night_only_when_grown_only_when_quiet(self):
        f = self.ns["should_refresh"]
        self.assertTrue(f(3, 11.0, True))
        self.assertFalse(f(3, 8.0, True))          # not grown
        self.assertFalse(f(3, 11.0, False))        # someone's talking, or the alarm is near
        self.assertFalse(f(14, 11.0, True))        # daytime
