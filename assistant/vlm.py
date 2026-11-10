"""One shared Qwen2.5-VL instance for the desk assistant.

Loading matches make_fast_verifier() in avi/run_study.py: 4-bit NF4 through
Transformers, answers read from the first-token scores in one forward pass,
no text generation. The voice loop can import and reuse the same object later,
so the model only sits in GPU memory once.
"""
import math
import random

import cv2

import settings

YES_WORDS = ("Yes", "yes", " Yes", " yes", "YES")
NO_WORDS = ("No", "no", " No", " no", "NO")
LETTERS = "ABCDEFGHIJ"


def softmax(values):
    m = max(values)
    exps = [math.exp(v - m) for v in values]
    s = sum(exps)
    return [e / s for e in exps]


def build_choice_prompt(question, wordings):
    lines = [question]
    for letter, text in zip(LETTERS, wordings):
        lines.append(f"{letter}. {text}")
    lines.append("Answer with the letter only.")
    return "\n".join(lines)


def local_4bit(model_id, folder=None):
    """The folder of a local 4-bit copy of `model_id`, or None.

    Loading the original reads ~9 GB of bf16 weights and quantizes them on the way to
    the card: +12.4 GB of RAM for 20 s, the body's 14.8 GB startup peak with 245 MB
    of RAM left (measured 2026-11-10). scripts/remote/make_vlm4.py saves the model as
    it sits on the card (3.07 GB); loading that peaks +3.0 GB, in 7 s, and answers
    the same. The copy names the model it came from, so a changed VLM_MODEL never
    loads a stale one."""
    import os
    folder = folder or os.environ.get("AVI_VLM_4BIT") or os.path.join(
        os.environ.get("USERPROFILE", os.path.expanduser("~")), "avi-remote", "vlm-4bit")
    try:
        with open(os.path.join(folder, "source.txt"), encoding="utf-8") as f:
            if f.read().strip() == model_id and os.path.exists(os.path.join(folder, "config.json")):
                return folder
    except OSError:
        pass
    return None


class DeskVLM:
    def __init__(self, model_id=settings.VLM_MODEL,
                 max_pixels=settings.VLM_MAX_PIXELS):
        local = local_4bit(model_id)
        if local:
            try:
                self._load(local, max_pixels)
                self.loaded_from = "local 4-bit copy"
                return
            except Exception as exc:                 # a damaged copy: the original still works
                print(f"[vlm] local 4-bit copy failed ({exc!r}); loading {model_id}", flush=True)
                self.model = self.proc = None
                import gc
                gc.collect()
        self._load(model_id, max_pixels)
        self.loaded_from = model_id

    def _load(self, model_id, max_pixels):
        import torch
        from transformers import (AutoProcessor, AutoModelForImageTextToText,
                                  BitsAndBytesConfig)
        from PIL import Image
        self._torch = torch
        self._Image = Image
        self.proc = AutoProcessor.from_pretrained(model_id, max_pixels=max_pixels)
        # bf16, as the weights are stored: asking for fp16 made the load hold both
        # copies at once, 17.5 GB of the MSI's 26 GB for half a minute (2026-11-07).
        self.model = AutoModelForImageTextToText.from_pretrained(
            model_id, dtype=torch.bfloat16, device_map={"": 0},
            quantization_config=BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16,
                bnb_4bit_quant_type="nf4"))
        self.model.eval()

        tok = self.proc.tokenizer

        def first_ids(words):
            out = set()
            for w in words:
                ids = tok.encode(w, add_special_tokens=False)
                if ids:
                    out.add(ids[0])
            return sorted(out)

        self.yes_ids = first_ids(YES_WORDS)
        self.no_ids = first_ids(NO_WORDS)
        self.letter_ids = {L: first_ids([L, " " + L]) for L in LETTERS}
        # A wrong token id silently flips every answer, so refuse to guess.
        if not self.yes_ids or not self.no_ids:
            raise RuntimeError("could not resolve yes/no token ids")
        seen = set()
        for L, ids in self.letter_ids.items():
            if not ids or seen & set(ids):
                raise RuntimeError(f"letter {L} has missing or shared token ids")
            seen |= set(ids)
        self.calls = 0

    def _last_logits(self, prompt, image_bgr):
        img = self._Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))
        msgs = [{"role": "user", "content": [
            {"type": "image", "image": img}, {"type": "text", "text": prompt}]}]
        inp = self.proc.apply_chat_template(
            msgs, add_generation_prompt=True, tokenize=True,
            return_dict=True, return_tensors="pt").to(self.model.device)
        with self._torch.inference_mode():
            logits = self.model(**inp).logits[0, -1].float()
        self.calls += 1
        return logits

    def ask(self, question, image_bgr, max_new_tokens=48):
        """A short answer in words, for the mind's `look`. The frame stays
        here; only this text ever leaves."""
        img = self._Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))
        msgs = [{"role": "user", "content": [
            {"type": "image", "image": img},
            {"type": "text", "text": question}]}]
        inp = self.proc.apply_chat_template(
            msgs, add_generation_prompt=True, tokenize=True,
            return_dict=True, return_tensors="pt").to(self.model.device)
        with self._torch.inference_mode():
            out = self.model.generate(**inp, max_new_tokens=max_new_tokens,
                                      do_sample=False)
        self.calls += 1
        fresh = out[0][inp["input_ids"].shape[1]:]
        return self.proc.decode(fresh, skip_special_tokens=True).strip()

    def yes_no(self, prompt, image_bgr):
        """Returns (is_yes, margin). Margin = best yes score minus best no score."""
        logits = self._last_logits(prompt, image_bgr)
        y = max(logits[i].item() for i in self.yes_ids)
        n = max(logits[i].item() for i in self.no_ids)
        return y > n, y - n

    def letter_scores(self, prompt, image_bgr, n_options):
        logits = self._last_logits(prompt, image_bgr)
        return [max(logits[i].item() for i in self.letter_ids[L])
                for L in LETTERS[:n_options]]

    def choose(self, question, options, image_bgr, passes=1, rng=None):
        """Multiple choice from first-token letter scores.

        options: list of (label, wording). The order is shuffled on every pass
        and the probabilities are averaged, so a bias toward one letter
        can't decide the answer.
        Returns (best_label, {label: probability}).
        """
        return choose_with(self.letter_scores, question, options, image_bgr,
                           passes=passes, rng=rng)


def choose_with(score_fn, question, options, image_bgr, passes=1, rng=None):
    if len(options) > len(LETTERS):
        raise ValueError(f"at most {len(LETTERS)} options")
    rng = rng or random.Random()
    totals = {label: 0.0 for label, _ in options}
    for _ in range(max(1, passes)):
        order = list(options)
        rng.shuffle(order)
        prompt = build_choice_prompt(question, [w for _, w in order])
        probs = softmax(score_fn(prompt, image_bgr, len(order)))
        for (label, _), p in zip(order, probs):
            totals[label] += p
    n = max(1, passes)
    probs = {label: total / n for label, total in totals.items()}
    best = max(probs, key=probs.get)
    return best, probs
