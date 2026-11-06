"""Room on the 6 GB graphics card for the vision model.

The bed search failed with the card out of memory while the vision model loaded
(2026-11-06). Qwen3-VL-4B in 4-bit takes about 3.1 GB; V-JEPA 2 (the latent loop's
encoder, 0.74 GB at its peak), both Whisper models, CUDA itself and Windows were
already on the card, and that was more than the 6.44 GB it has. The commit that
moved to the 4B measured 4.5 GB in use without the latent encoder loaded.

So before it loads, the vision model gets room: if the card is short, V-JEPA moves
to the processor (it only feeds the background latent log and the move judge, and
is slower there, not wrong). If a load still runs out, what it half-loaded is
freed, room is made and it tries once more, then says plainly that it doesn't fit.
Nothing here changes which models are used.
"""
import gc

VLM_NEED_GB = 3.6     # Qwen3-VL-4B NF4 ~3.1 GB, plus a picture's worth of working room
JEPA_NEED_GB = 1.2    # V-JEPA 2 ViT-L fp16, 0.74 GB peak measured 2026-10-05, plus margin


def _torch(torch=None):
    if torch is not None:
        return torch
    try:
        import torch as t
        return t
    except Exception:
        return None


def free_gb(torch=None):
    """(free, total) in GB on the card, or None with no card to ask."""
    t = _torch(torch)
    try:
        if t is None or not t.cuda.is_available():
            return None
        free, total = t.cuda.mem_get_info()
        return free / 1e9, total / 1e9
    except Exception:
        return None


def release(torch=None):
    """Hand back what nothing points to any more, including what a failed load left
    in torch's cache, where Whisper and the rest can't use it."""
    gc.collect()
    t = _torch(torch)
    try:
        if t is not None and t.cuda.is_available():
            t.cuda.empty_cache()
    except Exception:
        pass


def is_oom(exc):
    t = _torch()
    oom = getattr(getattr(t, "cuda", None), "OutOfMemoryError", None) if t else None
    if oom is not None and isinstance(exc, oom):
        return True
    return "out of memory" in str(exc).lower()


def _words(free):
    return "unknown" if free is None else f"{free[0]:.1f} of {free[1]:.1f} GB free"


def load_vlm(make, make_room, note=print, torch=None, need_gb=VLM_NEED_GB):
    """make() builds the vision model. make_room() moves what it can off the card and
    returns what it moved, or None. Returns the model, or raises a RuntimeError that
    says how much room there was."""
    free = free_gb(torch)
    if free is not None and free[0] < need_gb:
        moved = make_room()
        if moved:
            note(f"vision model: {_words(free)}, moved {moved} to the processor")
        release(torch)
    for attempt in (1, 2):
        failed = None
        try:
            return make()
        except Exception as exc:
            if not is_oom(exc):
                raise
            failed = f"{type(exc).__name__}: {str(exc)[:120]}"
        # Out of the except block, so the traceback no longer holds the half-loaded
        # model and its memory can actually be given back.
        release(torch)
        moved = make_room() if attempt == 1 else None
        if moved:
            release(torch)
            note(f"vision model ran out of graphics memory; moved {moved} to the "
                 "processor and trying once more")
            continue
        raise RuntimeError("the vision model doesn't fit on the graphics card "
                           f"({_words(free_gb(torch))}): {failed}")


def jepa_device(vlm_loaded, torch=None, need_gb=JEPA_NEED_GB):
    """Where V-JEPA should go: the card unless the vision model is there and the
    room left is too small for both, in which case the processor."""
    free = free_gb(torch)
    if free is None:
        return "cpu"
    if vlm_loaded and free[0] < need_gb:
        return "cpu"
    return "cuda"
