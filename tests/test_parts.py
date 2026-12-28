"""Checks that need no microphone, model or window. Run: .venv\\Scripts\\python -m unittest discover tests"""
import sys
import tempfile
import time
import unittest
import wave
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import meeting
import speech
import transcript
import win
from meeting import OTHERS, YOU
from microphone import pick_devices


class Hotkey(unittest.TestCase):
    def test_parses(self):
        self.assertEqual(win.parse_hotkey("ctrl+shift+space"), (6, 0x20))
        self.assertEqual(win.parse_hotkey("F9"), (0, 0x78))
        self.assertEqual(win.parse_hotkey("Win + J"), (8, ord("J")))

    def test_rejects_unknown_keys(self):
        for bad in ("ctrl+banana", "hyper+a", ""):
            with self.assertRaises(ValueError):
                win.parse_hotkey(bad)


class Microphones(unittest.TestCase):
    inputs = {23: "Microphone (Virtual)", 24: "Headset (Example)"}
    wanted = ["Headset (Example) (Bluetooth)", "default", "Microphone (Virtual)"]

    def test_follows_t3_order(self):
        self.assertEqual(pick_devices(self.wanted, self.inputs, 23), [24, 23])

    def test_headset_absent(self):
        self.assertEqual(pick_devices(self.wanted, {23: "Microphone (Virtual)"}, 23), [23])

    def test_no_preference_or_no_microphone(self):
        self.assertEqual(pick_devices([], self.inputs, 23), [23])
        self.assertEqual(pick_devices(self.wanted, {}, -1), [])


class Chunks(unittest.TestCase):
    def chunks(self, spans, long_form, max_ms=0):
        t = speech.Transcriber()
        t.vad = NS(run=lambda pcm, **_: NS(segments=[NS(start_sample=a, end_sample=b) for a, b in spans]))
        t.model = NS(capabilities=NS(max_audio_ms=max_ms), supports=lambda _: long_form)
        return [len(c) for c in t._speech(np.zeros(speech.RATE * 100, np.float32))]

    def test_trims_and_keeps_long_audio_whole(self):
        r = speech.RATE
        self.assertEqual(self.chunks([(r, 20 * r), (30 * r, 80 * r)], True), [79 * r])

    def test_splits_at_pauses_for_short_models(self):
        r = speech.RATE
        self.assertEqual(self.chunks([(0, 20 * r), (21 * r, 29 * r), (40 * r, 60 * r)], False), [29 * r, 20 * r])

    def test_silence_is_dropped(self):
        self.assertEqual(self.chunks([], True), [])


R = speech.RATE


