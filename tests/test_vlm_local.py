"""The vision model loads from a local 4-bit copy when one exists for the same model
(2026-11-10: the original's load was the body's 14.8 GB startup peak)."""
import ast
import os
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "assistant" / "vlm.py"


def local_4bit():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "local_4bit")
    space = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(SRC), "exec"), space)
    return space["local_4bit"]


class Local4Bit(unittest.TestCase):
    def setUp(self):
        self.f = local_4bit()
        self.dir = tempfile.mkdtemp()

    def make(self, source, config=True):
        Path(self.dir, "source.txt").write_text(source, encoding="utf-8")
        if config:
            Path(self.dir, "config.json").write_text("{}", encoding="utf-8")

    def test_used_when_it_is_a_copy_of_the_same_model(self):
        self.make("Qwen/Qwen3-VL-4B-Instruct\n")
        self.assertEqual(self.f("Qwen/Qwen3-VL-4B-Instruct", self.dir), self.dir)

    def test_a_copy_of_another_model_is_not_used(self):
        self.make("Qwen/Qwen3-VL-2B-Instruct")
        self.assertIsNone(self.f("Qwen/Qwen3-VL-4B-Instruct", self.dir))

    def test_missing_or_half_made_copies_are_not_used(self):
        self.assertIsNone(self.f("m", os.path.join(self.dir, "nope")))
        self.make("m", config=False)
        self.assertIsNone(self.f("m", self.dir))


if __name__ == "__main__":
    unittest.main()
