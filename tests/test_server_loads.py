"""server.py can't be imported on the Mac (it needs the MSI's camera libraries), so these
read it. A default argument naming a constant defined further down stops the body from
starting at all: it did, on 2026-11-03."""
import ast
import builtins
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"


class ServerLoads(unittest.TestCase):
    def test_it_compiles(self):
        compile(SRC.read_text(encoding="utf-8"), str(SRC), "exec")

    def test_class_level_names_exist_when_the_class_is_built(self):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
            known = set()
            for n in tree.body:
                if n is cls:
                    break
                if isinstance(n, ast.Assign):
                    known |= {t.id for t in n.targets if isinstance(t, ast.Name)}
                elif isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                    known.add(n.name)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    known |= {(a.asname or a.name).split(".")[0] for a in n.names}
            for f in cls.body:
                if not isinstance(f, ast.FunctionDef):
                    continue
                for d in f.args.defaults + [d for d in f.args.kw_defaults if d]:
                    for name in (x.id for x in ast.walk(d) if isinstance(x, ast.Name)):
                        self.assertTrue(name in known or hasattr(builtins, name),
                                        f"{cls.name}.{f.name} defaults to {name}, "
                                        "defined after the class")


if __name__ == "__main__":
    unittest.main()
