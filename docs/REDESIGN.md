# REDESIGN: one directive, self-supervised learning

Status: **direction approved, open questions answered.** Agreed in conversation on 2026-10-12. No code yet.

Where this disagrees with `BUILD_SPEC.md` sections 5, 9, 10 and 11, this file wins once Shaurya signs off.
`docs/LEARNING-DESIGN.md` (layers 1-4) carries over almost whole. This doc puts it at the centre.

---

## 1. The thesis

> **AVI learns by itself.** It improves at helping its owner over time from its own
> experience. Nobody labels data for it and nobody trains it by hand.

Two things are kept apart:

- **Training it** means a human labels data and fits a model. This is **not** allowed.
- **Learning by itself** means AVI produces its own labels from what happens next, from tracking
  across frames, and from Shaurya's reactions. It updates its own models continuously. This is
  self-supervised and online learning, and it is the whole point.

Pretrained encoders are allowed. They work as AVI's senses, like a newborn's visual cortex: they
turn pixels into numbers and never learn anything about Shaurya. **Everything about Shaurya is
learned by AVI.**

## 2. The one directive

> Interact with Shaurya and help him in any way you can, without being annoying.

There are no task-specific behaviours to program. AVI decides what helping means from the
directive, from its memory, and from what has worked before.

## 3. The loop

```
 camera, mic ──► SENSES (local, frozen)  ──► events + state, as TEXT
                         │                          │
                         ▼                          ▼
              SELF-LEARNED MODELS (local)  ──►  BRAIN (cloud LLM, text only)
               routine, identity, gestures,        │  directive + state + memories
               what-helps, body, curiosity         ▼
                         ▲                     TOOLS (whitelist)
                         │                      speak, gesture, look, remember,
                         │                      remind, lamp, media, ask
                         │                          │
                         └──── OUTCOME ◄────────────┘
                     (thanks / ignored / "stop" / thumbs up or down / undone)
```

Every night a **reflection** pass reviews the day. It retrains the self-learned models on the
day's logs, writes lessons, merges or drops skills, and picks small goals for tomorrow.

## 4. Senses: the camera becomes text

The LLM never sees a frame. Pixels stay on the MSI and only text crosses to the cloud.

| Sense | Model (frozen, local) | Emits |
|---|---|---|
| Face | InsightFace embeddings | `face_cluster_3 (0.93)` |
| Hands | MediaPipe Hands, 21 points, CPU | hand-shape vectors, built-in gestures |
| Body | MediaPipe Pose / Face Mesh | sitting / standing / lying, gaze at AVI, nod, yawn |
| Room | frame brightness, change detector (exists) | lights on/off, motion |
| Scene, on demand | Qwen2.5-VL-3B (exists, ~0.6 s) | answers to `look("...")` |
| Voice | wake word + faster-whisper (spec section 7) | transcript |

The LLM receives three things:

1. **A state summary** with every call. For example:
   `16:42 Shaurya at desk 38 min (face 0.93), looking at laptop · lights on · last gesture: thumbs-up 16:31 · routine: usually leaves ~17:30 (8/10 days) · unnamed: person_B x3, gesture_7 x12`
2. **Events** that wake it up: arrival or departure, a known gesture, a stranger, lights off,
   the wake word, a predicted routine change. The LLM is **not** called per frame.
3. **The `look` tool.** The LLM asks a narrow question and the local VLM answers in text.
   The paper's rule still holds: the vision model checks, it doesn't steer.

The cost is that the LLM only knows what the senses report or what it thinks to ask. The answer
is the self-learned vocabulary below, which grows over time.

## 5. What AVI learns by itself

| What | Self-generated labels | Model | Pre-registered metric |
|---|---|---|---|
| **Routine and sleep** | the next event that actually happens | sequence predictor, retrained nightly | held-out error vs. "same as yesterday" |
| **Who's who** | one face tracked across frames = free same-person pairs | online clustering + small projection head on his faces, his lighting | cluster purity; **false identity kept separate** |
| **Gestures and meaning** | recurring hand/body motions, linked to what follows | unsupervised motion clustering + association | does gesture_k predict the same outcome on held-out days |
| **What helps** | his reactions to each action | contextual bandit over (situation, action) | suggestion acceptance rate, week over week |
| **Its own body** | motor babbling (`selfmodel.py`, exists) | self-model; JEPA-AC later | pixel error on held-out moves |
| **What to explore** | where its own prediction error is falling fastest | learning-progress curiosity (LEARNING-DESIGN layer 3) | n/a, it is a driver |

Things AVI discovers get placeholder names (`person_B`, `gesture_7`). The LLM can ask Shaurya
**once** what they are. That is a name, not a training label, and the clustering already happened.

**Sleep.** The C270 cannot see in the dark, so sleep is inferred from last seen, lights off,
lying down, lights on and first seen. The camera can see the bed (decision 2), so lying in bed is observed directly
while the lights are on.

## 6. Proving the thesis

- **Curves, pre-registered before launch:** routine prediction error, acceptance rate and
  false-belief rate, plotted weekly from day 1.
- **Ablation:** AVI with day-1 memory against AVI with week-4 memory, **same LLM**, on the same
  held-out situations. Any difference comes from what AVI learned itself, not from the LLM.
- **False belief is reported separately from accuracy**, as in the paper. Nothing becomes a
  fact (a name, a routine, a skill) without a confidence gate.

## 7. Boundaries, and the freedom design (approved 2026-10-31)

Only four things are fixed. Everything else is AVI's reason and experience.

