"""Checks whether Write Anywhere can work on this computer. Changes no settings and records no sound.

Run it with "Check this computer.cmd". The first half needs nothing but Python itself.
"""
import ctypes
import json
import os
import platform
import shutil
import struct
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
lines = []


def show(ok, what, detail=""):
    mark = {True: "OK     ", False: "PROBLEM", None: "NOTE   "}[ok]
    lines.append(f"{mark} {what}" + (f": {detail}" if detail else ""))
    print(lines[-1], flush=True)


def attempt(what, job, advice=""):
    """Runs job(), which returns extra detail to show. Returns whether it worked."""
    try:
        show(True, what, job() or "")
        return True
    except Exception as error:
        show(False, what, f"{str(error).strip() or type(error).__name__}. {advice}".strip())
        return False


def computer():
    machine = os.environ.get("PROCESSOR_ARCHITEW6432") or platform.machine()
    show(None, "Windows", f"{platform.release()}, build {platform.version()}, {machine}")
    bits = struct.calcsize("P") * 8
    good = bits == 64 and "ARM" not in sys.version.upper() and sys.version_info >= (3, 11)
    show(good, "Python", f"{platform.python_version()}, {bits}-bit" + (
        "" if good else ". Install the 64-bit (x64) version of Python 3.13"))
    if "ARM" in machine.upper():
        show(None, "ARM processor", "the speech engine only runs here through Windows' x64 emulation")


def folder():
    def write():
        test = HERE / "check-write-test.tmp"
        test.write_text("test")
        test.unlink()

    attempt("This folder can be written to", write, "Move the folder")
    show(None, "Free disk space", f"{shutil.disk_usage(HERE).free / 1e9:.0f} GB (a meeting needs 0.23 GB per hour)")
    clouds = {os.environ.get(n) for n in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")} - {None, ""}
    if any(HERE.is_relative_to(cloud) for cloud in clouds):
        show(False, "Folder is in OneDrive", "recordings would be uploaded. Move the folder, or set meetings_folder")


def installed():
    ready = True
    for name, job in (("tkinter", "timer and clipboard"), ("numpy", "sound processing"), ("PIL.Image", "bubble"),
                      ("pystray", "tray icon"), ("sounddevice", "microphone"), ("soundcard", "meeting sound"),
                      ("transcribe_cpp", "speech engine")):
        ready &= attempt(f"{name} loads ({job})", lambda: __import__(name) and None,
                         "If it says blocked or DLL load failed, ask IT to allow this folder")
    return ready


def speech():
    from speech import MODELS, model_path
    if not attempt("T3 Code's speech model", lambda: model_path().name):
        return
    if not list(MODELS.glob("silero-vad-*.gguf")):
        show(None, "T3 Code's silence detection", "not found. Dictate once in T3 Code to get it")
    import numpy as np
    import transcribe_cpp
    noise = np.random.default_rng(0).normal(0, 0.003, 10 * 16000).astype(np.float32)

    def run(backend):
        with transcribe_cpp.Model(str(model_path()), backend=backend) as model, model.session() as session:
            session.run(noise)  # the first run also prepares the graphics card
            began = time.perf_counter()
            session.run(noise)
            return f"{time.perf_counter() - began:.1f}s for 10 seconds of sound, on {model.device.description.strip()}"

    attempt("Speech engine, processor only", lambda: run("cpu"))
    attempt("Speech engine, automatic", lambda: run("auto"), "The app falls back to the processor")


def sound():
    from meeting import scan_devices
    from speech import RATE, t3_preferences
    found = []
    if not attempt("Sound devices", lambda: found.extend(scan_devices(t3_preferences()["microphones"]))):
        return
    mics, outputs = found
    if not mics:
        show(False, "Microphone", "none found")

    def prepare(device):
        device.recorder(samplerate=RATE, channels=2, blocksize=RATE)  # set up, but never started

    for n, device in enumerate(mics):
        attempt(f"Microphone {'that will be used' if n == 0 else '(spare)'}, {device.name}", lambda: prepare(device))
    for device in outputs:
        attempt(f"Computer sound, {device.name}", lambda: prepare(device))


def shortcuts():
    import win
    from write_anywhere import DEFAULTS, SETTINGS
    if not win.claim_single_instance("write-anywhere-dictation"):
        return show(None, "Shortcuts", "not checked, as Write Anywhere is running")
    settings = {**DEFAULTS, **(json.loads(SETTINGS.read_text("utf-8")) if SETTINGS.exists() else {})}
    for name in ("hotkey", "meeting_hotkey"):
        flags, vk = win.parse_hotkey(settings[name])
        free = bool(win.user32.RegisterHotKey(None, 99, flags, vk))
        win.user32.UnregisterHotKey(None, 99)
        show(free, f"Shortcut {settings[name]}", "" if free else f'in use. Change "{name}" in settings.json')


def main():
    computer()
    folder()
    if sys.prefix == sys.base_prefix:  # not set up yet, so this runs on plain Python
        attempt("tkinter loads", lambda: __import__("tkinter") and None, "Install Python from python.org")
        attempt("Download site for the packages", lambda: urllib.request.urlopen(
            "https://pypi.org/simple/soundcard/", timeout=15).close(), "Ask IT how to install Python packages")
        show(None, "Not set up yet", "start Write Anywhere once, then run this check again for the rest")
    elif installed():
        speech()
        sound()
        shortcuts()
    problems = sum(line.startswith("PROBLEM") for line in lines)
    lines.append(f"\n{problems or 'No'} problem{'' if problems == 1 else 's'} found.")
    print(lines[-1])
    try:
        (HERE / "check-result.txt").write_text("\n".join(lines) + "\n", "utf-8")
        print("Saved in check-result.txt")
    except OSError:
        pass
    sys.stdout.flush()
    os._exit(0)  # the speech library can crash while it is being torn down


if __name__ == "__main__":
    ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    sys.stdout.reconfigure(encoding="utf-8")
    main()