class TimelineTest(unittest.TestCase):
    def test_lines_up_and_mixes(self):
        t = meeting.Timeline()
        ones = np.full(R, 0.25, np.float32)
        self.assertEqual(t.add(YOU, 0, R + 100, ones), R)            # jitter: stays joined up
        self.assertEqual(t.add(YOU, R, 2 * R - 900, ones), 2 * R)
        t.add(OTHERS, 0, 5 * R, ones)                                # started playing at 4 s
        t.add(OTHERS, 0, 5 * R, ones)                                # a second output at the same time
        out = t.take(6 * R) / 32767
        self.assertEqual(out.shape, (6 * R, 2))
        self.assertTrue(np.allclose(out[:2 * R, YOU], 0.25, atol=1e-3) and not out[2 * R:, YOU].any())
        self.assertTrue(np.allclose(out[4 * R:5 * R, OTHERS], 0.5, atol=1e-3) and not out[:4 * R, OTHERS].any())
        self.assertEqual(t.heard, [2 * R, 5 * R])

    def test_late_sound_is_cut_not_misplaced(self):
        t = meeting.Timeline()
        t.take(R)
        self.assertEqual(t.add(YOU, 0, R + R // 2, np.ones(R, np.float32)), R + R // 2)
        self.assertEqual(len(t.mix), R // 2)
        self.assertEqual(t.add(YOU, 5 * R, 4 * R, np.ones(R, np.float32)), 5 * R)

    def test_silence_does_not_count_as_heard(self):
        t = meeting.Timeline()
        t.add(YOU, 0, R, np.zeros(R, np.float32))
        self.assertEqual(t.heard, [None, None])


class FakeDevice:
    """Sends 10 ms blocks for as long as it is open, like a real one."""

    def __init__(self, id, breaks_after=None):
        self.id = self.name = id
        self.breaks_after = breaks_after
        self.opened = 0

    def recorder(self, **_):
        self.opened += 1
        self.began, self.sent = time.monotonic(), 0
        return self

    __enter__ = lambda self: self
    __exit__ = lambda self, *_: None

    def _capture_available_frames(self):
        if self.breaks_after and self.sent >= self.breaks_after * R:
            raise RuntimeError("unplugged")
        return int((time.monotonic() - self.began) * R) - self.sent >= 160

    def _record_chunk(self):
        self.sent += 160
        return np.full(320, 0.1, np.float32)  # two channels


class RecorderTest(unittest.TestCase):
    def test_writes_both_tracks_and_replaces_a_lost_microphone(self):
        headset, spare, output = FakeDevice("headset", breaks_after=0.5), FakeDevice("spare"), FakeDevice("out")
        with tempfile.TemporaryDirectory() as folder, self.assertLogs("write-anywhere"):
            path = Path(folder) / "x.wav"
            r = meeting.Recorder(path, lambda _: ([headset, spare], [output]))
            for _ in range(30):
                r.next_scan = 0
                r.tick()
                time.sleep(0.05)
            r.stop()
            with wave.open(str(path)) as f:
                data = np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, 2)
        self.assertEqual((headset.opened, spare.opened, output.opened), (1, 1, 1))
        self.assertGreater(len(data), 1.4 * R)
        self.assertGreater((data[:, OTHERS] != 0).mean(), 0.9)
        self.assertGreater((data[:, YOU] != 0).mean(), 0.75)
        self.assertTrue(data[-R // 4:-R // 8, YOU].any())

    def test_device_that_will_not_open_is_reported_soon(self):
        def refuse(**_):
            raise RuntimeError("in use")

        blocked = FakeDevice("mic")
        blocked.recorder = refuse
        with tempfile.TemporaryDirectory() as folder, self.assertLogs("write-anywhere"):
            m = meeting.Meetings(folder, 7, None, None)
            m.recorder = meeting.Recorder(Path(folder) / "x.wav", lambda _: ([blocked], [FakeDevice("out")]))
            m.recorder.began -= 5
            m.recorder.tick()
            time.sleep(0.2)
            self.assertEqual(m.status, "0:05  Can't record your microphone")
            m.recorder.stop()

    def test_sleep_is_not_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            r = meeting.Recorder(Path(folder) / "x.wav", lambda _: ([], []))
            r.began -= 8 * 3600 + 5
            r.asked -= 8 * 3600
            self.assertAlmostEqual(r.seconds, 5, delta=0.5)
            r.stop()


class MeetingsTest(unittest.TestCase):
    def test_only_old_transcribed_audio_is_deleted(self):
        with tempfile.TemporaryDirectory() as folder, self.assertLogs("write-anywhere"):
            m = meeting.Meetings(folder, 7, None, None)
            m.audio.mkdir()
            old, new = "2020-01-01 10.00.00", datetime.now().strftime(meeting.STAMP)
            keep = {f"{new}.wav", f"{old}{meeting.TODO}.wav", "my own song.wav"}
            for name in keep | {f"{old}.wav"}:
                (m.audio / name).touch()
            m._delete_old_audio()
            self.assertEqual({p.name for p in m.audio.iterdir()}, keep)

    def test_start_stop_and_unfinished_recordings(self):
        with tempfile.TemporaryDirectory() as folder, self.assertLogs("write-anywhere"):
            done, said = [], []
            m = meeting.Meetings(folder, 7, lambda text, _: said.append(text), done.append,
                                 lambda _: ([FakeDevice("mic")], []))
            m.audio.mkdir()
            left_over = m.audio / f"2020-01-01 10.00.00{meeting.TODO}.wav"
            left_over.touch()
            m.start()
            m.toggle()
            time.sleep(0.4)
            self.assertTrue(m.status.startswith("0:00"))
            m.toggle()
            time.sleep(0.6)
            self.assertIsNone(m.status)
            m.toggle()
            time.sleep(0.4)
            m.close()  # quitting while recording: kept for the next start
            self.assertEqual(len(said), 2)
            self.assertEqual(done[0], left_over)
            self.assertEqual(len(done), 2)


def turn(start, end, track, text, language="en"):
    return int(start * R), int(end * R), track, text, language


class LoadTest(unittest.TestCase):
    def test_broken_graphics_driver_falls_back_to_the_cpu(self):
        t, tried = speech.Transcriber(), []

        def load(path, backend):
            tried.append(backend)
            if backend == "auto":
                raise RuntimeError("driver")

        t._load = load
        with mock.patch("speech.model_path", return_value=Path("x")), self.assertLogs("write-anywhere"):
            t.load()
        self.assertEqual(tried, ["auto", "cpu"])


class TranscriptTest(unittest.TestCase):
    def test_joins_short_pauses_but_not_across_the_other_side(self):
        s = lambda *spans: [(int(a * R), int(b * R)) for a, b in spans]
        self.assertEqual(transcript.join(s((0, 2), (2.5, 4), (6, 7))), s((0, 4), (6, 7)))
        self.assertEqual(transcript.join(s((0, 2), (2.5, 4)), s((0, 2))), s((0, 2), (2.5, 4)))
        self.assertEqual(transcript.join(s((0, 20), (20.5, 40))), s((0, 20), (20.5, 40)))

    def test_echo_is_dropped_and_answers_stay(self):
        theirs = turn(0, 6, OTHERS, "We will ship the new version on Friday morning.")
        echo = turn(0.2, 6, YOU, "We will ship a new version on Friday morning")
        answers = [turn(3, 4, YOU, "Friday."), turn(3, 5, YOU, "On the version we ship, no."),
                   turn(9, 12, YOU, "We will ship the new version on Friday morning?")]
        self.assertEqual(transcript.drop_echo([theirs, echo, *answers]), [theirs, *answers])

    def test_usual_language_goes_by_time(self):
        turns = [turn(0, 1, YOU, "a", "en"), turn(1, 2, YOU, "b", "en"), turn(2, 9, OTHERS, "c", "nl")]
        self.assertEqual(transcript.usual_language(turns), "nl")
        self.assertIsNone(transcript.usual_language([]))

    def test_whole_file(self):
        """Loud parts are speech; the 'model' says how long the piece it was given is."""
        def spans(pcm):
            loud = np.flatnonzero(np.diff(np.concatenate([[0], abs(pcm) > 0.01, [0]]).astype(int)))
            return [tuple(map(int, pair)) for pair in loud.reshape(-1, 2)]

        model = NS(load=lambda: None, speech_spans=spans,
                   recognise=lambda pcm, *_: (f"piece of {len(pcm) / R:g} seconds", "en"))
        data = np.zeros((200 * R, 2), "<i2")
        data[5 * R:9 * R, YOU] = data[12 * R:20 * R, OTHERS] = 9000
        data[115 * R:125 * R, OTHERS] = 9000  # crosses the 120 second window
        with tempfile.TemporaryDirectory() as folder:
            audio = Path(folder) / "Audio"
            audio.mkdir()
            path = audio / f"2026-12-28 15.30.05{meeting.TODO}.wav"
            with wave.open(str(path), "wb") as f:
                f.setnchannels(2), f.setsampwidth(2), f.setframerate(R)
                f.writeframes(data.tobytes())
            progress = list(transcript.write_transcript(path, model, None, True, 7))
            self.assertEqual(progress, sorted(progress))
            self.assertEqual(progress[-1], 1)
            self.assertEqual([p.name for p in audio.iterdir()], ["2026-12-28 15.30.05.wav"])
            text = (Path(folder) / "2026-12-28 15.30.05.txt").read_text("utf-8")
        self.assertIn("Meeting 28-12-2026 15:30, 3:20 long", text)
        self.assertEqual(text.split("\n\n", 1)[1], "[0:05] You\npiece of 4 seconds\n\n[0:12] Others\n"
                         "piece of 8 seconds\n\n[1:55] Others\npiece of 10 seconds\n")


if __name__ == "__main__":
    unittest.main()
