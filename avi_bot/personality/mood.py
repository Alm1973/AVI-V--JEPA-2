"""Demeanor: how AVI carries itself right now, and what that does to its moves.

This used to be hand-tuned numbers: valence and arousal nudged by events, energy
from a curve of the hour with a low in fixed "quiet hours". Nothing in it learned,
and it decided AVI was sleepy from the clock. Now the mind sets it, for its own
reasons, from what it sees. Events are only recorded here.
"""
import time

EVENTS = ("praise", "scold", "arrived", "left", "task_ok", "task_failed",
          "new_object", "focus_start", "focus_end")
DEFAULT = "content"
# How lively each one is: how often the eyes flick, how deep the breath.
AROUSAL = {"excited": 0.8, "happy": 0.5, "curious": 0.5, "content": 0.3,
           "bored": 0.2, "sulky": 0.2, "sad": 0.2, "sleepy": 0.1}


class Mood:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.demeanor = DEFAULT
        self.present = False
        self.focus = False
        self.last_interaction = self.clock()
        self.log = []

    def set(self, emotion):
        """The mind chooses. "neutral" is the brain's word for the default."""
        emotion = DEFAULT if emotion == "neutral" else emotion
        if emotion not in AROUSAL:
            raise ValueError(f"unknown demeanor {emotion!r}")
        self.demeanor = emotion
        return emotion

    def event(self, name, target=None):
        if name not in EVENTS:
            raise ValueError(f"unknown mood event {name!r}")
        now = self.clock()
        if name == "arrived":
            self.present, self.last_interaction = True, now
        elif name == "left":
            self.present = False
        elif name in ("focus_start", "focus_end"):
            self.focus = name == "focus_start"
            self.last_interaction = now
        elif name in ("praise", "scold"):
            self.last_interaction = now
        self.log.append((now, name))
        del self.log[:-50]

    @property
    def arousal(self):
        return AROUSAL[self.demeanor]

    def emotion(self, now=None):
        return self.demeanor

    def snapshot(self, now=None):
        return {"emotion": self.demeanor, "arousal": self.arousal,
                "present": self.present, "focus": self.focus}


# --- how demeanor changes the way the arm moves ------------------------------
# BUILD_SPEC 5.5: the same move should read differently depending on mood.
# speed and amplitude scale the motion; bounce swaps a calm easing curve for an
# overshooting one.
#
# Speeds above 1.0 are deliberately modest. The arm manages about 27 deg/s and
# gestures are already sized to fit that, so asking for 1.5x would not be
# refused -- it would be silently clamped, which smears the gesture into a
# different shape. 1.15 is roughly what the headroom actually allows.
STYLES = {
    "excited":  {"speed": 1.15, "amplitude": 1.10, "bounce": 1.0},
    "happy":    {"speed": 1.10, "amplitude": 1.05, "bounce": 1.0},
    "content":  {"speed": 1.00, "amplitude": 1.00, "bounce": 0.0},
    "curious":  {"speed": 1.00, "amplitude": 1.00, "bounce": 0.0},
    "bored":    {"speed": 0.85, "amplitude": 0.90, "bounce": 0.0},
    "sulky":    {"speed": 0.70, "amplitude": 0.70, "bounce": 0.0},
    "sad":      {"speed": 0.70, "amplitude": 0.80, "bounce": 0.0},
    "sleepy":   {"speed": 0.60, "amplitude": 0.75, "bounce": 0.0},
}

# Sulking is "reluctant and delayed" (BUILD_SPEC 5.5), and delay is not
# something a Style can express, so it is carried separately for whoever starts
# the move.
START_DELAY_S = {"sulky": 0.6, "sad": 0.3, "sleepy": 0.4}


def style_for(emotion):
    """Returns the kwargs for avi_bot.motion.engine.Style."""
    return dict(STYLES.get(emotion, STYLES["content"]))


def start_delay_for(emotion):
    return START_DELAY_S.get(emotion, 0.0)
