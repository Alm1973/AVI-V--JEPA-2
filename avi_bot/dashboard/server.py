"""The V dashboard: camera, joints, poses, gestures, in one page.

    python dashboard.py --minutes 60

Then open http://msi:8000/ from any device on the tailnet.

This is BUILD_SPEC section 14's dashboard, and it is the fold of three separate
tools that each did part of the job: the camera stream, teleop's driving, and
calibrate's pose teaching.

IT IS BUILT ON calibrate's INTERACTION MODEL, NOT teleop's, on purpose.
teleop drove the arm with held keys and a velocity that integrated while a key
was down. That is right for flying an arm around and wrong for everything else
here: choosing a joint, then holding a key and hoping to let go in the right
place, was miserable enough that Shaurya said so in plain terms. So:

  - ONE SLIDER PER SERVO, absolute. Drag it and the joint goes there. There is
    no selected joint, because every slider already is one.
  - No velocity, no integration, no envelope. The only limits are each joint's
    soft limits, straight from config/joints.toml, enforced again in firmware.
  - The firmware eases toward the target under its own speed cap, so dragging
    fast cannot snap anything.
  - Picture quality over frame rate, because aiming a camera needs detail.

Gestures run through the real MotionEngine, so what plays here is exactly what
plays in the sim and on the arm in M2.

Nothing is written to disk except the taught poses, and no frame leaves the MSI
except to the tailnet address this binds to.
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import collections
import queue
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "assistant"))   # settings, camera_stream

import settings                                                   # noqa: E402
from camera_stream import BOUNDARY, Latest, grabber, tailscale_ip  # noqa: E402

from avi_bot.motion import (backends, engine, gestures, poses,     # noqa: E402
                            safety)
from avi_bot.personality import (attention as att_mod,            # noqa: E402
                                 mood as mood_mod)
from avi_bot import env as env_mod                                # noqa: E402
from avi_bot.brain import tools as brain_tools_mod                # noqa: E402
from avi_bot import code_requests as code_requests_mod            # noqa: E402
from avi_bot import wake_alarm as wake_alarm_mod                  # noqa: E402
from avi_bot.perception import parallax                           # noqa: E402
from avi_bot.perception import depth as depth_mod                 # noqa: E402
from avi_bot.perception import desk_changes as desk_mod           # noqa: E402
from avi_bot.perception import camera_health as camera_health_mod  # noqa: E402
from avi_bot.perception import scene as scene_mod                 # noqa: E402
from avi_bot.perception import habits as habits_mod               # noqa: E402
from avi_bot.perception import verify as verify_mod               # noqa: E402
from avi_bot.perception import dome as dome_mod                   # noqa: E402
from avi_bot.perception import horizon as horizon_mod             # noqa: E402
from avi_bot.perception import world as world_mod                 # noqa: E402
from avi_bot.dashboard import settings as settings_mod            # noqa: E402
from avi_bot.dashboard import brain_host as brain_host_mod        # noqa: E402
from avi_bot.dashboard import health as health_mod                # noqa: E402
from avi_bot.voice import output as output_mod                    # noqa: E402
from avi_bot.hearing import ear as ear_mod                        # noqa: E402
from avi_bot.hearing import listener as listener_mod              # noqa: E402
from avi_bot import body_api as body_api_mod                      # noqa: E402
from avi_bot import threads as threads_mod                        # noqa: E402
from avi_bot import gpu as gpu_mod                                # noqa: E402
from avi_bot.senses import store as senses_store_mod              # noqa: E402
from avi_bot.voice import tts as tts_mod                          # noqa: E402
from avi_bot.perception import look_check as look_check_mod       # noqa: E402
from avi_bot.senses import faces as faces_mod                    # noqa: E402
from avi_bot.motion import body as body_mod                      # noqa: E402
from avi_bot.motion import aim_tilt as aim_tilt_mod              # noqa: E402
from avi_bot.perception import room3d as room3d_mod               # noqa: E402
from avi_bot import birth as birth_mod                             # noqa: E402
from avi_bot import run_switch                                     # noqa: E402
from avi_bot.perception import room_model as room_mod             # noqa: E402
from avi_bot.perception import selfmodel as selfmodel_mod          # noqa: E402
from avi_bot.perception import feel as feel_mod                    # noqa: E402
from avi_bot.perception import spatial as spatial_mod             # noqa: E402
from avi_bot.perception import observations as observations_mod   # noqa: E402
from avi_bot.motion import backlash as backlash_mod               # noqa: E402
from avi_bot.perception import presence as presence_mod           # noqa: E402
from avi_bot.skills import find as find_mod                       # noqa: E402
from avi_bot.perception import roommap as roommap_mod             # noqa: E402

# Keys from .env, once, at import. The dashboard is what runs on the MSI, so
# if this does not happen here the cloud route is quietly unavailable there
# while testing fine from the Mac, where the key was exported by hand.
_LOADED_KEYS = env_mod.load()

def _resources():
    """Backup age, free disk and free memory for /health (plan.md 7.2). Never raises:
    a health check that crashes is worse than one that says it couldn't look."""
    try:
        try:
            import psutil
            ram = psutil.virtual_memory().available / 2 ** 30
        except Exception:
            ram = None
        remote = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote")
        return health_mod.resources(time.time(), os.path.join(remote, "backups"),
                                    os.path.abspath(os.sep), ram)
    except Exception as exc:
        return {"resources": {"state": "broken", "why": repr(exc)[:120]}}


TAUGHT_PATH = os.path.join(os.environ.get("USERPROFILE", "."),
                           "avi-remote", "taught_poses.json")

# The poses worth teaching, with what each one is for. Shown in this order.
WANTED = [
    ("HOME", "neutral resting posture; where it returns to"),
    ("OBSERVE", "spare; NOT the logging pose any more -- it faced a blank "
                "wall (sd 15.5, nothing detected at any base_yaw)"),
    ("ATTENTIVE", "THE LOGGING POSE. Object positions are recorded ONLY from "
                  "here, so aim it at the desk properly"),
    ("TALL", "alert and upright"),
    ("LOW", "shy or sulking; down and small"),
    ("REST", "asleep; folded as low as it goes, camera down"),
]


def log(msg):
    # The date too: one log spans days, and "00:40 model skipped" from
    # yesterday read as tonight (2026-10-09).
    print(f"[calib {datetime.now():%m-%d %H:%M:%S}] {msg}", flush=True)


def load_taught():
    try:
        with open(TAUGHT_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def save_taught(data):
    os.makedirs(os.path.dirname(TAUGHT_PATH), exist_ok=True)
    tmp = TAUGHT_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, TAUGHT_PATH)        # atomic: a crash cannot truncate it


class Arm:
    """The current target for every joint, the gesture engine, and the sender.

    Absolute targets, plus a MotionEngine for gestures. The firmware needs a P
    frame at least every 500 ms or its watchdog holds position, so a thread
    repeats the current target at a steady rate whether or not it changed.

    A gesture owns the arm while it plays: the sliders stop writing the base
    pose until it finishes, and then resume from wherever it left the arm. The
    alternative -- sliders rewriting the base 50 times a second underneath a
    running gesture -- is what made driving and posing fight each other in the
    tool this replaced.
    """

    def __init__(self, config, backend, start=None):
        self.config = config
        self.backend = backend
        self.limiter = safety.Limiter(config, start=start,
                                      drive_undriven=False)
        self.target = dict(start or poses.get_pose("HOME"))
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.sent = dict(self.target)
        self.events = []
        self.engine = engine.MotionEngine(config, backend, start_pose=self.target)
        if hasattr(backend, "on_link"):
            backend.on_link = self._arm_link
        # Breathing is 2 degrees rather than the default 1.5, and it moves the
        # wrist as well as the shoulder, because the camera is on the wrist:
        # a bob there is visible in the feed, which is how this gets reviewed.
        self.engine.breathing.amp = 2.0
        self.mood = mood_mod.Mood()
        self.attention = att_mod.Attention(config)
        self.idle_mode = threading.Event()
        self.tracking = threading.Event()
        # Until when the arm is someone else's: his sliders and recalls hold
        # it for SEAT_RETURN_AFTER_S, a find for its look. 0 = return to the
        # seat view at the first idle check after start (seat_loop).
        self.hold_until = 0.0
        # V-JEPA is shared by the latent loop and the move judge.
        self.encoder_lock = threading.Lock()
        # The stream, for judging moves from the picture (set by main()).
        self.latest = None
        self.last_verdict = None
        self.last_performance = None
        self.detector = None
        self._detector_lock = threading.Lock()
        self.last_person = None
        # Confidence alone cannot separate Shaurya (0.75-0.89) from the arm's
        # own hardware in shot (0.56-0.72): at 0.70 the tracker locked onto
        # itself, at 0.75 it found nothing in 84 frames. Parallax separates the
        # same two things by a factor of thirty, so the floor can come back
        # down and geometry can do the rejecting. See avi_bot/perception.
        self.rejector = parallax.ParallaxTracker(
            float(config.camera["yaw_deg_per_frame"]))
        # Track a named desk object instead of a person. The whole look-at
        # loop -- detector, attention, steering, spring -- is identical; only
        # the choice of target changes. That makes closed-loop convergence
        # testable when nobody is in the room, which is most of the time, and
        # against a landmark that cannot wander off on its own.
        self.track_label = None
        self.last_person = None
        self.track_error = None
        # Counted rather than inferred. Polling /state samples only the most
        # recent attempt, so a slow poll makes a healthy detector look like it
        # is failing most frames -- which is exactly the wrong conclusion to
        # draw before changing a confidence floor.
        self.track_hits = 0
        self.track_misses = 0
        self.last_trust = None
        self.last_light = None
        # Latent logging lives HERE rather than in its own process, because
        # the camera serves one consumer at a time and the two jobs were
        # taking turns: checking on the robot meant pausing the learning, and
        # collecting meant no POV page. Measured 2026-10-06 with YOLO already
        # resident: 5.38 GB of 6.44 free, and V-JEPA 2 ViT-L needs 0.74, so
        # they fit together and the turn-taking was never necessary.
        # One survey at a time: a scheduled desk scan must never start while
        # a /survey or a probe is sweeping the arm.
        self.survey_lock = threading.Lock()
        self._facing = threading.Lock()
        self._faced_at = 0.0
        self.social_at = 0.0           # he last talked to it, or it to him
        self.working = {}              # why it's busy with something big -> since when
        self.typed_at = 0.0            # he last typed to it in the page's chat box
        self.hey_v_only_until = 0.0    # on a call: only "hey V" reaches it until then
        self.scanning = False          # building the room's 3D model: it works quietly
        self.depth_model = None
        self._depth_lock = threading.Lock()
        self.room_queue = queue.Queue(maxsize=1)   # looks for the live room correction
        self.room_live = None
        self.work_pose = None          # where it was before folding up to work
        self.his_words = collections.deque(maxlen=8)   # (when, what) the ear heard from him
        self.latents = threading.Event()
        if settings_mod.load(settings_mod.path()).get("latents"):
            self.latents.set()          # it was on before the restart
        self.latent_encoder = None
        self.latent_db = None
        self.room_lock = threading.Lock()
        self.room_recent = collections.deque()
        self.room_fitted = None
        self.latent_count = 0
        self.latent_last_ts = None
        self.latent_ms = None
        self.latent_error = None
        # Where things are, as directions the arm can be commanded to. V is
        # bolted to a desk and cannot walk, so it never needs metres -- it
        # needs to know which way to turn. Loaded from disk so a survey is
        # worth doing once rather than every restart.
        # The deg-per-frame constants come from the MEASURED dome gains when
        # there are any, not from [camera]. The survey caught [camera] out:
        # one laptop was mapped as TWO places 19.6 degrees apart in wrist,
        # which is what a wrong vertical constant does -- it displaces the
        # computed direction by a fraction of a frame, so the same object seen
        # from two elevations lands in two places.
        #
        #     [camera] wrist_deg_per_frame   32.2
        #     dome gain 1.2734 implies       31/1.2734 = 24.3     33% apart
        #
        # Collapsing that duplicate is the test of which is right, and it is a
        # better one than either measurement on its own: the object has to be
        # in one place, so the constant that puts it there is correct.
        self.roommap = roommap_mod.RoomMap(*self.frame_constants(config),
                                           view=world_mod.View.from_config(
                                               config))
        # When he is at the desk, learned by watching. Launch-day rule: the
        # dev store unless AVI_PROFILE=live, same as the map and the latents.
        self.presence = presence_mod.Presence(self.presence_path())
        # What V's mind can see of all this: events, in order, as text
        # (avi_bot/body_api.py). The mind runs elsewhere and only gets this.
        self.bus = body_api_mod.Bus()
        self.mind = body_api_mod.Mind()
        self.feed = body_api_mod.Feed(self.store_path(
            {"dev": "avi-did-dev.jsonl", "live": "avi-did.jsonl"}))
        self.senses = None             # senses.runner.Loop, once it starts
        self.voices_at = None          # when someone last spoke, not what
        self.last_gesture = None
        self.vlm = None
        self._vlm_lock = threading.Lock()
        self.desk = desk_mod.DeskLog(self.store_path(desk_mod.PROFILES))
        # Whether its moves move the picture the way the 3D model says (feel_loop).
        try:
            felt_body = body_mod.load()
        except Exception:
            felt_body = None
        self.feel = feel_mod.Feel(felt_body)
        self.feel_ran_at = 0.0
        self.feel_said = False
        self.load_roommap()
        # Live-tunable, so a value can be changed and watched without a push
        # and a restart. Chasing a confidence floor through a deploy cycle each
        # time is the slow way to find it.
        # min_conf is now the DETECTOR's floor and should be low, so parallax
        # gets to see the candidates it needs to judge. trust_conf is the
        # separate gate for candidates parallax could not judge, which is the
        # common case because the arm is usually holding still.
        self.tune = {"min_conf": 0.35, "gain": att_mod.GAIN,
                     "period": 0.4, "deadband": att_mod.DEADBAND_FRAC,
                     "trust_conf": 0.0}
        # Off while poses are being set -- motion nobody asked for makes a
        # slider impossible to land -- and ON while idling, where they are the
        # whole difference between a robot that is alive and one that is
        # switched off. BUILD_SPEC 6.2 calls them continuous secondary layers;
        # leaving them at zero in idle mode was why the first idle run read as
        # "kinda just standing there".
        for layer in self.engine.layers:
            layer.weight = 0.0

    def note(self, msg):
        """A short ring buffer of what happened, shown in the page."""
        stamp = datetime.now().strftime("%H:%M:%S")
        self.events.append(f"{stamp}  {msg}")
        del self.events[:-40]
        log(msg)

    def busy(self):
        return self.engine.busy()

    def play(self, name, why=""):
        move = gestures.vary(gestures.make(name))
        self.engine.push(move)
        # Mood changes how a move reads, not which move it is (BUILD_SPEC 5.5).
        emotion = self.mood.emotion()
        self.engine.style = engine.Style(**mood_mod.style_for(emotion))
        self.note(f"gesture {name}{why} [{emotion}]")
        return move

    # A performance (motion/choreo.py) judged from the picture. Mean abs
    # difference of 64x36 grey thumbnails from the view before it started
    # (look_check.thumb; still 0.33, the frame of a 15-degree turn 5.86):
    # above PERFORM_MOVED at some point = it visibly moved; at most
    # PERFORM_BACK at the end = it came back to where it started.
    PERFORM_MOVED = 3.0
    PERFORM_BACK = 2.0
    # "Back" by ORB when the view has texture: the leftover slide between
    # the start and end pictures, in pixels. 40 px is ~1.5 degrees, about
    # twice base_yaw's measured repeatability (0.8, motion/backlash.py).
    # Thumbnails are the fallback only: a one-degree offset already reads
    # 3-4 on them, so 2.0 judged a good return as a miss.
    PERFORM_BACK_PX = 40.0

    def play_move(self, move, label=None):
        # A composed move has the mood folded in already (choreo.compose);
        # the engine's own styling would apply it twice, past the limits.
        self.engine.style = engine.Style()
        self.engine.push(move)
        self.note(f"perform {label or move.name} ({move.duration:.1f} s)")
        return move

    def check_moves(self):
        """Off since 2026-10-31, his call: checking every move cost GPU and
        time. /verify_move still tests one on demand; the setting brings back
        the rest, which motion_check's dance checks need."""
        return bool(settings_mod.load(settings_mod.path()).get(
            "check_moves", False))

    def perform(self, move, label=None, check=None):
        """Play `move` and say from the picture whether it happened: did
        the view change while it played, and is it back where it started.
        Thumbnails vote, and V-JEPA votes when its encoder is loaded -- in
        the dark only JEPA can see, as for single moves.

        check=None follows the check_moves setting; unchecked, the move
        plays and "moved" is None, which nobody reads as a failure."""
        import numpy as np
        check = self.check_moves() if check is None else check
        t_end = time.time() + 4.0
        while self.engine.busy() and time.time() < t_end:
            time.sleep(0.1)
        latest = self.latest
        # Start from where every base move ends: arrived going up. A start
        # reached going down is up to the backlash away from the one the
        # dance comes home to, and "did it come back" would be meaningless.
        used = [j for j in poses.JOINTS
                if any(abs(k[1].get(j, 0.0)) > 1e-6
                       for k in getattr(move, "keys", []))]
        if used:
            here = self.snapshot()
            arrive(self, {j: here[j] for j in used})
            if latest is not None and check:
                _settle(latest)
        if not check:
            self.play_move(move, label)
            self.last_performance = {"moved": None, "back": None,
                                     "why": "not checked"}
            return self.last_performance
        before, seq = _frame(latest) if latest is not None else (None, -1)
        self.play_move(move, label)
        if before is None:
            return {"moved": None, "back": None, "why": "no camera"}
        level = float(before.mean())
        dark = level < look_check_mod.DARK_LEVEL
        t0 = look_check_mod.thumb(before)
        ga = None
        try:
            ga = _jepa_grid(self, before)
        except Exception:
            ga = None
        diffs, sims = [], []
        start = time.time()
        marks = [start + move.duration * f for f in (0.25, 0.5, 0.75)]
        while time.time() < start + move.duration + 0.3:
            f, seq = _frame(latest, after=seq)
            if f is None:
                break
            diffs.append(float(np.abs(look_check_mod.thumb(f) - t0).mean()))
            if ga is not None and marks and time.time() >= marks[0]:
                marks.pop(0)
                try:
                    gb = _jepa_grid(self, f)
                    if gb is not None:
                        sims.append(verify_mod.similarity(ga, gb))
                except Exception:
                    pass
        t_end = time.time() + 5.0
        while self.engine.busy() and time.time() < t_end:
            time.sleep(0.1)
        time.sleep(0.8)
        after, _ = _frame(latest)
        votes_moved, votes_back = {}, {}
        final = None
        if not dark and diffs:
            votes_moved["thumbs"] = max(diffs) >= self.PERFORM_MOVED
        offset = None
        if after is not None:
            final = float(np.abs(look_check_mod.thumb(after) - t0).mean())
            try:
                reg = horizon_mod.register(before, after)
                offset = (round(reg["dx_px"], 1), round(reg["dy_px"], 1))
                votes_back["orb"] = (math.hypot(*offset)
                                     <= self.PERFORM_BACK_PX)
            except horizon_mod.NotMeasurable:
                if not dark:
                    votes_back["thumbs"] = final <= self.PERFORM_BACK
            if ga is not None:
                try:
                    gb = _jepa_grid(self, after)
                    if gb is not None:
                        votes_back["jepa"] = (verify_mod.similarity(ga, gb)
                                              >= verify_mod.STILL_WEAK)
                except Exception:
                    pass
        if sims:
            votes_moved["jepa"] = min(sims) < verify_mod.STILL_WEAK

        def combined(votes):
            if not votes:
                return None
            return any(votes.values())

        out = {"moved": combined(votes_moved),
               "back": (all(votes_back.values()) if votes_back else None),
               "votes": {"moved": votes_moved, "back": votes_back},
               "max_diff": round(max(diffs), 2) if diffs else None,
               "final_diff": None if final is None else round(final, 2),
               "end_offset_px": offset,
               "jepa_min": round(min(sims), 3) if sims else None,
               "light": round(level, 1), "dark": dark}
        self.note(f"performed {label or move.name}: moved {out['moved']}, "
                  f"back {out['back']} (diff max {out['max_diff']}, end "
                  f"{out['final_diff']}, off by {offset} px, jepa min "
                  f"{out['jepa_min']})")
        self.last_performance = out
        return out

    def mood_event(self, name, target=None):
        self.mood.event(name, target=target)
        self.note(f"event {name}"
                  + (f" ({target})" if target else "")
                  + f" -> {self.mood.emotion()}")

    @staticmethod
    def store_path(profiles):
        """A learned store's path under the launch-day rule: dev unless
        AVI_PROFILE=live."""
        profile = os.environ.get("AVI_PROFILE", "dev")
        name = profiles.get(profile)
        if name is None:
            raise ValueError(f"unknown profile {profile!r}")
        d = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    @classmethod
    def presence_path(cls):
        return cls.store_path(presence_mod.PROFILES)

    # The pose that looks at his seat. Absence only counts from here: not
    # seeing him while the camera points at the ceiling is not evidence that
    # he has gone. ATTENTIVE is the pose taught as "looking at where you sit".
    SEAT_VIEW = "ATTENTIVE"
    SEAT_TOLERANCE_DEG = 12.0

    # What a person at the desk looks like to the detector. The false "person"
    # boxes measured on 2026-10-06 were thin strips along the top edge of the
    # frame at high tilt -- one was 347x109, 15% of the frame height. Someone
    # sitting at the desk fills far more than that.
    #
    # And the EMPTY SEAT scores as a person. Measured the same afternoon, with
    # him away, at the seat view: a static box at (979, ~390), 602 x ~660 px --
    # over 90% of the frame -- at confidence 0.38 to 0.39, the same place every
    # look. Almost certainly the chair. At a 0.40 floor it flickered across the
    # line and was counted once within the first minute; two in a row would
    # have been a fake arrival. 0.50 clears the empty seat with margin.
    # STILL TO VALIDATE with him actually sitting there: a seated person should
    # score well above this (0.6+ expected), and if not, this is wrong.
    PERSON_MIN_CONF = 0.50
    PERSON_MIN_HEIGHT = 0.25
    # A phone is small and often half in a hand; COCO's "cell phone" scores
    # lower than a person does. Only used as focus-mode evidence, which
    # needs two minutes of it before anything happens.
    PHONE_MIN_CONF = 0.40

    def travelling(self, tol=1.0):
        """Is the arm still on its way to the commanded pose? A frame taken
        then is not the seat view yet: one counted the poster as him right
        after the 09:01 self-check came home (2026-10-09)."""
        sent, target = self.sent, self.snapshot()
        return any(abs(float(sent.get(j, target[j])) - float(target[j]))
                   > tol for j in poses.JOINTS)

    def view_ok_for_presence(self):
        seat = (load_taught() or {}).get(self.SEAT_VIEW)
        if not seat:
            return False
        now = self.snapshot()
        return all(abs(float(now[j]) - float(seat[j])) <= self.SEAT_TOLERANCE_DEG
                   for j in poses.JOINTS if j in seat)

    # How long his own slider or recall moves keep the arm before it goes
    # back to watching the seat.
    SEAT_RETURN_AFTER_S = 600.0

    def hold(self, seconds):
        self.hold_until = max(self.hold_until, time.time() + float(seconds))

    def judged_move(self, commanded, do, settle=1.0):
        """Run `do` (a move) and judge from the picture whether the camera
        went `commanded` (perception/verify.py). Returns the verdict, or
        None when there is no stream to judge with."""
        if (self.latest is None or commanded not in verify_mod.DIRECTIONS
                or not self.check_moves()):
            do()
            return None
        return judged_move(self, self.latest, commanded, do, settle=settle)

    def seat_loop(self, deadline, period=20.0):
        """Back to the seat view whenever nothing else wants the arm
        (presence.seat_return_due says why it matters)."""
        # A restart puts the arm at the seat pose without a run-up, and the
        # view lands up to ~3 degrees off the one the poster decoy was
        # learned in (2026-10-09 09:00). Arrive properly once, first.
        try:
            seat = (load_taught() or {}).get(self.SEAT_VIEW)
            if seat and self.view_ok_for_presence():
                time.sleep(3.0)
                arrive(self, {j: seat[j] for j in poses.JOINTS})
        except Exception as exc:
            self.note(f"seat loop start: {exc!r}")
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(period)
            try:
                seat = (load_taught() or {}).get(self.SEAT_VIEW)
                if not seat:
                    continue
                if not self.stays_put() and presence_mod.seat_return_due(
                        time.time(), self.hold_until,
                        busy=self.engine.busy(),
                        surveying=self.survey_lock.locked(),
                        paused=self.paused.is_set(),
                        tracking=self.tracking.is_set(),
                        at_seat=self.view_ok_for_presence()):
                    # Every joint from its own side (backlash): the seat
                    # view has to be the SAME view every time -- the poster
                    # V learned is not him is remembered by where it sits
                    # in that picture.
                    arrive(self, {j: seat[j] for j in poses.JOINTS})
                    self.note(f"back to {self.SEAT_VIEW}: absence only "
                              "counts from there")
            except Exception as exc:
                self.note(f"seat loop: {exc!r}")

    @staticmethod
    def selfcheck_path():
        d = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote")
        return os.path.join(d, "selfcheck.json")

    def last_selfcheck(self):
        try:
            with open(self.selfcheck_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def run_selfcheck(self, latest):
        """One small move per joint, out and back. What the camera saw is held
        against what babbling learned and the 3D body model expects."""
        history = []
        try:
            d = os.path.dirname(self.selfcheck_path())
            with open(os.path.join(d, "babble.jsonl")) as f:
                history = [json.loads(x) for x in f if x.strip()]
        except OSError:
            pass
        pose = self.snapshot()
        self.note("self-check: one small move per joint")
        with self.survey_lock:
            out = babble(self, latest, n=4, max_deg=selfmodel_mod.CHECK_DEG)
        expect = selfmodel_mod.expected(history[-200:], body_mod.load(), pose)
        verdicts = selfmodel_mod.judge_check(out["rows"], expect)
        rec = {"day": time.strftime("%Y-%m-%d"), "at": round(time.time(), 1),
               "joints": verdicts}
        with open(self.selfcheck_path(), "w") as f:
            json.dump(rec, f)
        words = selfmodel_mod.check_words(verdicts)
        self.note("self-check: " + (words or "every joint moved as learned ") + json.dumps(
            {j: v["ratio"] for j, v in verdicts.items()}))
        return rec, words

    def body_self_check(self):
        if self.latest is None:
            return {"error": "no camera"}
        if self.engine.busy() or self.survey_lock.locked():
            return {"error": "busy moving"}
        rec, words = self.run_selfcheck(self.latest)
        return {"joints": rec["joints"], "words": words or "every joint moved as expected"}

    def selfcheck_loop(self, latest, deadline, period=120.0):
        """Once a day, while he is away and the room is lit: one small move
        per joint, out and back, held against what babbling learned
        (perception/selfmodel.py). A joint that stopped moving the picture
        is told to him when he is back. Switch: self_check_daily."""
        while time.time() < deadline:
            time.sleep(period)
            try:
                on = settings_mod.load(settings_mod.path()).get(
                    "self_check_daily", True)
                last = (self.last_selfcheck() or {}).get("day")
                today = time.strftime("%Y-%m-%d")
                if (self.survey_lock.locked() or self.paused.is_set()
                        or self.engine.busy()
                        or not self.view_ok_for_presence()):
                    continue
                frame, _ = _frame(latest)
                light = None if frame is None else float(frame.mean())
                ok, _ = selfmodel_mod.check_due(
                    today, last, self.presence.here, light, enabled=bool(on))
                if not ok:
                    continue
                _, words = self.run_selfcheck(latest)
                host = getattr(self, "brain_host", None)
                if words and host is not None:
                    host.announce(words, kind="health")
            except Exception as exc:
                self.note(f"self-check loop: {exc!r}")

    def feel_loop(self, latest, deadline, hz=5.0):
        """A background sense of its own movement (perception/feel.py). The
        servos report nothing, and with the power off moves still reported
        fine; the camera is the only thing that can tell. About 5 times a
        second it notes the pose and the latest picture, and after a move has
        finished and settled it asks ORB, on the CPU, whether the picture slid
        the way the body model says. It never moves, holds or waits for the
        arm, and a failure is said once."""
        if self.feel.body is None:
            self.note("move feel: no body model, so it stays off")
            return
        watch = feel_mod.Watch(speed_deg_s=self.config.achievable)
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(1.0 / hz)
            try:
                self.feel_step(watch, latest)
            except Exception as exc:
                watch.reset()
                self.feel_say(f"move feel: {exc!r}")

    def feel_say(self, what):
        """Once. A loop at 5 Hz that fails the same way fills the log."""
        if not self.feel_said:
            self.feel_said = True
            self.note(what + " (said once)")

    def feel_step(self, watch, latest):
        # A survey, babbling and the self-check hold survey_lock: they move the
        # arm on purpose and measure it themselves. Only looked at, never taken.
        if self.paused.is_set() or self.survey_lock.locked():
            watch.reset()
            return
        if not self.sight().get("ok"):
            # An old picture can't show whether a move moved it: with the camera
            # stopped, every move would read as "the arm isn't moving".
            watch.reset()
            return
        jpeg, seq = latest.get_after(-1, timeout=0.2)
        # A copy, not snapshot(): the arm's lock is never taken here.
        pair = watch.poll(time.time(), dict(self.target), self.engine.busy(),
                          self.sent, (jpeg, seq))
        if pair is not None:
            self.feel_measure(*pair)

    def feel_measure(self, before, after):
        """One finished move: (pose, picture) before and after."""
        (p0, s0), (p1, s1) = before, after
        now = time.time()
        measured, why = None, "too small"
        if self.feel.worth(p0, p1):
            if now - self.feel_ran_at < feel_mod.MIN_GAP_S:
                return
            self.feel_ran_at = now
            measured, why = feel_mod.slide(s0, s1, _felt_decode,
                                           horizon_mod.register)
        row = self.feel.add(p0, p1, measured, why=why, at=now)
        if row is None:
            return
        try:
            feel_mod.log_row(self.store_path(
                {"dev": "felt-moves-dev.jsonl", "live": "felt-moves.jsonl"}),
                row, p0, p1)
        except Exception as exc:
            self.feel_say(f"move feel could not write its log: {exc!r}")
        if row["event"] == "arm_not_moving":
            n = self.feel.dead_run
            said = f"the last {n} moves didn't move the picture"
            self.bus.publish("arm_not_moving", {"moves": n, "why": said})
            self.note("move feel: the arm doesn't seem to be moving: " + said)
        elif row["event"] == "arm_moving_again":
            self.bus.publish("arm_moving_again",
                             {"why": "a move moved the picture again"})
            self.note("move feel: the picture moves with the arm again")

    def view_now(self):
        """What the wrist camera holds: (label, at the seat?). The label names
        a held view, because a poster's box only means something in the view
        it was learned in; None while it moves, when nothing can be concluded."""
        if self.engine.busy() or self.survey_lock.locked() or self.travelling():
            return None, False
        if self.view_ok_for_presence():
            return "seat", True
        now = self.snapshot()
        return "-".join(str(round(float(now[j]) / 10.0))
                        for j in poses.JOINTS), False

    def senses_loop(self, latest, deadline):
        """Camera -> text events, on the dashboard's own stream, always on
        (avi_bot/senses/). This replaced YOLO and hand-tuned rules for whether
        he is here. Nothing but numbers and events is ever kept."""
        from avi_bot.senses import runner
        store = senses_store_mod.Store(self.store_path(senses_store_mod.PROFILES))
        folder = os.path.join(str(_ROOT), "assistant", "models", "mediapipe")
        self.senses = runner.Loop(lambda seq: _frame(latest, after=seq), store,
                                  view=self.view_now, on_event=self.sense_event,
                                  note=self.note, folder=folder)
        threading.Thread(target=self.presence_log_loop, args=(deadline,),
                         name="presence-log", daemon=True).start()
        self.senses.run(deadline, should_stop=self.stop.is_set)

    def presence_log_loop(self, deadline, period=20.0):
        """The presence store's yes/no every `period`, for the habits it keeps
        (when he usually arrives, which the old loop fed)."""
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(period)
            loop = self.senses
            if loop is None:
                continue
            try:
                _, seat = self.view_now()
                self.presence.sample(loop.senses.present, view_ok=seat,
                                     light=None if loop.last_obs is None
                                     else loop.last_obs.brightness)
            except Exception as exc:
                self.note(f"presence log (continuing): {exc!r}")

    def sense_event(self, ev):
        """One thing the senses noticed. It goes to the mind; only a stop is
        acted on here, because a stop can't wait for the mind."""
        self.bus.publish(ev.kind, ev.detail, ts=ev.ts)
        if ev.kind == "arrived":
            self.presence.set_here(True, at=ev.ts)
            self.mood_event("arrived")
        elif ev.kind == "left":
            self.presence.set_here(False, at=ev.ts)
            self.mood_event("left")
        elif ev.kind == "gesture":
            self.last_gesture = {"name": ev.detail.get("name"), "ts": ev.ts}
            # An open palm toward V while it is doing something is a stop.
            # It's the one stop that works while V is talking: the laptop
            # mic can't hear him over the speakers.
            if ev.detail.get("name") == "Open_Palm" and self.acting():
                self.halt("open palm")
        elif ev.kind == "learned_decoy":
            self.note("senses: learned that a still 'person' is not him "
                      f"(a picture?): {ev.detail}")

    def acting(self):
        """Is V moving or making sound right now?"""
        host = getattr(self, "brain_host", None)
        talking = bool(self.listener is not None and self.listener.deaf)
        return self.engine.busy() or talking or (
            host is not None and host.speaker is not None
            and host.speaker.playing)

    def halt(self, why):
        """HIS OFF SWITCH. Motion, speech and whatever the mind is running,
        now, without asking anything. The mind can't edit this: it lives in
        the body, outside its account."""
        t0 = time.time()
        self.stopped_at = t0
        try:                              # kept across a restart, until he talks to it
            with open(STOPPED_FILE, "w", encoding="utf-8") as f:
                json.dump({"at": t0, "why": why}, f)
        except OSError:
            pass
        self.engine.hold(STOP_HOLD_S)
        firmware = self.engine.estop_acked
        host = getattr(self, "brain_host", None)
        if host is not None and host.speaker is not None:
            host.speaker.halt()
        killed = self.kill_mind()
        threading.Thread(target=kill_jobs, name="stop-jobs", daemon=True).start()
        ms = round((time.time() - t0) * 1000)
        self.bus.publish("stopped", {"why": why, "ms": ms, "mind": killed,
                                     "firmware": firmware})
        self.note(f"STOP ({why}): done in {ms} ms"
                  + (", mind stopped" if killed else "")
                  + {True: ", firmware stop acknowledged", False: ", FIRMWARE DID NOT ACKNOWLEDGE",
                     None: ""}[firmware])
        return {"stopped": True, "ms": ms, "mind": killed, "firmware": firmware}

    def kill_mind(self):
        """End the mind and everything it started. The watchdog brings it back
        unless he turned it off; a restarted mind sees that it was stopped."""
        pid = self.mind.pid
        if not pid or not self.mind.alive():
            return False
        import subprocess
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                       capture_output=True, timeout=15)
        self.mind.beat_at = None
        return True

    def mind_enabled(self):
        return bool(settings_mod.load(settings_mod.path()).get("mind", True))

    def set_mind_enabled(self, on):
        settings_mod.save(settings_mod.path(), "mind", bool(on))
        self.mind.enabled = bool(on)
        if not on:
            self.kill_mind()
        self.note("V's mind: " + ("on" if on else "off, by him"))

    # --- the door to the mind (avi_bot/body_api.py) ------------------------
    def sight(self, now=None):
        """Can what the camera shows be trusted as now? (perception/camera_health.py)
        A stand-in feed with no record of its own (a simulation) counts as fine."""
        latest = self.latest
        if latest is None:
            return {"state": "missing", "ok": False, "frame_age_s": None, "for_s": 0.0}
        health = getattr(latest, "health", None)
        if health is None:
            return {"state": "ok", "ok": True, "frame_age_s": 0.0, "for_s": 0.0}
        return health.status(now)

    def sound_devices(self):
        """What V can't hear or say through, as words; {} when both work. Only the
        ReSpeaker Lite is used, so a missing board is said, not worked around."""
        out = {}
        if self.speaker_missing:
            out["speaker"] = self.speaker_missing
        h = self.hearing or {}
        if h.get("state") == "off" and str(h.get("why", "")).startswith("no microphone"):
            out["microphone"] = str(h["why"])[len("no microphone: "):] or ear_mod.NO_BOARD
        return out

    def sight_loop(self, deadline, period=2.0):
        """Say it once when the camera is lost and once when it is back: to the mind
        (an event), the page and the log. Until now a camera that stopped was only a
        line in the grabber's log."""
        watch = camera_health_mod.Watch()
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(period)
            try:
                got = watch.update(self.sight(), time.time())
                if got:
                    kind, detail = got
                    self.note(f"camera: {kind} {detail}")
                    self.bus.publish(kind, detail)
            except Exception as exc:
                self.note(f"camera watch (continuing): {exc!r}")

    def scene_look(self):
        """One look by the detector, put on the bus for the mind's record of what it
        has observed (avi_home/observed.py), where it counts as ONE look. It moves
        nothing and keeps no picture: labels, places in the picture, and when the
        picture was taken."""
        latest = self.latest
        view, _ = self.view_now()
        ok, why = scene_mod.may_glance(self.sight(), view, self.scanning)
        if latest is None or not ok:
            return {"ok": False, "error": why or "no camera"}
        got = steady_detections(self, latest)
        taken = getattr(latest, "at", None) or time.time()
        if got is None:
            return {"ok": False, "error": "no new picture"}
        if self.view_now()[0] != view:
            return {"ok": False, "error": "the camera moved during the look"}
        kept, w, h, looks = got
        scene = scene_mod.pack(kept, w, h, taken, view, float(looks[-1].mean()), len(looks))
        self.bus.publish("scene", scene)
        return {"ok": True, "data": scene}

    def glance_loop(self, deadline):
        """A look every so often while it holds still (V_GLANCE_S; 0 = off), so that a
        change can be seen twice before V believes it. No model in the cloud is
        called: the mind files these without a thought."""
        period = scene_mod.period(os.environ)
        if not period:
            self.note("glances: off (V_GLANCE_S=0)")
            return
        said = None
        while not self.stop.is_set() and time.time() < deadline:
            self.stop.wait(period)
            try:
                out = self.scene_look()
                why = out.get("error")
            except Exception as exc:
                why = repr(exc)
            if why != said:              # said when it changes, not every time
                self.note("glances: " + (f"skipped ({why})" if why else "looking"))
                said = why

    def body_state(self):
        """Right now, as the mind may know it: words and numbers, no pictures."""
        now = time.time()
        loop = self.senses
        out = {"now": now, "time": time.strftime("%A %Y-%m-%d %H:%M"),
               "senses": bool(loop and loop.alive_at and now - loop.alive_at < 30),
               "working": sorted(self.working), "resting_to_work": bool(self.work_pose),
               "only_hey_v_for_min": max(0, round((self.hey_v_only_until - now) / 60.0)),
               "scanning_room": self.scanning,
               # Everything below that came from the camera is only as new as this.
               "sight": self.sight(now),
               "sound": self.sound_devices()}
        if loop is not None:
            se = loop.senses
            obs = loop.last_obs
            out.update({
                "here": se.present,
                "here_since": se.arrived_at if se.present else None,
                "last_seen": se.last_seen,
                "lights_on": se.lights.on,
                "brightness": None if obs is None else round(obs.brightness),
                "eyes_closed": se.eyes_closed,
                "faces": len(obs.faces or []) if obs is not None else 0,
                # Known faces in view by their gallery names (senses/faces.py),
                # so the mind can tell who it's with.
                "people": (loop.faces.in_view(now)
                           if getattr(loop, "faces", None) else []),
                "wake_alarm_next": self._alarm_next(),
                # The face seen most by far: whose room it is.
                "his_face": (faces_mod.name_of(loop.faces.owner()["id"])
                             if getattr(loop, "faces", None) and loop.faces.owner() else None),
                "lying": bool(obs and obs.bodies
                              and any(b.lying for b in obs.bodies)),
                "looking_at_avi": bool(obs and obs.faces and any(
                    se._looking(f) for f in obs.faces)),
            })
        view, seat = self.view_now()
        out.update({
            "voices_at": self.voices_at, "heard_at": self.last_heard_at or None,
            "last_gesture": self.last_gesture,
            "view": "moving" if view is None else
                    ("his chair" if seat else "elsewhere"),
            "pose": {j: round(float(v), 1) for j, v in self.snapshot().items()},
            "arm": self.link_status(), "moving": self.engine.busy(),
            "stopped_for_s": round(max(0.0, self.engine.held_until - now)),
            "self_check": self.last_selfcheck(),
            "born_at": birth_mod.load().get("born_at"),
        })
        try:
            # Where its own 3D geometry (motion/body.py) puts the camera, and
            # its tilt as measured wherever that was measured (motion/aim_tilt.py).
            model, pose = body_mod.load(), self.snapshot()
            out["camera"] = {"azimuth": round(model.azimuth(pose)),
                             "elevation": round(aim_tilt_mod.elevation(model, pose)),
                             "clearance_cm": round(model.clearance(pose) * 100)}
        except Exception:
            pass
        out["feel"] = self.feel.brief()
        host = getattr(self, "brain_host", None)
        if host is not None:
            brain = host._brain
            sched = getattr(brain, "scheduler", None)
            out["muted"] = bool(sched is not None and sched.muted())
            out["speech_on"] = bool(host.speaker and host.speaker.enabled())
            out["last_command_at"] = host.last_ask
            if brain is not None:
                out["coming_up"] = host.coming_up()
        return out

    def depth_of(self, frame):
        """Metres to whatever each pixel shows, from a small depth model made for rooms."""
        import cv2
        import numpy as np
        with self._depth_lock:
            if self.depth_model is None:
                self.note("loading the depth model for the room model ...")
                from PIL import Image          # noqa: F401
                from transformers import pipeline
                import torch
                free = torch.cuda.mem_get_info()[0] if torch.cuda.is_available() else 0
                self.depth_model = pipeline("depth-estimation", model=DEPTH_MODEL,
                                            device=0 if free > DEPTH_GPU_FREE else -1)
            from PIL import Image
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            out = self.depth_model(img)
        d = out["predicted_depth"]
        d = d.squeeze().float().cpu().numpy() if hasattr(d, "cpu") else np.asarray(d, float)
        h, w = frame.shape[:2]
        return cv2.resize(d.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)

    def room_things(self):
        try:
            with open(os.path.join(ROOM_DIR, "things.json"), encoding="utf-8") as f:
                return room3d_mod.Things(json.load(f))
        except (OSError, ValueError):
            return room3d_mod.Things()

    def start_room_scan(self, why):
        if self.scanning or self.survey_lock.locked():
            return {"ok": True, "say": None, "data": {"scan": "already running"}}
        threading.Thread(target=scan_room, args=(self, self.latest, why),
                         name="room-scan", daemon=True).start()
        return {"ok": True, "say": None, "data": {"scan": "started", "why": why}}

    def room_watch(self, why):
        """A look V took anyway, for the live correction of the room model (room_update).
        Only a nudge: the worker looks again once the arm is still."""
        try:
            self.room_queue.put_nowait(why)
        except queue.Full:
            pass

    def room3d_loop(self, deadline):
        """Keeps the 3D model right. A full scan when there's none, or it's ROOM_RESCAN_S
        old, once the room is lit, the arm is free and nobody's talked to it for a while.
        Between scans, live corrections: after looks V takes for its own reasons, and a
        look of its own when it's been still a while, each fixes the model where it looked."""
        last_update = last_idle = 0.0
        while not self.stop.is_set() and time.time() < deadline:
            try:
                why = self.room_queue.get(timeout=ROOM_TICK_S)
            except queue.Empty:
                why = None
            try:
                now, meta = time.time(), load_room_meta()
                obs = getattr(self.senses, "last_obs", None)
                lit = obs is not None and (obs.brightness or 0) >= ROOM_LIT
                calibrated = bool(meta and "elevation_offset" in meta)
                alarm = self.wake_alarm()
                # After his stop nothing moves on its own until he talks to it again: it
                # looked around every ten minutes after "stop moving" (2026-11-07).
                if not hasattr(self, "stopped_at"):
                    try:
                        with open(STOPPED_FILE, encoding="utf-8") as f:
                            self.stopped_at = float(json.load(f).get("at", 0.0))
                    except (OSError, ValueError, AttributeError):
                        self.stopped_at = 0.0
                stopped = self.stopped_at > getattr(self, "spoke_to_me_at", 0.0)
                free = (self.arm_free() and not self.engine.held() and not self.scanning
                        and alarm.ringing_since is None and self.latest is not None
                        and not stopped)
                loop = self.senses
                away = loop is None or not getattr(getattr(loop, "senses", None), "present", False)
                # A whole scan only with him out of the room and his alarm not near: one
                # started at 06:52 with him asleep and was sweeping when it rang at 7.
                alarm_near = any(alarm.due(now + d) for d in range(0, int(ROOM_ALARM_CLEAR_S), 600))
                # Not seeing his face isn't him being out: asleep in bed it isn't seen
                # either, and a scan swept the arm at 06:47 on Sunday as on Saturday. The
                # arm moves on its own only in the day.
                daytime = ROOM_DAY_HOURS[0] <= time.localtime(now).tm_hour < ROOM_DAY_HOURS[1]
                if ((not calibrated or now - meta.get("ended", 0) > ROOM_RESCAN_S) and lit
                        and free and away and not alarm_near and daytime
                        and now - self.social_at > ROOM_IDLE_S):
                    scan_room(self, self.latest, "keeping the room model fresh")
                    continue
                if not calibrated or not lit or self.scanning:
                    continue
                if why is None and free and away and daytime and now - last_idle > ROOM_IDLE_LOOK_S \
                        and now - self.social_at > 120:
                    why, last_idle = "a look of its own", now
                if why is None or now - last_update < ROOM_WATCH_EVERY_S:
                    continue
                if self.engine.busy() or self._vlm_lock.locked():
                    continue
                _settle(self.latest, timeout=SWEEP_SETTLE_S)
                v = _stop_view(self, self.latest, body_mod.load(), self.snapshot())
                if v is not None:
                    v["group"] = room_group(v["joints"])
                got = room_update(self, v) if v is not None else None
                last_update = time.time()
                if got:
                    log(f"room model corrected ({why}): saw {', '.join(got['seen'][:8]) or 'nothing new'}")
            except Exception as exc:
                self.note(f"room model loop: {exc!r}")

    def answering_him(self, now=None):
        """He said or typed something to it in the last ANSWER_S: what it says now is
        an answer, which quiet and sleep mode don't stop. They're for things unasked."""
        now = time.time() if now is None else now
        last = max([ts for ts, _ in self.his_words] + [self.typed_at])
        return now - last < ANSWER_S

    def typed_from_away(self, now=None):
        """He typed to it lately and the camera sees nobody: he's somewhere else, on
        the page. Unknown (no senses) counts as here, so it speaks as before."""
        now = time.time() if now is None else now
        if now - self.typed_at >= TYPED_S or now - self.last_heard_at < TYPED_S:
            return False
        se = getattr(self.senses, "senses", None)
        return se is not None and not se.present

    def body_say(self, text, move=None, delivered=None):
        host = getattr(self, "brain_host", None)
        if host is None or host.speaker is None:
            return {"said": False, "why": "no speaker"}
        if not host.speaker.enabled():
            return {"said": False, "why": "speech is switched off"}
        if self.engine.held():
            return {"said": False, "why": "he pressed stop, so stay quiet until he talks to you"}
        sched = getattr(host._brain, "scheduler", None)
        if sched is not None and sched.muted() and not self.answering_him():
            # Quiet, asleep or guest mode. The mind may have chosen it itself.
            return {"said": False, "why": "quiet mode is on: robot wake ends it, if he didn't ask for it"}
        if getattr(self, "scanning", False) and not self.answering_him():
            # He asked: while it works on the room model, it shuts up and works
            # (2026-11-06). An answer to him still gets through.
            return {"said": False, "why": "you're scanning the room; work quietly until it's done"}
        if self.typed_from_away():
            # He typed in the page from somewhere else: the answer shows there, not out
            # loud to an empty room ("Welcome back, did school go okay?", 2026-11-05).
            self.note(f"V answers on the page (he typed, nobody in view): {text}")
            self.social_at = time.time()
            if delivered is not None:
                delivered(True, None)             # it's on his screen: that's delivered
            return {"said": True, "voice": False,
                    "why": "he typed from somewhere else and nobody's in view: it's on his screen"}
        since = time.time() - self.last_heard_at
        self.note(f"V says ({since:.1f} s after he spoke): {text}" if since < 120.0
                  else f"V says: {text}")
        self.last_heard_at = 0.0
        self.social_at = time.time()
        self.body_language(move)
        # Back to the mind once it's under way, not when it's over: a long answer held
        # the mind for up to 17 s, when it could already be doing what it said it would.
        # The speaker keeps one voice at a time, so a second say waits its turn.
        box, done = {}, threading.Event()
        asked = time.time()

        def sentence(i, seconds):
            if i == 0:
                # How long the voice takes to start: the last unmeasured part of a reply.
                self.note(f"voice started {time.time() - asked:.2f} s after the say")
            self.on_sentence(i, seconds)

        def speak():
            why = None
            try:
                box["said"] = bool(host.speaker.say(text, on_sentence=sentence))
                if not box["said"]:
                    why = host.speaker.last_error or "the voice didn't play"
            except Exception as exc:
                box["said"], why = False, repr(exc)[:120]
                self.note(f"speaking: {exc!r}")
            finally:
                done.set()
                if delivered is not None:
                    # Only now is it said: the sound finished playing (Milestone 5).
                    try:
                        delivered(box.get("said", False), why)
                    except Exception as exc:
                        self.note(f"speaking: couldn't report delivery: {exc!r}")
        threading.Thread(target=speak, name="body-say", daemon=True).start()
        if done.wait(SAY_WAIT_S):
            return {"said": box["said"]}
        # Still playing. Not "said" until the sound has finished: the mind hears
        # avi_said then, or avi_unsaid if it never played (Phase 0: a reply counted
        # as spoken that nobody heard, 2026-11-09).
        return {"said": False, "speaking": True, "pending": True}

    def body_language(self, move=None):
        """While it talks: turn to face him, then the gesture the mind chose for the
        words. In the background, so speech starts at once. It used to speak without
        moving: "it barely moves and isn't connected" (2026-11-03)."""
        if getattr(self, "scanning", False):
            return                              # the arm is the scan's
        def run():
            try:
                self.face_him()
                if (move in brain_tools_mod.ARM_GESTURES and not self.engine.held()
                        and not self.work_pose):
                    self._gesture_unless_busy(move, " (with words)")
            except Exception as exc:
                self.note(f"body language: {exc!r}")
        threading.Thread(target=run, name="body-language", daemon=True).start()

    def _face_him_quietly(self):
        try:
            self.face_him()
        except Exception as exc:
            self.note(f"facing him: {exc!r}")

    def attend_loop(self, deadline):
        """While he and V are talking, keep his face in view: every second or so, if
        it has drifted from the middle and nothing else has the arm, a small turn back.
        Faces only, from the senses already running, so it costs no extra detection.
        V used to turn to him once and then not again ("it doesn't track me", 11-03)."""
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(ATTEND_EVERY_S)
            try:
                obs = getattr(self.senses, "last_obs", None)
                hearing = getattr(self, "hearing_now", None)
                if (hearing is not None and obs is not None and time.time() - obs.ts < FACE_FRESH_S
                        and (obs.faces or obs.bodies)
                        and time.time() >= self.hey_v_only_until):
                    hearing.seen_someone()          # anyone in view: no "hey V" needed
                if time.time() - self.social_at > ATTEND_FOR_S or not self.arm_free():
                    continue
                obs = getattr(self.senses, "last_obs", None)
                if (obs is None or not obs.faces or time.time() - obs.ts > FACE_FRESH_S
                        or obs.view is None):
                    continue
                f = max(obs.faces, key=lambda f: (f.box[2] * f.box[3]) if f.box else 0)
                if f.box and (abs(f.box[0] - 0.5) > ATTEND_DRIFT
                              or abs(f.box[1] - FACE_AT_Y) > ATTEND_DRIFT):
                    self.face_him()
            except Exception as exc:
                self.note(f"keeping him in view: {exc!r}")

    def wake_alarm(self):
        if getattr(self, "_wake_alarm", None) is None:
            self._wake_alarm = wake_alarm_mod.WakeAlarm(os.path.join(
                os.environ.get("USERPROFILE", "."), "avi-remote", "alarm.json"))
        return self._wake_alarm

    def _alarm_seen(self):
        """What the camera says about him for the alarm: lying in bed, here at all, how
        close his face is, and whether it's too dark to tell."""
        obs = getattr(self.senses, "last_obs", None)
        if obs is None or time.time() - obs.ts > 3.0:
            return {"lying": None, "person": False, "dark": True}
        bodies, faces = obs.bodies or [], obs.faces or []
        lying = any(b.lying for b in bodies) if bodies else False
        return {"lying": lying, "person": bool(bodies or faces),
                "face_h": max([f.box[3] for f in faces if f.box] or [0.0]),
                "dark": obs.brightness < ALARM_DARK}

    memory_warning = None

    def refresh_loop(self, deadline):
        """Watch the body's memory; never restart it (Milestone 3, 2026-11-10).

        This used to exit between 2 and 4 AM above 9.5 GB so the watchdog started it
        fresh. That hid a leak instead of fixing it (the detector's per-thread native
        pools, now fixed), fired 8 s after V spoke (its "quiet" read last_heard_at,
        which body_say resets), and once its exit hung: the old body kept the camera,
        COM5 and the GPU while the watchdog started a second one on the live mic.
        Now above MEMORY_WARN_GB it says so, with the thread count, once an hour."""
        import psutil
        me = psutil.Process()
        warned_at = 0.0
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(REFRESH_CHECK_S)
            try:
                gb = me.memory_info().private / 1e9
                if too_big(gb) and time.time() - warned_at > 3600.0:
                    warned_at = time.time()
                    self.memory_warning = {"gb": round(gb, 1), "threads": me.num_threads(),
                                           "at": warned_at}
                    self.note(f"memory high: {gb:.1f} GB, {me.num_threads()} threads "
                              f"(after warm-up it holds near 9.5 GB, ~300 threads)")
                elif not too_big(gb):
                    self.memory_warning = None
            except Exception as exc:
                log(f"memory check: {exc!r}")

    def alarm_loop(self, deadline):
        """The wake-up alarm (wake_alarm.py): rings on school days until he's up. His stop
        word holds it like everything else, so the hold is the snooze."""
        alarm, told_evening, looks = self.wake_alarm(), None, 0
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(ALARM_TICK_S)
            try:
                now, lt = time.time(), time.localtime()
                today = time.strftime("%Y-%m-%d", lt)
                if lt.tm_hour == ALARM_CHECK_HOUR and told_evening != today:
                    # The evening before: the mind checks his calendar for no school.
                    told_evening = today
                    self.bus.publish("alarm_tomorrow", alarm.tomorrow(now))
                if not alarm.due(now):
                    continue
                if self.engine.held():
                    continue                        # snoozed by his stop
                host = getattr(self, "brain_host", None)
                speaker = getattr(host, "speaker", None)
                self.hold(60.0)
                if alarm.ringing_since is None:
                    self.note("alarm: ringing")
                    self.bus.publish("alarm_ringing", {})
                    bed = (load_taught() or {}).get("bed_view")
                    if bed:
                        arrive(self, {j: bed[j] for j in poses.JOINTS})
                seen = self._alarm_seen()
                looks += 1
                if looks % ALARM_DESK_EVERY == 0 and not seen.get("lying"):
                    # A glance at his chair: up and at his desk ends it.
                    seat = (load_taught() or {}).get(self.SEAT_VIEW)
                    bed = (load_taught() or {}).get("bed_view")
                    if seat:
                        arrive(self, {j: seat[j] for j in poses.JOINTS})
                        time.sleep(2.0)
                        seen["at_desk"] = self._alarm_seen()["person"]
                        if bed and not seen["at_desk"]:
                            arrive(self, {j: bed[j] for j in poses.JOINTS})
                out = alarm.step(seen, now)
                if out.get("say") and speaker is not None:
                    self.note(f"alarm says: {out['say']}")
                    speaker.say(out["say"])
                if out.get("move"):
                    self._gesture_unless_busy(out["move"], " (alarm)")
                if out.get("done"):
                    self.note(f"alarm: {out['done']}"
                              + (f" ({out['how']})" if out.get("how") else ""))
                    self.bus.publish("alarm_done", {"why": out["done"]})
                    self.social_at = time.time()
            except Exception as exc:
                self.note(f"alarm loop: {exc!r}")

    def set_working(self, why, on):
        """Working on something big for itself (a code change through Claude, a plan of
        its own): once the conversation is over its body folds into the rest pose, so he
        can see it's busy, and comes back up when it's done (he asked, 2026-11-04)."""
        if on:
            self.working[why] = time.time()
        else:
            self.working.pop(why, None)
        return {"working": sorted(self.working)}

    def working_loop(self, deadline):
        while not self.stop.is_set() and time.time() < deadline:
            time.sleep(WORK_TICK_S)
            try:
                now = time.time()
                if self.working and not self.work_pose:
                    # Never mid-conversation: only once it's been quiet between them.
                    if (now - self.social_at < WORK_POSE_AFTER_S or not self.arm_free()
                            or self.wake_alarm().ringing_since is not None):
                        continue
                    rest = (load_taught() or {}).get("REST") or poses.get_pose("REST")
                    self.work_pose = dict(self.snapshot())
                    arrive(self, {j: rest[j] for j in poses.JOINTS})
                    self.note(f"working on {', '.join(sorted(self.working))}: resting pose")
                elif not self.working and self.work_pose:
                    back = self.work_pose
                    self.work_pose = None
                    if not self.engine.held():
                        arrive(self, {j: back[j] for j in poses.JOINTS})
                        self.engine.push(gestures.beat(0.8))
                    self.note("done working: back up")
                if self.work_pose:
                    self.hold(WORK_TICK_S * 3)       # the seat loop leaves it folded
            except Exception as exc:
                self.note(f"working pose: {exc!r}")

    def stays_put(self, now=None):
        """While he's around and talking with it, the arm stays where it last went:
        going back to the seat view after every move made it look less alive
        (2026-11-03). The seat view still matters when he's gone, since that's the
        view his absence is judged from."""
        now = time.time() if now is None else now
        return now - max(self.social_at, self._faced_at) < STAY_PUT_S

    def arm_free(self):
        """Nothing else has the arm: no stop, no move playing, no survey, and not
        turning to him. A small move pushed mid-turn would pull the base back."""
        return not (self.engine.held() or self.engine.busy() or self.survey_lock.locked()
                    or self._facing.locked())

    def _acknowledge(self):
        """His words are in: it faces him and moves a little, the way someone shows
        they heard before they answer. The answer itself is seconds away."""
        self._face_him_quietly()
        if self.arm_free():
            self.engine.push(gestures.beat(0.8))

    def he_starts_talking(self, hearing):
        """Someone starts speaking while a conversation is open: turn to him then, not
        after his words are written down. With him off to the side it used to start
        answering before it had finished turning (conversation sim, 2026-11-03)."""
        now = time.time()
        talking_to_it = max(hearing.follow_until, hearing.awake_until) > hearing.clock()
        if not talking_to_it or now - self._faced_at < FACE_AGAIN_S:
            return
        self._faced_at = now
        threading.Thread(target=self._face_him_quietly, name="face-him", daemon=True).start()

    def on_sentence(self, i, seconds):
        """Each sentence after the first starts with a small movement, so a long answer
        isn't said by a statue: one gesture covered 15% of a long answer in the
        conversation sim (scripts/conversation_sim.py)."""
        def run():
            # A small move every couple of seconds while the sentence lasts, whenever
            # the arm is free: after the chosen gesture, and within long sentences.
            import random
            end = time.time() + seconds
            wait = 0.0 if i > 0 else BEAT_EVERY_S[0]
            while True:
                time.sleep(wait)
                if time.time() > end - 0.4:
                    return
                if self.arm_free() and not self.work_pose:
                    self.engine.push(gestures.beat(min(1.0, end - time.time())))
                wait = random.uniform(*BEAT_EVERY_S)
        threading.Thread(target=run, name="beats", daemon=True).start()

    def face_him(self, near=None):
        """Turn to him if the camera sees him and nothing else has the arm. Quiet: no
        gesture, and no move at all when he's already near the middle of the view.
        One turn at a time: two at once fought over the base."""
        if not self._facing.acquire(blocking=False):
            return True                   # already turning to him
        try:
            return self._face_him(FACING_FRACTION if near is None else near)
        finally:
            self._facing.release()

    def _face_him(self, near):
        if self.work_pose:
            return False                    # folded up working: it doesn't turn to him
        # A small move ends in about a second: wait for it rather than not turning.
        end = time.time() + FACE_WAIT_S
        while self.engine.busy() and time.time() < end:
            time.sleep(0.1)
        if (self.engine.held() or self.engine.busy() or self.survey_lock.locked()
                or self.latest is None):
            return False
        self.hold(LOOK_HOLD_S + 5.0)
        found, _ = centre_on_him(self, self.latest, tries=2, near=near)
        return found

    def twin_allows(self, here, there):
        """The way from here to there, rehearsed on the twin first (motion/twin.py). A
        missing twin is never in the way."""
        twin = getattr(self, "_twin", None)
        if twin is None:
            try:
                from avi_bot.motion import twin as twin_mod
                twin = self._twin = twin_mod.load() or False
            except Exception:
                twin = self._twin = False
        if not twin:
            return True
        try:
            bad = twin.check_path(here, there)
        except (KeyError, ValueError, TypeError):
            return True
        if bad:
            self.note(f"didn't turn to him: {bad['why']}")
        return bad is None

    def body_tool(self, name, args):
        if name == "observe":            # a look moves nothing, so his stop doesn't bar it
            return self.scene_look()
        host = getattr(self, "brain_host", None)
        if host is None:
            return {"error": "no brain yet"}
        if self.engine.held():
            return {"ok": False, "error": "he pressed stop, so stay still until he talks to you"}
        if name == "save_pose":
            return self.save_pose(str((args or {}).get("name") or ""))
        if name == "scan_room":
            return self.start_room_scan("he asked" if (args or {}).get("why") is None
                                        else str(args.get("why"))[:80])
        if name == "listen_only_for_hey_v":
            return self.only_hey_v((args or {}).get("minutes", CALL_MIN))
        if name == "search_for":
            thing = str((args or {}).get("thing") or "").strip()
            if not thing or self.latest is None:
                return {"ok": False, "error": "search for what?" if not thing else "no camera"}
            found, how = search_for(self, self.latest, thing)
            self.note(f"search for {thing!r}: {how}")
            return {"ok": True, "say": None, "data": {"thing": thing, "found": found, "how": how}}
        if name == "look_around" and self.latest is not None:
            seen = look_around_slowly(self, self.latest, (args or {}).get("count", 3))
            self.note("looked around: " + " | ".join(seen))
            return {"ok": True, "say": None, "data": {"seen": seen}}
        if name == "focus":
            return {"ok": True, "data": self.set_working(
                "a plan of its own", bool((args or {}).get("on", True)))}
        if name == "same_person":
            a, loop = args or {}, self.senses
            if loop is None or not getattr(loop, "faces", None):
                return {"ok": False, "error": "no faces yet"}
            out = loop.faces.merge(str(a.get("face") or ""), str(a.get("is") or ""))
            if "merged" in out:
                loop.faces_changed = True          # the senses thread saves it
                self.note(f"faces: {out['merged']} is {out['into']}, {out['looks']} looks now")
            return {"ok": "merged" in out, "data": out}
        if name == "alarm":
            a = args or {}
            return {"ok": True, "data": self.wake_alarm().set(
                str(a.get("action") or "status"), date=a.get("date"), at=a.get("time"))}
        out = host.run_tool(name, args)
        self.hold(60.0)
        return out

    def _alarm_next(self):
        try:
            return self.wake_alarm().next_ring()
        except Exception:
            return None

    def save_pose(self, name):
        """Keep where the arm is now under a name of its own, to go back to with
        go_to_pose. The named poses it was given were examples, not the limit."""
        name = re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")[:40]
        if not name:
            return {"ok": False, "error": "give it a name"}
        taught = load_taught() or {}
        if name.upper() in taught or name.upper() in poses.POSES:
            return {"ok": False, "error": f"{name} is one of the poses you started with; pick a new name"}
        here = self.snapshot()
        taught[name] = {j: round(float(here[j]), 1) for j in poses.JOINTS}
        save_taught(taught)
        return {"ok": True, "say": None, "data": {"saved": name, **taught[name]}}

    @staticmethod
    def body_tools():
        from avi_bot.brain import tools as tools_mod
        out = []
        for t in tools_mod.TOOLS:
            f = t["function"]
            params = f.get("parameters")
            if f["name"] == "go_to_pose":
                # The poses it can actually ask for: taught ones can change.
                params = json.loads(json.dumps(params))
                params["properties"]["name"]["enum"] = sorted(
                    set(poses.POSES) | set(load_taught() or {}))
            out.append({"name": f["name"], "description": f.get("description"),
                        "parameters": params})
        out.append({"name": "observe", "description":
                    "One look with your detector: what is in view and where. Moves nothing. "
                    "A change needs two separate looks before you believe it.",
                    "parameters": {"type": "object", "properties": {}}})
        out.append({"name": "scan_room", "description":
                    "Build your 3D model of the room again now: you turn through the whole "
                    "room and learn where everything is. A few minutes, quietly. It also "
                    "happens by itself every few hours, since his things move.",
                    "parameters": {"type": "object", "properties": {}}})
        out.append({"name": "listen_only_for_hey_v", "description":
                    "He's on a call or talking to someone else: for this many minutes only "
                    "\"hey V\" reaches you, even with him in view, so you don't answer his "
                    "call. 0 to listen to anyone in view again. Saying he's on a call does "
                    "this by itself for an hour.",
                    "parameters": {"type": "object", "properties": {
                        "minutes": {"type": "number"}}, "required": ["minutes"]}})
        out.append({"name": "search_for", "description":
                    "Look all the way around the room, slowly, for anything at all (his "
                    "bed, his keys, a poster, him), checking each stop with your eyes, and "
                    "stop on it, centred. Up to about a minute. Then save_pose if he wants "
                    "to keep the view.",
                    "parameters": {"type": "object", "properties": {
                        "thing": {"type": "string"}}, "required": ["thing"]}})
        out.append({"name": "focus", "description":
                    "Starting something big for yourself (a plan, a big build): on, and once "
                    "the conversation's over your body folds into its rest pose so he knows "
                    "you're busy. off when you're done. A change through Claude does this "
                    "by itself.",
                    "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}},
                                   "required": ["on"]}})
        out.append({"name": "alarm", "description":
                    "His wake-up alarm, which your body runs: it talks and moves until he's "
                    "out of bed. School days ring at its time. time (HH:MM) changes that; "
                    "time with a date (YYYY-MM-DD) rings that day only, any day, for \"wake "
                    "me at 7 tomorrow\". skip/unskip a date, on, off, stop_today, status.",
                    "parameters": {"type": "object", "properties": {
                        "action": {"type": "string", "enum": ["status", "skip", "unskip", "time",
                                                              "on", "off", "stop_today"]},
                        "date": {"type": "string"}, "time": {"type": "string"}},
                        "required": ["action"]}})
        out.append({"name": "same_person", "description":
                    "Two faces are one person (he said \"it's me\"): face joins is, so you "
                    "know them from either look next time.",
                    "parameters": {"type": "object", "properties": {
                        "face": {"type": "string"}, "is": {"type": "string"}},
                        "required": ["face", "is"]}})
        out.append({"name": "save_pose", "description":
                    "Keep where your arm is now under a new name, to come back to with "
                    "go_to_pose. Make your own: the named poses were only a start.",
                    "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                                   "required": ["name"]}})
        return out

    def body_look(self, question):
        """A question about the picture, answered here by the local vision
        model. Text goes back; the frame stays. Yes/no and short answers: the
        paper's rule still holds, it checks and doesn't steer."""
        question = (question or "").strip()
        if not question:
            return {"error": "ask something"}
        latest = self.latest
        if latest is None:
            return {"error": "no camera"}
        frame, _ = _frame(latest)
        sight, taken = self.sight(), getattr(latest, "at", None)
        if frame is None:
            # Not answered from an old picture: said, with why.
            return {"error": "no new picture: " + (camera_health_mod.words(sight)
                                                   or "the camera gave none"),
                    "sight": sight}
        with self._vlm_lock:
            self._load_vlm()
            t0 = time.time()
            # Told plainly that the picture is its camera's: asked bare, it has answered
            # "there is no image attached" about the frame it was given (2026-11-01).
            text = self.vlm.ask("This photo is what my camera sees right now. "
                                + question + " Answer in a sentence or two.", frame)
        self.room_watch("it looked")
        out = {"answer": text, "seconds": round(time.time() - t0, 2)}
        if taken:
            # When the picture it answered from was taken: one frame, one moment.
            out["at"] = round(taken, 2)
        return out

    def _load_vlm(self):
        """Under _vlm_lock. Loading takes about 45 s, which the first look of the day
        used to spend while he waited (a 68 s answer, 2026-11-01)."""
        if self.vlm is None:
            self.note("loading the local vision model ...")
            from vlm import DeskVLM
            # It ran out of graphics memory loading with V-JEPA already on the card,
            # and every search after failed the same way (2026-11-06): see avi_bot/gpu.py.
            self.vlm = gpu_mod.load_vlm(DeskVLM, self._jepa_off_card, note=self.note)

    def _jepa_off_card(self):
        """Move V-JEPA to the processor to make room for the vision model. Returns
        what moved, or None when there was nothing on the card to move."""
        enc = self.latent_encoder
        if enc is None or getattr(enc, "device", "cpu") == "cpu" or not hasattr(enc, "to"):
            return None
        with self.encoder_lock:
            enc.to("cpu")
        return "V-JEPA 2"

    def new_latent_encoder(self):
        """V-JEPA, on the card only if the vision model leaves room for it. Under the
        vision model's lock, so the two never load at the same time."""
        import latent_log
        with self._vlm_lock:
            if self.vlm is None:
                # The vision model gets the card first. With V-JEPA there before it, the
                # 4B's load took the whole body down (2026-11-06, 16:38).
                try:
                    self._load_vlm()
                except Exception as exc:
                    self.note(f"couldn't load the vision model first: {exc!r}")
            return latent_log.Encoder(
                device=gpu_mod.jepa_device(self.vlm is not None))

    def preload_vlm(self, after_s=None):
        """Load it once the body has settled, so the first look is quick. It stays
        loaded after a first look anyway, so this changes when, not how much."""
        def run():
            time.sleep(VLM_PRELOAD_S if after_s is None else after_s)
            try:
                with self._vlm_lock:
                    self._load_vlm()
            except Exception as exc:
                self.note(f"couldn't preload the vision model: {exc!r}")
        threading.Thread(target=run, name="vlm-preload", daemon=True).start()

    def body_vectors(self, kind, since, limit):
        from avi_bot.senses.store import unpack
        import sqlite3
        db = sqlite3.connect(self.store_path(senses_store_mod.PROFILES),
                             timeout=5.0)
        try:
            rows = db.execute(
                "SELECT ts, data FROM vectors WHERE kind = ? AND ts > ? "
                "ORDER BY ts LIMIT ?", (kind, float(since), int(limit))).fetchall()
        finally:
            db.close()
        return [[ts] + unpack(blob) for ts, blob in rows]

    def start_body_api(self, host):
        """Open the door, once the brain exists: the mind thinks through the
        same provider chain as his commands, and the body holds the keys."""
        brain = host.brain
        if brain is None:
            # The door opens anyway, on a model chain of its own: with no API the mind
            # can't think, speak or be watched, and V was deaf for seven hours when one
            # file arrived empty and the voice brain failed to start (2026-11-06).
            self.note(f"body API: no voice brain ({host.error}); the mind thinks on its own chain")
            from avi_bot.brain import providers as providers_mod
            env_mod.load()
            chain = providers_mod.Chain(budget=providers_mod.Budget())
        else:
            chain = brain.chain
        path = self.store_path({"dev": "thinking-dev.json",
                                "live": "thinking.json"})
        thinking = body_api_mod.Thinking(chain, path=path)
        self.thinking = thinking
        self.preload_vlm()
        self.mind.enabled = self.mind_enabled()
        api = body_api_mod.API({
            "state": self.body_state, "say": self.body_say,
            "tool": self.body_tool, "tools": self.body_tools,
            "look": self.body_look, "vectors": self.body_vectors,
            "self_check": self.body_self_check, "save_curves": self.save_curves,
            "chain": chain, "thinking": thinking,
            "code": code_requests_mod.CodeRequests(os.path.join(
                os.environ.get("USERPROFILE", "."), "avi-remote", "code-requests.json")),
            "his_words": lambda: list(self.his_words),
            "working": self.set_working,
        }, bus=self.bus, mind=self.mind, feed=self.feed)
        self.body_api = api
        api.is_mind = self.from_mind
        api.serve()
        self.note(f"body API: 127.0.0.1:{body_api_mod.PORT}")
        return api

    def from_mind(self, client):
        """Is this dashboard request from V's own account? The dashboard
        shows the camera, and the mind must not see frames."""
        user = settings_mod.load(settings_mod.path()).get("mind_user")
        if not user or not str(client[0]).startswith(("127.", "100.", "::1")):
            return False
        import psutil
        return body_api_mod.caller_is_the_mind(
            client, user, lambda: psutil.net_connections(kind="tcp"),
            lambda pid: psutil.Process(pid).username())

    def track_loop(self, latest, deadline, period=0.4):
        """Offer person detections to attention, while tracking is on.

        Its own thread, at a few hertz, because a detection takes tens of
        milliseconds on the GPU and the arm loop runs at 50 Hz: doing it inline
        would stall the thing that has to keep sending P frames inside the
        firmware's 500 ms watchdog.

        The detector is loaded lazily, on first use, so the dashboard still
        starts in a second and still works on a machine with no GPU.
        """
        import cv2
        import numpy as np
        while not self.stop.is_set() and time.time() < deadline:
            if not self.tracking.is_set():
                time.sleep(0.2)
                continue
            try:
                if self.detector is None:
                    self.note("loading YOLO-World for person tracking ...")
                    self.get_detector()
                    self.note("tracking: looking for you")
                jpeg, _ = latest.get_after(-1, timeout=1.5)
                if not jpeg:
                    continue
                frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8),
                                     cv2.IMREAD_COLOR)
                if frame is None:
                    continue
                near = self.last_person["cx"] if self.last_person else None
                h, w = frame.shape[:2]
                yaw = self.snapshot()["base_yaw"]
                # Every candidate, not just the winner: the one that loses on
                # confidence this frame is exactly the one whose stillness has
                # to be watched across the next pan.
                if self.track_label:
                    found = [d for d in self.detector.everything(
                                 frame, min_conf=float(self.tune["min_conf"]))
                             if d["label"] == self.track_label]
                    found.sort(key=lambda d: -d["conf"])
                    found = [{"box": None, "conf": d["conf"],
                              "cx": float(d["cx"]), "cy": float(d["cy"])}
                             for d in found[:1]]
                else:
                    found = self.detector.people(
                        frame, min_conf=float(self.tune["min_conf"]))
                if self.track_label:
                    # No parallax test on a deliberately chosen landmark. It
                    # is a real object in the room, so it moves with the pan
                    # by construction, and running the filter here would only
                    # test the filter against itself.
                    live = found
                else:
                    self.rejector.classify(found, yaw, w)
                    # Brightness-aware, because a fixed threshold is wrong
                    # somewhere: tuned for the dark it misses him in daylight,
                    # tuned for daylight it hallucinates him at night.
                    # tune["trust_conf"] is a manual override when > 0.
                    manual = float(self.tune.get("trust_conf") or 0.0)
                    lit = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()
                    trust = manual or parallax.trust_for_light(lit)
                    self.last_trust = round(trust, 2)
                    self.last_light = round(float(lit), 1)
                    live = [c for c in found
                            if self.rejector.accept(c, min_conf_unknown=trust)]
                p = None
                for c in live:
                    # Continuity is real evidence -- a person does not
                    # teleport -- so it breaks ties between similar scores.
                    c["score"] = c["conf"]
                    if near is not None and w:
                        c["score"] += 0.10 * (1.0 - min(
                            1.0, abs(c["cx"] - near) / (w / 2.0)))
                    if p is None or c["score"] > p["score"]:
                        p = c
                if p:
                    self.track_hits += 1
                    self.last_person = {"conf": round(p["conf"], 2),
                                        "cx": round(p["cx"]),
                                        "cy": round(p.get("cy", 0)),
                                        "w": w, "h": h}
                    self.attention.offer("face", p["cx"], p["cy"], w, h,
                                         label="person", conf=p["conf"])
                else:
                    self.track_misses += 1
                    self.last_person = None
                    self.attention.drop("face")
            except Exception as exc:
                self.note(f"tracking error (continuing): {exc!r}")
                time.sleep(1.0)
            time.sleep(period)

    # The map is something V learned about the room, so it follows the same
    # launch-day rule as the latents: dev work accumulates in its own file and
    # launch day genuinely starts from nothing. Discovering his room is part of
    # what he wants to watch happen, not something to restore from a backup.
    ROOMMAP_PROFILES = {"dev": "roommap-dev.json", "live": "roommap.json"}
    # The voice brain's memory: what he asked, reminders, things he told it.
    BRAIN_PROFILES = {"dev": "brain-dev.db", "live": "brain.db"}

    def _gesture_unless_busy(self, name, why=""):
        """A gesture moves the arm; during a survey or probe it would file
        the next stops under a pose the arm never held. Skipped, and said."""
        if self.survey_lock.locked():
            self.note(f"gesture {name}{why} skipped: the arm is surveying")
            return None
        return self.play(name, why)

    def observed_notes(self):
        """What V has noticed about him, for "what do you know about me"."""
        try:
            _, objects = self.desk.last()
        except Exception:
            objects = []
        placed = [o for o in (objects or []) if "x" in o]
        return observations_mod.notes(self.presence.summary(),
                                      spatial_mod.layout(placed))

    def get_detector(self):
        """YOLO-World, loaded once. Nine places loaded it lazily with an
        unlocked check, so two threads could build it twice on a 6 GB GPU,
        and whatever touched the camera first after a start waited ~7 s
        for it (a look: "live 7.3s", 2026-10-09). main() preloads it."""
        with self._detector_lock:
            if self.detector is None:
                from detector import DeskDetector
                self.detector = LockedDetector(DeskDetector())
            return self.detector

    def situation(self, latest=None, look=False):
        """Right now, as text the cloud brain may be told: whether he is at
        the desk, what the camera sees, where the arm is, and the objects
        solidly seen on the desk (labels only -- never a frame;
        brain/context.py)."""
        out = {}
        if latest is not None and look:
            try:
                out["camera"] = camera_now(self, latest)
                out["light"] = light_words(self.last_light)
            except Exception as exc:
                self.note(f"camera for the brain: {exc!r}")
        loop = self.senses
        if loop is not None and loop.last_obs is not None:
            self.last_light = round(loop.last_obs.brightness, 1)
            out.setdefault("light", light_words(self.last_light))
        try:
            here = self.snapshot()
            taught = load_taught() or {}
            at = [n for n, p in taught.items()
                  if all(abs(float(here[j]) - float(p[j])) <= 4.0
                         for j in poses.JOINTS if j in p)]
            limits = ", ".join(
                f"{j} {lo:.0f}-{hi:.0f}" for j in poses.JOINTS
                for lo, hi in [self.config.soft_limits(j)])
            out["pose"] = (
                "Pose now: " + ", ".join(f"{j} {here[j]:.0f}"
                                         for j in poses.JOINTS)
                + (f" (= {at[0]})" if at else "")
                + f". Limits: {limits}. Taught poses: "
                + ", ".join(sorted(taught)) + ".")
        except Exception:
            pass
        try:
            s = self.presence.summary()
            if s.get("here"):
                m = s.get("for_minutes")
                out["activity"] = (f"at the desk for {int(m)} minutes"
                                   if m else "at the desk")
            else:
                out["activity"] = "away from the desk"
        except Exception:
            pass
        try:
            ts, objects = self.desk.last()
            objects = objects or []
            out["desk"] = spatial_mod.desk_sentence(
                objects, self.lens_height_m(), time.time() - (ts or 0.0))
            labels = []
            for o in objects:
                if (desk_mod.solid(o) and o["label"] != "person"
                        and o["label"] not in labels
                        # already in the desk sentence, with its distance
                        and not (out["desk"] and "x" in o)):
                    labels.append(o["label"])
            out["objects"] = labels
        except Exception:
            pass
        return out

    def lens_height_m(self):
        """The ruler's lens height above the desk at TALL (joints.toml
        [horizon]); 0 when unmeasured."""
        return float(self.config.raw.get("horizon", {}).get(
            "lens_height_m", 0.0) or 0.0)

    # --- hearing (hearing/ear.py) ------------------------------------------
    listener = None
    hearing = {"state": "off", "why": "not started"}

    speaker_missing = None           # why there is no working speaker, or None

    def _speaker_play(self):
        """Out through the ReSpeaker Lite (ear.SPEAKERS), so its echo canceller knows
        what V said. Without it there is no speaker at all (his decision, 2026-11-13):
        not the laptop's, not Windows' default. Each line then fails with the reason,
        the body's state says so, and the page shows it."""
        try:
            import sounddevice as sd
            spk = ear_mod.pick_device(sd, "output")
            why = ear_mod.NO_BOARD
        except Exception as exc:
            spk, why = None, f"no sound devices ({exc!r})"[:160]
        if spk is None:
            self.speaker_missing = why
            self.note(f"speaker: none ({why}); V will say so rather than use another")
            return output_mod.no_speaker(why)
        self.speaker_missing = None
        self.note(f"speaker: {sd.query_devices(spk)['name']} (device {spk})")
        play = output_mod.device_play(sd, spk)
        self.speaker_padded_s = play.padded_s
        return play

    speaker_padded_s = 0.0

    def _sound(self, on):
        if self.listener is not None:
            self.listener.speaking(on, self.speaker_padded_s)
        hearing = getattr(self, "hearing_now", None)
        if not on and hearing is not None:
            hearing.spoke()

    def listen_on(self):
        return bool(settings_mod.load(settings_mod.path()).get("listen", True))

    hearing_restarts = 0
    _voices = None

    def voices(self):
        """Whose voice is it (hearing/voice_id.py): loaded once, on the hearing thread.
        (None, why) when the model can't be had: hearing then runs as before."""
        if self._voices is None:
            from avi_bot.hearing import voice_id as voice_id_mod
            got, why = voice_id_mod.load(str(_ROOT), self.store_path(voice_id_mod.PROFILES))
            self._voices = (got, why)
            self.note("voice match: " + ("on" if got is not None else f"off ({why})"))
        return self._voices

    def _faces_in_view(self):
        loop = self.senses
        faces = getattr(loop, "faces", None) if loop is not None else None
        if faces is None:
            return None, []
        owner = faces.owner()
        return (faces_mod.name_of(owner["id"]) if owner else None), faces.in_view(time.time())

    def his_face_in_view(self):
        """His face (the one seen by far the most) is in view now."""
        his, names = self._faces_in_view()
        return his is not None and his in names

    def guest_in_view(self):
        """Someone other than him is in view now: their words may be meant for V."""
        his, names = self._faces_in_view()
        return any(n != his for n in names)
    hearing_errors = 0
    hearing_dropped = 0

    def hear_loop(self, deadline):
        """Hearing, kept alive (Milestone 4, 2026-11-09). It used to end for good on
        any failure -- no mic at start, a model that wouldn't load, a stream that died
        -- and the worker could die silently while /health said "ok". Now each run
        that ends early is started again after a pause that grows while it keeps
        failing, and the state says what happened."""
        pause = HEAR_RETRY_S
        while time.time() < deadline:
            started = time.time()
            self._hear_once(deadline)
            if time.time() >= deadline:
                return
            self.hearing_restarts += 1
            why = (self.hearing or {}).get("why") or (self.hearing or {}).get("state")
            self.note(f"hearing ended ({why}); starting it again in {pause:.0f} s")
            time.sleep(pause)
            pause = (HEAR_RETRY_S if time.time() - started > HEAR_HEALTHY_S
                     else min(pause * 2, HEAR_RETRY_MAX_S))

    def _hear_once(self, deadline):
        """Mic -> "hey AVI" -> one command -> the brain, as if typed.

        Every command goes through brain_host.ask, the same path as the
        page's text box: same rules, same model, same camera check on every
        move. Audio stays in memory; speech without "hey AVI" is dropped
        unlogged (hearing/ear.py); only commands are logged.
        """
        try:
            import queue

            import sounddevice as sd
            mic = ear_mod.pick_device(sd, "input")
            if mic is None:
                # Only the ReSpeaker Lite is used (his decision, 2026-11-13).
                self.hearing = {"state": "off", "why": "no microphone: " + ear_mod.NO_BOARD}
                return
            spot = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
            careful = ear_mod.load_asr(ear_mod.ASR_MODEL, hint=ear_mod.CAREFUL_HINT)
        except Exception as exc:
            self.hearing = {"state": "broken", "why": repr(exc)[:160]}
            self.note(f"hearing: {exc!r}")
            return
        self.listener = listener_mod.Listener()
        ear = ear_mod.Ear(self.listener)
        voices, voices_why = self.voices()
        hearing = self.hearing_now = ear_mod.Hearing(
            spot, careful,
            debug=lambda: settings_mod.hearing_debug(settings_mod.path()),
            voice_id=voices, his_face=self.his_face_in_view, guest_here=self.guest_in_view)
        channel = int(os.environ.get("AVI_MIC_CHANNEL", "0"))
        frames = queue.Queue(maxsize=250)       # 20 s of slack
        said = queue.Queue(maxsize=8)

        def got(indata, n, t, status):
            try:
                frames.put_nowait(indata[:, channel].copy())
            except queue.Full:
                pass

        def worker():
            # One at a time: the CPU models must not pile up on each other.
            while time.time() < deadline and not done.is_set():
                try:
                    samples, began = said.get(timeout=1.0)
                except queue.Empty:
                    continue
                try:
                    self._heard(hearing, samples, began)
                except Exception as exc:
                    # One bad line (birth, the bus, the alarm, the brain) used to end
                    # this thread, and every later word went nowhere.
                    self.hearing_errors += 1
                    self.note(f"hearing: handling words failed: {exc!r}")
        done = threading.Event()
        work = threading.Thread(target=worker, name="hearing-worker", daemon=True)
        work.start()

        ch = sd.query_devices(mic)["max_input_channels"]
        try:
            with sd.InputStream(device=mic, samplerate=ear_mod.RATE,
                                channels=ch, dtype="int16",
                                blocksize=ear_mod.FRAME, callback=got):
                self.note(f"hearing: {sd.query_devices(mic)['name']} "
                          f"(device {mic}), say \"hey V\"")
                peak, seen, last_frame = 0, 0, time.time()
                while time.time() < deadline:
                    if not work.is_alive():
                        raise RuntimeError("the hearing worker stopped")
                    try:
                        frame = frames.get(timeout=1.0)
                    except queue.Empty:
                        if time.time() - last_frame > HEAR_STALL_S:
                            raise RuntimeError(f"no sound from the mic for {HEAR_STALL_S:.0f} s")
                        continue
                    last_frame = time.time()
                    seen += 1
                    if seen % 125 == 0:
                        peak = 0                     # the loudest in ~10 s
                    peak = max(peak, int(abs(frame).max()))
                    on = self.listen_on()
                    self.hearing = {
                        "state": "ok" if on else "off",
                        "utterances": ear.utterances, "woke": hearing.woke,
                        "commands": self.hearing_commands,
                        "ignored": ear.ignored, "level": peak,
                        "floor": round(ear.floor or 0),
                        # misses, as counts only (scripts/mic_report.py)
                        "blank": hearing.blank, "near": hearing.near,
                        "rescued": hearing.rescued,
                        "voice_id": (voices.status() if voices is not None else f"off: {voices_why}"),
                        "not_their_voice": hearing.not_their_voice,
                        "voice_errors": hearing.voice_errors,
                        "checked": hearing.checked, "recovered": hearing.recovered,
                        "checked_sure": hearing.checked_sure,
                        "too_quiet": hearing.too_quiet, "voice_db": hearing.voice_db(),
                        "fillers": hearing.fillers, "cut": ear.cut,
                        "clicks": ear.clicks, "errors": self.hearing_errors,
                        "dropped": self.hearing_dropped,
                        "restarts": self.hearing_restarts}
                    if not on:
                        continue
                    was_listening = ear.listening
                    utt = ear.feed(frame)
                    if ear.listening:
                        self.voices_at = time.time()
                        if not was_listening:
                            self.he_starts_talking(hearing)
                    if utt is not None:
                        try:
                            said.put_nowait((utt, ear.last_began))
                        except queue.Full:
                            self.hearing_dropped += 1
        except Exception as exc:
            self.hearing = {"state": "broken", "why": repr(exc)[:160],
                            "restarts": self.hearing_restarts}
            self.note(f"hearing stopped: {exc!r}")
        finally:
            if "done" in locals():
                done.set()

    hearing_commands = 0
    last_heard_at = 0.0

    def _heard(self, hearing, samples, began=None):
        t0 = time.time()
        try:
            got = hearing.hear(samples, began)
        except Exception as exc:
            self.note(f"hearing: transcription failed: {exc!r}")
            return
        if got is None:
            return               # nothing for it, and nothing kept: not even the trace
        kind, text = got
        host = self.brain_host
        if kind != "stop" and birth_mod.ready() and birth_mod.hears_wake_up(text):
            self.be_born()
            return
        if kind == "stop":
            self._trace(hearing)
            self.note(f"heard {text!r}")
            self.halt("he said stop")
            return
        if kind != "wake":
            self.engine.release()    # he's talking to it again
        if kind == "wake":
            self._trace(hearing)
            self.note("heard \"hey V\", waiting for the command")
            # Calling it by name ends sleep and quiet mode: he wants it. A "good night"
            # before his nap left it mute all evening while he talked to it (2026-11-05).
            modes = getattr(getattr(host, "_brain", None), "modes", None)
            if modes is not None and (modes.asleep or modes.is_quiet):
                modes.wake()
                self.note("he called me: sleep and quiet mode are over")
            self.bus.publish("woke_me")
            self.social_at = self.spoke_to_me_at = time.time()
            threading.Thread(target=self._face_him_quietly, name="face-him",
                             daemon=True).start()
            if host is not None and host.speaker is not None:
                host.speaker.chirp_later("curious")
            return
        speaker = getattr(host, "speaker", None)
        if (speaker is not None and time.time() - speaker.last_at < ear_mod.ECHO_WINDOW_S
                and ear_mod.echo_of(text, speaker.last_text)):
            self.note("my own voice, not him")
            return
        alarm = self.wake_alarm() if hasattr(self, "wake_alarm") else None
        ringing = (alarm is not None and alarm.ringing_since is not None
                   and wake_alarm_mod.TURN_OFF.search(text))
        if ON_A_CALL.search(text):
            # On the phone, everything he said went to V and it answered his call
            # ("a name", 2026-11-05). Until it's over, only "hey V" reaches it.
            # Read here, never kept: it's a sign, not something said to V.
            self.only_hey_v(CALL_MIN)
        spoke_at = getattr(hearing, "spoke_at", 0.0) or 0.0
        since_v = ((began if began is not None else t0) - spoke_at) if spoke_at else None
        v_asked = bool(speaker is not None
                       and str(getattr(speaker, "last_text", "") or "").rstrip().endswith("?"))
        if not ringing and not ear_mod.for_v(kind, text, since_v, v_asked,
                                             self._someone_looking(), NAMES_V, ASKS):
            # Talk in the room that wasn't for V: no reply, and not kept anywhere.
            # The Phase 0 test logged family conversation word for word (2026-11-09).
            self.overheard = getattr(self, "overheard", 0) + 1
            self.note(f"overheard {len(text.split())} words, not for me")
            return
        self._trace(hearing)
        self.hearing_commands += 1
        self.last_heard_at = self.social_at = t0
        # Only words for it lift his stop: "Let me." to himself set the arm looking
        # around again an hour after "stop moving" (2026-11-07).
        self.spoke_to_me_at = t0
        self.his_words.append((t0, text))
        self.note(f"heard {text!r} ({time.time() - t0:.1f}s to transcribe)")
        if ringing:
            # His word ends it, in the body: the mind apologised three times and the
            # alarm rang on (2026-11-07).
            alarm.finish("he turned it off", how=f"his words: {text[:60]}")
            if speaker is not None:
                speaker.halt()
            self.note(f"alarm: off, he said {text!r}")
            self.bus.publish("alarm_off", {"text": text})
            if host is not None and speaker is not None:
                speaker.say(wake_alarm_mod.OFF_LINE)
            return
        quick = host is not None and host.reads_as_command(text)
        if self.mind_will_hear() and not quick:
            # The mind can plan, compose and build. A plain request takes the
            # short path below, and so does everything if the mind can't think.
            if kind == "command" and host is not None and host.speaker is not None:
                host.speaker.chirp_later("curious")
            # Whether he called it, or was answering it, or it only overheard him: at his
            # desk everything he said reached it, and it answered his calls, his videos
            # and half-sentences ("Snip?", "a question to someone else", 2026-11-05/06).
            since_v = (round(time.time() - speaker.last_at, 1)
                       if speaker is not None and getattr(speaker, "last_at", 0) else None)
            named = kind == "command" or bool(NAMES_V.search(text))
            self.bus.publish("reply", {"text": text,
                                       "called": named or bool(ASKS.search(text)),
                                       "named": named, "since_v": since_v})
            # It turns to him and shows it heard while it thinks of an answer.
            threading.Thread(target=self._acknowledge, name="acknowledge",
                             daemon=True).start()
            return
        if host is not None:
            out = host.ask(text, quick=quick)
            # A move with no speech ends no sound, so nothing else reopens
            # the follow-up window (a sound's end does, for a spoken reply).
            hearing.spoke()
            if body_api_mod.came_to_nothing(out):
                self.unanswered(text)

    def _trace(self, hearing):
        """hearing-debug.log, only for words meant for V: off by default and off by
        itself 15 minutes after he turns it on (settings.py)."""
        if not getattr(hearing, "trace", None):
            return
        try:
            log = os.path.join(os.path.dirname(settings_mod.path()), "hearing-debug.log")
            with open(log, "a", encoding="utf-8") as f:
                f.write(ear_mod.trace_line(hearing.trace))
        except OSError:
            pass

    def _someone_looking(self):
        """A face in view turned toward V, from the latest frame. False if unknown."""
        loop = getattr(self, "senses", None)
        obs = getattr(loop, "last_obs", None) if loop is not None else None
        try:
            return bool(obs is not None and obs.faces
                        and any(loop.senses._looking(f) for f in obs.faces))
        except Exception:
            return False

    def mind_will_hear(self):
        """It can think, or it will in a moment: after his stop, a deploy or a crash the
        watchdog brings it back and it reads what it missed. Right after his open palm,
        "send the email right now" got "I'm out of thinking for now" (2026-11-05)."""
        thinking = getattr(self, "thinking", None)
        return bool((self.mind.alive() or getattr(self.mind, "enabled", False))
                    and thinking is not None
                    and thinking.left()["thoughts_left"] > body_api_mod.RESERVE_THOUGHTS)

    def only_hey_v(self, minutes):
        """For a while, only "hey V" reaches it, even with him in view: a phone call,
        or someone else he's talking to. Its answers' follow-ups still work."""
        minutes = max(0.0, min(240.0, float(minutes or 0)))
        self.hey_v_only_until = time.time() + minutes * 60.0
        self.note(f"only \"hey V\" reaches me for {minutes:.0f} min" if minutes
                  else "listening to anyone in view again")
        return {"ok": True, "say": None, "data": {"only_hey_v_minutes": minutes}}

    def unanswered(self, text):
        """The quick rules found nothing to say or do for his words. The mind gets
        them if it can think. If not, he hears that it can't, not silence."""
        if self.mind_will_hear():
            self.bus.publish("reply", {"text": text})
            return "mind"
        api = getattr(self, "body_api", None)
        if api is not None:
            api.post("/say", {"text": body_api_mod.OUT_OF_THINKING})   # it keeps the pace
        elif (time.time() - getattr(self, "told_cant_think_at", 0.0)
              >= body_api_mod.OUT_OF_THINKING_EVERY_S):
            # Without the API, once in a while, not to everything he says: it answered
            # 40 things in a row with "I'm out of thinking" while broken (2026-11-06).
            self.told_cant_think_at = time.time()
            self.body_say(body_api_mod.OUT_OF_THINKING)
        return "told"

    def avi_status(self):
        """Is V okay? For the line at the top of the page."""
        thinking = getattr(self, "thinking", None)
        left = thinking.left() if thinking is not None else {}
        loop = self.senses
        now = time.time()
        latest = self.feed.latest(1)
        return {"mind": self.mind.status(), "enabled": self.mind_enabled(),
                "thoughts_left": left.get("thoughts_left"),
                "used_today": left.get("used_today"),
                "reserved": body_api_mod.RESERVE_THOUGHTS,
                "last": latest[-1] if latest else None, "now": now,
                "hearing": (getattr(self, "hearing", None) or {}).get("state"),
                "sight": self.sight(now),
                "senses": bool(loop and loop.alive_at and now - loop.alive_at < 30),
                "arm": self.link_status(), "moving": self.engine.busy(),
                "feel": self.feel.summary(),
                "held_s": round(max(0.0, self.engine.held_until - now)),
                "working": sorted(self.working), "resting_to_work": bool(self.work_pose)}

    def did_today(self):
        start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
        return [i for i in self.feed.latest(500) if i["ts"] >= start]

    def curves_path(self):
        return self.store_path({"dev": "avi-curves-dev.json", "live": "avi-curves.json"})

    def save_curves(self, rows):
        with open(self.curves_path(), "w") as f:
            json.dump(rows, f)

    def load_curves(self):
        try:
            with open(self.curves_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    # --- can it predict its room? (perception/room_model.py) ---------------
    def room_paths(self):
        return (self.store_path({"dev": "room-model-dev.json", "live": "room-model.json"}),
                self.store_path({"dev": "room-model-dev.npz", "live": "room-model.npz"}))

    def room_report(self):
        try:
            with open(self.room_paths()[0]) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def train_room(self):
        """From saved latents, on the CPU. Only a model that beat its nulls is kept."""
        import latent_log
        if not self.room_lock.acquire(blocking=False):
            return False
        try:
            report, fitted = room_mod.train(
                latent_log.PROFILES[os.environ.get("AVI_PROFILE", "dev")])
            report_path, weights_path = self.room_paths()
            room_mod.save(report_path, weights_path, report, fitted)
            self.room_fitted = fitted
            words = room_mod.words(report)
            self.note(words)
            self.feed.add("room model", words)
            return True
        except Exception as exc:
            self.note(f"room model: {exc!r}")
            return False
        finally:
            self.room_lock.release()

    def learn_twin(self):
        """Learn what it can reach on the digital twin. Moves nothing (motion/twin.py)."""
        from avi_bot.motion import twin as twin_mod
        try:
            out = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote", "twin-map.npy")
            table = twin_mod.learn(self.config.soft_limits, out)
            if table is not None:
                self.note(f"twin: knows {int(table[:, 6].sum())} safe poses out of {len(table)}")
        except Exception as exc:
            self.note(f"twin: {exc!r}")

    def room_loop(self, deadline, period=600.0):
        """Once a day, while he's away and nothing is moving."""
        self.room_fitted = room_mod.load_fitted(self.room_paths()[1])
        while time.time() < deadline:
            time.sleep(period)
            try:
                if (time.time() - self.room_report().get("at", 0) >= 86400.0
                        and not self.presence.here and not self.engine.busy()):
                    self.train_room()
            except Exception as exc:
                self.note(f"room loop: {exc!r}")

    def room_surprise(self, now, vec):
        """Tell the mind when the room isn't what the model expected, if it earned
        the right to say so. Most days it won't have."""
        fitted = getattr(self, "room_fitted", None)
        if not fitted:
            return
        self.room_recent.append((now, vec))
        horizon = float(fitted["horizon_s"])
        while len(self.room_recent) > 1 and now - self.room_recent[1][0] >= horizon:
            self.room_recent.popleft()
        then, before = self.room_recent[0]
        if abs(now - then - horizon) > max(30.0, horizon * 0.1):
            return
        score = room_mod.surprise(fitted, before, then, vec)
        if score is not None and score > 4.0:
            self.bus.publish("room_surprise", {"score": round(score, 1)})

    def be_born(self):
        """"Hey AVI, wake up." The script outlives this process, which it restarts."""
        import subprocess
        birth_mod.mark_born()
        self.note("hey V, wake up: V is being born")
        script = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote", "birth.ps1")
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)

    def mind_can_think(self):
        thinking = getattr(self, "thinking", None)
        return bool(self.mind.alive() and thinking is not None
                    and thinking.left()["thoughts_left"] > body_api_mod.RESERVE_THOUGHTS)

    def make_brain_host(self, latest):
        """The voice brain, built when its loop starts (brain_host.py)."""
        def voice_model():
            # dashboard-settings.json "voice": a Piper model file in
            # assistant/ (its .onnx.json beside it). Read per sentence, so
            # a new voice is heard from the next thing V says.
            name = settings_mod.load(settings_mod.path()).get("voice")
            return voice_path(name)

        def voice_tuning():
            st = settings_mod.load(settings_mod.path())
            return {"speed": st.get("voice_speed", 1.0),
                    "pitch": st.get("voice_pitch", 1.0)}

        def recall(name):
            taught = load_taught() or {}
            if name in taught:
                self.set_pose({j: taught[name][j] for j in poses.JOINTS})
                return True
            return False

        def make():
            from avi_bot import main as main_mod
            body = brain_host_mod.BrainArm(
                self, recall,
                lambda n, look: find_object(self, n, look=look,
                                            latest=latest),
                seat_view=self.SEAT_VIEW,
                look_at_person=lambda: look_at_person(self, latest))
            return main_mod.Avi(db_path=self.store_path(self.BRAIN_PROFILES),
                                arm=body, mood=self.mood,
                                observed=self.observed_notes,
                                situation=lambda look=False: self.situation(
                                    latest, look=look),
                                cloud_first=True)

        speaker = output_mod.Speaker(
            voice=tts_mod.Voice(backends=[tts_mod.Piper(
                model=voice_model, tuning=voice_tuning),
                                          tts_mod.Silent()]),
            enabled=lambda: bool(settings_mod.load(settings_mod.path()).get(
                "speak", False)),
            note=self.note, play=self._speaker_play(),
            on_sound=self._sound)
        host = self.brain_host = brain_host_mod.Host(
            make, present=lambda: bool(self.presence.here), note=self.note,
            speaker=speaker,
            cue=lambda: self._gesture_unless_busy(brain_host_mod.CUE_GESTURE,
                                                  " (announcement)"),
            perform=lambda g: self._gesture_unless_busy(g, " (reply)"),
            eager=True,
            on_turn=lambda text, out: self.bus.publish(
                "command", brain_host_mod.turn_detail(text, out)))
        return host

    @classmethod
    def roommap_path(cls, profile=None):
        profile = profile or os.environ.get("AVI_PROFILE", "dev")
        name = cls.ROOMMAP_PROFILES.get(profile)
        if name is None:
            raise ValueError(
                f"unknown profile {profile!r}; "
                f"have {sorted(cls.ROOMMAP_PROFILES)}")
        return os.path.join(os.environ.get("USERPROFILE", "."),
                            "avi-remote", name)

    @property
    def ROOMMAP_PATH(self):
        return self.roommap_path()

    FOV_DEG = (52.0, 31.0)          # the camera's own field of view

    @classmethod
    def frame_constants(cls, config):
        """(yaw_deg_per_frame, wrist_deg_per_frame), measured if possible.

        Derived from the dome gains, which were fitted on the arm with large
        steps and a one-sided approach, rather than from [camera], whose
        values came from single-landmark probes that disagree with each other.
        Falls back to [camera] when the dome is unmeasured.
        """
        g = config.dome
        cam = config.camera
        if g.get("measured"):
            fx, fy = cls.FOV_DEG
            try:
                return (fx / float(g["base_yaw"]), fy / float(g["wrist"]))
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                pass
        yaw, wrist = cam.get("yaw_deg_per_frame"), cam.get("wrist_deg_per_frame")
        if yaw is None or wrist is None:
            raise RuntimeError(
                "no camera constants: config/joints.toml has neither a "
                "measured [dome] nor a [camera] section, and a guessed "
                "deg-per-frame aims the arm at the wrong part of the room")
        return float(yaw), float(wrist)

    def load_roommap(self):
        """Load the saved map. A missing file is normal; a broken one is not.

        The two were one bare `except: pass`, which made "nothing learned yet"
        and "the map on disk no longer parses" look identical from the
        dashboard -- so a schema change could quietly empty the map and the
        only symptom would be a robot that had forgotten the room.
        """
        path = self.ROOMMAP_PATH
        if not os.path.exists(path):
            return False          # no map yet is the normal first case
        try:
            with open(path) as f:
                loaded = roommap_mod.RoomMap.from_dict(json.load(f))
            if (self.roommap.view is not None and loaded.view is None
                    and loaded.places):
                # A map filed with the flat constants cannot be mixed with
                # directions worked out on the sphere: the same object would
                # land in two places, one per geometry. Keep the old one on
                # disk and start this geometry clean.
                os.replace(path, path + ".flat.json")
                self.note(f"room map was flat geometry; archived to "
                          f"{path}.flat.json, starting a world-geometry map")
                return False
            self.roommap = loaded
            return True
        except Exception as exc:
            self.note(f"room map at {path} did not load, starting empty: {exc!r}")
            return False

    def save_roommap(self):
        try:
            os.makedirs(os.path.dirname(self.ROOMMAP_PATH), exist_ok=True)
            with open(self.ROOMMAP_PATH, "w") as f:
                json.dump(self.roommap.to_dict(), f, indent=1)
            return True
        except Exception as exc:
            self.note(f"could not save the room map: {exc!r}")
            return False

    def latent_loop(self, latest, deadline, period=15.0):
        """One V-JEPA latent every `period` seconds, while enabled.

        Its own thread for the same reason the detector has one: the encoder
        takes a few hundred milliseconds and must never delay a P frame inside
        the firmware's watchdog.

        Stores VECTORS, never frames. A failure here disables the loop and
        records why rather than retrying every period -- a missing model would
        otherwise fill the log and the GPU with the same error forever.
        """
        import cv2
        import numpy as np
        from datetime import datetime
        while not self.stop.is_set() and time.time() < deadline:
            if not self.latents.is_set() or self.latent_error:
                time.sleep(1.0)
                continue
            started = time.time()
            try:
                if self.latent_encoder is None:
                    self.note("loading V-JEPA 2 for latent logging ...")
                    import latent_log
                    self.latent_db = latent_log.open_db(
                        latent_log.PROFILES[os.environ.get("AVI_PROFILE", "dev")])
                    self.latent_encoder = self.new_latent_encoder()
                    self.note(f"latents: recording (on the {self.latent_encoder.device})")
                # A clip from the stream the dashboard already has, rather
                # than a second camera handle -- there is only one camera.
                frames, seq = [], -1
                gray = None
                for _ in range(latent_log.CLIP_FRAMES):
                    jpeg, seq = latest.get_after(seq, timeout=2.0)
                    if not jpeg:
                        break
                    bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8),
                                       cv2.IMREAD_COLOR)
                    if bgr is None:
                        break
                    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                    frames.append(cv2.resize(
                        cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB),
                        (latent_log.CLIP_SIZE, latent_log.CLIP_SIZE),
                        interpolation=cv2.INTER_AREA))
                if len(frames) < latent_log.CLIP_FRAMES or gray is None:
                    time.sleep(1.0)
                    continue
                with self.encoder_lock:
                    vec, ms = self.latent_encoder(frames)
                now = time.time()
                lt = datetime.fromtimestamp(now)
                self.latent_db.execute(
                    "INSERT INTO latents (ts, local_time, hour, weekday,"
                    " changed, light_mean, light_sd, encode_ms, model, pool,"
                    " dim, vec, pose) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (now, lt.strftime("%Y-%m-%d %H:%M:%S"), lt.hour,
                     lt.weekday(), 0, round(float(gray.mean()), 1),
                     round(float(gray.std()), 1), round(ms, 1),
                     self.latent_encoder.model_id,
                     self.latent_encoder.pool, int(vec.shape[0]),
                     vec.astype("float16").tobytes(),
                     json.dumps({"joints": {j: round(float(v), 1) for j, v in self.snapshot().items()},
                                 "moving": self.engine.busy()})))
                self.latent_db.commit()
                self.room_surprise(now, vec)
                self.latent_count += 1
                self.latent_ms = round(ms, 1)
                self.latent_last_ts = time.time()
            except Exception as exc:
                self.latent_error = f"{type(exc).__name__}: {exc}"[:160]
                self.note(f"latents off: {self.latent_error}")
            left = period - (time.time() - started)
            if getattr(self.latent_encoder, "device", None) == "cpu" and self.latent_ms:
                # On the processor a clip can take longer than the period; at least as
                # long idle as busy, so it never takes the processor from the detector.
                left = max(left, self.latent_ms / 1000.0)
            if left > 0:
                time.sleep(left)

    def follow(self):
        """One steering step. Called from the arm loop."""
        if not self.tracking.is_set():
            self.engine.look_at.weight = 0.0
            self.track_error = None
            return
        target = self.attention.choose(frame=(1280, 720))
        if target is None or target.source == "idle":
            # Nothing real to look at: let the spring relax rather than
            # chasing an invented point, which would fight the idle saccades.
            self.engine.look_at.set_target(yaw=0.0, pitch=0.0)
            self.engine.look_at.weight = 0.4
            self.track_error = None
            return
        self.attention.steer(self.engine.look_at, target, weight=1.0)
        ex, ey = self.attention.error_degrees(target)
        self.track_error = (round(ex, 1), round(ey, 1))

    def set_alive(self, on):
        """Breathing and saccades: the layers that make stillness read as calm
        rather than as powered down."""
        self.engine.breathing.weight = 1.0 if on else 0.0
        self.engine.saccades.weight = 1.0 if on else 0.0

    def tune_alive(self):
        """Scale the idle layers by mood, per BUILD_SPEC 5.5.

        Arousal drives how often the eyes flick and how deep the breath is; a
        sleepy robot breathes slowly and deeply and barely glances around, an
        excited one does the opposite. This is the part that makes stillness
        itself expressive, which matters a great deal on an arm too slow for
        big gestures.
        """
        m = self.mood
        self.engine.breathing.freq = 0.10 + 0.10 * m.arousal
        self.engine.breathing.depth = 1.6 - 0.6 * m.arousal
        self.engine.saccades.sigma = 0.8 + 2.2 * m.arousal
        self.engine.saccades.min_gap = 3.5 - 2.5 * m.arousal
        self.engine.saccades.max_gap = 7.0 - 3.5 * m.arousal
        if m.emotion() == "sleepy":
            self.engine.breathing.depth *= gestures.DOZE_BREATH

    def set(self, joint, deg):
        lo, hi = self.config.soft_limits(joint)
        deg = max(lo, min(hi, float(deg)))
        with self.lock:
            self.target[joint] = deg
            if self.engine.busy():
                # While a gesture plays, run() copies the engine's base INTO
                # target every tick, so a command issued now was silently
                # undone: a reply's nod during a desk scan put the shoulder
                # and elbow back to ATTENTIVE and the scan failed on the map's
                # shape check. Moving the base too means the gesture plays
                # around the new pose instead of reverting it.
                self.engine.base[joint] = deg
        return deg

    def set_pose(self, pose):
        for j in poses.JOINTS:
            if j in pose:
                self.set(j, pose[j])

    def snapshot(self):
        with self.lock:
            return dict(self.target)

    def link_status(self):
        """'ok', or why the arm cannot be reached."""
        be = self.backend
        if not hasattr(be, "healthy"):
            return "ok"                      # sim and dry-run cannot fail
        if hasattr(be, "link"):
            ln = be.link()
            if ln.get("estop"):
                return "emergency stop latched in the firmware"
            if not ln["ok"]:
                return be.last_error or f"no answer from the firmware for {ln['ack_age_s']} s"
            return "ok"
        if be.healthy:
            return "ok"
        return be.last_error or "serial link down"

    def _arm_link(self, ok):
        """The firmware stopped answering, or came back. Lost: drop every queued
        move; the firmware already holds after 500 ms without frames. Back: a
        reopened port reset the Uno, which forgets a latched stop, so latch it again."""
        if not ok:
            self.engine.clear()
            self.note("arm: no answer from the firmware; holding, no new moves")
            return
        if self.engine.estopped:
            stop = getattr(self.backend, "estop", None)
            self.engine.estop_acked = bool(stop and stop())
        self.note("arm: the firmware answers again"
                  + (", stop latched again" if self.engine.estopped else ""))

    def run(self, hz=None):
        """Repeat the current target forever, and play gestures.

        Wrapped because this thread dying is invisible from outside: the page
        stays up, the firmware holds position exactly as its watchdog should,
        and the arm simply never moves again. That is what happened on
        2026-10-05 when a serial write raised and nothing caught it.
        """
        hz = hz or self.config.tick_hz
        period = 1.0 / hz
        while not self.stop.is_set():
            now = time.time()
            try:
                if self.paused.is_set():
                    # Hold position: stop sending, and let the firmware's own
                    # watchdog do the holding rather than inventing a second
                    # mechanism for it.
                    time.sleep(float(self.tune["period"]))
                    continue
                self.follow()
                if self.idle_mode.is_set():
                    self.tune_alive()
                if not self.engine.busy():
                    self.engine.base = self.snapshot()
                else:
                    # Keep the sliders in step with where a gesture left the
                    # arm, so releasing control does not snap it back.
                    with self.lock:
                        self.target = dict(self.engine.base)
                self.engine.tick(now)
                self.sent = self.engine.last_sent
            except Exception as exc:
                self.note(f"arm loop error (continuing): {exc!r}")
                time.sleep(0.5)
            time.sleep(max(0.0, period - (time.time() - now)))
        log("arm loop ended")


POV = b"""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>V POV</title>
<style>
  :root { --bg:#0e1116; --fg:#e6e8eb; --dim:#8b949e; --ok:#3fb950;
          --warn:#d29922; --bad:#f85149; }
  * { box-sizing:border-box }
  body { margin:0; background:var(--bg); color:var(--fg);
         font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace; }
  header { display:flex; align-items:baseline; gap:12px; padding:10px 16px;
           border-bottom:1px solid #222831 }
  h1 { font-size:15px; margin:0; letter-spacing:.04em }
  #age { color:var(--dim); font-size:12px }
  main { padding:16px; max-width:900px; margin:0 auto }
  .shot { width:100%; border-radius:8px; background:#000; display:block;
          aspect-ratio:16/9; object-fit:contain }
  .grid { display:grid; gap:8px; margin-top:14px;
          grid-template-columns:repeat(auto-fit,minmax(130px,1fr)) }
  .cell { background:#161b22; border:1px solid #222831; border-radius:6px;
          padding:8px 10px }
  .k { color:var(--dim); font-size:11px; text-transform:uppercase;
       letter-spacing:.06em }
  .v { font-size:16px; margin-top:2px }
  .ok{color:var(--ok)} .warn{color:var(--warn)} .bad{color:var(--bad)}
  #joints { margin-top:14px; font-size:13px; color:var(--dim) }
  #joints b { color:var(--fg); font-weight:500 }
  footer { padding:10px 16px; color:var(--dim); font-size:12px }
  @media (prefers-color-scheme: light) {
    :root:not([data-theme="dark"]) { --bg:#f6f8fa; --fg:#1f2328;
      --dim:#59636e; }
    :root:not([data-theme="dark"]) .cell { background:#fff;
      border-color:#d1d9e0 }
    :root:not([data-theme="dark"]) header { border-color:#d1d9e0 }
  }
</style></head><body>
<header><h1>V \\u00b7 POV</h1><span id="age">connecting\\u2026</span></header>
<main>
  <img class="shot" id="shot" alt="camera view">
  <div class="grid" id="grid"></div>
  <div id="joints"></div>
</main>
<footer>live from the MSI over the tailnet. no frame is stored.</footer>
<script>
var shot = document.getElementById("shot");
shot.src = "/stream.mjpg";
function cell(k, v, cls) {
  return '<div class="cell"><div class="k">' + k + '</div><div class="v ' +
         (cls || "") + '">' + v + '</div></div>';
}
function light(n) {
  if (n === null || n === undefined) return ["?", "warn"];
  if (n < 30) return [n + " dark", "warn"];
  return [n + "", "ok"];
}
function tick() {
  fetch("/state", {cache: "no-store"}).then(function (r) { return r.json(); })
  .then(function (s) {
    document.getElementById("age").textContent =
      "build " + s.build + " \\u00b7 updated " + new Date().toLocaleTimeString();
    var hits = s.track_hits || 0, miss = s.track_misses || 0;
    var rate = (hits + miss) ? Math.round(100 * hits / (hits + miss)) : null;
    var lit = light(s.light);
    var g = "";
    g += cell("tracking", s.tracking ? "on" : "off",
              s.tracking ? "ok" : "dim");
    g += cell("sees you", s.person ? ("yes " + s.person.conf) : "no",
              s.person ? "ok" : "");
    g += cell("hit rate", rate === null ? "\\u2014" : rate + "%",
              rate === null ? "" : (rate > 50 ? "ok" : "warn"));
    g += cell("light", lit[0], lit[1]);
    g += cell("trust floor", s.trust === null || s.trust === undefined
              ? "\\u2014" : s.trust, "");
    g += cell("error", s.track_error ? (s.track_error[0] + "\\u00b0") : "\\u2014",
              s.track_error && Math.abs(s.track_error[0]) < 5 ? "ok" : "");
    g += cell("mood", (s.mood && s.mood.emotion) || "\\u2014", "");
    g += cell("busy", s.busy ? "moving" : "still", "");
    g += cell("latents", s.latent_error ? "error"
              : (s.latents ? (s.latent_count + " rec") : "off"),
              s.latent_error ? "bad" : (s.latents ? "ok" : ""));
    document.getElementById("grid").innerHTML = g;
    document.getElementById("joints").innerHTML = (s.joints || []).map(
      function (j) { return j.name + " <b>" + j.deg.toFixed(1) +
                     "\\u00b0</b>"; }).join(" \\u00b7 ");
  })
  .catch(function () {
    document.getElementById("age").textContent = "no answer from the robot";
  });
}
tick();
setInterval(tick, 2000);
</script>
</body></html>
"""

PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport"
  content="width=device-width,initial-scale=1"><title>V dashboard</title>
<style>
 :root{color-scheme:dark}
 *{box-sizing:border-box}
 body{margin:0;background:#0b0b0d;color:#e7e7ea;
      font:15px/1.45 -apple-system,system-ui,sans-serif;padding:14px;
      max-width:1180px;margin:0 auto}
 h1{font-size:16px;margin:0 0 10px;font-weight:600}
 h1 span{color:#71717a;font-weight:400;font-size:13px}
 .cols{display:flex;gap:18px;align-items:flex-start;flex-wrap:wrap}
 .cam{flex:1 1 560px;min-width:320px}
 .cam img{width:100%;border-radius:10px;background:#000;display:block}
 .side{flex:1 1 380px;min-width:300px}
 .j{margin:0 0 14px}
 .j .top{display:flex;justify-content:space-between;align-items:baseline;
         margin-bottom:5px}
 .j .nm{font-weight:600}
 .j .val{font:13px ui-monospace,monospace;color:#a1a1aa}
 input[type=range]{width:100%;height:30px;margin:0;accent-color:#3b82f6}
 .j .btns{display:flex;gap:5px;margin-top:4px}
 .j .btns button{flex:1;padding:5px 0;font:12px ui-monospace,monospace}
 button{font:inherit;padding:7px 13px;border-radius:7px;border:1px solid #3a3a42;
        background:#232329;color:#e7e7ea;cursor:pointer}
 button:hover{background:#32323a}
 button.pri{background:#1d4ed8;border-color:#2563eb;color:#fff}
 button.ok{border-color:#15803d}
 .pose{display:flex;gap:8px;align-items:center;padding:8px 0;
       border-top:1px solid #232329}
 .pose .meta{flex:1;min-width:0}
 .pose .nm{font-weight:600}
 .pose .why{color:#71717a;font-size:12px}
 .pose .saved{font:11px ui-monospace,monospace;color:#4ade80}
 .bar{display:flex;gap:8px;align-items:center;margin:12px 0 0;flex-wrap:wrap}
 code{color:#71717a;font-size:12px}
 #msg{min-height:18px;font-size:13px;color:#fbbf24}
 .sec{margin:16px 0 7px;font-size:12px;text-transform:uppercase;
      letter-spacing:.06em;color:#71717a;border-top:1px solid #232329;
      padding-top:9px}
 .g{display:flex;flex-wrap:wrap;gap:5px}
 .g button{padding:5px 10px;font-size:13px}
 #events{font:11px ui-monospace,monospace;color:#71717a;white-space:pre-wrap;
         max-height:150px;overflow:auto;margin:0}
 #gbusy{color:#60a5fa;text-transform:none;letter-spacing:0}
 body.paused{outline:3px solid #b45309;outline-offset:-3px}
 .mv{display:flex;align-items:center;gap:8px;margin:3px 0;
     font:11px ui-monospace,monospace;color:#a1a1aa}
 .mv .nm{width:62px}
 .mv .tr{flex:1;height:8px;background:#27272a;border-radius:4px;position:relative}
 .mv .fl{position:absolute;top:0;bottom:0;border-radius:4px;background:#60a5fa}
 .mv .zero{position:absolute;top:-2px;bottom:-2px;width:1px;background:#52525b}
 .mv .n{width:46px;text-align:right}
 #emo{color:#fbbf24;text-transform:none;letter-spacing:0;font-weight:600}
 #trkinfo{font:11px ui-monospace,monospace;color:#71717a;margin-top:4px}
 #link,#sight,#sound{display:none;background:#7f1d1d;color:#fecaca;padding:7px 11px;
       border-radius:8px;margin:0 0 10px;font-size:13px;font-weight:600}
 #link.show,#sight.show,#sound.show{display:block}
 .ask{display:flex;gap:6px;margin:0 0 6px}
 .ask input{flex:1;min-width:0;font:inherit;padding:7px 10px;border-radius:7px;
            border:1px solid #3a3a42;background:#18181b;color:#e7e7ea}
 #mic.on{background:#b91c1c;color:#fff}
 #said{min-height:20px;font-size:14px;color:#a7f3d0;margin:0 0 4px;
        max-height:260px;overflow-y:auto}
 #said .you{color:#94a3b8;margin-top:6px}
 #said .avi{color:#a7f3d0}
 #said .did{color:#cbd5e1;font-size:12px;padding-left:10px}
 #said .bad{color:#fca5a5}
</style></head>
<body>
 <h1>V <span id="sub"></span></h1>
 <div id="avi" style="border:1px solid #2a2a30;border-radius:10px;padding:10px 12px;margin:0 0 12px">
  <div id="avi-line" style="margin-bottom:8px">Checking on V...</div>
  <div style="display:flex;gap:8px;flex-wrap:wrap">
   <button id="avi-stop" style="background:#b91c1c;color:#fff;border:0;border-radius:8px;padding:10px 26px;font-size:16px;font-weight:700">STOP</button>
   <button id="avi-mind" style="border-radius:8px;padding:10px 14px"></button>
   <button id="avi-resume" hidden style="border-radius:8px;padding:10px 14px">Let it move again</button>
  </div>
  <details style="margin-top:8px"><summary>What V did today</summary><div id="avi-did" style="font-size:13px;max-height:320px;overflow:auto;overflow-wrap:anywhere"></div></details>
  <details style="margin-top:4px"><summary>What it's learning</summary><div id="avi-curves" style="font-size:13px;overflow-x:auto"></div></details>
 </div>
 <div id="link"></div>
 <div id="sight"></div>
 <div id="sound"></div>
 <div class="cols">
  <div class="cam">
    <img src="/stream.mjpg" alt="camera">
    <div class="bar">
      <button onclick="allCentre()">centre everything</button>
      <button onclick="selftest()">check every servo moves</button>
      <button id="pz" onclick="togglePause()">pause</button>
      <button id="idle" onclick="toggleIdle()">idle behaviour</button>
      <button id="trk" onclick="toggleTracking()">look at me</button>
      <code id="dl"></code>
    </div>
    <div id="msg"></div>
    <div id="trkinfo"></div>
  </div>
  <div class="side">
    <div class="sec" style="border-top:0;margin-top:0;padding-top:0">ask avi</div>
    <form class="ask" onsubmit="ask(); return false;">
      <input id="askin" autocomplete="off"
             placeholder="talk to avi: look left / wave hi / where's my pen?">
      <button type="button" id="mic" onclick="listen()"
              title="say it instead of typing">&#127908;</button>
      <button class="pri" type="submit">ask</button>
    </form>
    <div id="said"></div>
    <div id="joints"></div>
    <div class="sec">mood <span id="emo"></span></div>
   <div id="mood"></div>
   <div class="g" id="moodbtns"></div>
   <div class="sec">gestures <span id="gbusy"></span></div>
    <div class="g" id="gestures"></div>
    <div class="sec">poses</div>
    <div id="poses"></div>
    <div class="sec">dances avi made up</div>
    <div id="moves" class="dim" style="font-size:13px">none yet: ask it to dance like something</div>
    <div class="sec">what avi learned by itself</div>
    <div id="learned" class="dim" style="font-size:13px"></div>
    <div class="sec">body <span style="text-transform:none;letter-spacing:0">3D model, live</span></div>
    <div id="body3d"></div>
    <div class="sec">avi <span id="health" style="text-transform:none;letter-spacing:0"></span></div>
    <div class="g">
      <button id="spk" onclick="toggleSpeak()">speak: off</button>
      <button id="lsn" onclick="toggleListen()">listen: on</button>
    </div>
    <div class="sec">recent</div>
    <pre id="events"></pre>
    <div class="bar"><code id="build"></code></div>
  </div>
 </div>
<script>
let J = [];
let busy = false;

async function api(path, body){
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)});
  return r.json();
}
function msg(s){ document.getElementById("msg").textContent = s || ""; }

// The conversation, newest last: what he said, what V said, and what it
// DID -- each move with the camera's verdict (perception/verify.py).
const CHAT = [];
function esc(t){
  return String(t).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;",
    ">": "&gt;", '"': "&quot;"})[c]);
}
function didLine(d){
  const a = d.args || {};
  let s = d.tool.replace(/_/g, " ");
  if (a.direction) s += " " + a.direction + (a.degrees ? " " + a.degrees + "\\u00b0" : "");
  else if (a.target) s += " " + a.target;
  else if (a.name) s += " " + a.name;
  else if (a.steps) s += " (" + a.steps.length + " steps)";
  else if (a.text) s += ": " + a.text;
  else if (a.seconds) s += " " + (a.seconds % 60 ? a.seconds + "s"
                                  : a.seconds / 60 + " min");
  else if (a.minutes) s += " " + a.minutes + " min";
  else {
    const js = ["base_yaw", "shoulder", "elbow", "wrist"]
      .filter(k => a[k] != null).map(k => k + " " + a[k]);
    if (js.length) s += " " + js.join(", ");
  }
  if (!d.ok) return {bad: true, text: s + " \\u2717 " + (d.error || "failed")};
  // A look: did the camera find what it turned to?
  if (d.in_view === true) return {bad: false,
    text: s + " \\u2713 camera found it"};
  if (d.in_view === false) return {bad: true,
    text: s + " \\u2717 not in view"};
  const v = d.verdict;
  if (v && v.judged) {
    const who = Object.keys(v.votes).join(" + ") +
      (v.steps > 1 ? ", " + v.steps + " steps" : "");
    if (v.agrees) return {bad: false,
      text: s + " \\u2713 camera saw it (" + who + ")"};
    return {bad: true, text: s + " \\u2717 camera saw " +
      Object.values(v.votes).join(" / ") + " (" + who + ")" +
      (v.retried ? ", retried" : "")};
  }
  return {bad: false, text: s};
}
// The dances V made up: play one again (no model needed) or forget it.
function movesHtml(list){
  if (!list || !list.length) return "none yet: ask it to dance like something";
  return list.map(m => {
    const n = esc(m.name);
    const how = m.score > 0 ? " \\u2665" : m.score < 0 ? " \\u2717" : "";
    return '<div class="g"><button data-n="' + n + '" ' +
      'onclick="playMove(this.dataset.n)">' + n + how + '</button>' +
      '<button data-n="' + n + '" title="forget it" ' +
      'onclick="forgetMove(this.dataset.n)">\\u00d7</button></div>';
  }).join("");
}
// Shortcuts (words it answers without the model), the "people" it learned
// are not him, and today's self-check: V's learning, made visible.
function learnedHtml(r){
  const out = [];
  for (const k of (r.shortcuts || [])) {
    let did = "";
    try { did = JSON.parse(k.calls).map(c => c[0].replace(/_/g, " ") +
      (c[1].name ? " " + c[1].name : "")).join(", "); } catch (e) {}
    const n = esc(k.key);
    out.push('<div class="g"><span>\\u201c' + n + '\\u201d \\u2192 ' +
      esc(did) + (k.proven || k.seen >= 2 ? " \\u2713" : " (seen once)") +
      (k.uses ? ", used " + k.uses + "\\u00d7" : "") + '</span>' +
      '<button data-k="' + n + '" title="forget it" ' +
      'onclick="forgetShortcut(this.dataset.k)">\\u00d7</button></div>');
  }
  for (const d of (r.decoys || []))
    out.push("<div>ignores a still \\u2018person\\u2019 in the seat view " +
      "(a poster), seen " + d.hits + "\\u00d7</div>");
  const sc = r.selfcheck;
  if (sc && sc.joints) {
    const bad = Object.entries(sc.joints).filter(e => e[1].ok === false)
      .map(e => e[0]);
    out.push("<div>self-check " + esc(sc.day) + ": " + (bad.length ?
      "not moving: " + esc(bad.join(", ")) : "every joint moved") + "</div>");
  }
  return out.join("") || "nothing yet";
}
async function loadMoves(){
  try {
    const r = await api("/learned", {});
    document.getElementById("moves").innerHTML = movesHtml(r.moves);
    document.getElementById("learned").innerHTML = learnedHtml(r);
  } catch (e) {}
}
async function forgetShortcut(k){
  await api("/forget_shortcut", {key: k});
  loadMoves();
}
async function playMove(name){
  const r = await api("/perform", {name: name});
  msg(r.ok ? "dancing: " + name + " (" + ((r.data || {}).seconds || "?") +
      " s)" : "could not: " + (r.error || "?"));
  setTimeout(loadMoves, 2000);
}
async function forgetMove(name){
  await api("/forget_move", {name: name});
  loadMoves();
}
// V's body (motion/body.py) drawn from where the joints are now: the desk,
// the arm, and the way the camera looks. Seen from front-left and above.
function bodySvg(b){
  if (!b || !b.points) return "";
  const W = 300, H = 210, K = 330, ca = Math.cos(0.7), sa = Math.sin(0.7),
        ce = Math.cos(0.42), se = Math.sin(0.42);
  const P = p => {
    const xr = p[0] * ca + p[1] * sa, yr = -p[0] * sa + p[1] * ca;
    return [(W * 0.42 - yr * K).toFixed(1),
            (H * 0.86 - (p[2] * ce - xr * se) * K).toFixed(1)];
  };
  const desk = [[-0.15, -0.35, 0], [0.55, -0.35, 0], [0.55, 0.35, 0],
                [-0.15, 0.35, 0]].map(P).map(q => q.join(",")).join(" ");
  const names = ["base", "shoulder", "elbow", "wrist", "lens"];
  const pts = names.map(n => P(b.points[n]));
  const lens = b.points.lens, lk = b.look || [1, 0, 0];
  const tip = P([lens[0] + 0.14 * lk[0], lens[1] + 0.14 * lk[1],
                 lens[2] + 0.14 * lk[2]]);
  let svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" width="100%" ' +
    'role="img" aria-label="3D model of the arm">' +
    '<polygon points="' + desk + '" fill="rgba(127,127,127,.12)" ' +
    'stroke="rgba(127,127,127,.4)"/>' +
    '<polyline points="' + pts.map(q => q.join(",")).join(" ") +
    '" fill="none" stroke="currentColor" stroke-width="5" ' +
    'stroke-linecap="round" stroke-linejoin="round"/>' +
    '<line x1="' + pts[4][0] + '" y1="' + pts[4][1] + '" x2="' + tip[0] +
    '" y2="' + tip[1] + '" stroke="#e8a33d" stroke-width="2" ' +
    'stroke-dasharray="4 3"/>';
  for (const q of pts.slice(1))
    svg += '<circle cx="' + q[0] + '" cy="' + q[1] + '" r="4" ' +
      'fill="#e8a33d"/>';
  return svg + "</svg>" + '<div class="dim" style="font-size:12px">' +
    "camera " + (b.elevation >= 0 ? "up " : "down ") +
    Math.abs(b.elevation).toFixed(0) + "\\u00b0, lens " +
    (100 * lens[2]).toFixed(0) + " cm above the desk" +
    (b.measured ? "" : " (link lengths estimated)") + "</div>";
}
// Announcements join the conversation once each, keyed by when they were
// made; the ones already there when the page opened are not replayed.
const HEARD = new Set();
let HEARD_INIT = false;
function heardFrom(list){
  let added = false;
  for (const a of list) {
    const key = a.at + "|" + a.text;
    if (HEARD.has(key)) continue;
    HEARD.add(key);
    if (!HEARD_INIT) continue;
    CHAT.push({you: "", avi: a.text, did: [], err: "",
               note: (a.kind || "").replace(/_/g, " ")});
    added = true;
  }
  HEARD_INIT = true;
  if (added) paintChat();
}
function paintChat(){
  const out = document.getElementById("said");
  out.innerHTML = CHAT.slice(-8).map(e =>
    (e.you ? `<div class="you">you: ${esc(e.you)}</div>` : "") +
    (e.avi ? `<div class="avi">avi: ${esc(e.avi)}</div>` : "") +
    e.did.map(d => `<div class="did${d.bad ? " bad" : ""}">\\u2192 ` +
                   `${esc(d.text)}</div>`).join("") +
    (e.err ? `<div class="did bad">(${esc(e.err)})</div>` : "") +
    (e.note ? `<div class="did">(${esc(e.note)})</div>` : "")
  ).join("");
  out.scrollTop = out.scrollHeight;
}
// Saying it instead of typing: the browser's own speech recognition
// (Chrome, Edge, Safari). Nothing to install on the MSI, and the MSI never
// hears anything -- the words arrive as text, like typing. The audio goes
// to the browser maker's speech service. Browsers only give a page the mic
// over https, so on the plain http address the button explains that.
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
function micSetup(){
  const b = document.getElementById("mic");
  if (!SR) { b.style.display = "none"; return; }
  if (!window.isSecureContext) {
    b.title = "voice needs the https address of this page";
    b.style.opacity = 0.45;
  }
}
function listen(){
  if (!SR) return;
  if (!window.isSecureContext) {
    msg("voice needs the https address of this page");
    return;
  }
  const r = new SR();
  r.lang = "en-US";
  r.interimResults = false;
  r.maxAlternatives = 1;
  const b = document.getElementById("mic");
  b.classList.add("on");
  r.onresult = e => {
    document.getElementById("askin").value = e.results[0][0].transcript;
    ask();
  };
  r.onerror = e => msg("didn't catch that (" + e.error + ")");
  r.onend = () => b.classList.remove("on");
  r.start();
}

async function ask(){
  const box = document.getElementById("askin");
  const text = box.value.trim();
  if (!text) return;
  box.value = "";
  const entry = {you: text, avi: "\\u2026", did: [], err: "", note: ""};
  CHAT.push(entry);
  paintChat();
  try {
    const r = await api("/talk", {text: text});
    entry.avi = r.say || "";
    entry.did = r.to_mind ? r.did : (r.did || []).map(didLine);
    if (r.to_mind && !r.say && !r.did.length) entry.avi = "(its mind heard you, and hasn't answered yet)";
    if (r.error && !r.say) entry.err = r.error;
    if (r.fallback) entry.note = "answered by the quick rules: the AI " +
      "model was unavailable, out of free requests, or did nothing";
    if (r.route === "learned") entry.note = "instant: V learned what " +
      "these words mean from earlier turns";
    if (!entry.avi && !entry.did.length && !entry.err)
      entry.avi = r.gesture ? "(" + r.gesture + ")" : "(nothing to do)";
    if ((r.tools || []).includes("perform")) setTimeout(loadMoves, 1500);
  } catch (e) {
    entry.avi = "";
    entry.err = "no answer from the robot";
  }
  paintChat();
  box.focus();
}

function row(j){
  return `<div class="j" id="j-${j.name}">
    <div class="top"><span class="nm">${j.name}</span>
      <span class="val" id="v-${j.name}">${j.deg.toFixed(1)}&deg; &middot; ${j.count}</span></div>
    <input type="range" id="s-${j.name}" min="${j.lo}" max="${j.hi}" step="0.5"
           value="${j.deg}" oninput="slide('${j.name}', this.value)">
    <div class="btns">
      <button onclick="bump('${j.name}',-5)">-5</button>
      <button onclick="bump('${j.name}',-1)">-1</button>
      <button onclick="bump('${j.name}',1)">+1</button>
      <button onclick="bump('${j.name}',5)">+5</button>
      <button onclick="setJ('${j.name}',90)">90</button>
    </div></div>`;
}

let pending = {};
let flushing = false;
function slide(name, v){
  // Coalesce: a dragged slider fires far faster than the arm can be told, and
  // every event firing its own request just queues work behind the arm.
  pending[name] = parseFloat(v);
  document.getElementById("v-" + name).textContent = parseFloat(v).toFixed(1) + "\\u00b0";
  if (flushing) return;
  flushing = true;
  setTimeout(async () => {
    const batch = pending; pending = {}; flushing = false;
    for (const k in batch) await api("/set", {joint: k, deg: batch[k]});
  }, 60);
}
async function setJ(name, deg){
  document.getElementById("s-" + name).value = deg;
  await api("/set", {joint: name, deg: deg});
}
async function bump(name, d){
  const el = document.getElementById("s-" + name);
  await setJ(name, Math.max(+el.min, Math.min(+el.max, (+el.value) + d)));
}
async function allCentre(){
  for (const j of J) await setJ(j.name, 90);
  msg("everything centred");
}

function poseRow(p, taught){
  const t = taught[p.name];
  const saved = t ? ["base_yaw","shoulder","elbow","wrist"]
      .map(k => k[0] + ":" + t[k]).join("  ") : "";
  return `<div class="pose">
    <div class="meta"><div class="nm">${p.name}</div>
      <div class="why">${p.why}</div>
      ${t ? `<div class="saved">${saved}</div>` : ""}</div>
    ${t ? `<button onclick="recall('${p.name}')">go to</button>` : ""}
    <button class="pri ${t ? "ok" : ""}" onclick="save('${p.name}')">
      ${t ? "re-save" : "save"}</button></div>`;
}
async function save(name){
  const r = await api("/save", {name: name});
  msg("saved " + name + ": " + ["base_yaw","shoulder","elbow","wrist"]
      .map(k => k[0] + ":" + r.pose[k]).join("  "));
  await refresh();
}
async function recall(name){
  await api("/recall", {name: name});
  msg("moving to " + name);
}
async function selftest(){
  if (busy) return;
  busy = true;
  msg("checking each servo in turn, watch the picture ...");
  const r = await api("/selftest", {});
  busy = false;
  msg(r.lines.join("   |   "));
  await refresh();
}

async function playGesture(n){
  await api("/gesture", {name: n});
  msg("playing " + n);
}
async function togglePause(){
  const r = await api("/pause", {});
  msg(r.paused ? "paused: the arm is holding position"
               : "resumed");
}
function paintMood(s){
  const m = s.mood;
  document.getElementById("emo").textContent =
    "- " + m.emotion +
    (m.focus ? " / focus" : "") + (m.present ? "" : " / away");
  document.getElementById("idle").textContent =
    s.idle ? "stop idling" : "idle behaviour";
  document.getElementById("idle").className = s.idle ? "pri" : "";
  const tb = document.getElementById("trk");
  tb.textContent = s.tracking ? "stop looking" : "look at me";
  tb.className = s.tracking ? "pri" : "";
  document.getElementById("trkinfo").textContent = !s.tracking ? "" :
    (s.person
      ? "person at x=" + s.person.cx + "/" + s.person.w +
        " conf " + s.person.conf +
        (s.track_error ? "   error " + s.track_error[0] + "\\u00b0, "
                       + s.track_error[1] + "\\u00b0" : "")
      : "looking for you ...");
}
async function moodEvent(n){
  const body = {name: n};
  if (n === "new_object") body.target = "something new";
  await api("/mood_event", body);
  msg("event: " + n);
}
async function toggleTracking(){
  const r = await api("/tracking", {});
  msg(r.tracking ? "tracking on - loading the detector the first time, "
                 + "which takes a few seconds"
                 : "tracking off");
}
async function toggleIdle(){
  const r = await api("/idle", {});
  msg(r.idle ? "idling: it will pick its own behaviours"
             : "idle behaviour off");
}
function paintCommon(s){
  document.getElementById("gbusy").textContent =
    s.busy ? "- playing" : "";
  document.getElementById("pz").textContent = s.paused ? "resume" : "pause";
  document.body.classList.toggle("paused", s.paused);
  paintMood(s);
  document.getElementById("events").textContent =
    (s.events || []).join("\\n") || "nothing yet";
}
async function refresh(){
  loadMoves();
  const s = await api("/state");
  J = s.joints;
  const taught = s.taught;
  document.getElementById("joints").innerHTML = J.map(row).join("");
  document.getElementById("poses").innerHTML =
    s.wanted.map(p => poseRow(p, taught)).join("");
  document.getElementById("gestures").innerHTML = s.gestures.map(g =>
    `<button onclick="playGesture('${g}')">${g}</button>`).join("");
  document.getElementById("moodbtns").innerHTML = s.mood_events.map(e =>
    `<button onclick="moodEvent('${e}')">${e}</button>`).join("");
  document.getElementById("sub").textContent =
    (s.backend === "serial" ? "- live, moving the real arm"
                            : "- simulator, the arm is not moving") +
    "  \\u00b7 " + s.achievable.toFixed(0) + " deg/s measured";
  document.getElementById("build").textContent =
    "build " + s.build + (s.reopens ? "  reconnects: " + s.reopens : "");
  showLink(s);
  showSight(s);
  showSound(s);
  tick(s.ends_in);
}
function showLink(s){
  // A dead serial link looks exactly like working software from here: the page
  // responds, the sliders move, and the arm does not. Say so plainly.
  const el = document.getElementById("link");
  const bad = s.link !== "ok";
  el.classList.toggle("show", bad);
  if (bad) el.textContent = "ARM NOT RESPONDING - " + s.link +
    " (reconnecting automatically; the sliders are not reaching the servos)";
}
function showSight(s){
  // The last frame stays on screen after the camera stops, and looks live.
  const el = document.getElementById("sight");
  const g = s.sight || {ok: true};
  const bad = !g.ok && g.state !== "starting";
  el.classList.toggle("show", bad);
  if (bad) el.textContent = "CAMERA NOT GIVING NEW PICTURES - " + g.state +
    (g.for_s ? " for " + Math.round(g.for_s) + " s" : "") +
    (g.error ? " (" + g.error + ")" : "") +
    "; the picture shown is old, and it is reopened automatically";
}
function showSound(s){
  // Only the ReSpeaker Lite is used: without it V can't speak or hear, and says so.
  const el = document.getElementById("sound");
  const g = s.sound || {};
  const parts = [];
  if (g.speaker) parts.push("NO SPEAKER - " + g.speaker + ": nothing V says can be heard");
  if (g.microphone) parts.push("NO MICROPHONE - " + g.microphone + ": V can't hear you");
  el.classList.toggle("show", parts.length > 0);
  if (parts.length) el.textContent = parts.join(". ");
}
function tick(left){
  document.getElementById("dl").textContent =
    "auto-stops in " + Math.floor(left/60) + "m " +
    String(Math.floor(left%60)).padStart(2,"0") + "s";
}
// One tab, opened once. When the dashboard restarts -- new code, or the next
// run after it timed out -- the page reloads itself instead of sitting dead
// until someone clicks the link again.
let STARTED_AT = null, DOWN = false;
function seenServer(s){
  if (STARTED_AT === null) STARTED_AT = s.started;
  else if (s.started !== STARTED_AT) location.reload();
  if (DOWN) { DOWN = false; showLink(s); }
}
// Only the numbers refresh on a timer. Re-rendering the sliders underneath a
// finger being dragged is exactly how the old page felt unusable.
setInterval(async () => {
  let s;
  try { s = await api("/state"); }
  catch (e) {
    DOWN = true;
    const el = document.getElementById("link");
    el.classList.add("show");
    el.textContent = "dashboard restarting or stopped -- this tab reconnects " +
                     "and reloads by itself";
    return;
  }
  seenServer(s);
  for (const j of s.joints){
    const v = document.getElementById("v-" + j.name);
    if (v && !(j.name in pending))
      v.textContent = j.deg.toFixed(1) + "\\u00b0 \\u00b7 " + j.count;
  }
  showLink(s);
  showSight(s);
  showSound(s);
  paintCommon(s);
  tick(s.ends_in);
  heardFrom(s.announced || []);
  if (s.body) document.getElementById("body3d").innerHTML = bodySvg(s.body);
}, 700);
let SET = {};
function paintSettings(){
  document.getElementById("spk").textContent =
    "speak: " + (SET.speak ? "on" : "off");
  document.getElementById("lsn").textContent =
    "listen: " + (SET.listen === false ? "off" : "on");
}
async function loadSettings(){
  SET = await api("/settings", {});
  paintSettings();
}
async function toggleSpeak(){
  SET = await api("/settings", {speak: !SET.speak});
  paintSettings();
}
async function toggleListen(){
  SET = await api("/settings", {listen: SET.listen === false});
  paintSettings();
}
async function paintHealth(){
  try {
    const h = await api("/health", {});
    document.getElementById("health").textContent = h.summary;
  } catch (e) {
    document.getElementById("health").textContent = "no answer";
  }
}
setInterval(paintHealth, 15000);
refresh();
loadSettings();
paintHealth();
micSetup();
</script>
<script>
(function () {
  const el = id => document.getElementById(id);
  const ago = (now, ts) => { const s = Math.max(0, now - ts);
    return s < 90 ? Math.round(s) + " s ago" : s < 5400 ? Math.round(s / 60) + " min ago"
                  : (s / 3600).toFixed(1) + " h ago"; };
  let on = true;
  async function line() {
    let a;
    try { a = await (await fetch("/avi")).json(); }
    catch (e) { el("avi-line").textContent = "Can't reach V's body."; return; }
    on = a.enabled;
    const bits = [];
    if (!a.enabled) bits.push("V's mind is off.");
    else if (!a.mind.alive) bits.push("V's mind isn't running. The watchdog should restart it soon.");
    else bits.push("V's mind is running, last checked in " + a.mind.beat_s + " s ago.");
    if (a.thoughts_left !== null) {
      bits.push(a.thoughts_left <= a.reserved
        ? "Out of thoughts for today, so only simple commands work."
        : a.thoughts_left + " thoughts left today, " + a.used_today + " used.");
    }
    if (a.last) bits.push("Last: " + a.last.kind + " " + ago(a.now, a.last.ts) + ".");
    bits.push("Hearing " + (a.hearing || "off") + ", senses " + (a.senses ? "ok" : "off") + ", arm " + a.arm + ".");
    const f = a.feel;
    if (f && f.judged) bits.push("Move check: " + f.agreed + " of " + f.judged + " agree.");
    else if (f && f.cant_tell) bits.push("Move check: can't tell yet (dark, or nothing to see).");
    if (f && f.not_moving) bits.unshift("Warning: V's arm doesn't seem to be moving. The last " + f.dead_run + " moves didn't change the camera picture.");
    if (a.held_s > 0) bits.unshift("Stopped: V stays still and quiet for " + Math.ceil(a.held_s / 60) + " more min, or until you talk to it.");
    el("avi-line").textContent = bits.join(" ");
    el("avi-resume").hidden = !(a.held_s > 0);
    el("avi-mind").textContent = a.enabled ? "Turn V's mind off" : "Turn V's mind on";
  }
  async function did() {
    const r = await (await fetch("/did")).json();
    const box = el("avi-did"); box.textContent = "";
    if (!r.items.length) { box.textContent = "Nothing yet today."; return; }
    for (const i of r.items.slice().reverse()) {
      const d = document.createElement("div");
      d.textContent = new Date(i.ts * 1000).toLocaleTimeString() + "  " + i.kind + ": " + i.text;
      box.append(d);
    }
  }
  async function curves() {
    const r = await (await fetch("/curves")).json();
    const box = el("avi-curves"); box.textContent = "";
    if (!r.rows.length) { box.textContent = "Nothing measured yet. It reports after its first nightly reflection."; return; }
    const last = {}; for (const c of r.rows) (last[c.name] = last[c.name] || []).push(c);
    for (const name of Object.keys(last)) {
      const rows = last[name], c = rows[rows.length - 1], d = document.createElement("div");
      d.textContent = name + ": " + c.value + (c.baseline !== null ? " (baseline " + c.baseline + ")" : "")
        + ", " + rows.length + " measurements";
      box.append(d);
    }
  }
  el("avi-stop").onclick = async () => {
    const r = await (await fetch("/halt", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"})).json();
    el("avi-line").textContent = "Stopped in " + r.ms + " ms."; };
  el("avi-resume").onclick = async () => {
    await fetch("/resume", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    line(); };
  el("avi-mind").onclick = async () => {
    await fetch("/mind", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({on: !on})});
    line(); };
  document.querySelector("#avi details").addEventListener("toggle", did);
  document.querySelectorAll("#avi details")[1].addEventListener("toggle", curves);
  line(); setInterval(line, 5000);
})();
</script>
</body></html>
"""

BUILD = hashlib.md5(PAGE).hexdigest()[:7]
# Lets an open page notice that the dashboard restarted (new code, or a new
# run) and reload itself, instead of him re-opening the link every time.
STARTED = time.time()
PAGE_OUT = PAGE.replace(b"__BUILD__", BUILD.encode())
POV_OUT = POV.replace(b"__BUILD__", BUILD.encode())
# A socket that is silent this long is dropped. The pages poll every 2 s, so a
# live viewer never gets near it; a viewer that vanished stops holding a thread.
HANDLER_TIMEOUT_S = 120.0


def make_handler(st):
    arm, latest, deadline, fps = st["arm"], st["latest"], st["deadline"], st["fps"]
    stop_event = st["stop"]
    brain = st.get("brain")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        # A phone that left the network never closes its keep-alive
        # connection, and a handler waiting for its next request had no end.
        timeout = HANDLER_TIMEOUT_S

        def log_message(self, fmt, *a):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}

        def _state(self):
            cfg = arm.config
            sent = arm.sent
            return {
                "backend": arm.backend.name,
                "link": arm.link_status(),
                "sight": arm.sight(),
                "sound": arm.sound_devices(),
                "reopens": getattr(arm.backend, "reopens", 0),
                "build": BUILD, "started": STARTED,
                "ends_in": max(0.0, deadline - time.time()),
                "body": body_mod.state(sent),
                "last_performance": arm.last_performance,
                "joints": [{"name": j, "deg": sent[j],
                            "count": round(cfg.deg_to_count(j, sent[j])),
                            "lo": cfg.soft_limits(j)[0],
                            "hi": cfg.soft_limits(j)[1],
                            "driven": cfg.is_driven(j)}
                           for j in poses.JOINTS],
                "wanted": [{"name": n, "why": w} for n, w in WANTED],
                "taught": load_taught(),
                "gestures": sorted(gestures.GESTURES),
                "busy": arm.busy(),
                "paused": arm.paused.is_set(),
                "achievable": cfg.achievable,
                "events": list(reversed(arm.events[-14:])),
                "mood": arm.mood.snapshot(),
                "idle": arm.idle_mode.is_set(),
                "tracking": arm.tracking.is_set(),
                "person": arm.last_person,
                "track_error": arm.track_error,
                "track_hits": arm.track_hits,
                "track_misses": arm.track_misses,
                "tune": arm.tune,
                "attached": [round(k.cx)
                             for k in arm.rejector.attached_tracks()],
                "parallax_why": arm.rejector.describe(),
                "parallax_rejected": arm.rejector.rejected,
                "parallax_accepted": arm.rejector.accepted,
                "trust": arm.last_trust,
                "light": arm.last_light,
                "latents": arm.latents.is_set(),
                "latent_count": arm.latent_count,
                "latent_ms": arm.latent_ms,
                "latent_error": arm.latent_error,
                "map_places": len(arm.roommap.known()),
                "presence": arm.presence.summary(),
                "map_known": [
                    {"label": p.label, "yaw": round(p.yaw, 1),
                     "wrist": round(p.wrist, 1), "seen": p.count,
                     "conf": round(p.best_conf, 2),
                     "near": arm.roommap.nearest_anchor(p.yaw, p.wrist)[0]}
                    for p, w in arm.roommap.known()[:12]],
                "track_label": arm.track_label,
                # What V said on its own (timers, reminders, the
                # rundown): spoken only, it never reached the page, so a
                # timer going off with the speaker off was invisible.
                "announced": list(getattr(getattr(arm, "brain_host", None),
                                          "said", [])[-5:]),
                "mood_events": ["praise", "scold", "arrived", "left",
                                "task_ok", "task_failed", "new_object",
                                "focus_start", "focus_end"],
            }

        def _refused(self):
            """The mind's account gets no door here: this page has the camera."""
            try:
                blocked = arm.from_mind(self.client_address)
            except Exception as exc:
                arm.note(f"could not check a local caller: {exc!r}")
                blocked = False
            if blocked:
                arm.note("refused the mind's account at the dashboard")
                self.send_error(403)
            return blocked

        def do_GET(self):
            if self._refused():
                return
            if self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(PAGE_OUT)))
                self.send_header("Cache-Control", "no-store, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.end_headers()
                self.wfile.write(PAGE_OUT)
            elif self.path == "/avi":
                self._json(arm.avi_status())
            elif self.path == "/did":
                self._json({"items": arm.did_today()})
            elif self.path == "/curves":
                self._json({"rows": arm.load_curves()})
            elif self.path.startswith("/debug_mem"):
                self._json(debug_mem("start" in self.path, "reset" in self.path))
            elif self.path == "/room3d.bin":
                data = room_bin()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/room":
                page = ROOM_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
            elif self.path == "/room_model":
                self._json(arm.room_report())
            elif self.path == "/state":
                self._json(self._state())
            elif self.path == "/threads":
                self._json(threads_mod.counts())
            elif self.path == "/stream.mjpg":
                self.stream()
            elif self.path in ("/pov", "/pov.html"):
                # A deliberately tiny page: the camera's view plus the few
                # numbers that say whether the robot is alive. Exists because
                # the full dashboard is a control surface -- forty controls
                # and a mood panel -- and checking on the robot from a phone
                # at school is a different job from driving it.
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(POV_OUT)))
                self.send_header("Cache-Control", "no-store, must-revalidate")
                self.end_headers()
                self.wfile.write(POV_OUT)
            else:
                self.send_error(404)

        def do_POST(self):
            if self._refused():
                return
            body = self._body()
            if self.path == "/state":
                self._json(self._state())
            elif self.path == "/set":
                joint = (body.get("joint") or "").strip()
                if joint not in poses.JOINTS:
                    return self._json({"error": "unknown joint"}, 400)
                try:
                    deg = float(body.get("deg"))
                except (TypeError, ValueError):
                    return self._json({"error": "deg must be a number"}, 400)
                arm.hold(arm.SEAT_RETURN_AFTER_S)
                self._json({"ok": True, "joint": joint,
                            "deg": arm.set(joint, deg)})
            elif self.path == "/save":
                name = (body.get("name") or "").strip()
                if not name:
                    return self._json({"error": "need a name"}, 400)
                sent = arm.sent
                entry = {j: round(sent[j], 1) for j in poses.JOINTS}
                entry["counts"] = {j: round(arm.config.deg_to_count(j, sent[j]))
                                   for j in poses.JOINTS}
                entry["saved_at"] = datetime.now().isoformat(timespec="seconds")
                data = load_taught()
                data[name] = entry
                save_taught(data)
                log(f"saved {name}: " +
                    " ".join(f"{j}={entry[j]}" for j in poses.JOINTS))
                self._json({"ok": True, "name": name, "pose": entry})
            elif self.path == "/recall":
                name = (body.get("name") or "").strip()
                data = load_taught()
                if name not in data:
                    return self._json({"error": "not taught"}, 404)
                arm.hold(arm.SEAT_RETURN_AFTER_S)
                arm.set_pose({j: data[name][j] for j in poses.JOINTS})
                log(f"recalled {name}")
                self._json({"ok": True})
            elif self.path == "/gesture":
                name = (body.get("name") or "").strip()
                if name not in gestures.GESTURES:
                    return self._json({"error": "unknown gesture"}, 400)
                move = arm.play(name)
                self._json({"ok": True, "name": name,
                            "duration": round(move.duration, 2)})
            elif self.path == "/mood_event":
                name = (body.get("name") or "").strip()
                try:
                    arm.mood_event(name, target=body.get("target"))
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                self._json({"ok": True, "mood": arm.mood.snapshot()})
            elif self.path == "/idle":
                want = bool(body.get("on", not arm.idle_mode.is_set()))
                arm.idle_mode.set() if want else arm.idle_mode.clear()
                arm.set_alive(want)
                arm.note("idle behaviour on, breathing" if want
                         else "idle behaviour off, holding still")
                self._json({"ok": True, "idle": want})
            elif self.path == "/tune":
                for k, v in (body or {}).items():
                    if k not in arm.tune:
                        return self._json({"error": f"unknown knob {k}; "
                                           f"have {sorted(arm.tune)}"}, 400)
                    arm.tune[k] = float(v)
                arm.attention.gain = float(arm.tune["gain"])
                att_mod.DEADBAND_FRAC = float(arm.tune["deadband"])
                arm.note("tuned " + " ".join(f"{k}={arm.tune[k]}"
                                             for k in sorted(body or {})))
                self._json({"ok": True, "tune": arm.tune})
            elif self.path == "/train_room":
                threading.Thread(target=arm.train_room, name="train-room",
                                 daemon=True).start()
                self._json({"started": True})
            elif self.path == "/halt":
                self._json(arm.halt("the dashboard"))
            elif self.path == "/mind":
                arm.set_mind_enabled(bool(body.get("on")))
                self._json({"on": arm.mind_enabled()})
            elif self.path == "/reset_counts":
                arm.track_hits = arm.track_misses = 0
                arm.rejector.rejected = arm.rejector.accepted = 0
                arm.rejector.tracks = []
                self._json({"ok": True})
            elif self.path == "/detect_debug":
                floor = float(body.get("min_conf", 0.05))
                self._json(detect_debug(arm, latest, floor))
            elif self.path == "/presence":
                pr = arm.presence
                self._json({"summary": pr.summary(),
                            "recent": pr.recent(int(body.get("recent", 15))),
                            "routine": pr.routine(),
                            "sessions": [[round(a), None if b is None
                                          else round(b)]
                                         for a, b in pr.sessions()[-20:]],
                            "seat_view": arm.SEAT_VIEW,
                            "looking_at_seat": arm.view_ok_for_presence()})
            elif self.path == "/desk_scan":
                self._json(desk_scan(arm, latest,
                                     min_conf=float(body.get("min_conf", 0.30))))
            elif self.path == "/health":
                recent = arm.presence.recent(1)
                host = getattr(arm, "brain_host", None)
                self._json(health_mod.check(
                    time.time(),
                    presence_last_ts=recent[0]["ts"] if recent else None,
                    latents_on=arm.latents.is_set(),
                    latent_last_ts=arm.latent_last_ts,
                    latent_error=arm.latent_error,
                    brain_error=host.error if host else None,
                    brain_started=bool(host and host._brain is not None),
                    ends_in_s=max(0.0, deadline - time.time()),
                    selfcheck=arm.last_selfcheck(),
                    voice=(host.speaker.status()
                           if host is not None and host.speaker is not None
                           else None),
                    hearing=arm.hearing,
                    arm_link=arm.link_status(),
                    extra=_resources()))
            elif self.path == "/settings":
                path = settings_mod.path()
                for key, name in (("voice_speed", "speed"),
                                  ("voice_pitch", "pitch")):
                    if key in body:
                        speed, pitch = tts_mod.voice_tuning(
                            {name: body[key]})
                        val = speed if name == "speed" else pitch
                        settings_mod.save(path, key, val)
                        arm.note(f"voice {name}: {val}")
                if "voice" in body:
                    chosen = voice_path(body["voice"])
                    settings_mod.save(path, "voice",
                                      os.path.basename(chosen))
                    arm.note(f"voice: {os.path.basename(chosen)}")
                if "speak" in body:
                    settings_mod.save(path, "speak", bool(body["speak"]))
                    arm.note("speaking: " + ("on" if body["speak"] else "off"))
                if "check_moves" in body:
                    settings_mod.save(path, "check_moves",
                                      bool(body["check_moves"]))
                    arm.note("checking moves: "
                             + ("on" if body["check_moves"] else "off"))
                if "listen" in body:
                    settings_mod.save(path, "listen", bool(body["listen"]))
                    arm.note("listening: "
                             + ("on" if body["listen"] else "off"))
                if "hearing_debug" in body:
                    settings_mod.set_hearing_debug(
                        path, bool(body["hearing_debug"]))
                    arm.note("hearing test log: " + (
                        "on for 15 min" if body["hearing_debug"] else "off"))
                self._json(settings_mod.load(path))
            elif self.path == "/room_scan":
                self._json(arm.start_room_scan("asked from the page"))
            elif self.path == "/room_rebuild":
                threading.Thread(target=lambda: arm.note(str(build_room(
                    arm, load_views(), "rebuilt from the last scan's views"))[:200]),
                    name="room-rebuild", daemon=True).start()
                self._json({"rebuilding": True})
            elif self.path == "/resume":
                arm.engine.release()
                self._json({"held_s": 0})
            elif self.path == "/talk":
                # The page's chat box, routed like his voice.
                arm.engine.release()
                text = str(body.get("text") or "").strip()
                if (text and arm.mind_can_think()
                        and not (brain is not None and brain.reads_as_command(text))):
                    arm.typed_at = time.time()
                    self._json(body_api_mod.talk(arm.bus, arm.feed, text))
                elif brain is None:
                    self._json({"error": "no brain in this process"}, 503)
                else:
                    self._json(brain.ask(text))
            elif self.path == "/ask":
                arm.engine.release()
                if brain is None:
                    self._json({"error": "no brain in this process"}, 503)
                else:
                    self._json(brain.ask(body.get("text", "")))
            elif self.path in ("/learned", "/forget_shortcut"):
                # What V learned by itself, for the page: shortcuts, the
                # decoys presence ignores, today's self-check.
                if self.path == "/forget_shortcut":
                    return self._json({"forgot": brain.forget_shortcut(
                        str(body.get("key") or "")[:120])
                        if brain is not None else 0})
                self._json({
                    "shortcuts": brain.shortcuts() if brain else [],
                    "moves": brain.moves() if brain else [],
                    "decoys": arm.presence.decoys(),
                    "selfcheck": arm.last_selfcheck()})
            elif self.path in ("/perform", "/moves", "/forget_move"):
                # The dances V made up (motion/choreo.py): list, play one
                # by name with no model in the loop, or forget one.
                if brain is None:
                    return self._json({"error": "no brain in this process"},
                                      503)
                name = str(body.get("name") or "")[:60]
                if self.path == "/moves":
                    return self._json({"moves": brain.moves()})
                if not name:
                    return self._json({"error": "name a dance"}, 400)
                if self.path == "/forget_move":
                    return self._json({"forgot": brain.forget_move(name)})
                args = {"name": name}
                if isinstance(body.get("moves"), list):
                    args["moves"] = body["moves"][:12]
                self._json(brain.run_tool("perform", args))
            elif self.path == "/desk_layout":
                ts, objects = arm.desk.last()
                placed = [o for o in (objects or []) if "x" in o]
                lens_m = arm.lens_height_m()
                self._json({"scanned_at": ts,
                            "units": ("lens heights above the desk, and "
                                      f"metres (lens at {lens_m} m)"
                                      if lens_m else
                                      "lens heights above the desk "
                                      "(unmeasured: relative only)"),
                            "viewpoint": "V's, from its base",
                            "objects": spatial_mod.layout(placed, lens_m),
                            "unplaced": [o["label"] for o in (objects or [])
                                         if "x" not in o]})
            elif self.path == "/desk_history":
                self._json({"changes": arm.desk.history(
                    label=body.get("label"), limit=int(body.get("limit", 50)))})
            elif self.path == "/find":
                self._json(find_object(arm, (body.get("name") or "").strip(),
                                       look=bool(body.get("look", True)),
                                       latest=latest))
            elif self.path == "/sweep_report":
                self._json(sweep_report(name=body.get("name", "sweep"),
                                        draws=int(body.get("draws", 999))))
            elif self.path == "/sweep_dome":
                self._json(exclusive(
                    arm, sweep_dome, latest,
                    el_step=float(body.get("el_step", 4.0)),
                    el_start=float(body.get("el_start", 0.0)),
                    el_limit=(None if body.get("el_limit") is None
                              else float(body["el_limit"])),
                    azimuths=body.get("azimuths") or (0.0,),
                    dwell=float(body.get("dwell", 1.6)),
                    creep=float(body.get("creep", 2.5)),
                    settle_frames=int(body.get("settle_frames", 6)),
                    clip_frames=(None if body.get("clip_frames") is None
                                 else int(body["clip_frames"])),
                    out=body.get("out", "sweep"),
                    order=body.get("order", "down"),
                    seed=int(body.get("seed", 0))))
            elif self.path == "/build_dome":
                # magnitudes, frames and settle were accepted in the body and
                # then dropped on the floor, so several runs that looked like
                # they swept 2/4/6/8 actually swept step x 1,2,3. A parameter
                # that is read and ignored is worse than one that is absent.
                self._json(exclusive(
                    arm, build_dome, latest,
                    step=float(body.get("step", 5.0)),
                    min_conf=float(body.get("min_conf", 0.40)),
                    prefer=body.get("prefer", poses.OBSERVE_POSE),
                    frames=int(body.get("frames", 5)),
                    settle=float(body.get("settle", 0.8)),
                    approach=float(body.get("approach", 12.0)),
                    yaw_scale=float(body.get("yaw_scale", 4.0)),
                    magnitudes=body.get("magnitudes"),
                    start_el=(None if body.get("start_el") is None
                              else float(body["start_el"]))))
            elif self.path == "/speed_probe":
                self._json(exclusive(arm, speed_probe, latest))
            elif self.path == "/probe_pitch":
                self._json(exclusive(arm, probe_pitch, latest, names=body.get("poses"),
                                     delta=float(body.get("delta", 8.0))))
            elif self.path == "/probe_horizon":
                self._json(exclusive(
                    arm, probe_horizon, latest, delta=float(body.get("delta", 8.0)),
                    wrists=body.get("wrists"),
                    approach=float(body.get("approach", 24.0))))
            elif self.path == "/probe_backlash":
                self._json(exclusive(
                    arm, probe_backlash, latest, yaw=float(body.get("yaw", 90.0)),
                    wrist=float(body.get("wrist", 150.0))))
            elif self.path == "/probe_depth":
                self._json(exclusive(
                    arm, probe_depth, latest,
                    swing=float(body.get("swing", 40.0)),
                    steps=int(body.get("steps", 9)),
                    min_conf=float(body.get("min_conf", 0.35)),
                    frames=int(body.get("frames", 5))))
            elif self.path in ("/probe_parallax", "/probe_static"):
                self._json(exclusive(
                    arm, probe_parallax, latest, swing=float(body.get("swing", 15.0)),
                    min_conf=float(body.get("min_conf", 0.35)),
                    frames=int(body.get("frames", 3))))
            elif self.path in ("/probe_wrist", "/probe_yaw"):
                wrist = self.path == "/probe_wrist"
                self._json(exclusive(
                    arm, probe_axis, latest,
                    joint="wrist" if wrist else "base_yaw",
                    axis="cy" if wrist else "cx",
                    step=float(body.get("step", 6.0)),
                    n=int(body.get("n", 5)),
                    min_conf=float(body.get("min_conf", 0.25))))
            elif self.path == "/track_label":
                want = body.get("label") or None
                arm.track_label = str(want) if want else None
                arm.last_person = None
                arm.attention.drop("face")
                arm.note(f"tracking target: {arm.track_label or 'person'}")
                self._json({"ok": True, "track_label": arm.track_label})
            elif self.path == "/survey":
                self._json(run_survey(
                    arm, latest,
                    levels=body.get("wrist_levels"),
                    min_conf=float(body.get("min_conf", 0.30)),
                    pose=body.get("pose", dome_mod.POLE),
                    el_step=float(body.get("el_step", 12.0)),
                    az_step=float(body.get("az_step", 16.0)),
                    el_limit=float(body.get("el_limit", 60.0)),
                    el_start=float(body.get("el_start", 12.0)),
                    settle=float(body.get("settle", 1.8)),
                    frames=int(body.get("frames", 2))))
            elif self.path == "/forget_map":
                n = len(arm.roommap.places)
                arm.roommap.places = []
                arm.save_roommap()
                self._json({"ok": True, "forgot": n})
            elif self.path == "/latents":
                want = bool(body.get("on", not arm.latents.is_set()))
                arm.latents.set() if want else arm.latents.clear()
                if want:
                    arm.latent_error = None      # let a retry be possible
                try:
                    settings_mod.save(settings_mod.path(), "latents", want)
                except OSError as exc:
                    arm.note(f"could not remember latents={want}: {exc!r}")
                arm.note("latents on" if want else "latents off")
                self._json({"ok": True, "latents": want,
                            "count": arm.latent_count})
            elif self.path == "/tracking":
                want = bool(body.get("on", not arm.tracking.is_set()))
                arm.tracking.set() if want else arm.tracking.clear()
                if not want:
                    arm.attention.drop("face")
                arm.note("tracking on" if want else "tracking off")
                self._json({"ok": True, "tracking": want})
            elif self.path == "/cancel":
                arm.engine.clear()
                arm.note("gesture cancelled")
                self._json({"ok": True})
            elif self.path == "/pause":
                want = bool(body.get("on", not arm.paused.is_set()))
                arm.paused.set() if want else arm.paused.clear()
                arm.note("paused" if want else "resumed")
                self._json({"ok": True, "paused": want})
            elif self.path == "/babble":
                # The self-model experiment (perception/selfmodel.py).
                if arm.survey_lock.locked():
                    return self._json({"error": "the arm is surveying"}, 409)
                n = max(2, min(40, int(body.get("n", 16))))
                deg = max(3.0, min(12.0, float(body.get("max_deg", 8))))
                with arm.survey_lock:
                    out = babble(arm, latest, n, deg, body.get("seed"))
                self._json(out)
            elif self.path == "/verify_move" and body.get("joint"):
                # One joint by a few degrees, judged against what the body
                # model (motion/body.py) says the camera should do. Shoulder
                # and elbow had no expected direction before it, so they
                # were never judged; this is the experiment that says
                # whether the model's prediction can be trusted.
                joint = str(body.get("joint"))
                if joint not in poses.JOINTS:
                    return self._json({"error": "joint must be one of "
                                       + ", ".join(poses.JOINTS)}, 400)
                model = body_mod.load()
                if model is None:
                    return self._json({"error": "no body model"}, 400)
                deg = max(-20.0, min(20.0, float(body.get("degrees", 6))))
                if arm.survey_lock.locked():
                    return self._json({"error": "the arm is surveying"}, 409)
                arm.hold(60.0)
                pose0 = arm.snapshot()
                lo, hi = arm.config.soft_limits(joint)
                to = dict(pose0, **{joint: max(lo, min(hi, pose0[joint]
                                                       + deg))})
                want = model.direction(pose0, to, reach=True)
                turn = model.view_change(pose0, to)
                if want is None:
                    return self._json({"error": "the model expects no "
                                       "visible turn", "turn": turn}, 400)
                v = judged_move(arm, latest, want,
                                lambda: arm.set(joint, to[joint]))
                v["predicted"] = want
                v["predicted_turn_deg"] = [round(t, 1) for t in turn]
                v["pose_before"] = {j: round(pose0[j], 1)
                                    for j in poses.JOINTS}
                v["pose_after"] = {j: round(arm.snapshot()[j], 1)
                                   for j in poses.JOINTS}
                self._json(v)
            elif self.path == "/verify_move":
                # The test he asked for: move, then let the picture say
                # which way the camera actually went.
                direction = (body.get("direction") or "").strip().lower()
                if direction not in verify_mod.DIRECTIONS:
                    return self._json({"error": "direction must be one of "
                                       + ", ".join(verify_mod.DIRECTIONS)},
                                      400)
                # 0 is the control: nothing moves, and the judge must say so.
                deg = max(0.0, min(30.0, float(body.get("degrees", 12))))
                if arm.survey_lock.locked():
                    return self._json({"error": "the arm is surveying"}, 409)
                arm.hold(60.0)
                pose0 = arm.snapshot()
                v = judged_move(arm, latest, direction,
                                (lambda: nudge_arm(arm, direction, deg))
                                if deg > 0 else (lambda: None))
                v["pose_before"] = {j: round(pose0[j], 1)
                                    for j in poses.JOINTS}
                v["pose_after"] = {j: round(arm.snapshot()[j], 1)
                                   for j in poses.JOINTS}
                self._json(v)
            elif self.path == "/selftest":
                arm.hold(60.0)            # not the seat loop's mid-test
                self._json({"ok": True, "lines": run_selftest(arm, latest)})
            elif self.path == "/stop":
                self._json({"ok": True})
                stop_event.set()
                latest.stop.set()
            else:
                self.send_error(404)

        def stream(self):
            log(f"viewer from {self.client_address[0]}")
            self.send_response(200)
            self.send_header("Content-Type",
                             f"multipart/x-mixed-replace; boundary={BOUNDARY}")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            seq = 0
            period = 1.0 / max(1.0, fps)
            try:
                while not latest.stop.is_set() and time.time() < deadline:
                    jpeg, seq = latest.get_after(seq)
                    if jpeg is None:
                        continue
                    self.wfile.write(
                        b"--" + BOUNDARY.encode() + b"\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(jpeg)).encode() +
                        b"\r\n\r\n" + jpeg + b"\r\n")
                    # `period` (1/fps), computed above for exactly this.
                    # This line read self.tune -- an attribute the Handler
                    # never had -- so every stream died after its FIRST
                    # frame: the feed looked frozen to every viewer.
                    time.sleep(period)
            except OSError:
                # The viewer went away (reset, aborted, or too slow to take a
                # frame within the timeout): its thread ends here.
                pass

    return Handler


def _frame(latest, after=-1):
    """One decoded frame, and the sequence number it came from.

    `after` is what makes repeated calls return DIFFERENT images. Passing -1
    asks for whatever is current, which returns immediately and hands back the
    same frame every time if called in a loop.

    That was not hypothetical. A survey asking for three frames per stop
    logged `laptop:0.89, laptop:0.89, laptop:0.89` -- identical to two
    decimals, because it was one frame decoded three times. Worse, the
    median-of-nine added to build_dome to beat 12-21 px of box jitter was
    taking the median of nine copies of one frame, so it reduced nothing and
    the gains stayed exactly as noisy as before the fix.

    Callers that want N independent looks must thread the returned sequence
    back in. _look() does that.

    "Whatever is current" never means a picture from before the camera stopped
    (Phase 4): the stored frame outlives the camera, and every look used to answer
    from it. A stale one is passed over; this waits a few seconds for a new frame
    and then returns None, which every caller already treats as "no picture".
    """
    import cv2
    import numpy as np
    want = camera_health_mod.newer_than(latest, after)
    for _ in range(40 if want == after else 3):
        jpeg, seq = latest.get_after(want, timeout=2.0)
        if jpeg:
            f = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if f is not None:
                return f, seq
    return None, after


def _look(latest, n):
    """Yield up to `n` genuinely distinct frames, newest sequence onwards."""
    seq = -1
    for _ in range(int(n)):
        frame, seq = _frame(latest, after=seq)
        if frame is None:
            return
        yield frame


def detect_debug(arm, latest, min_conf=0.05):
    """What does the camera ACTUALLY see -- as labels, never as pixels.

    "0 hits in 1686 frames" has two completely different causes: nobody is in
    front of the camera, or the detector is broken. A confidence floor cannot
    tell them apart and neither can staring at the counter. This answers it
    without a frame leaving the MSI, because the camera faces Shaurya's room.
    """
    arm.get_detector()
    frame, _ = _frame(latest)
    if frame is None:
        return {"error": "no picture"}
    found = arm.detector.everything(frame, min_conf=min_conf)
    h, w = frame.shape[:2]
    # Brightness, because "no detections" and "dark room" are indistinguishable
    # from the counter and we have already confused them once. A number, not a
    # picture: mean level and spread over the whole frame say whether there is
    # anything to see without anything leaving the MSI.
    import cv2
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    lit = {"mean": round(float(g.mean()), 1), "sd": round(float(g.std()), 1)}
    log(f"detect_debug floor={min_conf}: {len(found)} detections, "
        f"mean level {lit['mean']}")
    return {"frame": [w, h], "min_conf": min_conf, "light": lit,
            "dark": lit["mean"] < 30.0,
            "n": len(found), "found": found[:25]}


# A box within this many pixels of the frame edge is treated as cut off.
EDGE_PX = 6

# Wrist stops are all reached going DOWN; a column's first stop gets this
# much run-up from above. The wrist's own backlash is unmeasured, so this is
# consistency, not a measured number.
WRIST_RUN_UP_DEG = 6.0

# Detections this weak are still reported, never recorded. The point is to
# tell "the wall is empty" apart from "the desk was there at 0.22".
REPORT_FLOOR = 0.10


def _yaw_to(arm, target, settle):
    """Put base_yaw at `target`, last move upward (motion/backlash.py).
    Returns whether the backlash is known to be taken up -- False near the
    soft limit, where the run-up gets cut short."""
    lo, _ = arm.config.soft_limits("base_yaw")
    slack = getattr(arm, "yaw_slack", None)
    if slack is None:
        slack = arm.yaw_slack = backlash_mod.Slack()
    here = arm.snapshot().get("base_yaw")
    known = (slack.settled and here is not None and slack.last is not None
             and abs(float(here) - slack.last) < 1e-6)
    cmds = backlash_mod.plan(here, target, lo, settled=known)
    for i, cmd in enumerate(cmds):
        arm.set("base_yaw", cmd)
        slack.command(here, cmd)
        if i < len(cmds) - 1:
            time.sleep(max(settle * 0.6, backlash_mod.travel_s(here, cmd)))
        here = cmd
    return slack.settled


def _clipped(d, frame):
    """Is this box cut off by the frame edge? A clipped box's centre is not
    the object's centre, and it slides at the wrong rate as the object
    leaves the frame."""
    fh, fw = frame.shape[:2]
    return (d["cx"] - d["w"] / 2 <= EDGE_PX
            or d["cx"] + d["w"] / 2 >= fw - EDGE_PX
            or d["cy"] - d["h"] / 2 <= EDGE_PX
            or d["cy"] + d["h"] / 2 >= fh - EDGE_PX)


DEFAULT_VOICE = "en_US-amy-medium.onnx"


def kill_jobs():
    """End every background program V started (avi_home/jobs.py marks them). The mind
    ends them on his stop, and killing the mind ends its own, but one left from a mind
    that crashed has no parent to take it down."""
    import subprocess
    if os.name != "nt":
        return
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                    "Where-Object { $_.CommandLine -like '*" + JOB_MARK + "*' } | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
                   capture_output=True, timeout=30)


JOB_MARK = "--avi-job"    # the same as avi_home/jobs.py MARK


def voice_path(name=None):
    """The Piper model for a voice name; the default if it is missing.
    Only a bare file name in assistant/ -- the setting comes over HTTP."""
    folder = os.path.join(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))), "assistant")
    if name:
        name = os.path.basename(str(name))
        if not name.endswith(".onnx"):
            name += ".onnx"
        path = os.path.join(folder, name)
        if os.path.exists(path) and os.path.exists(path + ".json"):
            return path
    return os.path.join(folder, DEFAULT_VOICE)


def run_survey(arm, latest, **kw):
    """One survey at a time (arm.survey_lock); see _run_survey."""
    lock = getattr(arm, "survey_lock", None)
    if lock is None:
        return _run_survey(arm, latest, **kw)
    if not lock.acquire(blocking=False):
        return {"error": "another survey is already running"}
    try:
        return _run_survey(arm, latest, **kw)
    finally:
        lock.release()


def exclusive(arm, fn, *a, **kw):
    """Run an arm-sweeping routine under the survey lock, or refuse. Probes
    and sweeps move the arm for minutes, exactly like a survey, and a
    scheduled desk scan starting under one would corrupt both."""
    lock = getattr(arm, "survey_lock", None)
    if lock is None:
        return fn(arm, *a, **kw)
    if not lock.acquire(blocking=False):
        return {"error": "the arm is busy with a survey or probe"}
    try:
        return fn(arm, *a, **kw)
    finally:
        lock.release()


def _run_survey(arm, latest, levels=None, min_conf=0.30, settle=1.8,
                frames=2, pose=None, el_step=12.0, az_step=16.0,
                el_limit=60.0, el_start=12.0):
    """Look around the room on purpose and write down what is where.

    This is the "look around" behaviour with a point to it. The stops come
    from the map itself, stepping by a frame width minus an overlap so nothing
    sitting on a seam is missed, and sweeping boustrophedon so the arm does
    not travel the whole width back between rows.

    Every detection is recorded as a DIRECTION -- the (yaw, wrist) that would
    centre it -- because that is the only thing a desk-bound robot can act on.
    The taught poses are anchored first, so the result can be described in
    Shaurya's own terms rather than in commanded degrees.
    """
    arm.get_detector()
    taught = load_taught()
    for name, joints in (taught or {}).items():
        if "base_yaw" in joints and "wrist" in joints:
            arm.roommap.anchor(name, joints["base_yaw"], joints["wrist"])

    # Shoulder and elbow are held FIXED for the whole survey, from a pose
    # that faces the desk. They cannot vary: the camera rides three links,
    # so the same (yaw, wrist) aims somewhere else once the shoulder moves,
    # and every sighting would be filed under a direction the robot cannot
    # reproduce. The map records the shape it was built at and refuses to
    # mix, so this is enforced rather than hoped for.
    pose = pose or poses.OBSERVE_POSE
    # A taught pose's name, or the joint angles themselves: /survey with
    # {"pose": {...}} used to die on `pose in taught` (a dict is unhashable).
    held = (pose if isinstance(pose, dict)
            else (taught or {}).get(pose) if isinstance(pose, str) else None)
    if held and "shoulder" in held and "elbow" in held:
        arm.set("shoulder", held["shoulder"])
        arm.set("elbow", held["elbow"])
        time.sleep(settle)
    shape = arm.snapshot()

    lo, hi = arm.config.soft_limits("base_yaw")
    wlo, whi = arm.config.soft_limits("wrist")

    # Stops come from the DOME, on the pole's own shape, which is Shaurya's
    # instruction and also the only geometry here that is exact. Holding
    # shoulder and elbow at TALL's values means the camera rotates in place:
    # base_yaw pans, the wrist tilts, nothing translates. The old uniform
    # sweep moved all four joints and so moved the lens as well as its aim,
    # which is why its results could not be reproduced across shapes.
    dome = None
    g = arm.config.dome
    if g.get("measured"):
        try:
            dome = dome_mod.Dome(
                taught,
                gains={k: float(g[k]) for k in
                       ("base_yaw", "shoulder", "elbow", "wrist")},
                limits={j: arm.config.soft_limits(j) for j in poses.JOINTS})
        except dome_mod.OffDome as exc:
            log(f"survey: no dome ({exc}); falling back to the flat sweep")

    if dome is not None:
        # Only the band the desk is actually in. The wrist spans 219 degrees
        # of elevation from the pole, and most of that is ceiling or carpet.
        grid = dome.grid(el_step=float(el_step), az_step=float(az_step),
                         limit=float(el_limit), start=float(el_start))
        stops = [(p["base_yaw"], p["wrist"]) for _, _, p in grid]
        # A stop closer to soft_min than the backlash can never get a full
        # run-up, so it is never settled and everything it sees is thrown
        # away. Visiting it anyway was ~18 of 99 moves per dense survey --
        # servo work on a servo that stalls under sustained work. Objects out
        # there are still seen at the left edge of the first settled column.
        floor = lo + backlash_mod.YAW_BACKLASH_DEG
        skipped = [st for st in stops if st[0] < floor]
        stops = [st for st in stops if st[0] >= floor]
        if skipped:
            log(f"survey: skipping {len(skipped)} stops below yaw "
                f"{floor:.0f}, which cannot be approached from below")
        # Column by column: the base steps up once per column instead of
        # sweeping and jumping back every row (motion/backlash.py).
        stops = backlash_mod.column_order(stops)
        shape_src = dome.pole_shape()
        arm.set("shoulder", shape_src["shoulder"])
        arm.set("elbow", shape_src["elbow"])
        time.sleep(settle)
        # RE-READ the shape now that it has changed. It used to be captured
        # above, before this branch moved shoulder and elbow to the pole's
        # values, and every sighting was then filed under the old shape. It
        # only worked because the /survey route happened to pass pose=TALL;
        # desk_scan called this without a pose, got ATTENTIVE's shape, and the
        # map rightly refused to mix the two.
        shape = arm.snapshot()
        log(f"survey: dome grid on {dome.pole}'s shape, {len(stops)} stops, "
            f"elevation {el_start}..{el_limit} in {el_step}, azimuth step "
            f"{az_step}")
    else:
        if not levels:
            levels = [max(wlo, 125.0), 148.0, min(whi, 170.0)]
        levels = [max(wlo, min(whi, float(v))) for v in levels]
        stops = arm.roommap.survey_stops((lo, hi), levels)

    start = arm.snapshot()
    seen, visited = 0, 0
    # What each stop actually saw, including what was thrown away. The first
    # survey reported "2 sightings across 6 stops" and nothing else, which is
    # the same output whether the detector saw an empty wall, saw the desk at
    # 0.25 and lost it all to the floor, or saw only a person. Three different
    # problems, one number, and no way to tune the grid without knowing which.
    per_stop = []
    # Every kept detection's DIRECTION, for desk_changes: the map merges and
    # decays, which is wrong for "is the pen there NOW", so a desk scan
    # snapshots what this survey actually saw. Labels canonicalised so a mug
    # read as "cup" on one scan cannot pass for something new.
    sightings, visited_stops = [], []
    # The previous stop's picture, to check the arm actually moved: base_yaw
    # once went silent mid-survey and eight stops filed one picture under
    # eight yaws. A turn that changes nothing is not trusted; two in a row
    # end the survey.
    # Compared against the SAME wrist level in the previous column: column
    # order means consecutive stops share a yaw, so the base's last move is
    # judged where the picture can show it.
    seen_at, stuck_run, stuck_total = {}, 0, 0
    last_wrist = None
    for yaw, wrist in stops:
        settled = _yaw_to(arm, yaw, settle)
        if last_wrist is not None and wrist > last_wrist:
            # A new column starts at the top: arrive going DOWN like every
            # other wrist stop in the survey.
            arm.set("wrist", min(whi, wrist + WRIST_RUN_UP_DEG))
            time.sleep(settle * 0.6)
        arm.set("wrist", wrist)
        last_wrist = wrist
        time.sleep(settle)
        frames_here = list(_look(latest, frames))
        moved_ok = True
        prev = seen_at.get(round(wrist, 1))
        # Only judged once the slack is taken up: a turn still eating the
        # backlash legitimately barely moves the picture.
        if (settled and prev is not None and frames_here
                and abs(yaw - prev[0]) >= horizon_mod.STUCK_MIN_TURN_DEG):
            try:
                reg = horizon_mod.register(prev[1], frames_here[-1])
            except horizon_mod.NotMeasurable:
                reg = None
            if horizon_mod.stuck(reg, yaw - prev[0]):
                moved_ok = False
        if frames_here:
            seen_at[round(wrist, 1)] = (yaw, frames_here[-1])
        if not moved_ok:
            stuck_run += 1
            stuck_total += 1
            log(f"survey: base_yaw did not move to {yaw:.1f} "
                f"(picture unchanged); stop not filed")
            if stuck_run >= 2:
                arm.set_pose(start)
                arm.save_roommap()
                return {"error": "base_yaw stopped responding: the picture "
                                 "did not change across two commanded turns",
                        "hint": "check the servo and its supply; restarting "
                                "the dashboard resets the Arduino",
                        "stopped_at": [yaw, wrist], "per_stop": per_stop,
                        "stuck_stops": stuck_total}
        else:
            stuck_run = 0
        settled = settled and moved_ok
        looked = {"yaw": yaw, "wrist": wrist, "frames": 0,
                  "yaw_settled": settled, "moved": moved_ok,
                  "kept": [], "below_floor": [], "people": 0,
                  # Raw boxes, so a direction model can be checked against
                  # the real detections after the fact (labels and numbers,
                  # never pixels).
                  "boxes": []}
        for frame in frames_here:
            visited += 1
            looked["frames"] += 1
            # Detect well BELOW the recording floor so near-misses are visible.
            # Only what clears min_conf is written to the map.
            for d in arm.detector.everything(
                    frame, min_conf=min(min_conf, REPORT_FLOOR)):
                if d["label"] == "person":
                    # People move. Mapping where a person was is mapping
                    # nothing, and would poison the one thing this map is for.
                    looked["people"] += 1
                    continue
                if d["conf"] < min_conf:
                    looked["below_floor"].append(
                        [d["label"], round(d["conf"], 2)])
                    continue
                looked["kept"].append([d["label"], round(d["conf"], 2)])
                looked["boxes"].append(
                    [roommap_mod.canonical_label(d["label"]),
                     round(float(d["conf"]), 3), int(d["cx"]), int(d["cy"]),
                     int(d["w"]), int(d["h"]), bool(_clipped(d, frame))])
                # A box cut off by the frame edge covers only the visible part
                # of the object, so its centre is pulled toward the middle of
                # the frame and the "direction" depends on which stop saw it.
                # The first desk scan split the laptop, the backpack and a pen
                # into pairs 13-16 degrees apart that way. Those boxes stay
                # out of the snapshot; an object is still caught from the
                # stops that see it whole.
                if not settled:
                    # Where it looked is uncertain by up to the backlash, so
                    # nothing seen here is filed anywhere.
                    continue
                if not _clipped(d, frame):
                    dy, dw = arm.roommap.direction_of(d["cx"], d["cy"],
                                                      yaw, wrist)
                    row = (roommap_mod.canonical_label(d["label"]),
                           round(dy, 2), round(dw, 2),
                           round(float(d["conf"]), 3))
                    # Where the box's BOTTOM edge meets the desk, in lens
                    # heights -- the object's foot, not its middle.
                    view = arm.roommap.view
                    if view is not None:
                        off = float(arm.config.raw.get("horizon", {}).get(
                            "offset_over_height", 0.0))
                        xy = view.on_plane(
                            d["cx"], d["cy"] + d["h"] / 2.0, yaw, wrist, off)
                        if xy is not None:
                            # And how tall: its top edge, standing over
                            # that foot.
                            z = view.height_over(
                                d["cx"], d["cy"] - d["h"] / 2.0, xy, yaw,
                                wrist, off)
                            row = row + ((round(xy[0], 3), round(xy[1], 3),
                                          None if z is None
                                          else round(z, 3)),)
                    sightings.append(row)
                try:
                    arm.roommap.observe(
                        d["label"], d["cx"], d["cy"], yaw, wrist,
                        conf=d["conf"], px_size=max(d["w"], d["h"]),
                        shoulder=shape["shoulder"], elbow=shape["elbow"])
                except roommap_mod.Unreachable as exc:
                    arm.set_pose(start)
                    return {"error": str(exc),
                            "hint": "POST /forget_map to rebuild at this shape"}
                seen += 1
        per_stop.append(looked)
        if settled:
            visited_stops.append((float(yaw), float(wrist)))
    arm.set_pose(start)
    arm.roommap.forget_stale()
    saved = arm.save_roommap()
    known = arm.roommap.known()
    unconfirmed = [p for p in arm.roommap.places if not p.confirmed]
    near_misses = sum(len(st["below_floor"]) for st in per_stop)
    blank = sum(1 for st in per_stop
                if not st["kept"] and not st["below_floor"] and not st["people"])
    log(f"survey: {len(stops)} stops, {seen} sightings, "
        f"{len(known)} confirmed, {len(unconfirmed)} seen once; "
        f"{blank} stops saw nothing at all, {near_misses} detections lost to "
        f"the {min_conf} floor")
    return {"stops": len(stops), "frames": visited, "sightings": seen,
            "saved": saved, "levels": levels, "min_conf": min_conf,
            "per_stop": per_stop, "blank_stops": blank,
            "sightings": sightings, "visited_stops": visited_stops,
            "near_misses": near_misses, "report_floor": REPORT_FLOOR,
            "shape": {"shoulder": shape["shoulder"], "elbow": shape["elbow"]},
            "unconfirmed": len(unconfirmed),
            "known": [{"label": p.label, "yaw": round(p.yaw, 1),
                       "wrist": round(p.wrist, 1), "seen": p.count,
                       "views": len(p.stops),
                       "conf": round(p.best_conf, 2),
                       "reachable": arm.roommap.reachable(
                           p.yaw, p.wrist, (lo, hi), (wlo, whi)),
                       "near": arm.roommap.nearest_anchor(p.yaw, p.wrist)[0]}
                      for p, w in known]}


def desk_scan(arm, latest, min_conf=0.30, el_step=10.0, az_step=16.0,
              el_start=12.0, el_limit=52.0):
    """Survey the desk band, snapshot it, and record what changed.

    Logs whether he was at the desk at the time, because that column is what
    turns "the backpack disappeared" into "the backpack leaves when he does".
    Ends at the seat view so presence keeps counting afterwards.
    """
    here = arm.presence.here
    res = run_survey(arm, latest, min_conf=min_conf, settle=1.0, frames=3,
                     pose=dome_mod.POLE, el_step=el_step, az_step=az_step,
                     el_start=el_start, el_limit=el_limit)
    seat = (load_taught() or {}).get(arm.SEAT_VIEW)
    if seat:
        arm.set_pose(seat)
    if res.get("error"):
        return res
    objects = desk_mod.snapshot(res.get("sightings") or [])
    half = (arm.roommap.yaw_deg_per_frame / 2.0,
            arm.roommap.wrist_deg_per_frame / 2.0)
    changes = arm.desk.record(objects, res.get("visited_stops") or [], half,
                              here=here)
    if changes and changes.get("appeared"):
        # Something new on the desk is what curiosity is for (mood
        # "new_object"); it had no caller outside the page's buttons.
        try:
            arm.mood_event("new_object",
                           target=changes["appeared"][0]["label"])
        except Exception:
            pass
    log(f"desk_scan: {len(objects)} objects, here={here}, changes "
        + ("none yet (first scan)" if changes is None else
           ", ".join(f"{k} {len(changes[k])}" for k in
                     ("appeared", "disappeared", "moved"))))
    return {"objects": objects, "changes": changes, "here": here,
            "stops": res.get("stops"), "sightings": len(res.get("sightings")
                                                         or [])}


# How long V keeps looking at a thing it found before going back to
# watching his seat. Presence can only count him as away from the seat view,
# and a find used to leave the arm staring at a pen until something else
# moved it.
LOOK_HOLD_S = 15.0
FACE_FRESH_S = 1.5        # a face the senses saw this recently is where he is now
FIND_MIN_CONF = 0.30      # a person cut off by the picture's edge scores low
CAMERA_HFOV_DEG = 60.0    # assumed, only without a calibrated view
SEARCH_STEPS = ((0, -14), (0, 14), (-25, -8), (25, -8))   # (yaw, wrist): lower first
FACE_AT_Y = 0.38          # where his face goes, as a share of the picture's height from the top
ALARM_TICK_S = 5.0        # how often the alarm looks while it's due
ALARM_DESK_EVERY = 12     # every this many looks, a glance at his chair
ALARM_DARK = 35.0         # mean brightness below this: too dark to judge the bed
ALARM_CHECK_HOUR = 20     # part of the alarm he asked for: the mind checks tomorrow for school
WORK_TICK_S = 2.0         # how often it checks whether to fold up to work, or come back up
WORK_POSE_AFTER_S = 45.0  # quiet between them this long before it folds up: never mid-talk
ATTEND_EVERY_S = 1.2      # how often it checks his face is still in view while they talk
ATTEND_FOR_S = 90.0       # it keeps him in view this long after they last spoke
ATTEND_DRIFT = 0.22       # share of the picture his face may drift from the middle
NAMES_V = re.compile(r"\b(V|AVI|Vee)\b")    # said its name somewhere in the sentence
# Worded as a request or a question: at his desk, that's for it even without its name.
ASKS = re.compile(r"^\W*(please\s+|ok(ay)?,?\s+|so,?\s+|and\s+|now\s+|then\s+|no,?\s+i\s+said\s+)?"
                  r"((can|could|would|will|do|did)"
                  r"\s+you|look|turn|find|show|set|wake|tell|remind|play|stop|start|go\s+ahead|"
                  r"come|face|search|check|read|add|make|save|open|send|put|move|nod|dance|"
                  r"what('?s)?|when|where|who|why|how\s+(do|does|did|much|many|long|far|is|are)|"
                  r"is\s+(it|there|my|everything|that|this)|are\s+(you|there)|keep|let'?s)\b", re.I)
ON_A_CALL = re.compile(r"\b(on (a|the) (phone )?call|on call|on the phone|on facetime|"
                       r"in a (meeting|call))\b", re.I)
CALL_MIN = 60.0              # saying he's on a call: only "hey V" for this long
ROOM_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>V's room</title>
<style>html,body{margin:0;height:100%;background:#111;color:#ddd;font:14px system-ui}
#info{position:absolute;top:8px;left:8px;right:8px;pointer-events:none}
#info b{color:#fff}.tag{position:absolute;color:#ffd166;font-size:12px;
text-shadow:0 0 3px #000;pointer-events:none;white-space:nowrap}
button{pointer-events:auto;margin-top:6px}</style>
<script type="importmap">{"imports":{"three":"https://unpkg.com/three@0.160.0/build/three.module.js",
"three/addons/":"https://unpkg.com/three@0.160.0/examples/jsm/"}}</script></head><body>
<div id="info"><b>V's 3D room model</b> <span id="meta">loading...</span><br>
<button id="scan">Scan again</button></div><div id="tags"></div>
<script type="module">
import * as THREE from "three";
import {OrbitControls} from "three/addons/controls/OrbitControls.js";
const buf = await (await fetch("/room3d.bin")).arrayBuffer();
const jl = new DataView(buf).getUint32(0, true);
const r = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, jl)));
const P = new Int16Array(buf, 4 + jl, r.n * 3), C = new Uint8Array(buf, 4 + jl + r.n * 6, r.n * 3);
const meta = document.getElementById("meta");
meta.textContent = r.scan ? `${r.n} points, ${r.things.length} things, scanned ` +
  new Date(r.scan.ended*1000).toLocaleString() : "no scan yet";
document.getElementById("scan").onclick = async () => {
  await fetch("/room_scan", {method: "POST", body: "{}"}); meta.textContent = "scanning...";};
const scene = new THREE.Scene(), cam = new THREE.PerspectiveCamera(60, innerWidth/innerHeight, 0.01, 50);
const ren = new THREE.WebGLRenderer({antialias: true});
ren.setSize(innerWidth, innerHeight); document.body.appendChild(ren.domElement);
const n = r.n, pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
for (let i = 0; i < n; i++) {           // mm, body frame (z up, y left) -> metres, three (y up)
  pos[3*i] = P[3*i]/1000; pos[3*i+1] = P[3*i+2]/1000; pos[3*i+2] = -P[3*i+1]/1000;
  col[3*i] = C[3*i]/255; col[3*i+1] = C[3*i+1]/255; col[3*i+2] = C[3*i+2]/255; }
const g = new THREE.BufferGeometry();
g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
g.setAttribute("color", new THREE.BufferAttribute(col, 3));
const cloud = new THREE.Points(g, new THREE.PointsMaterial({size: 0.025, vertexColors: true}));
scene.add(cloud);
const v = new THREE.Mesh(new THREE.SphereGeometry(0.06), new THREE.MeshBasicMaterial({color: 0x33ccff}));
scene.add(v); scene.add(new THREE.GridHelper(6, 12, 0x444444, 0x222222));
cam.position.set(-2.5, 2.2, 2.5);
const ctl = new OrbitControls(cam, ren.domElement); ctl.target.set(0.8, 0.4, 0); ctl.update();
const tags = r.things.map(t => { const d = document.createElement("div"); d.className = "tag";
  d.textContent = t.label; document.getElementById("tags").appendChild(d);
  if (t.shape) {                         // the thing's own upright box
    const [sx, sy, sz] = t.shape.size, [cx, cy, cz] = t.shape.centre;
    const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(sx, sz, sy)),
      new THREE.LineBasicMaterial({color: 0xffd166}));
    box.position.set(cx, cz, -cy); box.rotation.y = t.shape.yaw_deg * Math.PI / 180;
    scene.add(box);
    return [d, new THREE.Vector3(cx, cz + sz / 2 + 0.05, -cy)]; }
  return [d, new THREE.Vector3(t.where[0], t.where[2], -t.where[1])]; });
if (r.scan && r.scan.mismatch_after !== undefined) meta.textContent +=
  ` - views agree to ${(100 * (Math.exp(r.scan.mismatch_after) - 1)).toFixed(1)}% (was ` +
  `${(100 * (Math.exp(r.scan.mismatch_before) - 1)).toFixed(1)}%)`;
addEventListener("resize", () => { cam.aspect = innerWidth/innerHeight; cam.updateProjectionMatrix();
  ren.setSize(innerWidth, innerHeight); });
(function frame() { requestAnimationFrame(frame); ren.render(scene, cam);
  for (const [d, p] of tags) { const q = p.clone().project(cam);
    d.style.display = q.z < 1 ? "block" : "none";
    d.style.left = ((q.x+1)/2*innerWidth) + "px"; d.style.top = ((1-q.y)/2*innerHeight) + "px"; } })();
</script></body></html>
"""
ROOM_DIR = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote", "room3d")
ROOM_SHAPE = "ATTENTIVE"         # shoulder and elbow held through a scan, from this pose
# Tilt rows, from that pose's wrist. Every pass overlaps the last by 70-80%, his ask
# (2026-11-06): the picture is 31 deg tall, so rows 8.9 deg apart (71%; they were 20).
ROOM_WRIST_ROWS = (-45.0, -36.1, -27.2, -18.3, -9.4, -0.6, 8.3, 17.2, 26.1, 35.0)
# A close-up pass over the desk from a second place: OBSERVE puts the lens 12 cm further
# forward, looking down (his ask: "capture additional close-up passes"). Its views give
# the photos a second viewpoint; the model keeps them only if they agree with the first
# place (heights_agree), and the vision model isn't asked at them, to keep the scan short.
# Not LOW: that sweeps the folded arm low across a cluttered desk.
ROOM_CLOSE_SHAPE = "OBSERVE"
ROOM_CLOSE_ROWS = (-60.0, -51.1, -42.2, -33.3, -24.4)
# The heights a scan looks from. A second (OBSERVE, rows -40/-15/+10) was tried on
# 2026-11-06: its views disagreed with the first by 36% against 19%, since the body
# model has the camera wrong there, and it gave nothing. Add it back once that's fixed.
ROOM_SHAPES = ((ROOM_SHAPE, ROOM_WRIST_ROWS, True), (ROOM_CLOSE_SHAPE, ROOM_CLOSE_ROWS, False))
ROOM_STEP_FRACTION = 0.3         # of the picture's width between stops: 70% overlap
ROOM_FOCAL_PX = 1302.0           # MEASURED 2026-11-06 at 1280 wide (a 6 deg wrist tilt moved
                                 # the picture 141 px); [horizon]'s 48.6 deg said 1509
DENSE = (320, 180)               # points placed from each look
CARVE_MARGIN = 0.12              # a model point this far in front of what's seen is gone
ROOM_WATCH_EVERY_S = 20.0        # live corrections at most this often
ROOM_IDLE_LOOK_S = 600.0         # and a look of its own this often when it's still
ROOM_RESCAN_S = 6 * 3600.0       # his things move: a fresh scan this often
STOPPED_FILE = os.path.join(os.path.dirname(ROOM_DIR), "stopped.json")
ROOM_DAY_HOURS = (10, 21)         # scans and looks of its own only between these hours
ROOM_ALARM_CLEAR_S = 2 * 3600.0   # no whole scan this close before his alarm
ROOM_IDLE_S = 600.0              # nobody talking to it this long before one starts
ROOM_LIT = 45                    # the pictures need some light
ROOM_TICK_S = 60.0
ROOM_SURE_AFTER_SCAN = 3          # sightings a thing needs to stay after a full scan
DEPTH_MODEL = "depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf"  # Base ran Windows out of memory (2026-11-06)
DEPTH_GPU_FREE = 700 * 1024 ** 2  # on the graphics card only with this much spare
SURE_MARGIN = 2.0            # yes over no, in the model's scores, for "it's there"
SWEEP_STEP_FRACTION = 0.55   # of the picture's width between stops, so they overlap
SWEEP_ROWS = (0.0, -14.0)    # wrist offsets: level, then lower (a bed, the floor)
SWEEP_SETTLE_S = 2.5         # at each stop, how long to wait for a still picture
SWEEP_HOLD_S = 120.0         # nothing else moves the arm during a search
ANSWER_S = 90.0           # he spoke to it this recently: its answer isn't stopped by quiet mode
TYPED_S = 120.0           # typed this recently with nobody in view: answers go on the page
SAY_WAIT_S = 1.5          # how long a say holds the mind before speech is under way
FACING_FRACTION = 0.12    # he is "in front of it" within this share of the view from the middle
HEAR_RETRY_S = 5.0        # hearing ended early: try again after this...
HEAR_RETRY_MAX_S = 300.0  # ...doubling while it keeps failing, up to this
HEAR_HEALTHY_S = 600.0    # a run this long was healthy: the next pause starts over
HEAR_STALL_S = 10.0       # no frames from an open stream this long: it died
FACE_AGAIN_S = 3.0        # turning to him when he starts talking, at most this often
BEAT_EVERY_S = (1.6, 2.3)  # between the small moves it makes while talking
STAY_PUT_S = 600.0        # after talking with him, this long before the seat view again
FACE_WAIT_S = 1.5         # how long a turn to him waits for a small move to finish
VLM_PRELOAD_S = 90.0      # after start, so the camera, ear and arm come up first


class LockedDetector:
    """One detection at a time, always on the same thread.

    One at a time: presence, tracking, surveys, finds and every brain turn share one
    YOLO model, and ultralytics' predict is not thread-safe.

    The same thread (Milestone 3, 2026-11-10): torch on the CPU starts a pool of
    native worker threads for each thread that calls it, and never ends them. The
    body calls the detector from a new thread several times per reply (facing him,
    the reply's gesture), so the process gained ~20 OS threads and ~20 MB per heard
    line -- the "leak" behind the nightly 10+ GB. Measured: 20 calls from new threads
    took a process from 39 to 179 threads; through this one worker, 40 calls left it
    at 40.
    """

    def __init__(self, inner):
        from concurrent.futures import ThreadPoolExecutor
        self._inner = inner
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="detector")

    def _on_worker(self, fn, *a, **kw):
        if threading.current_thread().name.startswith("detector"):
            return fn(*a, **kw)              # already there: don't wait on itself
        return self._worker.submit(fn, *a, **kw).result()

    def everything(self, frame, **kw):
        return self._on_worker(self._inner.everything, frame, **kw)

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr):
            return attr

        def on_worker(*a, **kw):
            return self._on_worker(attr, *a, **kw)
        return on_worker


def camera_now(arm, latest, frames=3, floor=0.25, sure=0.50, agree=2):
    """What the camera sees right now, as words: "person (centre, 0.92)".
    Positions are in the PICTURE: left of centre means turn left to face
    it. Labels and places only -- the frames never leave this function.

    Consistency, not one hard cutoff: a label counts if it is seen in
    `agree` of `frames` frames at `floor`, or once at `sure`. At night
    (brightness 39/255, 2026-10-08) a mug scored 0.31-0.34 and he flickered
    around 0.40, so a single-frame 0.40 cutoff answered "nothing I
    recognise" with both in view.
    """
    got = steady_detections(arm, latest, frames, floor, sure, agree)
    if got is None:
        return None
    kept, w, h, looks = got
    out = []
    for d in sorted(kept, key=lambda d: -d["conf"])[:10]:
        x, y = d["cx"] / float(w), d["cy"] / float(h)
        side = "left" if x < 0.36 else "right" if x > 0.64 else "centre"
        tier = "top" if y < 0.33 else "bottom" if y > 0.67 else "middle"
        where = side if tier == "middle" else f"{tier} {side}"
        out.append(f"{d['label']} ({where}, {d['conf']:.2f})")
    # The light, so "I only see a laptop" can say it is dark: the latest
    # level was only measured while tracking him.
    arm.last_light = round(float(looks[-1].mean()), 1)
    return out


def steady_detections(arm, latest, frames=3, floor=0.25, sure=0.50,
                      agree=2):
    """Detections that held up over `frames` frames (see camera_now), one
    per CANONICAL label: the open-vocabulary detector called one mug both
    "cup" and "mug", and V said "a cup (centre), a mug (centre)".
    Returns (detections, width, height, frames), or None with no stream."""
    looks = [f for f in _look(latest, frames)]
    if not looks:
        return None
    arm.get_detector()
    h, w = looks[-1].shape[:2]
    best, count = {}, {}
    for frame in looks:
        here = {}
        for d in arm.detector.everything(frame, min_conf=floor):
            label = roommap_mod.canonical_label(d["label"])
            if d["conf"] > here.get(label, {}).get("conf", 0.0):
                here[label] = dict(d, label=label)
        for label, d in here.items():
            count[label] = count.get(label, 0) + 1
            if d["conf"] > best.get(label, {}).get("conf", 0.0):
                best[label] = d
    kept = [d for label, d in best.items()
            if count[label] >= min(agree, len(looks)) or d["conf"] >= sure]
    return kept, w, h, looks


def centre_on(arm, px, py, w, h, settle=0.6, safe=None):
    """Turn so picture point (px, py) of a w x h frame comes to the
    centre (world.View.recentre). Returns (yaw, wrist), or None without a
    calibrated view."""
    view = getattr(arm.roommap, "view", None)
    if view is None:
        return None
    sx, sy = view.width / float(w), view.height / float(h)
    here = arm.snapshot()
    yaw, wrist = view.recentre(px * sx, py * sy, here["base_yaw"],
                               here["wrist"])
    lo, hi = arm.config.soft_limits("base_yaw")
    yaw = max(lo, min(hi, yaw))
    lo, hi = arm.config.soft_limits("wrist")
    wrist = max(lo, min(hi, wrist))
    if safe is not None and not safe(here, dict(here, base_yaw=yaw, wrist=wrist)):
        return None
    _yaw_to(arm, yaw, settle)
    arm.set("wrist", wrist)
    time.sleep(settle)
    return yaw, wrist


def arrival_s(arm, before, margin=0.5):
    """Seconds for the servos to get from `before` to the commanded pose,
    at the speed they actually manage (joints.toml achievable_deg_s)."""
    now = arm.snapshot()
    far = max(abs(float(now[j]) - float(before.get(j, now[j])))
              for j in poses.JOINTS)
    return far / max(1.0, arm.config.achievable) + margin


def _settle(latest, timeout=2.5):
    """Wait until the picture stops changing: the servos report nothing,
    so a still view is the evidence the arm has arrived
    (look_check.wait_still)."""
    seq = {"s": -1}

    def next_frame():
        f, seq["s"] = _frame(latest, after=seq["s"])
        return f
    return look_check_mod.wait_still(next_frame, timeout=timeout)


def _felt_decode(jpeg):
    """A frame as a grey picture no wider than ORB works on (perception/feel)."""
    import cv2
    import numpy as np
    g = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if g is not None and g.shape[1] > feel_mod.ORB_WIDTH:
        k = feel_mod.ORB_WIDTH / float(g.shape[1])
        g = cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    return g


def _quietly(arm, fn, what):
    """Run fn in a background thread's body; a failure is noted, not
    raised (the first real use will try again and say why)."""
    try:
        fn()
        arm.note(f"{what}: done")
    except Exception as exc:
        arm.note(f"{what} failed: {exc!r}")


STOP_HOLD_S = 300.0


class QuietServer(ThreadingHTTPServer):
    """A viewer closing the camera stream mid-frame is not an error. Each
    one printed a full traceback (WinError 10053/10054: 16 in a day), and
    the log's real failures were hard to find among them."""

    GONE = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], self.GONE):
            return
        super().handle_error(request, client_address)


def _surveying(arm):
    scanning = getattr(arm, "survey_lock", None)
    return scanning is not None and scanning.locked()


def _detectable(name):
    """The canonical label for `name` if the detector has a word for it,
    else None."""
    want = roommap_mod.canonical_label(find_mod.canonical(name))
    vocab = {roommap_mod.canonical_label(v)
             for v in getattr(settings, "DESK_OBJECTS", [])} | {"person"}
    return want if want in vocab else None


def live_look(arm, latest, name):
    """If `name` is in the picture now, centre it and return True."""
    want = _detectable(name)
    if want is None:
        return False
    got = steady_detections(arm, latest)
    if got is None:
        return False
    kept, w, h, _ = got
    hit = look_check_mod.best(kept, want)
    if hit is None:
        return False
    if hasattr(arm, "hold"):
        arm.hold(LOOK_HOLD_S + 5.0)
    centre_on(arm, hit["cx"], hit["cy"], w, h)
    return True


def confirm_look(arm, latest, name):
    """After turning to where the map says `name` is: is it actually in
    the picture? Searches around the aim (perception/look_check.py),
    centres it if found, and teaches the map where it really was. "look at
    the laptop" turned to a day-old aim and the camera saw a mug, while the
    reply said nothing (robot, 2026-10-08). True / False, or None when the
    detector has no word for it."""
    want = _detectable(name)
    if want is None:
        return None
    t_end = time.time() + 3.0
    while arm.engine.busy() and time.time() < t_end:
        time.sleep(0.1)
    time.sleep(0.4)
    start = arm.snapshot()

    def move(yaw, wrist):
        here = arm.snapshot()
        if abs(here["base_yaw"] - yaw) > 0.5:
            _yaw_to(arm, yaw, 0.8)
        if abs(here["wrist"] - wrist) > 0.5:
            arm.set("wrist", wrist)
            time.sleep(0.6)

    def detect():
        _settle(latest)               # the picture, not the clock, says
        got = steady_detections(arm, latest)
        return None if got is None else got[:3]

    frame, _ = _frame(latest)
    dark = frame is not None and float(frame.mean()) < \
        look_check_mod.DARK_LEVEL
    found = look_check_mod.search(
        want, (start["base_yaw"], start["wrist"]), move, detect,
        arm.config.soft_limits("base_yaw"), arm.config.soft_limits("wrist"),
        stops=look_check_mod.STOPS[:1] if dark else look_check_mod.STOPS)
    if found is None:
        move(start["base_yaw"], start["wrist"])
        if dark:
            # At 9/255 nothing at all was detected: a miss in the dark is
            # not evidence the thing has gone (robot, 2026-10-09 00:36).
            arm.note(f"look check: too dark to see the {want}")
            return "dark"
        arm.note(f"look check: no {want} where the map says")
        return False
    hit, (dyaw, dwr) = found["hit"], found["offset"]
    centre_on(arm, hit["cx"], hit["cy"], found["w"], found["h"])
    # The map learns only from a sighting NEAR THE MIDDLE of a still
    # picture, after centring: there "the pose that centres it" is a
    # measurement. The first fix filed the search's own sighting, and one
    # from mid-swing moved the mug 15 degrees the wrong way.
    _settle(latest)
    again = steady_detections(arm, latest)
    sure = None
    if again is not None:
        kept, w, h, _ = again
        sure = look_check_mod.best(kept, want)
        if sure is not None and not look_check_mod.centred(sure, w, h):
            sure = None
    filed = "map unchanged"
    if sure is not None:
        pose = arm.snapshot()
        try:
            kw = dict(conf=sure["conf"], px_size=max(sure["w"], sure["h"]),
                      shoulder=pose["shoulder"], elbow=pose["elbow"])
            if dyaw or dwr:
                # Not at the aim: the map was wrong, and now it knows where.
                arm.roommap.correct(want, sure["cx"], sure["cy"],
                                    pose["base_yaw"], pose["wrist"],
                                    was=(start["base_yaw"], start["wrist"]),
                                    **kw)
                filed = "map corrected"
            else:
                arm.roommap.observe(want, sure["cx"], sure["cy"],
                                    pose["base_yaw"], pose["wrist"], **kw)
                filed = "map reinforced"
            arm.save_roommap()
        except Exception as exc:          # the look still counts
            filed = f"not filed in the map ({exc!r})"
    arm.note(f"look check: {want} in view ({hit['conf']:.2f}, "
             f"yaw {dyaw:+.0f} wrist {dwr:+.0f}), centred, {filed}")
    return True


# Mean frame level (0-255) below which the room is "dim": the night of
# 2026-10-08 was 39, and a mug scored 0.31 there against 0.8 by day.
DIM_LIGHT = 60.0


def light_words(level):
    """'dim (39/255)' when detections are unreliable, else None."""
    if level is None or float(level) >= DIM_LIGHT:
        return None
    return f"dim ({float(level):.0f}/255)"


def _jepa_grid(arm, frame):
    """V-JEPA 2's token grid for one frame (a still clip of it), or None
    when the encoder is not loaded -- the latent loop owns loading it."""
    enc = getattr(arm, "latent_encoder", None)
    if enc is None or not hasattr(enc, "tokens"):
        return None
    import cv2
    import latent_log
    rgb = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB),
                     (latent_log.CLIP_SIZE, latent_log.CLIP_SIZE),
                     interpolation=cv2.INTER_AREA)
    with arm.encoder_lock:
        return enc.tokens([rgb] * latent_log.CLIP_FRAMES)


def judged_move(arm, latest, commanded, do, settle=1.0):
    """Frame, move, frame -- then ORB and V-JEPA each say which way the
    camera went, and the verdict says whether that was `commanded`."""
    # A gesture still playing (the wave before "look right") moves the
    # picture under both frames and the judge goes blind: let it finish.
    t_end = time.time() + 4.0
    while arm.engine.busy() and time.time() < t_end:
        time.sleep(0.1)
    before, _ = _frame(latest)
    do()
    time.sleep(settle)
    after, _ = _frame(latest)
    orb = jepa = None
    token_px = (80.0, 45.0)
    detail = {}
    if before is not None and after is not None:
        try:
            reg = horizon_mod.register(before, after)
            orb = (reg["dx_px"], reg["dy_px"])
            detail["orb_inliers"] = reg["inliers"]
        except horizon_mod.NotMeasurable as exc:
            detail["orb"] = f"unmeasurable: {exc}"
        try:
            ga, gb = _jepa_grid(arm, before), _jepa_grid(arm, after)
            if ga is not None and gb is not None:
                sh = verify_mod.token_shift(
                    ga, gb, axis=verify_mod.AXIS.get(commanded))
                # On the search edge the real shift may be beyond it:
                # JEPA abstains rather than vote a wrong direction.
                jepa = (sh["dx"], sh["dy"]) if sh["confident"] else None
                h, w = before.shape[:2]
                token_px = (w / float(ga.shape[1]), h / float(ga.shape[0]))
                detail["jepa"] = sh
            else:
                detail["jepa"] = "encoder not loaded (latents off?)"
        except Exception as exc:
            detail["jepa"] = f"failed: {exc!r}"[:120]
    v = verify_mod.judge(commanded, orb_px=orb, jepa_tokens=jepa,
                         token_px=token_px)
    v["detail"] = detail
    arm.last_verdict = v
    arm.note(f"judged {commanded}: votes {v['votes']} "
             f"{'OK' if v['agrees'] else 'MISMATCH' if v['judged'] else 'blind'}"
             f" {v['motion']}" + ("" if v["judged"] else
                                  " -- " + blind_why(detail, before, after)))
    return v


def blind_why(detail, before=None, after=None):
    """Why neither judge voted, in a few words for the log. A bare "blind"
    on the robot (2026-10-08, 'look right a little') could not be told
    apart from a dead encoder."""
    if before is None or after is None:
        return "no frame"
    why = [str(detail.get("orb", "orb ?"))[:40]]
    j = detail.get("jepa")
    if isinstance(j, dict):
        why.append("jepa on the search edge" if j.get("edge") else
                   f"jepa peak too flat ({j.get('prominence')})")
    else:
        why.append(str(j)[:60])
    return "; ".join(why)


def babble(arm, latest, n=16, max_deg=8.0, seed=None, save=True):
    """Motor babbling (perception/selfmodel.py): small single-joint moves
    from where the arm is, out and back, each measured by ORB and V-JEPA.
    Returns {"rows", "compare"}; rows also go to avi-remote/babble.jsonl.
    Calibration, not learning about him, so one file for both profiles."""
    import numpy as np
    model = body_mod.load()
    start = arm.snapshot()
    seed = int(time.time()) if seed is None else int(seed)
    trials = selfmodel_mod.plan(start, n, max_deg, arm.config.soft_limits,
                                body=model, seed=seed)
    arm.hold(len(trials) * 15.0 + 60.0)
    arm.note(f"babbling: {len(trials)} small moves from here, to learn what "
             "each joint does to the picture")
    rows = []

    def go(joint, deg):
        before = arm.snapshot()
        if joint == "base_yaw":
            _yaw_to(arm, deg, 0.6)
        else:
            arm.set(joint, deg)
        time.sleep(arrival_s(arm, before))

    def measure(joint, delta, pose_before, before, after):
        row = {"joint": joint, "delta": round(delta, 2),
               "pose": {j: round(float(pose_before[j]), 2)
                        for j in poses.JOINTS},
               "light": round(float(before.mean()), 1),
               "orb": None, "jepa": None}
        try:
            reg = horizon_mod.register(before, after)
            row["orb"] = {"dx": round(reg["dx_px"], 1),
                          "dy": round(reg["dy_px"], 1),
                          "roll": round(reg["roll_deg"], 2),
                          "scale": round(reg["scale"], 4),
                          "inliers": reg["inliers"]}
        except horizon_mod.NotMeasurable:
            pass
        try:
            ga, gb = _jepa_grid(arm, before), _jepa_grid(arm, after)
            if ga is not None and gb is not None:
                sh = verify_mod.token_shift(ga, gb)
                h, w = before.shape[:2]
                tx, ty = w / float(ga.shape[1]), h / float(ga.shape[0])
                if sh["confident"]:
                    row["jepa"] = {"dx": round(sh["dx"] * tx, 1),
                                   "dy": round(sh["dy"] * ty, 1),
                                   "raw0": sh["raw0"]}
        except Exception:
            pass
        return row

    try:
        for joint, delta in trials:
            if arm.stop.is_set():
                break
            for to in (start[joint] + delta, start[joint]):
                pose_before = arm.snapshot()
                _settle(latest)
                before, _ = _frame(latest)
                go(joint, to)
                _settle(latest)
                after, _ = _frame(latest)
                if before is None or after is None:
                    continue
                rows.append(measure(joint, to - pose_before[joint],
                                    pose_before, before, after))
    finally:
        arrive(arm, start)        # the same view it started from
    if save:
        try:
            d = os.path.join(os.environ.get("USERPROFILE", "."),
                             "avi-remote")
            with open(os.path.join(d, "babble.jsonl"), "a") as f:
                for r in rows:
                    f.write(json.dumps(dict(r, ts=round(time.time(), 1),
                                            seed=seed)) + "\n")
        except Exception as exc:
            arm.note(f"babble: could not save rows: {exc!r}")
    out = {"rows": rows, "seed": seed,
           "compare": {k: selfmodel_mod.compare(rows, model, which=k)
                       for k in ("orb", "jepa")}}
    arm.note("babbling done: " + "; ".join(
        f"{j}: {v}" for j, v in out["compare"]["orb"]["verdict"].items()))
    return out


def arrive(arm, pose):
    """Put the arm at `pose` with each joint's last approach from its
    ARRIVE side, after a run-up past it (motion/backlash.py): the same
    pose, the same view, every time. Waits until it is there."""
    here = arm.snapshot()
    pre = {}
    for j, deg in pose.items():
        p = backlash_mod.run_up(j, deg, arm.config.soft_limits(j))
        if p is not None:
            pre[j] = p
    if pre:
        arm.set_pose(dict(pose, **pre))
        time.sleep(arrival_s(arm, here))
        here = arm.snapshot()
    arm.set_pose(pose)
    slack = getattr(arm, "yaw_slack", None)
    if "base_yaw" in pose and slack is not None:
        slack.command(pre.get("base_yaw"), pose["base_yaw"])
    time.sleep(arrival_s(arm, here))


def nudge_arm(arm, direction, degrees, settle=0.6):
    """The move "look a bit left/right/up/down" makes. Base turns end going
    up (backlash); +base_yaw turns right, +wrist tilts up."""
    here = arm.snapshot()
    d = float(degrees)
    if direction in ("left", "right"):
        _yaw_to(arm, here["base_yaw"] + (d if direction == "right" else -d),
                settle)
    else:
        arm.set("wrist", here["wrist"] + (d if direction == "up" else -d))


def find_him(arm, latest, after=0.0):
    """Where he is in the picture now, as (x, y, width, height) in pixels with (x, y) the
    point to centre, or None. His face first: it's what to look at, and the face model
    finds one cut off at the edge of the picture, where the person detector didn't ("look
    at me: nobody in frame" while he sat low in it, 2026-11-03). Then a person, with a
    lower bar than before, aimed at the top of the box."""
    frame, _ = _frame(latest)
    if frame is None:
        return None
    h, w = frame.shape[:2]
    loop = getattr(arm, "senses", None)
    obs = getattr(loop, "last_obs", None)
    # A face seen before the arm last moved is where he WAS in the picture.
    if (obs is not None and obs.faces and obs.ts > after
            and time.time() - obs.ts < FACE_FRESH_S):
        f = max(obs.faces, key=lambda f: (f.box[2] * f.box[3]) if f.box else 0)
        if f.box:
            return f.box[0] * w, f.box[1] * h, w, h
    arm.get_detector()
    people = [d for d in arm.detector.everything(frame, min_conf=FIND_MIN_CONF)
              if d["label"] == "person"]
    if people:
        p = max(people, key=lambda d: d["w"] * d["h"])
        # Faces sit in the top part of a person box, and a box cut off by the bottom
        # of the picture has its top nearest his head.
        return p["cx"], p["cy"] - p["h"] * 0.3, w, h
    return None


def _offset_deg(arm, x, y, w, h):
    """(right, up) in degrees from the middle of the picture to (x, y)."""
    view = getattr(arm.roommap, "view", None)
    here = arm.snapshot()
    if view is not None:
        sx, sy = view.width / float(w), view.height / float(h)
        az0, el0 = view.direction(view.width / 2.0, view.height / 2.0, here["base_yaw"], here["wrist"])
        az1, el1 = view.direction(x * sx, y * sy, here["base_yaw"], here["wrist"])
        return (az1 - az0 + 180.0) % 360.0 - 180.0, el1 - el0
    return (x / w - 0.5) * CAMERA_HFOV_DEG, (0.5 - y / h) * CAMERA_HFOV_DEG * h / w


def _aim_by_twin(arm, right, up):
    """Turn the camera by (right, up) degrees with the whole arm, chosen and rehearsed on
    the twin: for when the wrist alone can't tilt that far."""
    import numpy as np
    from avi_bot.motion import twin as twin_mod
    path = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote", "twin-map.npy")
    twin = twin_mod.load()
    if twin is None or not os.path.exists(path):
        return False
    model, here = body_mod.load(), arm.snapshot()
    az = model.azimuth(here) + right
    el = aim_tilt_mod.elevation(model, here) + up
    pose = twin.aim(np.load(path), az, el, near=here)
    if pose is None:
        return False
    pose.pop("elevation", None)
    target = dict(here, **pose)
    if not arm.twin_allows(here, target):
        return False
    before = dict(here)
    arm.set_pose(target)
    time.sleep(arrival_s(arm, before))
    return True


def centre_on_him(arm, latest, tries=3, near=None):
    """Find him and bring him to the middle of the picture, looking again after each
    move until he's there. Returns (found, how)."""
    near = FACING_FRACTION if near is None else near
    moved_at = 0.0
    for attempt in range(tries):
        got = find_him(arm, latest, after=moved_at)
        if got is None:
            return attempt > 0, "lost him while centring" if attempt else "not in the picture"
        x, y, w, h = got
        if abs(x - w / 2) < near * w and abs(y - FACE_AT_Y * h) < near * h:
            return True, "centred on him"
        # His face goes a little above the middle, not in it: centred, his hair filled
        # the top and he looked low (he asked, 2026-11-03). Aiming at a point below his
        # face by the same amount puts the face there.
        y = y + (0.5 - FACE_AT_Y) * h
        here = arm.snapshot()
        yaw, wrist = None, None
        view = getattr(arm.roommap, "view", None)
        if view is not None:
            sx, sy = view.width / float(w), view.height / float(h)
            yaw, wrist = view.recentre(x * sx, y * sy, here["base_yaw"], here["wrist"])
        lo, hi = arm.config.soft_limits("wrist")
        if wrist is not None and lo <= wrist <= hi:
            # The wrist can do it: the quick way.
            ylo, yhi = arm.config.soft_limits("base_yaw")
            target = dict(here, base_yaw=max(ylo, min(yhi, yaw)), wrist=wrist)
            if not arm.twin_allows(here, target):
                return False, "the twin said no to that turn"
            _yaw_to(arm, target["base_yaw"], 0.0)
            arm.set("wrist", wrist)
            time.sleep(arrival_s(arm, here, margin=0.3))
            moved_at = time.time()
        else:
            # Too far up or down for the wrist (he was low in the picture): the whole arm.
            right, up = _offset_deg(arm, x, y, w, h)
            if not _aim_by_twin(arm, right, up):
                return False, "couldn't tilt that far safely"
            moved_at = time.time()
    return True, "nearly centred"


def search_for_him(arm, latest):
    """Not in the picture: a short look around where he usually is, lower first. Never
    back to the seat pose, which turned it away from him."""
    start = arm.snapshot()
    lo, hi = arm.config.soft_limits("wrist")
    ylo, yhi = arm.config.soft_limits("base_yaw")
    for dyaw, dwrist in SEARCH_STEPS:
        target = dict(start, base_yaw=max(ylo, min(yhi, start["base_yaw"] + dyaw)),
                      wrist=max(lo, min(hi, start["wrist"] + dwrist)))
        if not arm.twin_allows(arm.snapshot(), target):
            continue
        before = arm.snapshot()
        _yaw_to(arm, target["base_yaw"], 0.0)
        arm.set("wrist", target["wrist"])
        time.sleep(arrival_s(arm, before, margin=0.6))
        _settle(latest, timeout=SWEEP_SETTLE_S)
        if find_him(arm, latest, after=time.time() - 0.2) is not None:
            return True
    before = arm.snapshot()
    _yaw_to(arm, start["base_yaw"], 0.0)
    arm.set("wrist", start["wrist"])
    time.sleep(arrival_s(arm, before, margin=0.2))
    return False


def load_room_meta():
    try:
        with open(os.path.join(ROOM_DIR, "scan.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def go_to_aim(arm, latest, aim):
    """Turn to a pose the room model kept for a thing. False if the twin says no."""
    here = arm.snapshot()
    target = dict(here, **{j: float(aim[j]) for j in poses.JOINTS if j in aim})
    if not arm.twin_allows(here, target):
        return False
    arm.hold(LOOK_HOLD_S + 10.0)
    arm.set_pose(target)
    time.sleep(arrival_s(arm, here, margin=0.4))
    _settle(latest, timeout=SWEEP_SETTLE_S)
    return True


ROOM_ASK = ("This photo is what my camera sees right now. Find every object and piece of "
            "furniture in it. Reply with JSON only, a list like "
            '[{"label": "bed", "bbox_2d": [x1, y1, x2, y2]}], coordinates from 0 to 1000.')
PEOPLE_WORDS = re.compile(r"\b(person|man|woman|boy|girl|people|face|human|child|kid)\b")


def room_group(joints):
    """Which of the scan's arm shapes a pose is nearest, for its tilt correction."""
    taught = load_taught() or {}
    best, far = 0, float("inf")
    for g, (name, *_) in enumerate(ROOM_SHAPES):
        shape = taught.get(name) or poses.POSES.get(name)
        if not shape:
            continue
        d = abs(float(shape["shoulder"]) - float(joints["shoulder"])) + \
            abs(float(shape["elbow"]) - float(joints["elbow"]))
        if d < far:
            best, far = g, d
    return best


def room_hfov():
    return 2.0 * math.degrees(math.atan(640.0 / ROOM_FOCAL_PX))


def _stop_view(arm, latest, model, joints, ask=True):
    """At a still stop: the picture, its depth, the lens and look direction, and what
    the vision model boxes in it. Everything the room model needs from one look."""
    import cv2
    import numpy as np
    frame, _ = _frame(latest)
    if frame is None:
        return None
    h, w = frame.shape[:2]
    depth = arm.depth_of(frame)
    boxes = []
    if ask:
        with arm._vlm_lock:
            arm._load_vlm()
            text = arm.vlm.ask(ROOM_ASK, frame, max_new_tokens=700)
        boxes = [b for b in room3d_mod.parse_boxes(text, w, h)
                 if not PEOPLE_WORDS.search(b["label"])]
    gw, gh = room3d_mod.GRID
    return {"joints": dict(joints), "lens": model.points(joints)["lens"],
            "az": model.azimuth(joints), "el": aim_tilt_mod.elevation(model, joints),
            "focal": ROOM_FOCAL_PX * w / 1280.0, "size": (w, h),
            "depth": depth.astype(np.float16),
            "small": cv2.resize(depth, (gw, gh), interpolation=cv2.INTER_AREA),
            "colour": cv2.resize(frame, (DENSE[0], DENSE[1]), interpolation=cv2.INTER_AREA),
            "jpg": cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes(),
            "boxes": boxes}


def _place(arm, v, cal, scale, floor_z=None, bend=None):
    """One look's points and things, with the scan's calibration and this look's depth
    scale and near-against-far correction: (points, colours, [(label, centre, aim, shape
    points)]). With the floor's height, a thing's points leave the floor out."""
    import cv2
    import numpy as np
    de = (cal.get("group_offsets") or {}).get(str(v.get("group", 0)), cal["elevation_offset"])
    gain = cal["yaw_gain"]
    az, el = v["az"] * gain, v["el"] + de
    w, h = v["size"]
    depth = room3d_mod.bend(v["depth"].astype(np.float32) * scale, bend)
    dense = cv2.resize(depth, DENSE, interpolation=cv2.INTER_AREA)
    ok = room3d_mod.steady(dense) & (dense > 0.15) & (dense < room3d_mod.MAX_DEPTH_M)
    vv, uu = np.nonzero(ok)
    f = v["focal"] * DENSE[0] / float(w)
    pts = np.asarray(v["lens"])[None, :] + dense[vv, uu][:, None] * room3d_mod.rays(
        az, el, f, DENSE[0], DENSE[1], uu + 0.5, vv + 0.5)
    cols = v["colour"][vv, uu][:, ::-1]
    things = []
    okfull = room3d_mod.steady(depth)
    view = getattr(arm.roommap, "view", None)
    for b in (v["boxes"] if cal.get("boxes", True) else []):
        bp = room3d_mod.box_points(depth, v["lens"], az, el, v["focal"], b["box"], ok=okfull,
                                   floor_z=floor_z)
        if len(bp) < 8:
            continue
        centre = [round(float(c), 3) for c in np.median(bp, axis=0)]
        aim = dict(v["joints"])
        if view is not None:
            cx, cy = (b["box"][0] + b["box"][2]) / 2, (b["box"][1] + b["box"][3]) / 2
            aim["base_yaw"], aim["wrist"] = view.recentre(
                cx * view.width / w, cy * view.height / h, aim["base_yaw"], aim["wrist"])
        things.append((b["label"], centre, {j: round(float(x), 1) for j, x in aim.items()}, bp))
    return pts, cols, things


def scan_room(arm, latest, why=""):
    """Turn through the whole room and build its 3D model (perception/room3d.py).
    At each still stop: the picture's metric depth, and the vision model's boxes. Then
    the camera's real tilt and each picture's depth scale are worked out from where the
    overlapping pictures agree, and only then is anything placed: 60% accurate, he
    said of the first version (2026-11-06), which trusted the body model's tilt and the
    wrong focal length. Things become shapes from their own points. Quiet while it
    runs. Saved on the robot only: it's a picture of his room."""
    import numpy as np
    locked = None
    if not arm.survey_lock.acquire(blocking=False):
        return {"error": "the arm is busy with a survey or a scan"}
    arm.scanning = True
    started = time.time()
    start = arm.snapshot()
    try:
        arm.note(f"room scan: starting ({why})")
        taught = load_taught() or {}
        wlo, whi = arm.config.soft_limits("wrist")
        stops = []
        # Two heights: the second lens position, about 12 cm from the first, is what
        # lets the views check the depth model's metres (he chose this, 2026-11-06).
        for group, (name, rows, ask) in enumerate(ROOM_SHAPES):
            shape = taught.get(name) or poses.POSES.get(name) or start
            base = {j: float(shape[j]) for j in poses.JOINTS}
            wrists = sorted({round(max(wlo, min(whi, base["wrist"] + d)), 1) for d in rows})
            stops += [(group, base, yaw, wrist, ask) for yaw, wrist in room3d_mod.plan(
                arm.config.soft_limits("base_yaw"), wrists, room_hfov() * ROOM_STEP_FRACTION)]
        model = body_mod.load()
        views = []
        locked = lock_camera(arm, latest, stops[len(stops) // 2] if stops else None)
        for group, base, yaw, wrist, ask in stops:
            if arm.engine.held():
                arm.note("room scan: stopped by him")
                break
            if arm.wake_alarm().due():
                arm.note("room scan: stopped for his alarm")
                break
            arm.hold(SWEEP_HOLD_S)
            here = arm.snapshot()
            target = dict(base, base_yaw=yaw, wrist=wrist)
            if not arm.twin_allows(here, target):
                continue
            arm.set_pose(target)
            time.sleep(arrival_s(arm, here, margin=0.6))
            _settle(latest, timeout=SWEEP_SETTLE_S)
            v = _stop_view(arm, latest, model, arm.snapshot(), ask=ask)
            if v is not None:
                v["group"] = group
                views.append(v)
        unlock_camera(arm, latest, locked)
        locked = None
        if len(views) < 4:
            arm.note(f"room scan: only {len(views)} views, kept the old model")
            return {"error": "too few views"}
        kept = save_photos(views)
        arm.note(f"room scan: {kept} photos saved, repeats and dark ones left out")
        save_views(views)
        out = build_room(arm, views, why, started, len(stops))
        return out
    except Exception as exc:
        import traceback
        arm.note(f"room scan failed: {exc!r}")
        log(traceback.format_exc())
        return {"error": repr(exc)}
    finally:
        if locked:
            unlock_camera(arm, latest, locked)
        try:
            here = arm.snapshot()
            if arm.twin_allows(here, start):
                arm.set_pose(start)
                time.sleep(arrival_s(arm, here, margin=0.3))
        finally:
            arm.scanning = False
            arm.survey_lock.release()


# Locked for a scan, so every photo has the same exposure, focus and colour (his ask,
# 2026-11-06: "lock camera focus and exposure"). DirectShow: 0 holds the current value,
# 1 hands it back to the camera.
CAMERA_LOCKS = (("exposure", "CAP_PROP_AUTO_EXPOSURE"), ("focus", "CAP_PROP_AUTOFOCUS"),
                ("white balance", "CAP_PROP_AUTO_WB"))
LOCK_BRIGHTNESS = (0.75, 1.33)   # a lock that changes the picture this much is undone


def _brightness(latest):
    frame, _ = _frame(latest)
    return None if frame is None else float(frame.mean())


def lock_camera(arm, latest, stop=None):
    """Meter at a middle stop, then hold exposure, focus and white balance. Returns what
    was locked, for unlock_camera. A camera that ignores it, or whose picture jumps when
    locked, is left on auto: a scan of dark photos is worse than one of uneven ones."""
    import cv2
    if stop is not None:
        group, base, yaw, wrist = stop[:4]
        here, target = arm.snapshot(), dict(base, base_yaw=yaw, wrist=wrist)
        if arm.twin_allows(here, target):
            arm.set_pose(target)
            time.sleep(arrival_s(arm, here, margin=0.6) + 1.5)    # auto settles here
    before = _brightness(latest)

    def hold(cap):
        return {name: bool(cap.set(getattr(cv2, prop), 0)) for name, prop in CAMERA_LOCKS}

    done = latest.on_camera(hold) if hasattr(latest, "on_camera") else None
    if not isinstance(done, dict) or "error" in done or not any(done.values()):
        arm.note(f"room scan: the camera can't lock ({done}); photos stay on auto")
        return None
    time.sleep(1.0)
    after = _brightness(latest)
    if before and after and not LOCK_BRIGHTNESS[0] <= after / before <= LOCK_BRIGHTNESS[1]:
        unlock_camera(arm, latest, done)
        arm.note(f"room scan: locking changed the picture ({before:.0f} -> {after:.0f}); "
                 "photos stay on auto")
        return None
    arm.note("room scan: camera locked: " + ", ".join(k for k, v in done.items() if v))
    return done


def unlock_camera(arm, latest, locked):
    import cv2
    if not locked:
        return

    def free(cap):
        return {name: bool(cap.set(getattr(cv2, prop), 1)) for name, prop in CAMERA_LOCKS
                if locked.get(name)}

    latest.on_camera(free)


def save_photos(views):
    """Each stop's full picture, for him to hand to another 3D tool (2026-11-06: "export
    all the photos ... cut out repeats"). A stop that looks like one already kept, or is
    too dark to show anything, is left out. Takes the pictures out of the views, so
    views.pkl stays small. Only the latest scan's photos are kept, on the robot."""
    import shutil
    import cv2
    import numpy as np
    folder = os.path.join(ROOM_DIR, "photos")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)
    jpgs = [v.pop("jpg", None) for v in views]
    thumbs = [None if j is None else cv2.resize(cv2.imdecode(
        np.frombuffer(j, np.uint8), cv2.IMREAD_GRAYSCALE), room3d_mod.PHOTO_THUMB,
        interpolation=cv2.INTER_AREA) for j in jpgs]
    keep = room3d_mod.distinct_photos(thumbs)
    for n, k in enumerate(keep, 1):
        with open(os.path.join(folder, f"room_{n:02d}.jpg"), "wb") as f:
            f.write(jpgs[k])
    return len(keep)


def save_views(views):
    """What a scan captured, so the model can be rebuilt without moving the arm again."""
    import pickle
    os.makedirs(ROOM_DIR, exist_ok=True)
    with open(os.path.join(ROOM_DIR, "views.pkl"), "wb") as f:
        pickle.dump(views, f, protocol=4)


def load_views():
    import pickle
    with open(os.path.join(ROOM_DIR, "views.pkl"), "rb") as f:
        return pickle.load(f)


def build_room(arm, views, why, started=None, n_stops=None, scan_id=None):
    """From a scan's views to the model: calibrate, place points and things, combine
    with every earlier scan's dots, save. Dots only: he found every kind of surface built
    from them worse than the dots (2026-11-07). Separate from the capture so a fix can be
    rebuilt from the same views."""
    import numpy as np
    started = time.time() if started is None else started
    scan_id = scan_id or _views_id()
    rviews = [room3d_mod.View(v["small"], v["lens"], v["az"], v["el"], v["focal"],
                              v["size"], group=v.get("group", 0)) for v in views]
    calib = room3d_mod.calibrate(rviews, room_hfov())
    dropped = 0
    close = None
    if not room3d_mod.heights_agree(calib):
        # Its dots are still kept, as their own set: lined up by shape when the sets are
        # combined, and left out if they don't fit even then.
        cal_all = {"elevation_offset": calib["elevation_offset"], "yaw_gain": calib["yaw_gain"],
                   "group_offsets": {str(g): o for g, o in calib["group_offsets"].items()},
                   "boxes": False}
        cvox = room3d_mod.Voxels()
        for v, sc in zip(views, calib["scales"]):
            if v.get("group", 0) != 0:
                cvox.add(*_place(arm, v, cal_all, sc)[:2])
        close = cvox.arrays()
        # The second height's views don't fit the first: the body model has its camera
        # wrong there. A model from the first height alone is better than a blurred one.
        keep = [k for k, rv in enumerate(rviews) if rv.group == 0]
        dropped = len(views) - len(keep)
        arm.note(f"room scan: the second height disagrees ({calib['mismatch_cross']:.2f} vs "
                 f"{calib['mismatch_within']:.2f}); building from the first alone")
        views, rviews = [views[k] for k in keep], [rviews[k] for k in keep]
        calib = room3d_mod.calibrate(rviews, room_hfov())
    scales, gain = calib["scales"], calib["yaw_gain"]
    # Near against far, per view: what smeared everything close to it (2026-11-06).
    bends = room3d_mod.depth_bends(rviews, room_hfov(), calib["group_offsets"], gain, scales)
    bviews = [room3d_mod.bent_view(rv, sc, b) for rv, sc, b in zip(rviews, scales, bends)]
    calib["mismatch_after"] = min(calib["mismatch_after"], room3d_mod.mismatch(
        bviews, room3d_mod._pairs(bviews, room_hfov()), calib["group_offsets"], None, gain))
    before, after = calib["mismatch_before"], calib["mismatch_after"]
    cal = {"elevation_offset": calib["elevation_offset"], "yaw_gain": gain,
           "focal_px": ROOM_FOCAL_PX,
           "group_offsets": {str(g): round(o, 2) for g, o in calib["group_offsets"].items()},
           "metric": round(calib["metric"], 3),
           "mismatch_before": round(before, 4), "mismatch_after": round(after, 4),
           "dropped_views": dropped}
    vox, things = room3d_mod.Voxels(), room3d_mod.Things()
    for v, sc, b in zip(views, scales, bends):
        pts, cols, _ = _place(arm, v, dict(cal, boxes=False), sc, bend=b)
        vox.add(pts, cols)
    points, colours = vox.arrays()
    cal["floor_z"] = room3d_mod.floor_height(points)
    for v, sc, b in zip(views, scales, bends):
        for label, centre, aim, bp in _place(arm, v, cal, sc, cal["floor_z"], bend=b)[2]:
            things.seen(label, centre, aim, points=bp)
    planes = room3d_mod.room_planes(points, origin=(0.0, 0.0, 0.25))
    cal["planes"] = [f"{pl['kind']} ({pl['points']} points)" for pl in planes]
    things.tidy(planes, ROOM_SURE_AFTER_SCAN)
    archive_dots(f"scan_{scan_id}", points, colours)
    if close is not None and len(close[0]):
        archive_dots(f"scan_{scan_id}_close", *close)
    sets = load_dot_sets(first=f"scan_{scan_id}")
    points, colours, merged = room3d_mod.merge_dots(sets)
    cal["combined"] = [list(m) for m in merged]
    arm.note("room scan: combined dots: " + "; ".join(
        f"{n} {how}" + (f" ({b:.2f} -> {a:.2f} m)" if how != "base" else "")
        for n, how, b, a in merged))
    save_room(points, colours, things, dict(
        cal, started=started, ended=time.time(), stops=n_stops or len(views),
        done=len(views), points=int(len(points)), things=len(things.words(999)), why=why,
        near_bend=[round(float(bends[:, 0].min()), 3), round(float(bends[:, 0].max()), 3)],
        scale_range=[round(min(scales), 3), round(max(scales), 3)]))
    arm.room_live = None
    arm.note(f"room scan: {len(views)}/{n_stops or len(views)} stops, {len(points)} points, "
             f"{len(things.words(999))} things in {time.time() - started:.0f} s; tilt "
             f"{cal['group_offsets']} deg, yaw x{gain:.3f}, metres x{calib['metric']:.2f}, "
             f"mismatch {before:.3f} -> {after:.3f}")
    arm.bus.publish("room_scanned", {"things": things.words(25),
                                     "stops": f"{len(views)}/{n_stops or len(views)}"})
    return {"done": len(views), "calibration": cal}


DOTS_DIR = os.path.join(ROOM_DIR, "dots")


def _views_id():
    """A scan's name, from when its views were saved: a rebuild of the same views keeps
    the same name, so it replaces its own dots rather than adding a copy."""
    try:
        return time.strftime("%Y%m%d-%H%M%S", time.localtime(
            os.path.getmtime(os.path.join(ROOM_DIR, "views.pkl"))))
    except OSError:
        return time.strftime("%Y%m%d-%H%M%S")


def archive_dots(name, points, colours):
    """One scan's dots, kept for good (he asked for every scan's dots, combined)."""
    import numpy as np
    os.makedirs(DOTS_DIR, exist_ok=True)
    np.savez_compressed(os.path.join(DOTS_DIR, name + ".npz"),
                        points=np.asarray(points, np.float32), colors=np.asarray(colours, np.uint8))


def load_dot_sets(first=None):
    """[(name, points, colours)]: `first`, then the rest newest first."""
    import numpy as np
    try:
        names = sorted((f[:-4] for f in os.listdir(DOTS_DIR) if f.endswith(".npz")), reverse=True)
    except OSError:
        return []
    if first in names:
        names.remove(first)
        names.insert(0, first)
    out = []
    for n in names:
        try:
            d = np.load(os.path.join(DOTS_DIR, n + ".npz"))
            out.append((n, d["points"], d["colors"]))
        except (OSError, ValueError, KeyError):
            continue
    return out


def save_room(points, colours, things, meta):
    import numpy as np
    os.makedirs(ROOM_DIR, exist_ok=True)
    np.savez_compressed(os.path.join(ROOM_DIR, "points.npz"), points=points, colors=colours)
    with open(os.path.join(ROOM_DIR, "things.json"), "w", encoding="utf-8") as f:
        json.dump(things.rows, f)
    if meta is not None:
        with open(os.path.join(ROOM_DIR, "scan.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)


def room_update(arm, v):
    """The live correction (he asked, 2026-11-06): a look V took for its own reasons,
    with the scan's calibration, fixes the model where it looked. Things seen again
    move to where they are now; things that should have been in view and weren't are
    missed, and gone after two; the points in view are replaced, so a moved chair
    doesn't leave a ghost. This look's depth scale comes from the model it agrees with."""
    import numpy as np
    meta = load_room_meta()
    if not meta or "elevation_offset" not in meta:
        return None
    d = np.load(os.path.join(ROOM_DIR, "points.npz"))
    old_p, old_c = d["points"].astype(np.float64), d["colors"]
    things = arm.room_things()
    cal = meta
    w, h = v["size"]
    de = (cal.get("group_offsets") or {}).get(str(v.get("group", 0)), cal["elevation_offset"])
    rv = room3d_mod.View(v["small"], v["lens"], v["az"] * cal["yaw_gain"],
                         v["el"] + de, v["focal"], v["size"])
    pu, pv, zf, inside = rv.project(old_p)
    scale = 1.0
    if inside.sum() > 200:
        val, good = rv.depth_at(pu[inside], pv[inside])
        if good.sum() > 200:
            scale = float(np.clip(np.median(zf[inside][good] / val[good]),
                                  *room3d_mod.SCALE_LIMIT))
    pts, cols, found = _place(arm, v, cal, scale, cal.get("floor_z"))
    # Carve: model points in view now in front of what the camera sees are gone.
    keep = np.ones(len(old_p), bool)
    if inside.any():
        val, good = rv.depth_at(pu[inside], pv[inside])
        idx = np.nonzero(inside)[0]
        freed = good & (zf[inside] < scale * val * (1.0 - CARVE_MARGIN))
        keep[idx[freed]] = False
    vox = room3d_mod.Voxels()
    vox.add(old_p[keep], old_c[keep].astype(np.float64))
    vox.add(pts, cols)
    p, c = vox.arrays(min_count=1)
    labels = []
    for label, centre, aim, bp in found:
        things.seen(label, centre, aim, points=bp)
        labels.append(label)

    def visible(where):
        a, b, z, ins = rv.project(np.asarray([where], float))
        if not ins[0]:
            return False
        val, good = rv.depth_at(a, b)
        return bool(good[0] and z[0] <= scale * val[0] * 1.1)   # not hidden behind something
    things.looked(visible, labels)
    save_room(p, c, things, None)
    return {"seen": labels, "scale": round(scale, 3), "points": int(len(p))}


def _finite(x):
    """JSON a browser can read: an infinity or NaN in the scan's notes left the room page
    stuck on "loading" (2026-11-07)."""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    return x


_MEM_BASE = {}


MEMORY_WARN_GB = 12.0             # warm body ~9.5 GB; past this, something grows
REFRESH_CHECK_S = 300.0


def too_big(private_gb):
    return private_gb > MEMORY_WARN_GB


def debug_mem(start=False, reset=False):
    """Where the body's memory goes, to find what grows while he talks (2026-11-08: about
    14 MB a heard line, though hearing, the detector and speech recognition each hold flat
    on their own). Off until started; then Python allocations since the start, by line,
    and object counts by type compared with the last look."""
    import collections
    import gc
    import tracemalloc
    if start and not tracemalloc.is_tracing():
        tracemalloc.start(8)
        _MEM_BASE.clear()
    out = {"tracing": tracemalloc.is_tracing()}
    if tracemalloc.is_tracing():
        snap = tracemalloc.take_snapshot().filter_traces(
            [tracemalloc.Filter(False, tracemalloc.__file__)])
        top = snap.statistics("traceback")[:12]
        out["top"] = [{"mb": round(st.size / 1e6, 2), "count": st.count,
                       "where": [f"{f.filename.split('avi')[-1]}:{f.lineno}"
                                 for f in st.traceback[-4:]]} for st in top]
        cur, peak = tracemalloc.get_traced_memory()
        out["traced_mb"], out["peak_mb"] = round(cur / 1e6, 1), round(peak / 1e6, 1)
    counts = collections.Counter(type(o).__name__ for o in gc.get_objects())
    grew = {k: v - _MEM_BASE.get(k, 0) for k, v in counts.items()}
    out["objects_grew"] = dict(sorted(((k, v) for k, v in grew.items() if v > 0),
                                      key=lambda kv: -kv[1])[:15])
    if reset or not _MEM_BASE:
        _MEM_BASE.clear()
        _MEM_BASE.update(counts)
    return out


def room_json():
    """The model's words for the page: things and the scan's notes (finite, so a browser
    can read them). The dots come separately, in room_bin."""
    try:
        with open(os.path.join(ROOM_DIR, "things.json"), encoding="utf-8") as f:
            things = room3d_mod.Things(json.load(f)).sure()
    except (OSError, ValueError):
        things = []
    return {"things": [{"label": r["label"], "where": r["where"], "shape": r.get("shape"),
                        "last_seen": r["last_seen"]} for r in things],
            "scan": _finite(load_room_meta())}


def room_bin():
    """The model for the page in one binary: a uint32 length, that much JSON (room_json
    plus the dot count, padded to 4 bytes), then the dots as int16 millimetres (x, y, z,
    z up) and their colours as bytes. 27 MB of JSON numbers took seconds to load and parse;
    this is a quarter of that (2026-11-07)."""
    import numpy as np
    try:
        d = np.load(os.path.join(ROOM_DIR, "points.npz"))
        pts, cols = np.asarray(d["points"], float), np.asarray(d["colors"], np.uint8)
    except (OSError, KeyError, ValueError):
        pts, cols = np.zeros((0, 3)), np.zeros((0, 3), np.uint8)
    ok = np.all(np.abs(pts) < 32.0, axis=1)
    pts, cols = pts[ok], cols[ok]
    head = json.dumps(dict(room_json(), n=int(len(pts))), allow_nan=False).encode("utf-8")
    head += b" " * (-len(head) % 4)
    return (np.array([len(head)], "<u4").tobytes() + head
            + np.round(pts * 1000.0).astype("<i2").tobytes() + cols.tobytes())


def sweep_plan(start_yaw, start_wrist, yaw_range, wrist_range, step, rows=None):
    """Where to stop on a look all the way round: the view it has first, then yaw stops
    `step` apart across the whole range, nearest first, one row per wrist offset (level,
    then lower for a bed or the floor). Stops closer than a third of a step to one
    already planned are dropped."""
    rows = SWEEP_ROWS if rows is None else rows
    ylo, yhi = yaw_range
    wlo, whi = wrist_range
    n = max(1, int(math.ceil((yhi - ylo) / step)))
    yaws = [ylo + i * (yhi - ylo) / n for i in range(n + 1)]
    out = []
    for dw in rows:
        wrist = max(wlo, min(whi, start_wrist + dw))
        row = [start_yaw] + sorted(yaws, key=lambda y: abs(y - start_yaw))
        for yaw in row:
            if all(abs(yaw - y) >= step / 3 or abs(wrist - w) > 0.5 for y, w in out):
                out.append((round(yaw, 1), round(wrist, 1)))
    return out


def parse_where(text):
    """The vision model's answer to "is there a X, and where": left, center, right, or
    None for no."""
    t = re.sub(r"[^a-z' ]", " ", (text or "").lower()).strip()
    if not t or re.match(r"(no|none|nothing|not|there is no|there's no|i (don't|do not|can't|"
                         r"cannot) see)\b", t):
        return None
    for word, where in (("left", "left"), ("right", "right"), ("center", "center"),
                        ("centre", "center"), ("middle", "center")):
        if re.search(rf"\b{word}\b", t):
            return where
    return "center" if t.startswith("yes") else None


def is_person(thing):
    t = re.sub(r"^(the|a|an|my)\s+", "", (thing or "").strip().lower())
    return t in ("me", "him", "her", "shaurya", "you", "person", "someone", "somebody",
                 "anyone", "people", "a person", "my face", "face", "here", "over here")


def _hfov(arm):
    right, _ = _offset_deg(arm, 1280.0, 360.0, 1280.0, 720.0)
    return 2.0 * abs(right) or CAMERA_HFOV_DEG


def _turn_toward(arm, x, y, w, h, latest=None):
    """Bring picture point (x, y) to the middle with base yaw only. False if the twin
    says no."""
    here = arm.snapshot()
    view = getattr(arm.roommap, "view", None)
    if view is not None:
        sx, sy = view.width / float(w), view.height / float(h)
        yaw, _ = view.recentre(x * sx, y * sy, here["base_yaw"], here["wrist"])
    else:
        yaw = here["base_yaw"] + _offset_deg(arm, x, y, w, h)[0]
    ylo, yhi = arm.config.soft_limits("base_yaw")
    target = dict(here, base_yaw=max(ylo, min(yhi, yaw)))
    if not arm.twin_allows(here, target):
        return False
    _yaw_to(arm, target["base_yaw"], 0.0)
    time.sleep(arrival_s(arm, here, margin=0.3))
    if latest is not None:
        _settle(latest, timeout=SWEEP_SETTLE_S)
    return True


def vlm_where(arm, latest, thing):
    """Ask the local vision model whether `thing` is in the picture now, and where:
    "left", "center", "right" or None. It knows far more things than the detector,
    a bed, a door, a poster, his shoes."""
    frame, _ = _frame(latest)
    if frame is None:
        return None
    thing = re.sub(r"[^\w '-]", "", str(thing))[:60]
    with arm._vlm_lock:
        arm._load_vlm()
        text = arm.vlm.ask(
            "This photo is what my camera sees right now. Is there a " + thing + " anywhere "
            "in it? If not, answer exactly: no. If there is, answer with only where it is "
            "in the photo: left, center or right.", frame)
    return parse_where(text)


def vlm_sure(arm, latest, thing):
    """Is `thing` in the middle of the picture now? Only a clear yes counts."""
    frame, _ = _frame(latest)
    if frame is None:
        return False
    thing = re.sub(r"[^\w '-]", "", str(thing))[:60]
    with arm._vlm_lock:
        arm._load_vlm()
        yes, margin = arm.vlm.yes_no(
            "This photo is what my camera sees right now. Is there a " + thing + " in the "
            "middle of it? Answer yes or no.", frame)
    return bool(yes and margin >= SURE_MARGIN)


def _found_here(arm, latest, thing, person, want, arrived):
    """Is it in the settled picture at this stop? Centres it if so."""
    if person:
        if find_him(arm, latest, after=arrived) is not None:
            centre_on_him(arm, latest)
            return "seen"
    elif want is not None:
        got = steady_detections(arm, latest)
        if got is not None:
            kept, w, h, _ = got
            hit = look_check_mod.best(kept, want)
            if hit is not None:
                centre_on(arm, hit["cx"], hit["cy"], w, h)
                return "seen"
    where = vlm_where(arm, latest, "person" if person else thing)
    if where is None:
        return None
    if where != "center":
        frame, _ = _frame(latest)
        h, w = frame.shape[:2] if frame is not None else (720, 1280)
        _turn_toward(arm, w / 6.0 if where == "left" else w * 5 / 6.0, h / 2.0, w, h, latest)
    # A second look where it turned, a plain yes or no with how sure it is: asked the
    # same way again, the small model "found" his bed in his desk (2026-11-05).
    if not vlm_sure(arm, latest, "person" if person else thing):
        return None
    if person:
        centre_on_him(arm, latest)
    return "seen by the vision model"


def search_for(arm, latest, thing):
    """Look all the way round, slowly, for anything at all. At each stop the arm
    arrives, the picture is let go still, and it's checked before moving on: a quick
    look-around read three frames mid-turn, recognised nothing, and stopped facing the
    door and the wall (he asked for this, 2026-11-05). It stops on the thing, centred,
    or goes back where it started. Returns (found, how)."""
    person = is_person(thing)
    want = None if person else _detectable(thing)
    start = arm.snapshot()
    stops = sweep_plan(start["base_yaw"], start["wrist"],
                       arm.config.soft_limits("base_yaw"), arm.config.soft_limits("wrist"),
                       _hfov(arm) * SWEEP_STEP_FRACTION)
    arm.hold(SWEEP_HOLD_S)
    for i, (yaw, wrist) in enumerate(stops):
        if arm.engine.held() and i:
            break                                       # his stop
        here = arm.snapshot()
        if abs(here["base_yaw"] - yaw) > 0.5 or abs(here["wrist"] - wrist) > 0.5:
            target = dict(here, base_yaw=yaw, wrist=wrist)
            if not arm.twin_allows(here, target):
                continue
            _yaw_to(arm, yaw, 0.0)
            arm.set("wrist", wrist)
            time.sleep(arrival_s(arm, here, margin=0.3))
        _settle(latest, timeout=SWEEP_SETTLE_S)
        how = _found_here(arm, latest, thing, person, want, time.time())
        if how:
            arm.hold(LOOK_HOLD_S)
            if hasattr(arm, "room_watch"):
                arm.room_watch(f"found {thing}")
            return True, f"{how} at stop {i + 1} of {len(stops)}"
    here = arm.snapshot()
    if arm.twin_allows(here, start):
        _yaw_to(arm, start["base_yaw"], 0.0)
        arm.set("wrist", start["wrist"])
        time.sleep(arrival_s(arm, here, margin=0.2))
    return False, f"not in any of {len(stops)} places, back where it started"


def look_around_slowly(arm, latest, count=3):
    """Left, ahead and right, each looked at properly by the vision model once the
    picture is still, then back. What it saw, in its own words."""
    start = arm.snapshot()
    ylo, yhi = arm.config.soft_limits("base_yaw")
    off = _hfov(arm) * 0.6
    arm.hold(SWEEP_HOLD_S)
    seen = []
    for side, d in (("left", -off), ("ahead", 0.0), ("right", off)):
        here = arm.snapshot()
        target = dict(here, base_yaw=max(ylo, min(yhi, start["base_yaw"] + d)))
        if not arm.twin_allows(here, target):
            continue
        _yaw_to(arm, target["base_yaw"], 0.0)
        time.sleep(arrival_s(arm, here, margin=0.3))
        _settle(latest, timeout=SWEEP_SETTLE_S)
        frame, _ = _frame(latest)
        if frame is None:
            continue
        with arm._vlm_lock:
            arm._load_vlm()
            text = arm.vlm.ask("This photo is what my camera sees right now. Name the main "
                               f"things in it, up to {max(1, min(6, int(count or 3)))}, "
                               "in a few words, no sentence.", frame)
        seen.append(f"{side}: {text.strip()[:160]}")
    here = arm.snapshot()
    if arm.twin_allows(here, start):
        _yaw_to(arm, start["base_yaw"], 0.0)
        time.sleep(arrival_s(arm, here, margin=0.2))
    return seen


def look_at_person(arm, latest):
    """Find him in the picture and centre him, searching a little if he isn't in it.
    "look at me" used to give up on anyone low in the picture and go back to the seat
    pose, away from him (2026-11-03)."""
    arm.hold(LOOK_HOLD_S + 20.0)
    found, how = centre_on_him(arm, latest)
    if not found and search_for_him(arm, latest):
        found, how = centre_on_him(arm, latest)
        how = "found him looking around; " + how
    if not found:
        # Not near where it was looking (on his bed, 2026-11-05): all the way round.
        found, how = search_for(arm, latest, "person")
        how = "looked all the way round: " + how
    arm.note(f"look at me: {how}")
    if found:
        # A small move from where it now is: a pose here would turn it away again.
        arm.engine.push(gestures.beat(0.7))
    return {"looked": found, "how": how}


def _back_to_seat_later(arm, hold=LOOK_HOLD_S):
    """Return to the seat view after `hold` seconds -- unless something else
    moved the arm meanwhile, in which case that something is in charge."""
    if hasattr(arm, "hold"):
        arm.hold(hold + 5.0)       # the seat loop must not cut the look short
    looking_at = arm.snapshot()

    def later():
        time.sleep(hold)
        if arm.snapshot() != looking_at:
            return
        stays = getattr(arm, "stays_put", None)
        if callable(stays) and stays():
            return                 # he's around: it stays looking where it looked
        seat = (load_taught() or {}).get(arm.SEAT_VIEW)
        if seat:
            arm.set_pose({j: seat[j] for j in poses.JOINTS})
            arm.note(f"back to {arm.SEAT_VIEW} after looking")

    threading.Thread(target=later, name="back-to-seat", daemon=True).start()


def _search(arm, latest, name):
    """He asked for something the map does not know: look over the desk,
    then tell him what turned up. Runs in the background; a desk scan takes
    a couple of minutes."""
    def run():
        res = desk_scan(arm, latest)
        if res.get("error"):
            text = f"I couldn't look for your {name}: {res['error']}."
        else:
            label = roommap_mod.canonical_label(name)
            placed = [o for o in res.get("objects") or [] if "x" in o]
            hit = [o for o in res.get("objects") or [] if o["label"] == label]
            if hit:
                where = spatial_mod.describe(label, placed) or ""
                text = f"Found your {name}. {where}".strip()
            else:
                text = f"I looked over the desk; no {name}."
        host = getattr(arm, "brain_host", None)
        if host is not None:
            host.announce(text)
        arm.note(f"search for {name!r}: {text}")

    if arm.survey_lock.locked():
        return False
    threading.Thread(target=run, name="desk-search", daemon=True).start()
    return True


def find_object(arm, name, look=True, latest=None):
    """Where is it, from the room map -- and turn to look.

    The voice brain (avi_bot.main.Avi) is not wired to this process's arm in
    production; nothing constructs it with one. So this is the path on which
    "where's my pen" actually reaches the map built by the surveys. Map-only:
    this process has no sightings database, so a thing the map does not know
    is reported as unknown rather than guessed.
    """
    took = {}                          # phase -> seconds, for the log
    t_phase = time.time()
    if look and latest is not None and not _surveying(arm):
        # In the picture right now beats any memory of it: "look at the
        # mug" with the mug in view started a two-minute desk scan, because
        # the map had no mug (robot, 2026-10-08).
        here = live_look(arm, latest, name)
        took["live"] = time.time() - t_phase
        if here:
            _back_to_seat_later(arm)
            log(f"find {name!r}: in view now, centred")
            return {"say": "It's right in front of me.", "aim": None,
                    "moved": True, "in_view": True,
                    "known": [p.label for p, _ in arm.roommap.known()]}
    yaw_dpf, wrist_dpf = arm.frame_constants(arm.config)
    f = find_mod.Finder(None, yaw_dpf, wrist_deg_per_frame=wrist_dpf,
                        roommap=arm.roommap)
    text, _, _ = f.find(name)
    aim = f.aim(name)
    spot = None
    try:
        ts, objects = arm.desk.last()
        spot = spatial_mod.where_words(
            roommap_mod.canonical_label(name), objects or [],
            arm.lens_height_m(), time.time() - (ts or 0.0))
    except Exception as exc:                     # a layout is a bonus
        log(f"find: no layout ({exc!r})")
    if spot:
        # The scan's place, with its age, IS the answer. The finder's own
        # words ("it usually sits near OBSERVE", "The desk, around 1:53.")
        # name a pose or a zone, and in front of the place they used up
        # the 20-word reply and cut it off.
        text = spot
    moved = False
    if look and _surveying(arm):
        # A survey is sweeping the arm; moving it now would file the survey's
        # next stops under a pose it never held. Answer from the map, stay put.
        look = False
    in_view, dark = None, False
    if look and aim and aim.get("confident"):
        if hasattr(arm, "hold"):
            arm.hold(LOOK_HOLD_S + 20.0)   # the seat loop waits for the check
        pose0, t0 = arm.snapshot(), time.time()
        for joint in ("shoulder", "elbow", "base_yaw", "wrist"):
            if aim.get(joint) is None:
                continue
            if joint == "base_yaw":
                _yaw_to(arm, aim[joint], 1.0)
            else:
                arm.set(joint, aim[joint])
        moved = True
        if latest is not None:
            # snapshot() is the COMMAND; the servos are still on their way.
            # Map aims are at the map's shape, so the shoulder and elbow can
            # swing ~50 degrees from the seat pose, and the check that ran
            # mid-swing missed a laptop dead centre at the aim (robot,
            # 2026-10-08).
            time.sleep(max(0.0, t0 + arrival_s(arm, pose0) - time.time()))
            took["travel"] = time.time() - t0
            t_check = time.time()
            in_view = confirm_look(arm, latest, name)
            took["check"] = time.time() - t_check
            if in_view == "dark":
                dark, in_view = True, None
                text = f"{text} Too dark to check it's there."
            elif in_view is False:
                text = f"{text} Not there now."
        if in_view is True:
            _back_to_seat_later(arm)
    if look and latest is not None and name and in_view is not True and not dark:
        # The room model first: where it last saw it, checked with a sure yes.
        hit = arm.room_things().find(name) if hasattr(arm, "room_things") else None
        if hit and hit.get("aim") and go_to_aim(arm, latest, hit["aim"]) \
                and vlm_sure(arm, latest, name):
            log(f"find {name!r}: where the room model had it")
            arm.room_watch(f"looked at the {name}")
            return {"say": f"There's your {name}.", "aim": None, "moved": True,
                    "in_view": True, "dark": False,
                    "known": [p.label for p, _ in arm.roommap.known()]}
    if look and latest is not None and name and in_view is not True and not dark:
        # Not where the map said, or never mapped, or a thing the detector has no word
        # for (a bed): look all the way round, slowly, with the vision model checking
        # each stop. It used to say "I can't recognise a bed yet" and stay facing the
        # door (2026-11-05).
        t_search = time.time()
        found, how = search_for(arm, latest, name)
        took["search"] = time.time() - t_search
        moved, in_view = True, found
        text = (f"Found the {name}, I'm looking at it." if found else
                f"I looked all the way around and didn't find a {name}.")
        log(f"search for {name!r}: {how}")
    log(f"find {name!r}: {text} moved={moved}"
        + (" (" + ", ".join(f"{k} {v:.1f}s" for k, v in took.items()) + ")"
           if took else ""))
    return {"say": text, "aim": aim, "moved": moved, "in_view": in_view,
            "dark": dark,
            "known": [p.label for p, _ in arm.roommap.known()]}


def _pixel_distances(thumbs):
    """Cosine distances between mean-centred thumbnails. Images discarded.

    Mean-centring per thumbnail removes overall brightness, which the probe
    already controls for separately, so this measures LAYOUT likeness.
    """
    import numpy as np
    T = np.vstack(thumbs).astype(np.float64)
    T = T - T.mean(axis=1, keepdims=True)
    n = np.linalg.norm(T, axis=1, keepdims=True)
    n[n == 0] = 1.0
    U = T / n
    return (1.0 - U @ U.T).astype(np.float32)


def sweep_report(name="sweep", draws=999):
    """Run view_probe on a saved sweep. Vectors only -- no frame is read.

    Done here rather than on the Mac so the latents never leave the MSI; they
    are not images, but there is no reason to move them either.
    """
    import os
    import numpy as np
    from avi_bot.perception import view_probe
    path = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote",
                        f"{name}-dev.npz")
    if not os.path.exists(path):
        return {"error": f"no sweep at {path}; run POST /sweep_dome first"}
    z = np.load(path)
    X, el = z["latents"], z["elevation"]
    t = z["t"] if "t" in z.files else None
    light = z["light"] if "light" in z.files else None
    out = {"file": path, "levels": int(len(el)), "dim": int(X.shape[1]),
           "has_time": t is not None, "has_light": light is not None}
    if t is None:
        # Sweeps saved before timestamps existed were all top-to-bottom, so
        # visit order IS elevation order. Reconstructing that is honest; it
        # also guarantees the confound check fires, which is the point.
        t = np.argsort(np.argsort(-el)).astype(float)
        out["time_reconstructed_from_order"] = True
    try:
        out["mantel"] = view_probe.mantel(X, el, t=t, light=light,
                                          draws=int(draws))
        out["nn"] = view_probe.nn_adjacent(X, el)
        if "pixel_dist" in z.files:
            out["baseline"] = view_probe.compare(
                X, z["pixel_dist"], el, t=t, light=light, draws=int(draws))
        else:
            out["baseline"] = {"verdict": "no pixel baseline in this sweep; "
                                          "re-run sweep_dome to get one"}
    except view_probe.NotEnoughData as exc:
        out["error"] = str(exc)
    return out


def sweep_dome(arm, latest, el_step=4.0, el_start=0.0, el_limit=None,
               azimuths=(0.0,), dwell=1.6, creep=2.5, settle_frames=6,
               clip_frames=None, out="sweep", order="down", seed=0):
    """Walk every level of the hemisphere, encode a V-JEPA latent at each, and
    PROVE the video actually swept.

    Three things it does that matter.

    SLOW, to keep motion blur out of the clips. The arm creeps to each level in
    `creep` degree increments rather than one commanded jump, then waits
    `dwell`, then discards `settle_frames` frames before any are kept. A clip
    containing the tail of a movement is a smeared clip, and a world model
    trained on smear learns smear.

    LABELLED. Each latent is stored with the (azimuth, elevation) it was taken
    at, so the latents have ground truth attached. That turns a pile of vectors
    into a dataset: depth_probe can ask whether the representation can be
    decoded back to where the camera was pointing, which is the actual test of
    whether it encodes space or only texture.

    VERIFIED, which is the part that needs doing because the obvious failure is
    silent. _frame used to hand back the same image on every call -- a survey
    asking three frames per stop logged laptop:0.89 three times, identical to
    two decimals -- so a sweep could look complete while every level held the
    same picture. Two numbers settle it per level:

        between  mean |pixel| difference against the PREVIOUS level
        within   same, between the first and last frame of this level's clip

    A real sweep of stationary views has `between` much larger than `within`:
    the view changed between levels and did not change during one. Both near
    zero means the camera never moved. `within` as large as `between` means the
    clips are catching the arm still moving, so slow it down further.
    """
    import cv2
    import numpy as np
    import latent_log

    taught = load_taught() or {}
    if dome_mod.POLE not in taught:
        return {"error": f"{dome_mod.POLE} is not taught; the dome has no pole"}
    g = arm.config.dome
    if not g.get("measured"):
        return {"error": "dome gains are unmeasured; run POST /build_dome "
                         "first or the elevation labels are guesses"}
    dome = dome_mod.Dome(
        taught,
        gains={k: float(g[k]) for k in
               ("base_yaw", "shoulder", "elbow", "wrist")},
        limits={j: arm.config.soft_limits(j) for j in poses.JOINTS})

    n_frames = int(clip_frames or latent_log.CLIP_FRAMES)
    start = arm.snapshot()
    shape = dome.pole_shape()
    arm.set("shoulder", shape["shoulder"])
    arm.set("elbow", shape["elbow"])
    time.sleep(dwell)

    rungs = dome.ladder(step=float(el_step), start=float(el_start),
                        limit=el_limit)
    levels = [el for el, _ in rungs]
    # ORDER matters for anything learned from this. A single descending pass
    # confounds elevation with time: level k is always captured just after
    # k-1, so slow drift -- light, auto-exposure, sensor warm-up -- makes
    # neighbouring elevations look alike for reasons unrelated to the view,
    # and that is indistinguishable from "the latent encodes elevation".
    # A shuffled order decorrelates elevation from capture time by design.
    if order == "up":
        levels = list(reversed(levels))
    elif order == "shuffle":
        import random
        levels = list(levels)
        random.Random(int(seed)).shuffle(levels)
    if not levels:
        arm.set_pose(start)
        return {"error": "no reachable levels between "
                         f"{el_start} and {el_limit}"}

    enc = arm.latent_encoder
    if enc is None:
        arm.note("sweep_dome: loading V-JEPA 2 ...")
        try:
            enc = arm.latent_encoder = arm.new_latent_encoder()
        except Exception as exc:
            arm.set_pose(start)
            return {"error": f"could not load the encoder: {exc!r}"}

    def creep_to(joint, target):
        """Arrive in small increments, so nothing is moving when we look."""
        here = arm.snapshot()[joint]
        span = target - here
        n = max(1, int(abs(span) / max(0.5, float(creep))))
        for i in range(1, n + 1):
            arm.set(joint, here + span * i / n)
            time.sleep(0.12)
        time.sleep(float(dwell))

    rows, latents, prev_first = [], [], None
    # Tiny grayscale thumbnails for the PIXEL BASELINE. Held in memory only;
    # what is saved is the pairwise distance matrix, not the images, because
    # the camera faces his room. 32x18 is enough to say "these two views look
    # alike" and far too small to show anything.
    thumbs = []
    t_start = time.time()
    for az in [float(a) for a in azimuths]:
        try:
            creep_to("base_yaw", dome.pose_at(az, levels[0])["base_yaw"])
        except dome_mod.OffDome as exc:
            rows.append({"azimuth": az, "skipped": str(exc)})
            continue
        for el in levels:
            try:
                want = dome.pose_at(az, el)
            except dome_mod.OffDome as exc:
                rows.append({"azimuth": az, "elevation": el,
                             "skipped": str(exc)})
                continue
            creep_to("wrist", want["wrist"])

            # Throw away frames that may still hold the tail of the move.
            seq = -1
            for _ in range(int(settle_frames)):
                _, seq = _frame(latest, after=seq)

            frames, seqs, first, last = [], [], None, None
            for _ in range(n_frames):
                bgr, seq = _frame(latest, after=seq)
                if bgr is None:
                    break
                seqs.append(seq)
                g0 = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                if first is None:
                    first = g0
                last = g0
                frames.append(cv2.resize(
                    cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB),
                    (latent_log.CLIP_SIZE, latent_log.CLIP_SIZE),
                    interpolation=cv2.INTER_AREA))
            if len(frames) < n_frames or first is None:
                rows.append({"azimuth": az, "elevation": el,
                             "skipped": f"only {len(frames)} frames arrived"})
                continue

            within = float(np.mean(np.abs(
                first.astype(np.int16) - last.astype(np.int16))))
            between = (None if prev_first is None else float(np.mean(np.abs(
                first.astype(np.int16) - prev_first.astype(np.int16)))))
            prev_first = first

            # latent_log.Encoder is CALLED, and returns (vector, ms). The first
            # draft of this called a .encode() that does not exist, which would
            # have failed on the first level of the first sweep -- and only on
            # the MSI, because this file cannot be imported on the Mac.
            try:
                vec, ms = enc(frames)
            except Exception as exc:
                arm.set_pose(start)
                return {"error": f"encode failed at az {az} el {el}: {exc!r}",
                        "rows": rows}
            latents.append(np.asarray(vec, dtype=np.float32).ravel())
            thumbs.append(cv2.resize(first, (32, 18),
                                     interpolation=cv2.INTER_AREA)
                          .astype(np.float32).ravel())
            rows.append({
                "t": round(time.time() - t_start, 2),
                "visit": len(latents) - 1,
                "azimuth": round(az, 1), "elevation": round(el, 1),
                "wrist": round(want["wrist"], 1),
                "base_yaw": round(want["base_yaw"], 1),
                "frames": len(frames),
                "distinct_seqs": len(set(seqs)),
                "within": round(within, 2),
                "between": None if between is None else round(between, 2),
                "light": round(float(first.mean()), 1),
                "sd": round(float(first.std()), 1),
                "encode_ms": round(ms, 1)})
    arm.set_pose(start)

    got = [r for r in rows if "within" in r]
    out_path = None
    if latents:
        import os
        d = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote")
        os.makedirs(d, exist_ok=True)
        out_path = os.path.join(d, f"{out}-dev.npz")
        np.savez_compressed(
            out_path,
            latents=np.vstack(latents),
            azimuth=np.array([r["azimuth"] for r in got], dtype=np.float32),
            elevation=np.array([r["elevation"] for r in got], dtype=np.float32),
            t=np.array([r["t"] for r in got], dtype=np.float32),
            pixel_dist=_pixel_distances(thumbs),
            light=np.array([r["light"] for r in got], dtype=np.float32),
            sd=np.array([r["sd"] for r in got], dtype=np.float32))

    res = {"levels": len(levels), "azimuths": list(azimuths), "order": order,
           "el_step": el_step, "measured": len(got), "saved": out_path,
           "dim": int(latents[0].size) if latents else 0,
           "clip_frames": n_frames, "rows": rows}

    betweens = [r["between"] for r in got if r["between"] is not None]
    withins = [r["within"] for r in got]
    stale = [r for r in got if r["distinct_seqs"] < r["frames"]]
    if betweens:
        b = sum(betweens) / len(betweens)
        w = sum(withins) / len(withins)
        res["mean_between"] = round(b, 2)
        res["mean_within"] = round(w, 2)
        res["ratio"] = round(b / w, 2) if w > 0.01 else None
        res["repeated_frames"] = len(stale)
        if b < 1.0:
            res["verdict"] = ("THE VIDEO DID NOT SWEEP. Consecutive levels "
                              "are the same picture -- the arm did not move, "
                              "or the stream is frozen.")
        elif w > 0.6 * b:
            res["verdict"] = ("SWEPT, BUT BLURRED. Frames change as much "
                              "DURING a level as between levels, so the clips "
                              "are catching the arm still moving. Raise dwell "
                              "or settle_frames.")
        elif stale:
            res["verdict"] = (f"SWEPT, but {len(stale)} levels reused a frame; "
                              "the stream is slower than the clip length.")
        else:
            res["verdict"] = ("THE VIDEO SWEPT. Each level is a distinct, "
                              f"stationary view: between {b:.1f} vs within "
                              f"{w:.1f}.")
    log(f"sweep_dome: {len(got)}/{len(levels) * len(azimuths)} levels, "
        f"{res.get('verdict', 'no verdict')[:60]}")
    return res


def build_dome(arm, latest, step=5.0, settle=0.8, min_conf=0.40,
               prefer=None, frames=5, magnitudes=None, yaw_scale=4.0,
               approach=12.0, start_el=None):
    """Learn the dome's joint-to-direction map from the arm's own motion.

    What Shaurya asked for: establish a dome with TALL at the top, then move
    the servos and derive the rest of the frame from what that motion does to
    the view. Each joint is moved ALONE by a known amount while a fixed
    landmark is tracked; how far the landmark slid IS that joint's effect on
    the look direction. It is the measurement that produced
    wrist_deg_per_frame, generalised to all four joints and solved together.

    Moving one joint at a time is not a convenience. If shoulder and elbow
    always move together their individual gains are not identifiable, and a
    fit would return an arbitrary split of one real number -- dome._fit_pitch
    refuses rather than inventing the split, and this is how the data is kept
    separable in the first place.

    Steps are small and the arm is returned to where it started. shoulder and
    elbow have never been exercised by a probe before, and they swing the
    whole arm rather than just the camera.
    """
    arm.get_detector()
    prefer = prefer or poses.OBSERVE_POSE
    taught = load_taught() or {}
    if dome_mod.POLE not in taught:
        return {"error": f"{dome_mod.POLE} is not taught; the dome has no "
                         f"pole. Teach it on the calibrate page first.",
                "taught": sorted(taught)}

    start = arm.snapshot()
    if start_el is not None:
        # Start ON THE DOME: TALL's shoulder and elbow, wrist at the given
        # elevation below the pole. Added because by early afternoon nothing
        # cleared 0.35 at HOME any more, while every survey from TALL's shape
        # saw the laptop at 0.89-0.93 around wrist 166 -- the measurement
        # should start where the robot can actually see something.
        g = arm.config.dome
        d0 = dome_mod.Dome(
            taught, gains={k: float(g.get(k, dome_mod.DEFAULT_GAINS[k]))
                           for k in ("base_yaw", "shoulder", "elbow", "wrist")},
            limits={j: arm.config.soft_limits(j) for j in poses.JOINTS})
        arm.set_pose(d0.pose_at(0.0, float(start_el)))
        time.sleep(settle * 2)
    elif prefer in taught:
        arm.set_pose(taught[prefer])
        time.sleep(settle)

    def best_landmark():
        """The strongest non-person box, and where it is."""
        frame, _ = _frame(latest)
        if frame is None:
            return None
        got = [d for d in arm.detector.everything(frame, min_conf=min_conf)
               if d["label"] != "person"]
        if not got:
            return None
        return max(got, key=lambda d: d["conf"])

    def go(joint, target, lo, hi):
        """Drive a joint to `target`, always arriving from BELOW it.

        base_yaw has severe asymmetric backlash. Measured on this arm with a
        shared home reference, positive travel was clean and monotonic --
        11.5, 13.3, 17.8, 19.1 px per degree at 2, 4, 8 and 16 degrees -- while
        negative travel barely moved at all: 2 and 4 degree commands produced
        3 px, which is noise, and 8 degrees produced motion the wrong way.

        Approaching every target from one side is what the diagnosis itself
        recommends, and it removes a confound this probe had introduced. An
        earlier version took its reference once per joint to save time, which
        meant negative samples arrived from the opposite side and measured
        backlash rather than gain.
        """
        pre = target - approach
        if pre < lo:
            pre = min(hi, target + approach)      # no room below; come down
        arm.set(joint, pre)
        time.sleep(settle * 0.6)
        arm.set(joint, target)
        time.sleep(settle)

    def find(label):
        """Where `label` is now: the MEDIAN over several frames.

        Measured on the real arm, a laptop's box centre scatters by 12 to 21
        px between frames -- the box edges wobble as the detector's confidence
        moves, and a large object's centre moves with them. At a 2 degree step
        base_yaw only shifts the view ~15 px, so the noise was the same size
        as the signal and its gain came back as 0.21, 0.24, 0.51 and 0.68 on
        four runs of the same arm.

        Median rather than mean because the failure is an occasional box
        snapping to a different extent, which is an outlier rather than
        Gaussian noise, and one of those drags a mean a long way.
        """
        xs, ys = [], []
        for frame in _look(latest, frames):
            for d in arm.detector.everything(frame, min_conf=min_conf):
                if d["label"] == label:
                    xs.append(d["cx"])
                    ys.append(d["cy"])
                    break
        if len(xs) < 3:
            return None
        mid = lambda v: sorted(v)[len(v) // 2]
        return mid(xs), mid(ys)

    anchor_det = best_landmark()
    if anchor_det is None:
        arm.set_pose(start)
        return {"error": "no landmark to track; nothing detected above "
                         f"{min_conf}. Put something recognisable in view.",
                "hint": "a laptop, a bottle or a mug works"}
    label = anchor_det["label"]

    # SEVERAL magnitudes per joint, not one. Two samples per joint is a fit
    # through two points: it cannot fail and it cannot be checked, which is
    # how base_yaw came back as 0.21, 0.24, 0.51 and 0.68 from the same arm
    # on four runs. More magnitudes give the residual something to say.
    mags = [float(m) for m in (magnitudes or (step, step * 2, step * 3))]
    # base_yaw gets BIGGER steps than the pitch joints, and that asymmetry is
    # measured rather than aesthetic. Per degree it moves the view three to
    # five times less than shoulder or elbow do, so the same step gives it a
    # far worse signal-to-noise ratio -- while it also has the most headroom
    # (20..160) to take a larger one without losing the landmark.
    per_joint = {"base_yaw": [m * yaw_scale for m in mags]}
    samples, lost = [], []
    for joint in ("base_yaw", "shoulder", "elbow", "wrist"):
        lo, hi = arm.config.soft_limits(joint)
        home = arm.snapshot()
        at_home = None
        for signed in [s for m in per_joint.get(joint, mags)
                       for s in (+m, -m)]:
            target = home[joint] + signed
            if not (lo <= target <= hi):
                lost.append(f"{joint}{signed:+.0f}: outside {lo:.0f}..{hi:.0f}")
                continue
            # The reference reading is taken ONCE per joint, at home, rather
            # than before every sample. The arm used to be driven out and all
            # the way back between samples, which paid two settles and two
            # travels for one measurement.
            if at_home is None:
                go(joint, home[joint], lo, hi)
                at_home = find(label)
                if at_home is None:
                    lost.append(f"{joint}: lost {label} at the home reading")
                    break
            before_j = dict(home)
            at_before = at_home
            go(joint, target, lo, hi)
            after_j = arm.snapshot()
            at_after = find(label)
            if at_after is None:
                lost.append(f"{joint}{signed:+.0f}: {label} left the frame")
                continue
            samples.append((before_j, after_j,
                            at_after[0] - at_before[0],
                            at_after[1] - at_before[1]))
        go(joint, home[joint], lo, hi)
    arm.set_pose(start)

    limits = {j: arm.config.soft_limits(j)
              for j in ("base_yaw", "shoulder", "elbow", "wrist")}
    d = dome_mod.Dome(taught, limits=limits)
    before_gains = dict(d.gains)
    learned = d.learn(samples)

    out = {"landmark": label, "step": step, "magnitudes": mags,
           "magnitudes_base_yaw": per_joint["base_yaw"], "frames": frames,
           "approach_deg": approach,
           "samples": len(samples), "fit": d.fit,
           "residuals": d.residuals,
           "diagnosis": {j: d.diagnose(j)
                         for j in ("base_yaw", "shoulder", "elbow", "wrist")},
           "lost": lost, "gains_before": before_gains,
           "learned": {k: round(v, 4) for k, v in learned.items()},
           "still_assumed": d.unknown(),
           "azimuth_limits": [round(v, 1) for v in d.azimuth_limits()]}
    if not learned:
        out["why_nothing"] = (
            "no gain was identifiable. Either too few usable samples, or the "
            "joints did not move independently enough to separate them.")
        log(f"build_dome: {len(samples)} samples, nothing identifiable")
        return out

    # Where the taught poses sit on the dome, in HIS terms, as the check that
    # the frame came out sane: TALL at 0, REST far below, the desk poses
    # bunched together.
    places = {}
    for name, pose in taught.items():
        try:
            az, el = d.direction_of(pose)
            places[name] = {"azimuth": round(az, 1), "elevation": round(el, 1)}
        except dome_mod.OffDome as exc:
            places[name] = {"off_dome": str(exc)}
    out["poses_on_dome"] = places
    log(f"build_dome: learned {out['learned']} from {len(samples)} samples "
        f"on {label}")
    return out


def probe_depth(arm, latest, swing=40.0, steps=9, settle=1.6,
                min_conf=0.35, frames=5,
                approach=backlash_mod.YAW_BACKLASH_DEG):
    """Pan once, track everything, and report range per object.

    Also settles the open question in config/joints.toml [kinematics]. The
    apparent shift rate is s = g * (1 + (r/rho) cos eta): rotation, which is
    the same for everything, plus parallax, which is not. So:

      * if base_yaw really UNDER-TRAVELS its command, every object in the
        scene shifts at nearly the same rate and the spread is small;
      * if the 0.62 is parallax, rates differ by tens of per cent between a
        desk object and the far wall.

    One pan decides it, and the answer is `rate_spread` below. Nothing here
    needs the kinematics to be measured: the ORDERING is calibration-free,
    which is why it is reported even when ranges cannot be.
    """
    import numpy as np
    arm.get_detector()
    start = arm.snapshot()
    lo, hi = arm.config.soft_limits("base_yaw")
    here = start["base_yaw"]
    half = swing / 2.0
    a, b = max(lo, here - half), min(hi, here + half)
    if b - a < depth_mod.MIN_SWING_DEG:
        return {"error": f"only {b - a:.1f} deg of yaw available here; "
                         f"need {depth_mod.MIN_SWING_DEG}",
                "hint": "move base_yaw toward the middle of its range first"}

    fov = arm.config.camera.get("fov_deg") or 52.0
    tracks, seen_at = {}, {}
    yaws = [a + (b - a) * i / (steps - 1) for i in range(steps)]
    # Arrive at the first stop from BELOW, like every later one. base_yaw's
    # backlash is asymmetric (build_dome measured it); a first sample that
    # came from the other side is offset by the backlash, not by parallax.
    arm.set("base_yaw", max(lo, a - approach))
    time.sleep(settle)
    for yaw in yaws:
        arm.set("base_yaw", yaw)
        time.sleep(settle)
        per = {}
        for frame in _look(latest, frames):
            best = {}
            for d in arm.detector.everything(frame, min_conf=min_conf):
                if d["label"] == "person":
                    continue        # people move; a moving point has no range
                if _clipped(d, frame):
                    continue        # its centre slides at the wrong rate
                # One box per label per frame, the strongest. Two boxes of
                # the same class cannot be told apart without a tracker, and
                # guessing the correspondence is how a wrong depth gets made.
                if d["conf"] > best.get(d["label"], {"conf": -1})["conf"]:
                    best[d["label"]] = d
            for k, d in best.items():
                per.setdefault(k, []).append(d["cx"])
        for k, xs in per.items():
            if 2 * len(xs) < frames:
                continue            # in under half the frames: a flicker
            # The MEDIAN over frames: a box centre scatters 12-21 px between
            # frames, which is the same size as the parallax being measured.
            seen_at.setdefault(k, []).append(yaw)
            tracks.setdefault(k, depth_mod.Track(k, fov)).add(
                yaw, float(np.median(xs)))
    arm.set_pose(start)

    out = {"swing": round(b - a, 1), "stops": steps, "fov_deg": fov,
           "labels": {k: len(v.xs) for k, v in tracks.items()}}
    if not tracks:
        out["error"] = "nothing detected across the pan"
        return out
    try:
        order, info = depth_mod.ordering(list(tracks.values()))
    except depth_mod.NotMeasurable as exc:
        out["error"] = str(exc)
        return out
    out["nearest_first"] = [[k, round(v, 4)] for k, v in order]
    out["rejected"] = info["rejected"]

    rates = [v for _, v in order]
    if len(rates) >= 2:
        spread = (max(rates) - min(rates)) / max(rates)
        out["rate_spread"] = round(spread, 4)
        out["reading"] = (
            "rates differ across the scene, so the 0.62 in [camera] is "
            "largely PARALLAX and yaw_deg_per_frame is distance-dependent"
            if spread > 0.12 else
            "rates agree across the scene, so the 0.62 is the joint "
            "UNDER-TRAVELLING its command, as config/joints.toml assumes")

    kin = arm.config.kinematics
    out["kinematics_measured"] = bool(kin.get("measured"))
    if kin.get("measured") and kin.get("camera_radius_m"):
        got, rinfo = depth_mod.ranges(list(tracks.values()),
                                      r=float(kin["camera_radius_m"]))
        out["ranges_m"] = {
            k: (None if v["range"] is None else round(v["range"], 3))
            for k, v in got.items()}
        out["range_info"] = {k: v for k, v in rinfo.items() if k != "rates"}
    else:
        out["why_no_ranges"] = kin.get("why", "camera_radius_m is 0")
    log(f"probe_depth: {len(tracks)} tracks, spread "
        f"{out.get('rate_spread')}, {out.get('reading', '')[:60]}")
    return out


def speed_probe(arm, latest, sizes=(10.0, 60.0), timeout=8.0):
    """How fast the base really turns. The 27 deg/s in joints.toml came from timing one
    sweep length with the camera, so the camera's own delay counted as movement. Two
    lengths, each both ways: the difference between them is pure movement. Moves only the
    base, which he watches, and comes back to where it started."""
    import cv2
    import numpy as np

    def grey():
        f, _ = _frame(latest)
        if f is None:
            return None
        g = cv2.cvtColor(cv2.resize(f, (160, 90)), cv2.COLOR_BGR2GRAY)
        return g.astype(np.float32)

    def changed(a, b):
        return a is not None and b is not None and float(np.abs(a - b).mean()) > 2.5

    def time_move(target):
        before = grey()
        t0 = time.time()
        arm.set("base_yaw", target)
        start = None
        prev, calm = before, 0
        while time.time() - t0 < timeout:
            time.sleep(0.03)
            g = grey()
            if start is None:
                if changed(before, g):
                    start = time.time()
                prev = g
                continue
            calm = calm + 1 if not changed(prev, g) else 0
            prev = g
            if calm >= 4:
                return {"total_s": round(time.time() - t0, 2),
                        "moving_s": round(time.time() - start, 2)}
        return {"total_s": None, "moving_s": None}

    arm.hold(120.0)
    # Its idle breathing and glances move the picture too, and read as movement.
    arm.set_alive(False)
    here = arm.snapshot()
    lo, hi = arm.config.soft_limits("base_yaw")
    home = max(lo + max(sizes), min(hi - max(sizes), here["base_yaw"]))
    arm.set("base_yaw", home)
    time.sleep(2.5)
    rows = []
    for size in sizes:
        for sign in (1.0, -1.0):
            out = time_move(home + sign * size)
            rows.append(dict(out, size=size))
            time.sleep(0.8)
            time_move(home)
            time.sleep(0.8)
    arm.set("base_yaw", here["base_yaw"])
    arm.set_alive(True)
    by = {s: [r["total_s"] for r in rows if r["size"] == s and r["total_s"]] for s in sizes}
    speed = None
    if all(by[s] for s in sizes):
        a, b = sizes
        dt = sum(by[b]) / len(by[b]) - sum(by[a]) / len(by[a])
        speed = round((b - a) / dt, 1) if dt > 0 else None
    note = (f"speed probe: about {speed} deg/s of base_yaw" if speed
            else "speed probe: couldn't tell")
    arm.note(note + " " + json.dumps(rows))
    return {"deg_per_s": speed, "rows": rows,
            "firmware_cap": arm.config.speed_cap, "assumed": arm.config.achievable}


def probe_pitch(arm, latest, names=None, delta=8.0, approach=24.0, settle=1.6, centre=90.0):
    """Where the camera really looks in the taught poses, measured, not worked out.

    A base turn rolls the picture by g sin(e), where e is the camera's elevation, so two
    small turns at a pose give its elevation with no ruler and no model. It's how the
    digital twin gets checked against the real arm, in a few moves (perception/horizon.py).
    """
    start = arm.snapshot()
    a, b, c = centre - delta, centre, centre + delta
    yaw_gain = float(arm.config.raw.get("horizon", {}).get("yaw_gain", 0.95))
    rows = []
    try:
        for name in names or ["ATTENTIVE", "HOME", "OBSERVE", "TALL"]:
            pose = dict(name) if isinstance(name, dict) else poses.get_pose(name)
            before = arm.snapshot()
            arm.set_pose(dict(pose, base_yaw=a - approach))
            # Long moves need the time to finish, or the first picture is mid-swing.
            time.sleep(arrival_s(arm, before) + settle)
            shots = []
            for yaw in (a, b, c):
                before = arm.snapshot()
                arm.set("base_yaw", yaw)
                time.sleep(arrival_s(arm, before) + settle)
                got = list(_look(latest, 3))
                shots.append(got[-1] if got else None)
            row = {"pose": name if isinstance(name, str) else "custom", "joints": pose, "rolls": []}
            for x, y in ((0, 1), (1, 2)):
                try:
                    r = horizon_mod.register(shots[x], shots[y])
                    row["rolls"].append(round(r["roll_deg"] / delta, 4))
                except (horizon_mod.NotMeasurable, TypeError) as exc:
                    row["error"] = str(exc)[:80]
            if len(row["rolls"]) == 2:
                rate = sum(row["rolls"]) / 2.0
                row["elevation"] = round(math.degrees(math.asin(max(-1.0, min(1.0, rate / yaw_gain)))), 1)
                row["disagree"] = round(abs(row["rolls"][0] - row["rolls"][1]), 4)
            rows.append(row)
            log(f"probe_pitch: {name} {row.get('elevation')} {row['rolls']}")
    finally:
        arm.set_pose(start)
    return {"rows": rows}


def probe_horizon(arm, latest, wrists=None, delta=8.0, approach=24.0,
                  settle=1.6, centre=90.0):
    """Which way is level, the base's true gain, and the lens's true FOV.

    At each wrist tilt on TALL's shape, turn the base by `delta` twice and
    register the pictures: a base turn rolls the image by g sin(e) and slides
    it by g cos(e). See perception/horizon.py. Every stop is approached from
    below (base_yaw backlash), and each tilt measures two halves so the
    disagreement between them is visible as the noise floor.
    """
    taught = load_taught() or {}
    if dome_mod.POLE not in taught:
        return {"error": f"{dome_mod.POLE} is not taught"}
    start = arm.snapshot()
    wlo, whi = arm.config.soft_limits("wrist")
    ylo, yhi = arm.config.soft_limits("base_yaw")
    if wrists is None:
        top = min(whi, taught[dome_mod.POLE]["wrist"])
        wrists = [top - 12.0 * i for i in range(14) if top - 12.0 * i >= wlo]
    a, b, c = centre - delta, centre, centre + delta
    if a - approach < ylo or c > yhi:
        return {"error": f"yaw stops {a}..{c} fall outside {ylo}..{yhi}"}
    arm.set("shoulder", taught[dome_mod.POLE]["shoulder"])
    arm.set("elbow", taught[dome_mod.POLE]["elbow"])
    levels = []
    try:
        for w in wrists:
            arm.set("base_yaw", a - approach)
            pre = w - approach if w - approach >= wlo else min(whi, w + approach)
            arm.set("wrist", pre)
            time.sleep(settle * 0.6)
            arm.set("wrist", w)
            time.sleep(settle * 0.6)
            shots = []
            for yaw in (a, b, c):
                arm.set("base_yaw", yaw)
                time.sleep(settle)
                got = list(_look(latest, 3))
                shots.append(got[-1] if got else None)
            row = {"wrist": round(w, 1), "halves": []}
            for x, y in ((0, 1), (1, 2)):
                if shots[x] is None or shots[y] is None:
                    row["halves"].append({"error": "no picture"})
                    continue
                try:
                    r = horizon_mod.register(shots[x], shots[y])
                    row["halves"].append(
                        {"roll": round(r["roll_deg"] / delta, 4),
                         "slide": round(r["dx_px"] / delta, 2),
                         "rise": round(r["dy_px"] / delta, 2),
                         "scale": round(r["scale"], 4),
                         "inliers": r["inliers"]})
                except horizon_mod.NotMeasurable as exc:
                    row["halves"].append({"error": str(exc)})
            ok = [h for h in row["halves"] if "roll" in h]
            if len(ok) == 2:
                row["roll"] = round((ok[0]["roll"] + ok[1]["roll"]) / 2, 4)
                row["slide"] = round((ok[0]["slide"] + ok[1]["slide"]) / 2, 2)
                row["disagree"] = round(abs(ok[0]["roll"] - ok[1]["roll"]), 4)
            levels.append(row)
            log(f"probe_horizon: wrist {w:.0f} roll {row.get('roll')} "
                f"slide {row.get('slide')}")
    finally:
        arm.set_pose(start)

    out = {"delta": delta, "centre_yaw": centre, "levels": levels}
    good = [r for r in levels if "roll" in r
            and r["disagree"] <= horizon_mod.MAX_HALF_DISAGREE]
    out["used"] = [r["wrist"] for r in good]
    try:
        ws = [r["wrist"] for r in good]
        rolls = [r["roll"] for r in good]
        free = horizon_mod.fit_roll(ws, rolls, k_grid=[0.70 + 0.01 * i
                                                       for i in range(61)])
        fixed = horizon_mod.fit_roll(
            ws, rolls, k=float(arm.config.dome.get("wrist", 1.0)))
        out["fit"], out["fit_dome_k"] = free, fixed
        P, prms = horizon_mod.px_per_deg(ws, [r["slide"] for r in good], free)
        width = shots[0].shape[1] if shots and shots[0] is not None else 1280
        out["px_per_deg"] = round(P, 2)
        out["fov_deg"] = round(width / P, 1)
        out["slide_rms_px"] = round(prms, 2)
        out["reading"] = (
            f"base_yaw turns {free['g']:.2f}x its command; the view is level "
            f"at wrist {free['w_level']:.0f} on TALL's shape; lens FOV "
            f"{width / P:.1f} deg (config assumes 52)")
    except horizon_mod.NotMeasurable as exc:
        out["error"] = str(exc)
    return out


def probe_backlash(arm, latest, yaw=90.0, wrist=150.0, run=40.0, settle=2.0,
                   repeats=2):
    """base_yaw's backlash, in degrees, from two pictures.

    Arrive at `yaw` from below, then from above, and register the pictures.
    Their slide, divided by how far one degree of turn slides the picture at
    this tilt (g cos(e) px/deg, from [horizon]), is the backlash. Arriving
    from below twice gives the repeatability to judge it against.
    """
    h = arm.config.raw.get("horizon", {})
    if not h.get("measured"):
        return {"error": "[horizon] is not measured; POST /probe_horizon"}
    taught = load_taught() or {}
    start = arm.snapshot()
    lo, hi = arm.config.soft_limits("base_yaw")
    if yaw - run < lo or yaw + run > hi:
        return {"error": f"{yaw}+-{run} leaves {lo}..{hi}"}
    if dome_mod.POLE in taught:
        arm.set("shoulder", taught[dome_mod.POLE]["shoulder"])
        arm.set("elbow", taught[dome_mod.POLE]["elbow"])
    arm.set("wrist", wrist)

    def shot(frm):
        arm.set("base_yaw", frm)
        time.sleep(backlash_mod.travel_s(None, 0) / 2)
        arm.set("base_yaw", yaw)
        time.sleep(settle)
        got = list(_look(latest, 3))
        return got[-1] if got else None

    e = float(h.get("wrist_gain", 1.0)) * (wrist - float(h["level_wrist"]))
    per_deg = (float(h.get("yaw_gain", 1.0)) * math.cos(math.radians(e))
               * 1280.0 / float(h.get("fov_deg", 48.6)))
    out = {"yaw": yaw, "wrist": wrist, "elevation": round(e, 1),
           "px_per_deg_of_turn": round(per_deg, 2), "trials": []}
    try:
        for _ in range(int(repeats)):
            a, b, c = shot(yaw - run), shot(yaw + run), shot(yaw - run)
            trial = {}
            for name, (x, y) in (("below_vs_above", (a, b)),
                                 ("below_vs_below", (a, c))):
                try:
                    r = horizon_mod.register(x, y)
                    trial[name] = round(r["dx_px"] / per_deg, 2)
                    trial[name + "_inliers"] = r["inliers"]
                except (horizon_mod.NotMeasurable, TypeError) as exc:
                    trial[name] = None
                    trial[name + "_error"] = str(exc)
            out["trials"].append(trial)
    finally:
        arm.set_pose(start)
    got = [t["below_vs_above"] for t in out["trials"]
           if t.get("below_vs_above") is not None]
    rep = [t["below_vs_below"] for t in out["trials"]
           if t.get("below_vs_below") is not None]
    if got:
        out["backlash_deg"] = round(abs(sum(got) / len(got)), 2)
    if rep:
        out["repeatability_deg"] = round(max(abs(v) for v in rep), 2)
    log(f"probe_backlash: {out.get('backlash_deg')} deg "
        f"(repeat {out.get('repeatability_deg')})")
    return out


def probe_parallax(arm, latest, swing=15.0, settle=1.8, min_conf=0.35,
                   frames=3):
    """Pan on purpose and report what each candidate turns out to be.

    The passive version only learns while the arm happens to be panning, and
    the failure this exists to prevent is exactly the one where the arm has
    saturated and STOPPED panning. So this asks the question deliberately.

    `swing` has a floor set by geometry: the two hypotheses -- moved with the
    pan, or did not move -- have to separate by more than detection jitter
    before a match between them means anything.
    """
    arm.get_detector()
    need = parallax.MIN_SEPARATION_PX / arm.rejector.px_per_deg(1280)
    if swing < need:
        return {"error": f"swing {swing} deg is too small to tell the two "
                         f"hypotheses apart; need at least {need:.1f}"}
    start = arm.snapshot()
    lo, hi = arm.config.soft_limits("base_yaw")
    here = start["base_yaw"]
    stops = [here, max(lo, here - swing), min(hi, here + swing), here,
             max(lo, here - swing)]
    seen = []
    for yaw in stops:
        arm.set("base_yaw", yaw)
        time.sleep(settle)
        for frame in _look(latest, frames):
            w = frame.shape[1]
            found = arm.detector.people(frame, min_conf=min_conf)
            arm.rejector.classify(found, yaw, w)
            for c in found:
                seen.append({"yaw": round(yaw, 1), "cx": round(c["cx"]),
                             "conf": round(c["conf"], 2),
                             "verdict": c["parallax"], "track": c["track"]})
    arm.set_pose(start)
    log(f"probe_parallax: {len(seen)} sightings, "
        f"{len(arm.rejector.attached_tracks())} attached")
    return {"swing": swing, "sightings": seen,
            "attached": [round(k.cx) for k in arm.rejector.attached_tracks()],
            "why": arm.rejector.describe()}


def probe_axis(arm, latest, joint="wrist", axis="cy", step=6.0, n=5,
               min_conf=0.25):
    """Measure wrist_deg_per_frame the way yaw was measured: off a DETECTION.

    `joint` is the joint to step and `axis` the box coordinate that should
    move as a result: ("wrist", "cy") for vertical, ("base_yaw", "cx") for
    horizontal. Both constants in [camera] come out of the same procedure,
    which is the point -- yaw's 29.0 was measured a different way, and a
    constant the parallax filter depends on deserves a second method.

    THE METHOD MATTERS. Four optical measurements of arm motion failed on
    2026-10-05: phase correlation twice (no peak, 0.00-0.07), dense Farneback
    (17-78 px disagreement) and template matching (false matches, 165 px) --
    all while the scene's own noise with the arm still measured 4 px, so the
    methods were at fault, not the signal. Do not attempt a fifth. What DID
    work was watching a detected box move, so that is what this does: pick the
    most confident thing on the desk, step the wrist across a span, and fit its
    cy against the commanded angle.

    A fit is reported only if it is actually linear. A slope from two noisy
    points is how a guess gets written down as a measurement.
    """
    arm.get_detector()
    start = arm.snapshot()
    lo, hi = arm.config.soft_limits(joint)
    here = start[joint]
    half = step * (n - 1) / 2.0
    angles = [here - half + i * step for i in range(n)]
    angles = [a for a in angles if lo <= a <= hi]
    if len(angles) < 3:
        arm.set_pose(start)
        return {"error": f"no room to sweep: {joint} at {here} in {lo}..{hi}"}

    # Lock onto one landmark. The desk's most confident object, chosen once at
    # the middle of the sweep, then followed by nearest-box so a second mug
    # cannot be mistaken for the first one moving.
    arm.set(joint, angles[len(angles) // 2])
    time.sleep(1.8)
    frame, _ = _frame(latest)
    if frame is None:
        arm.set_pose(start)
        return {"error": "no picture"}
    h, w = frame.shape[:2]
    seed = [d for d in arm.detector.everything(frame, min_conf=min_conf)
            if d["label"] != "person"]
    if not seed:
        arm.set_pose(start)
        return {"error": f"nothing on the desk above {min_conf} to track"}
    label = seed[0]["label"]

    pts, track = [], seed[0]
    for a in angles:
        arm.set(joint, a)
        time.sleep(1.8)
        frame, _ = _frame(latest)
        if frame is None:
            continue
        cands = [d for d in arm.detector.everything(frame, min_conf=min_conf)
                 if d["label"] == label]
        if not cands:
            continue
        track = min(cands, key=lambda d: abs(d["cx"] - track["cx"]))
        pts.append((a, float(track[axis])))
    arm.set_pose(start)

    if len(pts) < 3:
        return {"error": f"only saw {label} in {len(pts)} of {len(angles)} "
                         f"positions", "points": pts}
    # Least squares, plus the residual, because the residual is the only thing
    # that says whether the slope means anything.
    k = len(pts)
    mx = sum(a for a, _ in pts) / k
    my = sum(y for _, y in pts) / k
    sxx = sum((a - mx) ** 2 for a, _ in pts)
    sxy = sum((a - mx) * (y - my) for a, y in pts)
    if sxx == 0:
        return {"error": "all samples at one angle"}
    slope = sxy / sxx                      # px of cy per commanded degree
    syy = sum((y - my) ** 2 for _, y in pts)
    r2 = (sxy * sxy / (sxx * syy)) if syy else 0.0
    span = abs(slope) * (max(a for a, _ in pts) - min(a for a, _ in pts))
    size = h if axis == "cy" else w
    out = {"joint": joint, "axis": axis, "landmark": label,
           "points": [[round(a, 1), round(y)] for a, y in pts],
           "slope_px_per_deg": round(slope, 2), "r2": round(r2, 3),
           "span_px": round(span), "frame": [w, h]}
    # 4 px is the measured scene noise; a span near it proves nothing, and a
    # scattered fit means the landmark was not what moved.
    if span < 40 or r2 < 0.80 or slope == 0:
        out["error"] = ("fit too weak to record: need span >= 40 px and "
                        "r2 >= 0.80")
        return out
    out["deg_per_frame"] = round(abs(size / slope), 1)
    if axis == "cy":
        out["landmark_moves"] = "down" if slope > 0 else "up"
        out["view_tilts"] = "up" if slope > 0 else "down"
    else:
        out["landmark_moves"] = "right" if slope > 0 else "left"
        out["view_pans"] = "left" if slope > 0 else "right"
    log(f"probe_axis {joint}/{axis}: {out['deg_per_frame']} deg/frame "
        f"off {label}, r2={r2:.3f}")
    return out


def run_selftest(arm, latest, swing=8.0, settle=1.6):
    """Move each joint a little and report whether the picture changed.

    "The wrist is not moving" needs to be a measurement, not an argument. The
    camera is on the arm, so any real motion changes the picture; a still scene
    differs by about one grey level and a real move by tens.
    """
    import cv2
    import numpy as np

    def frame():
        for _ in range(40):
            jpeg, _ = latest.get_after(-1, timeout=2.0)
            if jpeg:
                g = cv2.imdecode(np.frombuffer(jpeg, np.uint8),
                                 cv2.IMREAD_GRAYSCALE)
                if g is not None:
                    return cv2.resize(g, (320, 180))
        return None

    out = []
    start = arm.snapshot()
    for j in poses.JOINTS:
        if not arm.config.is_driven(j):
            out.append(f"{j}: pinned")
            continue
        lo, hi = arm.config.soft_limits(j)
        here = arm.snapshot()[j]
        # Swing whichever way there is room for, so a joint near a limit is
        # still tested rather than reported dead.
        to = here + swing if here + swing <= hi else here - swing
        a = frame()
        arm.set(j, to)
        time.sleep(settle)
        b = frame()
        arm.set(j, here)
        time.sleep(settle)
        if a is None or b is None:
            out.append(f"{j}: no picture")
            continue
        d = float(cv2.absdiff(a, b).mean())
        out.append(f"{j}: {'MOVED' if d > 3.0 else 'NO MOTION'} ({d:.1f})")
        log(f"selftest {out[-1]}")
    arm.set_pose(start)
    return out


def main():
    os.environ.setdefault("AVI_PROFILE", birth_mod.profile())
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--camera", type=int, default=settings.CAMERA_INDEX)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--backend", default="serial",
                    choices=("sim", "dry-run", "serial"))
    ap.add_argument("--port-name", default="COM5")
    # Aiming a camera needs detail, not frame rate. teleop's defaults are the
    # other way round on purpose.
    ap.add_argument("--fps", type=float, default=7.0)
    ap.add_argument("--quality", type=int, default=90)
    ap.add_argument("--width", type=int, default=0, help="0 keeps native 1280")
    ap.add_argument("--minutes", type=float, default=60.0)
    ap.add_argument("--bind", default="")
    # For the daily run: hold the MSI awake for as long as THIS process lives,
    # and no longer. Windows drops the request when the process exits.
    ap.add_argument("--keep-awake", action="store_true")
    ap.add_argument("--wait-min", type=float, default=30.0,
                    help="how long to wait for Tailscale and the arm")
    args = ap.parse_args()
    # One body at a time, however it was started (its task, a test rig, by hand): a
    # second would fight the first for the camera, the microphone and the arm's port.
    if not run_switch.only_one("body"):
        log("another body is already running: not starting a second")
        return 0

    host = args.bind or health_mod.wait_until(
        tailscale_ip, args.wait_min, "a Tailscale address", note=log)
    if not host:
        log("no Tailscale address to bind to; refusing 0.0.0.0, which would "
            "put the camera on the whole LAN")
        return 2

    config = poses.load()
    if args.backend == "serial":
        # Retried only while the port cannot be opened, so nothing moves:
        # the Uno resets and the servos stir on the open that succeeds.
        backend = health_mod.wait_until(
            lambda: backends.SerialBackend(args.port_name, config).open(),
            args.wait_min, f"the arm on {args.port_name}", note=log)
        if backend is None:
            return 2
        state = backend.read_state()
        start = state[0] if state else poses.get_pose("HOME")
        if state:
            log("arm reports " +
                " ".join(f"{j}={start[j]:.1f}" for j in poses.JOINTS))
    elif args.backend == "dry-run":
        backend, start = backends.DryRunBackend(), poses.get_pose("HOME")
    else:
        backend, start = backends.SimBackend(config), poses.get_pose("HOME")

    if args.keep_awake and os.name == "nt":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        log("keeping the MSI awake while the dashboard runs")
    arm = Arm(config, backend, start=start)
    deadline = time.time() + args.minutes * 60.0
    latest = Latest()
    stop_event = threading.Event()

    threading.Thread(target=grabber, args=(latest, args, deadline),
                     name="camera-grabber", daemon=True).start()
    threading.Thread(target=arm.run, name="arm-send", daemon=True).start()
    threading.Thread(target=arm.track_loop, args=(latest, deadline),
                     name="track", daemon=True).start()
    threading.Thread(target=arm.senses_loop, args=(latest, deadline),
                     name="senses", daemon=True).start()
    threading.Thread(target=arm.latent_loop, args=(latest, deadline),
                     name="latents", daemon=True).start()
    threading.Thread(target=arm.room_loop, args=(deadline,),
                     name="room", daemon=True).start()
    threading.Thread(target=arm.learn_twin, name="twin-learn", daemon=True).start()
    threading.Thread(target=arm.seat_loop, args=(deadline,),
                     name="seat", daemon=True).start()
    threading.Thread(target=arm.attend_loop, args=(deadline,),
                     name="attend", daemon=True).start()
    threading.Thread(target=arm.refresh_loop, args=(deadline,),
                     name="nightly-refresh", daemon=True).start()
    threading.Thread(target=arm.alarm_loop, args=(deadline,),
                     name="alarm", daemon=True).start()
    threading.Thread(target=arm.room3d_loop, args=(deadline,),
                     name="room3d", daemon=True).start()
    threading.Thread(target=arm.working_loop, args=(deadline,),
                     name="working", daemon=True).start()
    threading.Thread(target=arm.selfcheck_loop, args=(latest, deadline),
                     name="selfcheck", daemon=True).start()
    threading.Thread(target=arm.feel_loop, args=(latest, deadline),
                     name="feel", daemon=True).start()
    arm.latest = latest
    threading.Thread(target=arm.sight_loop, args=(deadline,),
                     name="sight", daemon=True).start()
    threading.Thread(target=arm.glance_loop, args=(deadline,),
                     name="glance", daemon=True).start()
    brain = arm.make_brain_host(latest)
    threading.Thread(target=brain.loop, args=(deadline,),
                     name="brain", daemon=True).start()
    threading.Thread(target=lambda: _quietly(
        arm, lambda: arm.start_body_api(brain), "body API"),
        name="body-api-start", daemon=True).start()
    threading.Thread(target=arm.hear_loop, args=(deadline,),
                     name="hearing", daemon=True).start()

    srv = QuietServer((host, args.port), make_handler({
        "arm": arm, "latest": latest, "deadline": deadline, "brain": brain,
        "fps": args.fps, "stop": stop_event}))
    srv.daemon_threads = True
    # handle_request() waits for a request; without a timeout the deadline
    # was only checked when someone next opened the page. A run that ended
    # at 23:20 was still holding the camera and the serial port at 00:17,
    # loops stopped, until a health check happened to arrive (2026-10-09) --
    # and the 08:10 start needs both free.
    srv.timeout = 1.0
    log(f"backend={backend.name} page build {BUILD}")
    log(f"serving http://{host}:{args.port}/ (http://msi:{args.port}/) "
        f"for {args.minutes:.0f} min")
    try:
        while not stop_event.is_set() and time.time() < deadline:
            srv.handle_request()
    except KeyboardInterrupt:
        log("interrupted")
    finally:
        stop_event.set()
        arm.stop.set()
        latest.stop.set()
        srv.server_close()
        time.sleep(0.3)
        backend.close()
        log(f"stopped. taught poses are in {TAUGHT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
