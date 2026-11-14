"""Live hearing: the mic -> "hey AVI" -> one command -> text.

THE WAKE WORD IS HEARD BY SPEECH RECOGNITION, NOT A WAKE MODEL
He wants "hey AVI". openWakeWord has no pretrained "hey AVI", and training
one means thousands of synthetic clips and a long GPU run on a card that is
already full. So the wake word is spotted the way a person would: every
stretch of speech is transcribed by a small fast model (tiny.en, ~0.2 s on
the CPU for a few seconds of audio), and only one that STARTS with "hey AVI"
goes on. That one is transcribed again by the accurate model (small.en),
and everything after the wake word is the command.

What is said without "hey AVI" is dropped right there: not logged, not
kept, not sent anywhere. The mic is in his room.

THE PIECES
- Ear cuts the stream into utterances: speech start (energy over an
  adaptive floor, two frames in a row) to END_SILENCE_S of quiet, with a
  short pre-roll so the "h" of "hey" is not clipped. Counted in frames, not
  wall time, so the tests are exact.
- Hearing decides what an utterance is: nothing, a stop, a bare wake ("hey
  AVI" and a pause: the next utterance within AWAKE_S is the command, no wake
  word needed), a command, or a follow-up (his answer right after V spoke
  or acted, which needs no wake word either). A window is judged by when he
  began speaking, and an "um" or a cough does not use one up.
- A stop works with no wake word and no model: the fast transcript alone
  decides, so "stop" can't wait on the cloud. The off switch is not up to V.
- The echo gate (listener.deaf) stops an utterance from starting while V
  is making sound. On the laptop's mic and speakers that gate is all there
  is; a ReSpeaker adds its own echo canceller, because V's voice then
  plays through the same board.
"""
import collections
import re
import time

import numpy as np

from avi_bot.hearing.listener import HEY_AVI

RATE = 16000
FRAME = 1280                 # 80 ms
PREROLL_S = 0.4
START_FRAMES = 2             # loud frames in a row that start speech
MIN_VOICED_S = 0.25          # shorter is a click or a cough
END_SILENCE_S = 0.45          # was 0.55; a sentence split in two is joined by the mind now (2026-11-03)
MAX_S = 8.0
# int16 units; a floor under the adaptive one. It was 300, set for the ReSpeaker. On the
# laptop mic his normal voice peaks around 1100-2600 over a noise floor of about 35, so
# its RMS rarely reached 300 and whole sentences were never noticed (2026-11-01).
MIN_SPEECH_RMS = 90.0
SPEECH_OVER_FLOOR = 3.0
TARGET_PEAK = 0.5            # what a utterance is scaled to before transcribing
MAX_GAIN = 12.0
SPOT_S = 3.0                 # the wake word is in the first seconds
NEAR_MAX_S = 4.0             # a near-miss is re-heard by the careful model only if this short
AWAKE_S = 6.0                # after a bare "hey AVI", the command window
# After V speaks or acts, his reply needs no wake word. Ten seconds was too short to
# think of one, and every exchange starts it again (Hearing.spoke).
FOLLOW_S = 25.0
# His words keep it open only a little, and never long past V's last words or act. They
# used to start the full window again, so once open, anyone talking in the room kept it
# open for good, and all of it went to the models (2026-11-01, a whole conversation).
FOLLOW_MORE_S = 12.0
PRESENT_S = 20.0             # someone seen this recently: no wake word needed
FOLLOW_CAP_S = 45.0
STOP_MAX_WORDS = 5           # longer is talk that happens to contain "stop"
# The careful model's hint: its name, his, and the words he uses with it most. "Look at
# my bed" came out "look at my dad", "bed view" "bad news", and Shaurya "Shari" and
# "Shara" (2026-11-06). Short, so it can't talk the model into hearing them in noise.
CAREFUL_HINT = "Hey V. Shaurya: look at my bed, my desk, wake me up, the alarm."
# Two checks added 2026-11-13 (his go), after the chair test with his fan and music on:
# the quick model found "hey V" in only 2 of 6 of his tries, and a sound from the music
# 20 s after V spoke would have been taken as his reply.
# 1. A short utterance the quick model heard nothing in, or wasn't sure of, is re-heard
#    by the careful model, which must hear the wake word plainly at the start, and be
#    sure of it, before V wakes.
SPOT_UNSURE = -0.8           # the quick model's mean log-probability under this: not sure
RESCUE_SURE = -1.0           # the careful model must be at least this sure to wake V
# Room test (2026-11-13): the quick model was sure, and wrong, on 6 of 11 of his "hey V"s
# away from his chair (0 of 3 while walking). Once his level is known, a short utterance
# at his level (no more than this far under it) is re-heard too, however sure it was.
RESCUE_NEAR_DB = 15.0
RESCUE_WAKE = re.compile(
    r"^\W*(?:hey|hi|hay|okay|ok)\W+(?:v|vee|vi|a\W{0,2}v\W{0,2}i|avi|avee)\b\W*", re.I)
