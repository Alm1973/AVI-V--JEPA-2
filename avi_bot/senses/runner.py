"""The senses, running on the dashboard's own camera stream.

The Oct 12 version took the camera for itself, so senses and everything else
could not run together. Here frames come from whoever owns the camera, and this
loop only reads them.

Hands at up to 15 Hz, body and face at 5 Hz, on the CPU at 640x480 (3% of the
MSI, measured 2026-10-12). Face vectors once a second, tagged with a track id:
one face followed across frames gives the identity model its same-person pairs
for free (avi_home/learn/identity.py).

PRIVACY: frames never leave memory. Only events, a time series and numbers
derived from a frame are stored, and they stay on the MSI.

The camera is on the wrist: `view()` says what it holds right now, and while it
moves nothing is learned and nothing is concluded (senses/events.py).
"""
import math
import os
import time
import urllib.request

from avi_bot.senses import events as E
from avi_bot.senses.faces import Faces

MODEL_URLS = {
    "gesture_recognizer.task": "https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/latest/gesture_recognizer.task",
    "pose_landmarker_lite.task": "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task",
    "face_landmarker.task": "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task",
    "face_detection_yunet_2023mar.onnx": "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx": "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
}
RATES = {"hands": 15.0, "body": 5.0, "face": 5.0}
VECTOR_EVERY = {"hand": 0.5, "face_blend": 1.0, "pose": 1.0, "face_id": 1.0}
LYING_DEG = 55.0           # torso this far from vertical in the image = lying
VIS = 0.5                  # landmark visibility needed to use it
SAVE_LEARNED_S = 60.0
SIZE = (640, 480)
TRACK_IOU = 0.3            # same box from one face look to the next = same face
TRACK_GAP_S = 3.0          # longer unseen than this = a new track


def box_of(points):
    xs = [min(1.0, max(0.0, p.x)) for p in points]
    ys = [min(1.0, max(0.0, p.y)) for p in points]
    if not xs:
        return None
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    return ((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0)


def body_of(landmarks, aspect):
    seen = [p for p in landmarks if getattr(p, "visibility", 1.0) >= VIS]
    box = box_of(seen)
    if box is None:
        return None
    sh, hp = (landmarks[11], landmarks[12]), (landmarks[23], landmarks[24])
    lying = None
    if all(p.visibility >= VIS for p in sh + hp):
        dx = ((hp[0].x + hp[1].x) - (sh[0].x + sh[1].x)) / 2 * aspect
        dy = ((hp[0].y + hp[1].y) - (sh[0].y + sh[1].y)) / 2
        lying = math.degrees(math.atan2(abs(dx), abs(dy))) > LYING_DEG
    return E.Body(box, lying)


def head_pose(matrix):
    """(yaw, pitch) in degrees from a face transformation matrix."""
    r = matrix[:3, :3]
    yaw = math.degrees(math.atan2(r[0][2], r[2][2]))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, -r[1][2]))))
    return yaw, pitch


def hand_vector(points):
    """21 points relative to the wrist, scaled to unit size: position- and
    distance-free, so the same hand shape gives the same vector anywhere."""
    w = points[0]
    rel = [(p.x - w.x, p.y - w.y, p.z - w.z) for p in points]
    scale = max(math.sqrt(x * x + y * y + z * z) for x, y, z in rel) or 1.0
    return [v / scale for xyz in rel for v in xyz]


