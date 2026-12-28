"""Checks that need no microphone, model or window. Run: .venv\\Scripts\\python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import speech
import win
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


if __name__ == "__main__":
    unittest.main()