# 2. In the reply window, a sound far quieter than his own voice is not him. His voice
#    is learned from what he says after "hey V". Measured: his replies at most 15 dB
#    under his normal level (whispering, chair test v2); the music's false reply 19 dB
#    under (v3); faint room sounds 23 dB and more (v2).
QUIET_REPLY_DB = 17.0
# 3. (2026-11-13, his go) With music as loud as him, only the voice tells them apart. In
#    the reply window and right after a bare "hey V", what is heard must sound like him
#    or like someone who said "hey V" lately (hearing/voice_id.py), unless someone other
#    than him is in view: then it may be them, and is passed on as before.
TALKER_S = 1200.0            # a voice that said "hey V" may reply for this long
VOICE_MIN = 3                # his level is used once this many wakes have set it
VOICE_KEEP = 12
SPOT_MODEL = "tiny.en"
ASR_MODEL = "small.en"
# The ReSpeaker Lite only, for both (his decision, 2026-11-13). The laptop's mic array,
# the webcam's mic and the laptop's speakers used to be taken when it was missing; now
# V says it has no working microphone or speaker instead (body_state, the page).
MICS = ("respeaker",)
SPEAKERS = ("respeaker",)
NO_BOARD = "the ReSpeaker Lite is not connected"

# "Stop", "AVI stop", "stop it", "stop moving", "be quiet", "shut up".
STOP_WORDS = re.compile(
    r"\b(?:stop|shut up|be quiet|quiet|enough|halt|freeze)\b", re.I)


def is_stop(text):
    """A short utterance that is a command to stop, wake word or not."""
    text = (text or "").strip()
    return bool(text and len(text.split()) <= STOP_MAX_WORDS
                and STOP_WORDS.search(text))


GREETING = re.compile(r"^(?:h[ae]+y+a?|hi+|high|hay|hei|okay|ok|yo)$")
# Words that sound like the name on a far mic but are everyday talk.
NOT_THE_NAME = {"away", "above", "aware", "about", "abide", "avoid",
                # sound like "V" here, but are everyday talk after a "hey"
                "we", "be", "wee", "why", "way", "bye", "by", "buy", "view", "fee", "few",
                "vow", "bow", "boy", "bay", "fey", "very", "for", "free"}
NAMES = ("v", "vi", "avi", "avri")   # V, its name; avi, its old one ("Avery", "Aubrey")


def _key(word):
    """A rough sound of a word: b/f/w read as v, the first vowel as a, the last
    as i, the ones between dropped. 'Abby', 'Ava', 'ay vee', 'Avie' -> 'avi'."""
    w = re.sub(r"[^a-z]", "", word.lower())
    w = w[:1] + w[1:].replace("h", "")
    w = re.sub(r"[bfw]", "v", w)
    w = re.sub(r"(.)\1+", r"\1", w)
    parts = re.findall(r"[aeiouy]+|[^aeiouy]+", w)
    out = []
    for i, part in enumerate(parts):
        if part[0] in "aeiouy":
            if i == 0:
                out.append("a" if part[0] == "a" else part)
            elif i == len(parts) - 1:
                out.append("i")
        else:
            out.append(part)
    return re.sub(r"(.)\1+", r"\1", "".join(out))


def _distance(a, b):
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1,
                                       prev + (ca != cb))
    return row[-1]