def iou(a, b):
    """Overlap of two (x, y, w, h) boxes, corner-based."""
    ax1, ay1, bx1, by1 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    ix = max(0.0, min(ax1, bx1) - max(a[0], b[0]))
    iy = max(0.0, min(ay1, by1) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


class Tracks:
    """Which face is which from one look to the next. Id only, no identity:
    two looks with the same id are almost surely one person, which is the
    label the identity model learns from."""

    def __init__(self, first_id=1):
        self.next_id = first_id
        self.live = []               # [{"id", "box", "ts"}]

    def assign(self, ts, boxes):
        self.live = [t for t in self.live if ts - t["ts"] <= TRACK_GAP_S]
        out, free = [], list(self.live)
        for box in boxes:
            best, score = None, TRACK_IOU
            for t in free:
                s = iou(box, t["box"])
                if s >= score:
                    best, score = t, s
            if best is None:
                best = {"id": self.next_id, "box": box, "ts": ts}
                self.next_id += 1
                self.live.append(best)
            else:
                free.remove(best)
                best.update(box=box, ts=ts)
            out.append(best["id"])
        return out


class Eyes:
    """The frozen models. Downloaded once, a few MB each, then local."""

    def __init__(self, folder):
        import cv2
        from mediapipe.tasks.python import BaseOptions, vision
        self.folder = folder

        def base(name):
            return BaseOptions(model_asset_path=self.path(name))
        video = vision.RunningMode.VIDEO
        self.hands = vision.GestureRecognizer.create_from_options(
            vision.GestureRecognizerOptions(
                base_options=base("gesture_recognizer.task"),
                running_mode=video, num_hands=2))
        self.body = vision.PoseLandmarker.create_from_options(
            vision.PoseLandmarkerOptions(
                base_options=base("pose_landmarker_lite.task"),
                running_mode=video, num_poses=2))
        self.face = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=base("face_landmarker.task"),
                running_mode=video, num_faces=3,
                output_face_blendshapes=True,
                output_facial_transformation_matrixes=True))
        self.finder = cv2.FaceDetectorYN.create(
            self.path("face_detection_yunet_2023mar.onnx"), "", SIZE,
            score_threshold=0.7)
        self.namer = cv2.FaceRecognizerSF.create(
            self.path("face_recognition_sface_2021dec.onnx"), "")

    def path(self, name):
        path = os.path.join(self.folder, name)
        if not os.path.isfile(path):
            os.makedirs(self.folder, exist_ok=True)
            urllib.request.urlretrieve(MODEL_URLS[name], path)
        return path

    def face_vectors(self, frame):
        """[(box, 128 numbers)], or []. Numbers, never the crop."""
        _, found = self.finder.detect(frame)
        if found is None:
            return []
        out = []
        for row in found:
            crop = self.namer.alignCrop(frame, row)
            out.append((tuple(float(v) for v in row[:4]),
                        [float(v) for v in self.namer.feature(crop).flatten()]))
        return out