1. The arm's joint limits and the firmware watchdog.
2. His off switch: "stop", an open palm, the dashboard, shutdown. AVI can't edit it.
3. The goal: "Interact with Shaurya and help him in any way you can, without being annoying."
4. Camera frames and raw audio stay on the MSI. Only text leaves.

**Not built, whatever else is open:** copying itself to other computers, getting into devices or
accounts nobody gave it, getting past CAPTCHAs, resisting shutdown.

**No limit on how often AVI speaks up** (Shaurya, 2026-10-31): no daily cap, minimum gap or quiet
hours. Speaking up is how it learns, and "without being annoying" is learned from his reactions.
Its prompt reasons through worked examples, which it's free to outgrow.

**Its own home.** The mind runs as a separate Windows account with shell, Python, files, web, email
and self-made skills and connectors. The wall around it is the operating system's, checked by
`assistant/wall_check.py`. That wall doesn't cover the camera and mic: Windows' per-account setting
(`scripts/remote/avi-lock-devices.ps1`) didn't bind, so its account can reach both. Shaurya accepted
that on 2026-11-01, since it's all on the same computer. Rule 4 now rests on its prompt, not on a wall.

**Requests aren't routed by the nearest word** (his catch while testing): a plain request the quick
rules read goes straight to the arm, and anything else goes to the mind, which can plan over steps
and compose motion. Every performance is new unless he asks for the same one again.

**Thoughts are the real limit.** The free tiers allow about 3 thoughts a minute per model and 200K
tokens a day. Most thoughts carry only core tools (`tools.CORE`) and the rest open with `workshop`,
which cut a third of each thought's cost.

**Decision copy:** a small local model handles obvious moments and still sends a share to the full
mind, so it can't quietly learn that waiting is always right.

**The room model** (`perception/room_model.py`) must beat its null tests by 5% on later data, or it
stays logging only. As of 2026-11-01, on 8 days of latents, it doesn't.

## 8. What stays, what goes

| Stays | Goes, or comes back only as a tool that earns it |
|---|---|
| firmware v2, joint limits, measured speed (27 deg/s) | YOLO-World in any decision path |
| remote ops: wake, sleep, deploy, task-ctl | hand-tuned OpenCV heuristics for presence |
| Qwen2.5-VL-3B, demoted to the `look` tool | JEPA as a move *checker*: off since 2026-10-31, his call, it cost GPU and time (returns as JEPA-AC body model, later) |
| `selfmodel.py` babbling and self-check, now also the mind's `self_check` tool | scripted behaviour selection (replaced by the loop + bandit) |
| gestures and chirps, as **tools** | |
| the free LLM provider chain (spec section 8.2) | |

## 9. Decisions (Shaurya, 2026-10-12)

1. **Captions: yes.** A local one-line scene caption may go to the cloud LLM every few minutes.
   It is generated on the MSI; the frame never leaves.
2. **Bed: yes, the camera can see it.** Sleep can use lying-down detection in the bed area,
   not only desk presence. Lights off still stands in for "asleep" once it is dark, since the
   C270 cannot see without light.
3. **Naming: yes.** AVI may ask him **once** to name a person or gesture cluster it discovered.
4. **Speak up without limit.** See section 7. The more it speaks up, the more it learns.

## 10. Order of work (proposed)

1. Senses → text events: face, hands, pose, lights. Log only, no brain yet. Start immediately,
   because every self-learned model needs data.
2. Self-learned identity and routine models on those logs. Check the curves.
3. The brain loop with tools and memory. Reactions logged as feedback.
4. Bandit over actions, and nightly reflection.
5. Pre-registered 4-week run and the ablation.

## 11. Built since, up to launch (2026-11-01 to 11-03)

- **Thinking.** Claude Haiku 5.5 on OpenRouter thinks first, by his choice, capped at
  600 calls a day (about $0.45); the free models follow (`brain/providers.py` `PAID`).
  The mind listens while it thinks: his words drop a thought of its own and restart it
  with them, or join a job already under way. It checks for his words every 0.25 s, and
  a model reply with no answer in it moves on to the next model instead of crashing it.
- **Hearing.** People talking in the room can't hold the listening window open: his
  words extend it a little, and only AVI answering opens it fully again, never past 45 s
  after its last words (`hearing/ear.py`).
- **Body language.** It turns to him as he starts talking to it, makes a small move when
  his words are in, faces him and plays the gesture the mind picked for its words, and
  moves a little every couple of seconds while it talks. One turn at a time, rehearsed on
  the twin, and never mid-turn. A `say` hands back to the mind once speech is under way.
- **Growing.** Background jobs (`avi_home/jobs.py`): a skill run with no time limit,
  reaching the body from code, for alarms, watching, following, anything over time. His
  stop ends them all, from the body too. Its own check-ins always run, so it works on its
  goals; reflection sets concrete ones. It can save poses it makes up (`save_pose`).
- **Connections.** His Gmail, Drive and Calendar, read-only, once he signs in
  (`avi_home/google_tool.py`, `scripts/remote/google-connect.ps1`).
- **The twin.** Its safety check is about 150x faster with the same answers (8 ms a
  dance). `scripts/twin_conditions.py` draws thousands of possible real arms, keeps those
  that fit the measured tilts, and picks the six poses to measure next.
  `scripts/twin_face_sim.py` times turning to him; `scripts/conversation_sim.py` runs the
  real mind against scripted models to time a whole exchange.
- **Open.** The arm's measured 27 deg/s probably counts the camera's delay (one sweep
  length only); timing a short and a long sweep would settle it. No servo position
  feedback without wiring. `scripts/bringup.sh` deploys and measures the real delays.