def _name_len(tokens, near=False, sizes=(1, 2, 3)):
    """How many leading tokens sound like the name (0: none). Short pieces may
    run together ('a v i', 'ay vee'); a longer word must stand alone."""
    for n in sizes:
        group = tokens[:n]
        if len(group) < n or (n > 1 and any(len(t) > 3 for t in group)):
            continue
        word = "".join(group)
        if word in NOT_THE_NAME:
            continue
        key = _key(word)
        if key in NAMES or (near and key[:1] == "a"
                            and min(_distance(key, k) for k in NAMES) <= 1):
            return n
    return 0


def _lead(text, near=False):
    """(end offset in text, words matched) of a wake-like start, or None."""
    toks = [(m.group().lower(), m.end()) for m in re.finditer(r"[A-Za-z]+", text)]
    words = [t for t, _ in toks[:5]]
    if words and GREETING.match(words[0]):
        n = _name_len(words[1:], near)
        return (toks[n][1], n + 1) if n else None
    if _name_len(words, near, sizes=(3,)):
        # no "hey" heard, but spelled out: "a v i", "ay vee eye"
        return toks[2][1], 3
    if near and words and _name_len(words[:1], near):
        return toks[0][1], 1
    return None


def wake_split(text):
    """'Hey AVI, look left.' -> (True, 'look left.'); no wake -> (False, '').

    The strict spellings first, then the way a small model hears "hey AVI"
    from across a room ('hey Ava', 'hey Abby', 'hey ay vee', 'a v i', 'hey
    Avery'), judged by sound on the first few words only. A greeting is still
    required unless the name is spelled out, so talk that merely starts with a
    name, and 'hey everybody', do not wake it.
    """
    text = text or ""
    m = HEY_AVI.match(text)
    if m:
        return True, text[m.end():].strip()
    got = _lead(text)
    if not got:
        return False, ""
    return True, re.sub(r"^\W+", "", text[got[0]:]).strip()


def wake_near(text):
    """Is this close to a wake word without being one? The fast model's text
    only; the careful model decides."""
    return not wake_split(text)[0] and _lead(text or "", near=True) is not None


FILLERS = {"um", "umm", "uh", "uhh", "er", "erm", "hm", "hmm", "mm", "mhm",
           "ah", "oh", "eh", "huh", "ha", "hah"}


def is_filler(text):
    """An 'um', a cough written as [coughs], or less than two letters: nothing
    to answer, so it must not use up a window."""
    text = re.sub(r"[\[(*][^\])*]*[\])*]", " ", text or "")
    words = re.findall(r"[a-z']+", text.lower())
    return (not words or all(w in FILLERS for w in words)
            or sum(len(w) for w in words) < 2)


