"""Milestone 3 (2026-11-10): every detector call runs on one long-lived thread. torch
on the CPU leaves native worker threads behind for each new calling thread; the body
called it from a new thread several times per reply (~20 OS threads, ~20 MB a line)."""
import ast
import threading
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"


def locked_detector():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LockedDetector")
    space = {"threading": threading}
    exec(compile(ast.Module(body=[cls], type_ignores=[]), str(SRC), "exec"), space)
    return space["LockedDetector"]


class Inner:
    conf = 0.25

    def __init__(self):
        self.threads = set()

    def everything(self, frame, min_conf=0.05):
        self.threads.add(threading.get_ident())
        return [frame, min_conf]

    def people(self, frame):
        self.threads.add(threading.get_ident())
        return ["person"]


class OneThread(unittest.TestCase):
    def test_calls_from_many_new_threads_all_run_on_one_thread(self):
        inner = Inner()
        d = locked_detector()(inner)
        out = []
        for k in range(25):
            t = threading.Thread(target=lambda k=k: out.append(
                d.everything(k, min_conf=0.3) if k % 2 else d.people(k)))
            t.start(); t.join()
        self.assertEqual(len(out), 25)
        self.assertEqual(len(inner.threads), 1)
        self.assertNotIn(threading.get_ident(), inner.threads)
        self.assertEqual(d.everything(7, min_conf=0.4), [7, 0.4])     # results come back

    def test_plain_attributes_pass_through(self):
        d = locked_detector()(Inner())
        self.assertEqual(d.conf, 0.25)

    def test_an_error_reaches_the_caller(self):
        class Bad(Inner):
            def everything(self, frame, min_conf=0.05):
                raise ValueError("no frame")
        with self.assertRaises(ValueError):
            locked_detector()(Bad()).everything(None)


if __name__ == "__main__":
    unittest.main()