class Loop:
    """Frames in, events out. `frames()` returns (bgr frame, seq) or (None, _);
    `view()` returns (view label or None, at the seat?)."""

    def __init__(self, frames, store, view=lambda: ("seat", True),
                 on_event=None, note=print, folder="models", clock=time.time):
        self.frames = frames
        self.store = store
        self.view = view
        self.on_event = on_event
        self.note = note
        self.clock = clock
        self.folder = folder
        self.senses = E.Senses(lights_hist=store.load("lights_hist"),
                               decoys=store.load("decoys"))
        self.tracks = Tracks(first_id=int(store.load("next_track", 1) or 1))
        self.faces = self._load_faces()
        self.last_obs = None
        self.fps = 0.0
        self.error = None
        self.alive_at = None

    def save_learned(self):
        self.store.save("lights_hist", self.senses.lights.hist)
        self.store.save("decoys", self.senses.decoys_saved())
        self.store.save("next_track", self.tracks.next_id)
        self.store.save("faces", self.faces.saved())

    def _load_faces(self):
        """Everyone seen before, so nobody is greeted as new after a restart. The
        first time, that's learned from the face vectors already stored."""
        saved = self.store.load("faces")
        if saved is not None:
            return Faces(saved)
        faces = Faces()
        try:
            faces.learn_quietly(self.store.vectors("face_id"))
        except Exception as exc:
            self.note(f"couldn't learn past faces: {exc!r}")
        self.store.save("faces", faces.saved())
        return faces

    def emit(self, ev):
        self.store.event(ev)
        if self.on_event is not None:
            self.on_event(ev)

    def run(self, deadline, should_stop=lambda: False):
        import cv2
        import mediapipe as mp
        try:
            eyes = Eyes(self.folder)
        except Exception as exc:
            self.error = repr(exc)[:200]
            self.note(f"senses could not start: {exc!r}")
            return
        self.note("senses: watching")
        t0 = time.monotonic()
        due = {k: 0.0 for k in RATES}
        vec_due = {k: 0.0 for k in VECTOR_EVERY}
        last_ms, seq, frames = -1, -1, 0
        next_save = t0 + SAVE_LEARNED_S
        window_at, window_n = t0, 0
        while time.time() < deadline and not should_stop():
            try:
                frame, seq = self.frames(seq)
                if frame is None:
                    time.sleep(0.2)
                    continue
                if frame.shape[1] != SIZE[0] or frame.shape[0] != SIZE[1]:
                    frame = cv2.resize(frame, SIZE)
                frames += 1
                window_n += 1
                mono, ts = time.monotonic(), self.clock()
                self.alive_at = ts
                ms = max(last_ms + 1, int((mono - t0) * 1000))
                last_ms = ms
                h, w = frame.shape[:2]
                image = mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                label, seat = self.view()
                obs = E.Obs(ts=ts, brightness=float(frame.mean()), view=label,
                            seat=seat)
                run = {k for k, hz in RATES.items() if mono >= due[k]}
                for k in run:
                    due[k] = mono + 0.9 / RATES[k]
                if "hands" in run:
                    self._hands(eyes, image, ms, obs, ts, mono, vec_due)
                if "body" in run:
                    self._body(eyes, image, ms, obs, ts, mono, vec_due, w / h)
                if "face" in run:
                    self._face(eyes, image, ms, obs, ts, mono, vec_due)
                if mono >= vec_due["face_id"]:
                    vec_due["face_id"] = mono + VECTOR_EVERY["face_id"]
                    self._face_ids(eyes, frame, ts)
                for ev in self.senses.update(obs):
                    self.emit(ev)
                row = self.senses.sample(ts)
                if row:
                    self.store.sample(row)
                    self.store.commit()
                self.last_obs = obs
                if mono - window_at >= 5.0:
                    self.fps = window_n / (mono - window_at)
                    window_at, window_n = mono, 0
                if mono >= next_save:
                    self.save_learned()
                    next_save = mono + SAVE_LEARNED_S
            except Exception as exc:
                self.error = repr(exc)[:200]
                self.note(f"senses error (continuing): {exc!r}")
                time.sleep(1.0)
        self.save_learned()
        self.store.commit()

    def _hands(self, eyes, image, ms, obs, ts, mono, vec_due):
        r = eyes.hands.recognize_for_video(image, ms)
        obs.hands = []
        for i, pts in enumerate(r.hand_landmarks):
            top = r.gestures[i][0] if r.gestures and r.gestures[i] else None
            side = (r.handedness[i][0].category_name
                    if r.handedness and r.handedness[i] else "")
            obs.hands.append(E.Hand(top.category_name if top else "None",
                                    top.score if top else 0.0, side))
            if mono >= vec_due["hand"]:
                self.store.vector(ts, "hand", hand_vector(pts))
        if r.hand_landmarks and mono >= vec_due["hand"]:
            vec_due["hand"] = mono + VECTOR_EVERY["hand"]

    def _body(self, eyes, image, ms, obs, ts, mono, vec_due, aspect):
        r = eyes.body.detect_for_video(image, ms)
        obs.bodies = [b for b in (body_of(lm, aspect) for lm in r.pose_landmarks)
                      if b]
        if r.pose_landmarks and mono >= vec_due["pose"]:
            self.store.vector(ts, "pose",
                              [v for p in r.pose_landmarks[0]
                               for v in (p.x, p.y, p.z, p.visibility)])
            vec_due["pose"] = mono + VECTOR_EVERY["pose"]

    def _face(self, eyes, image, ms, obs, ts, mono, vec_due):
        r = eyes.face.detect_for_video(image, ms)
        obs.faces = []
        for i, lm in enumerate(r.face_landmarks):
            blend = ({c.category_name: c.score for c in r.face_blendshapes[i]}
                     if r.face_blendshapes else {})
            yaw, pitch = (head_pose(r.facial_transformation_matrixes[i])
                          if r.facial_transformation_matrixes else (90.0, 90.0))
            obs.faces.append(E.Face(
                box_of(lm), yaw, pitch, blend.get("jawOpen", 0.0),
                (blend.get("eyeBlinkLeft", 0.0)
                 + blend.get("eyeBlinkRight", 0.0)) / 2))
        if r.face_blendshapes and mono >= vec_due["face_blend"]:
            self.store.vector(ts, "face_blend",
                              [c.score for c in r.face_blendshapes[0]])
            vec_due["face_blend"] = mono + VECTOR_EVERY["face_blend"]

    def _face_ids(self, eyes, frame, ts):
        if getattr(self, "faces_changed", False):
            # Merged from another thread (same_person); the store is this thread's.
            self.faces_changed = False
            self.store.save("faces", self.faces.saved())
        found = eyes.face_vectors(frame)
        ids = self.tracks.assign(ts, [box for box, _ in found])
        for track, (_, vec) in zip(ids, found):
            self.store.vector(ts, "face_id", [float(track)] + vec)
            new = self.faces.seen(ts, track, vec)
            if new is not None:
                self.emit(new)
                self.store.save("faces", self.faces.saved())