def level_db(samples):
    """How loud an utterance is where it is loudest: the 90th percentile of its 80 ms
    frames' RMS, in dBFS. Silence before or after does not pull it down."""
    a = np.asarray(samples, dtype=np.float32)
    n = len(a) // FRAME
    if n == 0:
        return -120.0
    r = np.sqrt((a[:n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1))
    return float(20.0 * np.log10(max(float(np.percentile(r, 90)), 1e-6) / 32768.0))


def _frames(seconds):
    return max(1, int(round(seconds * RATE / FRAME)))


def rms(frame):
    x = np.asarray(frame, dtype=np.float32)
    return float(np.sqrt((x * x).mean())) if x.size else 0.0


# What Whisper writes for noise and for videos in the room, learned from its
# training captions. Never a reply to V.
NOT_SPEECH = re.compile(r"\b(for watching|subscribe|this video|see you (in the )?next"
                        r"|subtitles by|amara\.org)\b", re.I)
# Scraps of the same kind that are too short for that: seen in the log as him talking
# when the room was quiet. The whole utterance has to be one of these, so "what are you
# watching" and "it was time to go" still count. "yes", "no", "thanks", "sure" and the
# rest of what people really answer are not here and must never be.
NOT_A_REPLY = {"watching", "it was time", "you", "the end"}
ECHO_WINDOW_S = 20.0


def for_v(kind, text, since_v_s, v_asked, looking, names, asks):
    """Whether words it heard were meant for V. Only these reach the mind or any log.

    In the Phase 0 test (2026-11-09) 32 of 42 lines it heard were people talking in
    the room: with anyone in view, everything said reached the mind, and V told a joke
    because of a line it overheard. Being in view is no longer enough. It's for V if:
      - he said "hey V" (kind "command"), or its name anywhere;
      - V spoke under FOLLOW_S ago and either asked something or he's facing V;
      - he's facing V and it's worded as a request or a question.
    since_v_s: seconds from V finishing speaking to these words, None if never.
    """
    if kind == "command" or names.search(text or ""):
        return True
    if since_v_s is not None and 0 <= since_v_s <= FOLLOW_S and (v_asked or looking):
        return True
    return bool(looking and asks.search(text or ""))


def not_a_reply(text):
    """Noise Whisper turned into words: no reply to anything V said."""
    clean = " ".join(re.findall(r"[a-z']+", (text or "").lower()))
    # "Shh", "Shhh!": what Whisper writes for a hiss or a fan. He's never said it to V,
    # and taken as words it went quiet on him twice in one evening (2026-11-05).
    return bool(NOT_SPEECH.search(text or "") or clean in NOT_A_REPLY
                or re.fullmatch(r"(?:sh+ ?)+", clean))


def echo_of(heard, said):
    """Is this V's own voice coming back through the mic? Most of the words
    heard are words it just said."""
    words = re.findall(r"[a-z']+", (heard or "").lower())
    spoken = set(re.findall(r"[a-z']+", (said or "").lower()))
    # Short ones must match word for word: "I'm out of bed, look." was dropped as an
    # echo of "...until you're out of bed" (4 of 5 words, 2026-11-07).
    need = 1.0 if len(words) < 6 else 0.75
    return len(words) >= 2 and sum(w in spoken for w in words) / len(words) >= need


class Ear:
    """Utterances out of a stream of FRAME-sized int16 chunks."""

    def __init__(self, listener=None, clock=time.time):
        self.listener = listener
        self.clock = clock
        self.pre = collections.deque(maxlen=_frames(PREROLL_S))
        self.buf = None
        self.floor = None
        self.loud = 0
        self.utterances = 0
        self.ignored = 0             # speech starts dropped by the echo gate
        self.cut = 0                 # utterances cut off when V began to talk
        self.clicks = 0              # sounds too short to be speech
        self.began = self.last_began = 0.0    # when the latest utterance started
        self.gated = False           # this speech start is already counted

    def threshold(self):
        return max(MIN_SPEECH_RMS, SPEECH_OVER_FLOOR * (self.floor or 0.0))

    def _track_floor(self, level):
        # Up slowly (talk barely moves it), down fast. Always tracked: gated
        # on "below the threshold", a fan louder than MIN_SPEECH_RMS from the
        # first frame never became the floor and counted as speech forever.
        if self.floor is None:
            self.floor = level
        elif level < self.floor:
            self.floor = 0.9 * self.floor + 0.1 * level
        else:
            self.floor = 0.999 * self.floor + 0.001 * level

    @property
    def listening(self):
        return self.buf is not None

    def feed(self, frame):
        """One FRAME of int16 mono. Returns a finished utterance or None."""
        frame = np.asarray(frame, dtype=np.int16)
        level = rms(frame)
        loud = level >= self.threshold()
        if self.buf is None:
            self.pre.append(frame)
            self.loud = self.loud + 1 if loud else 0
            self._track_floor(level)
            if not loud:
                self.gated = False
            if self.loud < START_FRAMES:
                return None
            if self.listener is not None and self.listener.deaf:
                if not self.gated:
                    self.ignored += 1
                    self.gated = True
                # V is talking: that is its own voice. In the echo tail after
                # it stopped, though, he may already have begun: keep the count
                # so the moment the gate opens the speech starts, with the
                # pre-roll holding what he said under the tail.
                if not getattr(self.listener, "in_tail", False):
                    self.loud = 0
                else:
                    self.loud = START_FRAMES
                return None
            self.buf = list(self.pre)
            self.voiced = self.loud
            self.silent = 0
            self.loud = 0
            self.gated = False
            self.began = self.clock()
            return None
        if self.listener is not None and self.listener.deaf:
            # V started talking over this, so the rest would be its own voice.
            self.buf = None
            self.pre.clear()
            self.ignored += 1
            self.cut += 1
            return None
        self.buf.append(frame)
        if loud:
            self.voiced += 1
            self.silent = 0
        else:
            self.silent += 1
        if (self.silent < _frames(END_SILENCE_S)
                and len(self.buf) < _frames(PREROLL_S) + _frames(MAX_S)):
            return None
        out, voiced = np.concatenate(self.buf), self.voiced
        self.buf = None
        self.pre.clear()
        if voiced < _frames(MIN_VOICED_S):
            self.clicks += 1
            return None
        self.utterances += 1
        self.last_began = self.began
        return out


class Hearing:
    """An utterance -> ("stop", text), ("command", text), ("followup", text),
    ("wake", "") or None.

    The counts say what went wrong without keeping a word: spotted/woke, blank
    (the fast model heard nothing in it), near (a wake word it nearly heard),
    rescued (of those, the careful model confirmed), fillers (an um or a
    cough in a window, which was kept open).
    """

    def __init__(self, spot, transcribe, clock=time.time, awake_s=AWAKE_S,
                 debug=None, voice_id=None, his_face=None, guest_here=None):
        self.spot = spot                  # (samples, rate) -> rough text
        self.transcribe = transcribe      # (samples, rate) -> careful text
        self.clock = clock
        self.awake_s = awake_s
        self.debug = debug or (lambda: False)
        self._t = None
        self.trace = None                 # set only while debug() is on
        self.awake_until = 0.0
        self.follow_until = 0.0
        self.follow_cap = 0.0             # his words can't hold it open past this
        self.spoke_at = 0.0               # when V last finished speaking or acting
        self.spotted = 0                  # utterances checked for the wake
        self.woke = 0
        self.blank = 0
        self.near = 0
        self.rescued = 0
        self.fillers = 0
        self.checked = 0                  # short utterances re-heard because the quick model missed
        self.recovered = 0                # of those, woke V
        self.checked_sure = 0             # of the checked, ones the quick model was sure of
        self.too_quiet = 0                # reply-window sounds dropped as far quieter than him
        self.voice = collections.deque(maxlen=VOICE_KEEP)    # his level, from his wakes
        self.voice_id = voice_id          # whose voice (hearing/voice_id.py), or None
        if voice_id is not None and hasattr(voice_id, "levels_db"):
            # His level, kept with his voiceprint: known from the first utterance after
            # a start, not only after three wakes.
            self.voice.extend(voice_id.levels_db()[-VOICE_KEEP:])
        self.his_face = his_face or (lambda: False)      # his face in view now
        self.guest_here = guest_here or (lambda: False)  # someone else in view now
        self.talkers = []                 # [(voice vector, when)] of who said "hey V"
        self.not_their_voice = 0          # dropped: didn't sound like anyone talking with V
        self.voice_errors = 0

    def seen_someone(self, present_s=PRESENT_S):
        """Someone is in view: what's said needs no "hey V" while they are, and a little
        after. He asked (2026-11-04) that it wake on its own for anyone it sees, him or
        not. Talk with nobody in view still needs the wake word, so a TV or a voice from
        the next room doesn't start a conversation."""
        now = self.clock()
        self.follow_until = max(self.follow_until, now + present_s)
        self.follow_cap = max(self.follow_cap, now + present_s)

    def spoke(self, follow_s=FOLLOW_S):
        """AVI just finished speaking, or acted: his next words may be the
        reply."""
        now = self.clock()
        self.spoke_at = now
        self.follow_until = now + follow_s
        self.follow_cap = now + max(follow_s, FOLLOW_CAP_S)

    def _careful(self, samples):
        text = (self.transcribe(samples, RATE) or "").strip()
        if self._t is not None:
            self._t["careful"] = text
        woke, rest = wake_split(text)
        return rest if woke else text

    def hear(self, samples, began=None):
        """began: when he started speaking. A window is judged by that, not
        by when the utterance and its transcription were finished."""
        self._t = {} if self.debug() else None
        got = self._decide(samples, began)
        if got and got[0] == "command":
            # He spoke to it by name, so he may keep talking.
            self.spoke()
        elif got and got[0] == "followup":
            # He may add to what he said. Only V answering opens it fully again.
            self.follow_until = max(self.follow_until,
                                    min(self.clock() + FOLLOW_MORE_S, self.follow_cap))
        self.trace = None
        if self._t is not None:
            self.trace = dict(self._t, got=got[0] if got else None)
        return got

    def voice_db(self):
        """His usual level, once it has been heard enough; else None."""
        if len(self.voice) < VOICE_MIN:
            return None
        return float(np.median(list(self.voice)))

    def _vector(self, samples):
        if self.voice_id is None:
            return None
        try:
            return self.voice_id.vector(samples)
        except Exception:
            self.voice_errors += 1        # a broken model must not stop him being heard
            return None

    def _theirs(self, samples, now):
        """Could this be someone talking with V? Yes when nothing is known to say no:
        no voice model, no vector, someone else in view, or no voice known yet."""
        vec = self._vector(samples)
        if vec is None or self.guest_here():
            return True
        from avi_bot.hearing import voice_id as voice_id_mod
        self.talkers = [(v, t) for v, t in self.talkers if now - t <= TALKER_S]
        if self.voice_id.is_him(vec):
            return True
        if any(voice_id_mod.alike(v, vec) >= voice_id_mod.MATCH for v, _ in self.talkers):
            return True
        if self.voice_id.print_() is None and not self.talkers:
            return True
        self.not_their_voice += 1
        return False

    def _woke_by(self, samples, now, level=None):
        """Who said "hey V": they may reply, and if it is him, his voiceprint (and how
        loud he is) learns."""
        vec = self._vector(samples)
        if vec is None:
            return
        self.talkers = [(v, t) for v, t in self.talkers if now - t <= TALKER_S] + [(vec, now)]
        try:
            self.voice_id.learn(vec, his_face=self.his_face(), level=level)
        except Exception:
            self.voice_errors += 1

    def _far_quieter(self, level):
        voice = self.voice_db()
        return voice is not None and level < voice - QUIET_REPLY_DB

    def _rescue(self, samples, level):
        """A short utterance the quick model missed: the careful model decides, and only
        a plain, sure "hey V" at the start wakes V. Returns its text, or None."""
        self.checked += 1
        scored = getattr(self.transcribe, "scored", None)
        if scored is not None:
            text, sure = scored(samples, RATE)
        else:
            text, sure = self.transcribe(samples, RATE), None
        text = (text or "").strip()
        if self._t is not None:
            self._t["careful"] = text
        if not RESCUE_WAKE.match(text) or (sure is not None and sure < RESCUE_SURE):
            return None
        self.recovered += 1
        return text

    def _decide(self, samples, began):
        self.spotted += 1
        scored = getattr(self.spot, "scored", None)
        if scored is not None:
            rough, rough_sure = scored(samples[:int(SPOT_S * RATE)], RATE)
        else:
            rough, rough_sure = self.spot(samples[:int(SPOT_S * RATE)], RATE), None
        rough = (rough or "").strip()
        level = level_db(samples)
        if self._t is not None:
            self._t["spot"] = rough
        if not rough:
            self.blank += 1
        if is_stop(rough) or is_stop(wake_split(rough)[1]):
            self.awake_until = self.follow_until = 0.0
            return ("stop", rough)
        now = self.clock()
        at = now if began is None else began
        if at < self.awake_until:
            # Right after a bare "hey AVI": this is the command.
            if self._far_quieter(level):
                self.too_quiet += 1
                return None               # the window stays open
            if not self._theirs(samples, now):
                return None               # the window stays open
            text = self._careful(samples)
            if is_filler(text):
                self.fillers += 1
                return None               # the window stays open
            self.awake_until = 0.0
            self.voice.append(level)
            return ("command", text)
        careful = None
        woke = wake_split(rough)[0]
        if (not woke and len(samples) <= NEAR_MAX_S * RATE
                and wake_near(rough)):
            # Close to "hey AVI" but not it: let the careful model decide.
            self.near += 1
            careful = (self.transcribe(samples, RATE) or "").strip()
            if self._t is not None:
                self._t["careful"] = careful
            if wake_split(careful)[0]:
                woke = True
                self.rescued += 1
        unsure = not rough or (rough_sure is not None and rough_sure < SPOT_UNSURE)
        his = self.voice_db()
        like_him = his is not None and level >= his - RESCUE_NEAR_DB
        if (not woke and careful is None and (unsure or like_him) and at >= self.follow_until
                and len(samples) <= NEAR_MAX_S * RATE and not self._far_quieter(level)):
            self.checked_sure += not unsure
            careful = self._rescue(samples, level)
            woke = careful is not None
        if woke:
            self.voice.append(level)
            self._woke_by(samples, now, level)
            self.woke += 1
            self.follow_until = 0.0
            text = careful
            if text is None:
                text = (self.transcribe(samples, RATE) or "").strip()
                if self._t is not None:
                    self._t["careful"] = text
            heard, rest = wake_split(text)
            if not heard:
                # The careful model heard the wake word differently ("Hey,
                # everybody"); the fast one already placed it at the start.
                rest = " ".join(text.split()[2:])
            if not rest:
                self.awake_until = now + self.awake_s
                return ("wake", "")
            return ("command", rest)
        if at < self.follow_until:
            if self._far_quieter(level):
                # Far under his voice: the music, the fan, the room. Not a reply, and the
                # window stays as it was.
                self.too_quiet += 1
                return None
            if not self._theirs(samples, now):
                # Doesn't sound like him or anyone who said "hey V": the music, the TV.
                return None
            if careful is not None:
                heard, rest = wake_split(careful)
                text = rest if heard else careful
            else:
                text = self._careful(samples)
            if is_filler(text) or not_a_reply(text):
                self.fillers += 1
                return None               # the window stays open
            return ("followup", text)
        return None                       # not for V: dropped, unlogged


def trace_line(trace, now=None):
    """One line for hearing-debug.log: what each model heard. His words, so
    only ever written while the test mode is on (dashboard/settings.py)."""
    return "%s spot=%r careful=%r -> %s\n" % (
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        trace.get("spot"), trace.get("careful"), trace.get("got"))


# --- the real devices and models (MSI only; imported lazily) -------------

def pick_device(sd, kind, names=None):
    """The best device's index for "input" or "output", or None.

    names is in order of preference. By default only the ReSpeaker Lite (MICS,
    SPEAKERS): without it this returns None and nothing else is used, not even
    Windows' default, which can be a headset or a monitor not in the room.

    MME first within a name: Windows resamples there, so any rate works.
    """
    names = names or (MICS if kind == "input" else SPEAKERS)
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    apis = sd.query_hostapis()
    devices = list(sd.query_devices())
    for name in names:
        found = [(0 if apis[d["hostapi"]]["name"] == "MME" else 1, i)
                 for i, d in enumerate(devices)
                 if name in d["name"].lower() and d[key] > 0]
        if found:
            return min(found)[1]
    return None


def open_whisper(model, whisper=None, cuda=None):
    """On the GPU if it'll have it: about 0.2 s against 1.4 s for a sentence on the CPU,
    which is the difference between a conversation and a wait (measured 2026-11-01, with
    about 1 GB of the 6 in use). Importing torch puts CUDA's libraries on the path."""
    if whisper is None:
        from faster_whisper import WhisperModel as whisper
    if cuda is None:
        try:
            import torch
            cuda = torch.cuda.is_available()
        except Exception:
            cuda = False
    if cuda:
        try:
            return whisper(model, device="cuda", compute_type="int8_float16")
        except Exception:
            pass
    return whisper(model, device="cpu", compute_type="int8")


def load_asr(model=ASR_MODEL, hint=None):
    """faster-whisper, on the GPU if there's room.

    hint: words to bias toward ("Hey AVI"). Safe because the bias cannot
    wake V by itself: the spotter's text must still match HEY_AVI, and
    the careful model only runs once the spotter has. Without it on the
    careful model, "Hey A.V.I., what time is it?" came out "Hey AV, High,
    what time is it?" and the command started with "High".
    """
    m = open_whisper(model)

    def scored(samples, rate=RATE):
        """(text, how sure): the lowest mean log-probability of the parts kept, or
        None when nothing was kept."""
        audio = np.asarray(samples, dtype=np.float32) / 32768.0
        # A quiet mic gives Whisper little to go on. Bring speech up, within reason.
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        if peak > 0.0:
            audio = audio * min(TARGET_PEAK / peak, MAX_GAIN)
        segments, _ = m.transcribe(audio, language="en", beam_size=1,
                                   vad_filter=True, hotwords=hint,
                                   condition_on_previous_text=False)
        kept = [s for s in segments if s.no_speech_prob < 0.6 and s.avg_logprob > -1.5]
        return (" ".join(s.text.strip() for s in kept).strip(),
                min(s.avg_logprob for s in kept) if kept else None)

    def transcribe(samples, rate=RATE):
        return scored(samples, rate)[0]
    transcribe.scored = scored
    return transcribe
