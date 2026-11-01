"""Every thread the body starts has a name, so /threads can say what is piling up."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "avi_bot"


class Named(unittest.TestCase):
    def test_every_thread_has_a_name(self):
        bad = []
        for path in sorted(ROOT.rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call)
                        and ast.unparse(node.func) == "threading.Thread"
                        and "name" not in {k.arg for k in node.keywords}):
                    bad.append(f"{path.relative_to(ROOT.parent)}:{node.lineno}")
        self.assertEqual(bad, [], "give these threads a name=")


if __name__ == "__main__":
    unittest.main()
