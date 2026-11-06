"""Room on the graphics card for the vision model. The bed search failed because the
vision model ran out of graphics memory loading on a card V-JEPA was already on
(2026-11-06). A fake card here: the vision model needs 3.6 GB, V-JEPA holds 0.74."""
import ast
import unittest
from pathlib import Path

from avi_bot import gpu

ROOT = Path(__file__).resolve().parents[1]
GB = 1e9


class OutOfMemoryError(RuntimeError):
    pass


class Card:
    """A fake torch whose card holds what's been put on it."""
    def __init__(self, total=6.44, used=2.1):
        self.total, self.used, self.cached, self.emptied = total, used, 0.0, 0
        card = self

        class cuda:
            OutOfMemoryError = OutOfMemoryError

            @staticmethod
            def is_available():
                return True

            @staticmethod
            def mem_get_info():
                return ((card.total - card.used - card.cached) * GB, card.total * GB)

            @staticmethod
            def empty_cache():
                card.emptied += 1
                card.cached = 0.0
        self.cuda = cuda

    def free(self):
        return self.total - self.used - self.cached


class Jepa:
    def __init__(self, card, device="cuda"):
        self.card, self.device = card, device
        if device == "cuda":
            card.used += 0.74

    def to(self, device):
        if self.device == "cuda" and device == "cpu":
            self.card.used -= 0.74
            self.card.cached += 0.74      # torch keeps it until empty_cache
        self.device = device


class Loading(unittest.TestCase):
    def setUp(self):
        self.card = Card()
        self.jepa = Jepa(self.card)
        self.notes = []
        self.loads = 0

    def make(self):
        self.loads += 1
        if self.card.free() < 3.2:
            self.card.cached += 1.5       # what it got onto the card before failing
            raise OutOfMemoryError("CUDA out of memory. Tried to allocate 260.00 MiB")
        self.card.used += 3.1
        return "vlm"

    def make_room(self):
        if self.jepa.device == "cpu":
            return None
        self.jepa.to("cpu")
        return "V-JEPA 2"

    def load(self):
        return gpu.load_vlm(self.make, self.make_room, note=self.notes.append,
                            torch=self.card)

    def test_a_full_card_moves_jepa_off_first_and_loads_once(self):
        self.card.used = 2.1 + 0.74 + 0.6        # Windows, CUDA, Whisper, V-JEPA, more
        self.assertEqual(self.load(), "vlm")
        self.assertEqual(self.loads, 1)
        self.assertEqual(self.jepa.device, "cpu")
        self.assertIn("V-JEPA 2", self.notes[0])

    def test_room_enough_leaves_jepa_on_the_card(self):
        self.card.used = 1.5
        self.assertEqual(self.load(), "vlm")
        self.assertEqual(self.jepa.device, "cuda")
        self.assertEqual(self.notes, [])

    def test_out_of_memory_anyway_frees_what_it_half_loaded_and_tries_again(self):
        # The free figure looked fine, then the load ran out (something else grew).
        self.card.used = 2.3
        real_make = self.make
        first = [True]

        def make():
            if first[0]:
                first[0] = False
                self.loads += 1
                self.card.cached += 1.5
                raise OutOfMemoryError("CUDA out of memory.")
            return real_make()
        self.make = make
        self.assertEqual(self.load(), "vlm")
        self.assertEqual(self.loads, 2)
        self.assertEqual(self.jepa.device, "cpu")
        self.assertEqual(self.card.cached, 0.0)

    def test_no_room_at_all_says_so_plainly_and_leaves_the_card_clean(self):
        self.card.used = 5.0
        with self.assertRaises(RuntimeError) as got:
            self.load()
        self.assertIn("doesn't fit on the graphics card", str(got.exception))
        self.assertIn("GB free", str(got.exception))
        self.assertEqual(self.card.cached, 0.0)
        self.assertLessEqual(self.loads, 2)

    def test_other_errors_are_not_mistaken_for_memory(self):
        def make():
            raise ValueError("could not resolve yes/no token ids")
        self.make = make
        with self.assertRaises(ValueError):
            self.load()


class WhereJepaGoes(unittest.TestCase):
    def test_the_card_unless_the_vision_model_left_too_little(self):
        card = Card(used=1.0)
        self.assertEqual(gpu.jepa_device(False, torch=card), "cuda")
        self.assertEqual(gpu.jepa_device(True, torch=card), "cuda")
        card.used = 5.6
        self.assertEqual(gpu.jepa_device(True, torch=card), "cpu")
        self.assertEqual(gpu.jepa_device(False, torch=card), "cuda")

    def test_no_card_means_the_processor(self):
        class NoCard:
            class cuda:
                @staticmethod
                def is_available():
                    return False
        self.assertEqual(gpu.jepa_device(False, torch=NoCard), "cpu")


class Wired(unittest.TestCase):
    """The dashboard loads the vision model and V-JEPA only through these."""
    def setUp(self):
        self.src = (ROOT / "avi_bot" / "dashboard" / "server.py").read_text(encoding="utf-8")

    def test_every_load_goes_through_the_room_check(self):
        self.assertNotIn("self.vlm = DeskVLM()", self.src)
        self.assertIn("gpu_mod.load_vlm(DeskVLM, self._jepa_off_card", self.src)
        self.assertNotIn("latent_log.Encoder()", self.src)

    def test_jepa_moves_under_its_own_lock(self):
        tree = ast.parse(self.src)
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "_jepa_off_card")
        text = ast.get_source_segment(self.src, fn)
        self.assertIn("with self.encoder_lock:", text)
        self.assertIn('enc.to("cpu")', text)

    def test_the_encoder_can_move_and_runs_full_precision_on_the_processor(self):
        src = (ROOT / "assistant" / "latent_log.py").read_text(encoding="utf-8")
        self.assertIn("def __init__(self, model_id=MODEL_ID, device=None)", src)
        self.assertIn('torch.float16 if device == "cuda" else torch.float32', src)
        self.assertNotIn(".half()", src)


if __name__ == "__main__":
    unittest.main()
