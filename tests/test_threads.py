"""The thread count the dashboard reports, from fake threads."""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot import threads                                     # noqa: E402


class Fake:
    def __init__(self, name, target=None):
        self.name, self._target = name, target


def serve():
    pass


class Counts(unittest.TestCase):
    def test_numbers_are_grouped_by_name(self):
        got = threads.counts([Fake("say-later"), Fake("say-later"),
                              Fake("MainThread"), Fake("Dummy-3")],
                             native=lambda: 40)
        self.assertEqual(got, {"python": 4, "os": 40,
                               "by_name": {"Dummy": 1, "MainThread": 1,
                                           "say-later": 2}})

    def test_an_unnamed_thread_is_grouped_by_its_target(self):
        a = threading.Thread(target=serve)
        b = threading.Thread(target=serve)
        got = threads.counts([a, b], native=lambda: None)
        self.assertEqual(got["by_name"], {"serve": 2})
        self.assertIsNone(got["os"])

    def test_python_names_with_a_target_are_read_back(self):
        got = threads.counts([Fake("Thread-12 (process_request_thread)"),
                              Fake("Thread-13 (process_request_thread)")],
                             native=lambda: 0)
        self.assertEqual(got["by_name"], {"process_request_thread": 2})

    def test_it_counts_the_live_threads_by_default(self):
        done = threading.Event()
        t = threading.Thread(target=done.wait, name="holder-7", daemon=True)
        t.start()
        try:
            got = threads.counts(native=lambda: 1)
            self.assertGreaterEqual(got["by_name"].get("holder", 0), 1)
            self.assertEqual(got["python"], sum(got["by_name"].values()))
        finally:
            done.set()
            t.join()

    def test_only_numbers_come_back(self):
        got = threads.counts([Fake("x-1")], native=lambda: 3)
        self.assertTrue(all(isinstance(v, int) for v in got["by_name"].values()))


if __name__ == "__main__":
    unittest.main()
