"""Senses: observations in, events out, no camera. The rules that decide WHEN
something has happened, each learned the hard way on the real robot."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.senses import events as E                        # noqa: E402
from avi_bot.senses.store import Store, pack, unpack          # noqa: E402

BOX = (0.5, 0.5, 0.3, 0.6)


def obs(ts, bodies=None, faces=None, hands=None, light=120.0, **kw):
    return E.Obs(ts=ts, brightness=light, bodies=bodies, faces=faces,
                 hands=hands, **kw)


def kinds(evs):
    return [e.kind for e in evs]


def body(box=BOX, lying=False):
    return E.Body(box, lying)


def face(yaw=0.0, pitch=0.0, jaw=0.0, blink=0.0, box=BOX):
    return E.Face(box, yaw, pitch, jaw, blink)


def run(s, frames):
    out = []
    for o in frames:
        out += s.update(o)
    return out


class Presence(unittest.TestCase):
    def wobble(self, i):
        return (0.5 + 0.02 * (i % 5), 0.5, 0.3, 0.6)

    def test_one_frame_is_not_an_arrival(self):
        s = E.Senses()
        self.assertEqual(kinds(run(s, [obs(0.0, bodies=[body()])])), [])
        self.assertFalse(s.present)

    def test_arrives_after_continuous_sightings(self):
        s = E.Senses()
        evs = run(s, [obs(i * 0.2, bodies=[body(self.wobble(i))]) for i in range(20)])
        self.assertEqual(kinds(evs), ["arrived"])
        self.assertEqual(evs[0].ts, 0.0)            # stamped at the first sighting

    def test_a_gap_restarts_the_arrival_clock(self):
        s = E.Senses()
        evs = run(s, [obs(0.0, bodies=[body()]), obs(2.5, bodies=[body()])])
        self.assertEqual(kinds(evs), [])

    def test_leaves_after_a_long_absence_stamped_at_last_sighting(self):
        s = E.Senses()
        run(s, [obs(i * 0.2, bodies=[body(self.wobble(i))]) for i in range(20)])
        last = 19 * 0.2
        evs = run(s, [obs(t, bodies=[]) for t in (10.0, 50.0, last + E.LEAVE_S)])
        self.assertEqual(kinds(evs), ["left"])
        self.assertEqual(evs[0].ts, last)

    def test_a_sense_that_did_not_run_is_not_absence(self):
        s = E.Senses()
        run(s, [obs(i * 0.2, bodies=[body(self.wobble(i))]) for i in range(20)])
        self.assertEqual(kinds(run(s, [obs(500.0)])), [])
        self.assertTrue(s.present)

    def test_looking_away_is_not_leaving(self):
        s = E.Senses()
        run(s, [obs(i * 0.2, bodies=[body(self.wobble(i))]) for i in range(20)])
        # Five minutes pointed at the bookshelf: he may well still be there.
        evs = run(s, [obs(t, bodies=[], view="elsewhere", seat=False)
                      for t in range(10, 300, 10)])
        self.assertEqual(kinds(evs), [])
        self.assertTrue(s.present)
        # Back at the seat he gets the full wait from the moment it can see.
        self.assertEqual(kinds(run(s, [obs(310.0, bodies=[])])), [])
        self.assertEqual(kinds(run(s, [obs(290.0 + E.LEAVE_S + 1, bodies=[])])), ["left"])

    def test_nothing_counts_while_the_camera_moves(self):
        s = E.Senses()
        evs = run(s, [obs(i * 0.2, bodies=[body(self.wobble(i))], view=None, seat=False)
                      for i in range(40)])
        self.assertEqual(kinds(evs), [])
        self.assertFalse(s.present)


class Decoys(unittest.TestCase):
    def poster(self, s, start=0.0, seconds=None, view="seat"):
        seconds = seconds or E.DECOY_STILL_S + 5
        return run(s, [obs(start + t, bodies=[body()], view=view)
                       for t in range(0, int(seconds), 2)])

    def test_a_still_body_is_learned_as_a_decoy(self):
        s = E.Senses()
        evs = self.poster(s)
        self.assertIn("learned_decoy", kinds(evs))
        self.assertEqual(len(s.decoys.known), 1)

    def test_a_learned_decoy_is_not_a_person(self):
        s = E.Senses(decoys=[{"box": list(BOX)}])
        self.assertEqual(kinds(self.poster(s, seconds=60)), [])
        self.assertFalse(s.present)

    def test_decoys_belong_to_the_view_they_were_learned_in(self):
        s = E.Senses(decoys={"seat": [{"box": list(BOX)}]})
        evs = run(s, [obs(t * 0.5, bodies=[body()], view="shelf", seat=False)
                      for t in range(20)])
        self.assertEqual(kinds(evs), ["arrived"])

    def test_old_list_format_loads_as_the_seat_view(self):
        s = E.Senses(decoys=[{"box": list(BOX)}])
        self.assertEqual(s.decoys_saved(), {"seat": [{"box": list(BOX)}]})

    def test_decoys_round_trip(self):
        s = E.Senses(decoys={"a": [{"box": [1, 2, 3, 4]}], "b": []})
        self.assertEqual(E.Senses(decoys=s.decoys_saved()).decoys_saved(),
                         {"a": [{"box": [1, 2, 3, 4]}]})

    def test_a_decoy_that_moves_is_forgotten(self):
        s = E.Senses(decoys=[{"box": list(BOX)}])
        moved = E.Body((0.6, 0.5, 0.3, 0.6), False)
        for i in range(E.DECOY_FORGET_AFTER):
            s.update(obs(i * 0.2, bodies=[moved]))
        self.assertEqual(s.decoys.known, [])

    def test_a_blinking_face_cannot_become_a_decoy(self):
        s = E.Senses()
        frames = []
        for t in range(0, int(E.DECOY_STILL_S) + 10, 2):
            frames.append(obs(float(t), bodies=[body()], faces=[face(blink=0.9)]))
            frames.append(obs(t + 0.2, bodies=[body()], faces=[face(blink=0.0)]))
        self.assertNotIn("learned_decoy", kinds(run(s, frames)))

    def test_lying_down_cannot_become_a_decoy(self):
        s = E.Senses()
        evs = run(s, [obs(float(t), bodies=[body(lying=True)])
                      for t in range(0, int(E.DECOY_STILL_S) + 10, 2)])
        self.assertNotIn("learned_decoy", kinds(evs))


class Face(unittest.TestCase):
    def test_looked_at_avi_after_a_hold_then_cools_down(self):
        s = E.Senses()
        evs = run(s, [obs(t * 0.2, faces=[face()]) for t in range(10)])
        self.assertEqual(kinds(evs).count("looked_at_avi"), 1)
        self.assertEqual(kinds(run(s, [obs(5.0 + t, faces=[face()]) for t in range(5)]))
                         .count("looked_at_avi"), 0)

    def test_looking_elsewhere_does_not_count(self):
        s = E.Senses()
        evs = run(s, [obs(t * 0.2, faces=[face(yaw=45.0)]) for t in range(20)])
        self.assertNotIn("looked_at_avi", kinds(evs))

    def test_a_yawn(self):
        s = E.Senses()
        evs = run(s, [obs(t * 0.2, faces=[face(jaw=0.8)]) for t in range(10)])
        self.assertIn("yawn", kinds(evs))

    def test_eyes_closed_then_opened(self):
        s = E.Senses()
        evs = run(s, [obs(t * 0.5, faces=[face(blink=0.9)]) for t in range(14)])
        self.assertIn("eyes_closed", kinds(evs))
        evs = run(s, [obs(8.0, faces=[face(blink=0.0)])])
        self.assertEqual(kinds(evs), ["eyes_opened"])

    def test_a_blink_is_not_eyes_closed(self):
        s = E.Senses()
        evs = run(s, [obs(0.0, faces=[face(blink=0.9)]),
                      obs(0.2, faces=[face(blink=0.0)])])
        self.assertNotIn("eyes_closed", kinds(evs))
        self.assertTrue(s.alive_face)

    def test_others_present(self):
        s = E.Senses()
        evs = run(s, [obs(t * 0.5, faces=[face(), face(box=(0.2, 0.5, 0.1, 0.1))])
                      for t in range(10)])
        self.assertIn("others_present", kinds(evs))


class Hands(unittest.TestCase):
    def test_a_held_gesture_fires_once(self):
        s = E.Senses()
        evs = run(s, [obs(t * 0.1, hands=[E.Hand("Thumb_Up", 0.9, "Right")])
                      for t in range(100)])
        self.assertEqual(kinds(evs), ["gesture"])
        self.assertEqual(evs[0].detail["name"], "Thumb_Up")

    def test_it_rearms_after_leaving_the_window(self):
        s = E.Senses()
        up = [obs(t * 0.1, hands=[E.Hand("Thumb_Up", 0.9)]) for t in range(10)]
        gone = [obs(1.0 + t * 0.1, hands=[]) for t in range(10)]
        back = [obs(5.0 + t * 0.1, hands=[E.Hand("Thumb_Up", 0.9)]) for t in range(10)]
        self.assertEqual(kinds(run(s, up + gone + back)), ["gesture", "gesture"])

    def test_a_weak_or_brief_gesture_does_not_fire(self):
        s = E.Senses()
        self.assertEqual(run(s, [obs(t * 0.1, hands=[E.Hand("Open_Palm", 0.3)])
                                 for t in range(20)]), [])
        s = E.Senses()
        self.assertEqual(run(s, [obs(0.0, hands=[E.Hand("Open_Palm", 0.9)]),
                                 obs(0.1, hands=[])]), [])


class Lights(unittest.TestCase):
    def lights(self):
        lights = E.Lights()
        self.thr = 100.0
        lights.threshold = lambda: (self.thr, True)
        return lights

    def play(self, lights, levels, start=1000.0, step=5.0):
        out = []
        for i, b in enumerate(levels):
            ev = lights.update(start + i * step, b)
            if ev:
                out.append(ev.kind)
        return out

    def test_a_switch_is_lights_on(self):
        lights = self.lights()
        got = self.play(lights, [40] * 6 + [200] * 6)
        self.assertEqual(got, ["lights_on"])

    def test_the_sun_coming_up_is_not_someone_turning_on_a_light(self):
        lights = self.lights()
        rising = [self.thr - 8 + i * 0.2 for i in range(90)]
        self.assertEqual(self.play(lights, rising, step=10.0), ["room_brighter"])

    def test_dawn_hovering_at_the_line_does_not_flicker(self):
        lights = self.lights()
        wobble = [self.thr - 20] * 3 + [self.thr + (1 if i % 2 else -1) for i in range(60)]
        self.assertEqual(self.play(lights, wobble, step=10.0), [])

    def test_otsu_splits_two_humps(self):
        hist = [0] * 256
        hist[20], hist[150] = 500, 500
        t = E.otsu(hist)[0]
        self.assertTrue(20 < t < 150)

    def test_default_threshold_until_both_humps_seen(self):
        lights = E.Lights()
        self.assertEqual(lights.threshold(), (E.LIGHTS_DEFAULT, False))

    def test_learned_threshold(self):
        hist = [0] * 256
        hist[10], hist[200] = 400, 400
        thr, learned = E.Lights(hist).threshold()
        self.assertTrue(learned)
        self.assertTrue(10 < thr < 200)

    def test_needs_a_hold_to_fire(self):
        s = E.Senses()
        s.update(obs(0.0, light=120.0))
        self.assertEqual(kinds(run(s, [obs(1.0, light=5.0), obs(2.0, light=120.0),
                                       obs(3.0, light=5.0)])), [])
        evs = run(s, [obs(3.0 + t, light=5.0) for t in range(12)])
        self.assertEqual(kinds(evs), ["lights_off"])


class Samples(unittest.TestCase):
    def test_a_row_every_interval_event_or_not(self):
        s = E.Senses()
        s.update(obs(0.0))
        self.assertIsNone(s.sample(1.0))
        s.update(obs(5.0))
        row = s.sample(E.SAMPLE_EVERY_S + 0.1)
        self.assertEqual(row["present"], 0)
        self.assertEqual(row["brightness"], 120.0)
        self.assertIsNone(s.sample(E.SAMPLE_EVERY_S + 0.2))


class TracksTest(unittest.TestCase):
    def test_the_same_box_keeps_its_id_and_a_new_one_gets_its_own(self):
        from avi_bot.senses.runner import Tracks
        t = Tracks()
        a = (10.0, 10.0, 50.0, 50.0)
        b = (300.0, 10.0, 50.0, 50.0)
        self.assertEqual(t.assign(0.0, [a]), [1])
        self.assertEqual(t.assign(1.0, [(12.0, 11.0, 50.0, 50.0)]), [1])
        self.assertEqual(t.assign(2.0, [(12.0, 11.0, 50.0, 50.0), b]), [1, 2])

    def test_two_faces_never_share_a_track(self):
        from avi_bot.senses.runner import Tracks
        t = Tracks()
        a = (10.0, 10.0, 50.0, 50.0)
        self.assertEqual(t.assign(0.0, [a]), [1])
        self.assertEqual(t.assign(1.0, [a, a]), [1, 2])

    def test_a_long_gap_starts_a_new_track(self):
        from avi_bot.senses.runner import TRACK_GAP_S, Tracks
        t = Tracks(first_id=5)
        a = (10.0, 10.0, 50.0, 50.0)
        self.assertEqual(t.assign(0.0, [a]), [5])
        self.assertEqual(t.assign(TRACK_GAP_S + 1, [a]), [6])


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "s.db"), clock=lambda: 5.0)

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def test_events_round_trip(self):
        self.store.event(E.Event(1.0, "arrived"))
        self.store.event(E.Event(2.0, "gesture", {"name": "Victory"}))
        self.store.commit()
        self.assertEqual(self.store.events(), [(1.0, "arrived", {}),
                                               (2.0, "gesture", {"name": "Victory"})])
        self.assertEqual(len(self.store.events(since=1.5)), 1)
        self.assertEqual(len(self.store.events(kind="arrived")), 1)

    def test_learned_values_round_trip(self):
        self.store.save("decoys", {"seat": []})
        self.assertEqual(self.store.load("decoys"), {"seat": []})
        self.assertEqual(self.store.load("nope", 7), 7)

    def test_vectors_and_counts(self):
        self.store.vector(1.0, "hand", [0.5, 0.25])
        self.store.commit()
        self.assertEqual(self.store.counts()["vectors"], 1)
        self.assertEqual(unpack(pack([0.5, 0.25])), [0.5, 0.25])


if __name__ == "__main__":
    unittest.main()
