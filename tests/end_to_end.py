"""Presses the real hotkey, feeds WAV files as the microphone, and reads back what gets typed.

It opens its own text window and only presses keys while that window has focus.
Run: .venv\\Scripts\\python tests\\end_to_end.py short.wav   (16 kHz mono, 16-bit)
"""
import sys
import threading
import time
import tkinter as tk
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import win
import write_anywhere as wa


class WavMicrophone:
    name, level, hearing = "test file", 0.05, True

    def __init__(self, path):
        with wave.open(path) as f:
            self.pcm = np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float32) / 32768

    def start(self, wanted):
        pass

    def stop(self):
        return self.pcm


win.use_real_pixels()
mic = WavMicrophone(sys.argv[1])
app = wa.App({**wa.DEFAULTS, "hotkey": "ctrl+shift+f12"}, mic)
app.start()
if app.hotkey_error:
    sys.exit(app.hotkey_error)
overlay = wa.Screen(app)
top = tk.Toplevel(overlay.root)
top.title("Write Anywhere test")
top.attributes("-topmost", True)
box = tk.Text(top, width=70, height=8)
box.pack()
results = []


def press(vk, up=False):
    win.user32.keybd_event(vk, 0, 2 if up else 0, 0)


def talk_keys(seconds):
    if win.foreground() != target:
        raise RuntimeError("test window lost focus; stopped without pressing keys")
    for vk in (0x11, 0x10, 0x7B):
        press(vk)
    released = time.monotonic() + seconds
    time.sleep(min(seconds, 0.4))
    while time.monotonic() < released:  # a held key repeats, just like on a real keyboard
        press(0x7B)
        time.sleep(0.033)
    for vk in (0x7B, 0x10, 0x11):
        press(vk, up=True)


def typed():
    time.sleep(0.2)
    done = threading.Event()
    out = []
    overlay.root.after(0, lambda: (out.append(box.get("1.0", "end-1c")), box.delete("1.0", "end"), done.set()))
    done.wait(5)
    return out[0]


def wait_done(timeout=10):
    end = time.monotonic() + timeout
    time.sleep(0.2)
    while (app.recording or app.listening or app.pending) and time.monotonic() < end:
        time.sleep(0.02)


def check(name, ok, detail=""):
    results.append(ok)
    print("PASS" if ok else "FAIL", name, detail, flush=True)


def above(hwnd, other):
    """The test window is always-on-top too. Raise it, then see who ends up in front."""
    win.user32.SetWindowPos(other, win.w.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
    if order().index(hwnd) < order().index(other):
        return False  # raising it had no effect, so this would prove nothing
    time.sleep(0.6)
    return order().index(hwnd) < order().index(other)


def order():
    found = []
    each = win.ctypes.WINFUNCTYPE(win.w.BOOL, win.w.HWND, win.w.LPARAM)
    win.user32.EnumWindows(each(lambda h, _: found.append(h) or True), 0)
    return found


def scenario():
    global target
    try:
        target = win.user32.GetAncestor(top.winfo_id(), 2)
        for _ in range(100):  # Windows may refuse focus; click the test window if it does
            if win.foreground() == target:
                break
            time.sleep(0.1)
        time.sleep(0.8)
        talk_keys(1.3)
        time.sleep(0.3)
        check("toggle: a long first press keeps recording", app.listening)
        talk_keys(1.3)
        began = time.monotonic()
        check("toggle: a long second press stops and does not restart", not app.recording)
        wait_done()
        text = typed()
        check("toggle: typed once", text.count("budget numbers") == 1 and text.endswith(" "), repr(text))

        app.hold_to_talk = True
        talk_keys(1.3)
        time.sleep(0.1)
        check("hold: letting go stops", not app.recording)
        wait_done()
        check("hold: typed once", typed().count("budget numbers") == 1)
        app.hold_to_talk = False

        talk_keys(0.1)
        time.sleep(0.8)
        check("toggle: a tap keeps recording", app.listening)
        check("bubble listens and focus stays", overlay.bubble.mode == "listening" and win.foreground() == target)
        check("bubble is above another always-on-top window", above(overlay.bubble.window.hwnd, target))
        talk_keys(0.1)
        began = time.monotonic()
        wait_done()
        print("     second dictation:", round(time.monotonic() - began, 2), "s")
        check("second tap types", "budget numbers" in typed())

        talk_keys(0.1)
        time.sleep(0.4)
        if win.foreground() == target:
            press(win.VK_ESCAPE)
            press(win.VK_ESCAPE, up=True)
        wait_done()
        check("Esc cancels", typed() == "" and not app.recording)

        talk_keys(0.1)
        time.sleep(0.3)
        talk_keys(0.1)
        other = []
        overlay.root.after(0, lambda: (other.append(tk.Toplevel(overlay.root)), other[0].focus_force()))
        wait_done()
        check("text does not go to another window", typed() == "" and app.notice[0].startswith("The window changed"),
              app.notice[0])
        overlay.root.after(0, lambda: (other[0].destroy(), top.focus_force(), box.focus_force()))
        time.sleep(0.5)

        special = "Één café, 3 × €5 – “ok” 😀"
        win.type_text(special, target)
        got = typed()
        check("accents, symbols and emoji", got == special, repr(got))

        mic.pcm = np.zeros(16000, np.float32)
        talk_keys(0.1)
        time.sleep(0.3)
        talk_keys(0.1)
        wait_done()
        check("dead microphone is reported", app.notice[0] == "No sound from test file" and typed() == "")
    except Exception as error:
        check("ran to the end", False, repr(error))
    finally:
        app.quitting = True


top.after(100, lambda: (top.focus_force(), box.focus_force()))
threading.Thread(target=scenario, daemon=True).start()
overlay.tick()
overlay.root.mainloop()
print(f"{sum(results)}/{len(results)} passed")
sys.stdout.flush()
wa.os._exit(0 if results and all(results) else 1)
