"""Write Anywhere: press a shortcut, talk, and the words are typed wherever the cursor is."""
import ctypes
import json
import logging
import os
import queue
import sys
import threading
import time
import winreg
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path


def fail(message):
    ctypes.windll.user32.MessageBoxW(None, message, "Write Anywhere", 0x30)
    sys.exit(1)


try:
    import tkinter as tk

    import pystray
    from PIL import Image, ImageDraw

    import win
    from bubble import Bubble
    from meeting import Meetings
    from microphone import Microphone
    from speech import NoModel, Transcriber, startup_problem, t3_preferences
    from transcript import write_transcript
except (ImportError, OSError) as problem:  # there is no console window to show this in
    fail(f"A part of Write Anywhere could not be loaded. Company security can cause this.\n\n{problem}\n\n"
         "Run \"Check this computer\" in the same folder for details.")

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "settings.json"
DEFAULTS = {"hotkey": "ctrl+shift+space", "hold_to_talk": False, "trailing_space": True, "show_when_idle": True,
            "unload_after_minutes": 10, "meeting_hotkey": "ctrl+shift+alt+m", "meetings_folder": "Meetings",
            "keep_meeting_audio_days": 7}
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
HOLD_SECONDS = 0.35    # with hold_to_talk, a shorter press still works as a toggle
TAIL_SECONDS = 0.2     # sound still on its way from a wireless headset at key release
MAX_SECONDS = 10 * 60  # stops a forgotten hands-free recording
TALK, CANCEL, MEETING = 1, 2, 3  # hotkey ids
log = logging.getLogger("write-anywhere")


def key_name(hotkey):
    return "+".join(part.strip().capitalize() for part in hotkey.split("+"))


def save_settings(settings):
    SETTINGS.write_text(json.dumps(settings, indent=2) + "\n", "utf-8")


def load_settings():
    if not SETTINGS.exists():
        save_settings(DEFAULTS)
    return {**DEFAULTS, **json.loads(SETTINGS.read_text("utf-8"))}


class App:
    def __init__(self, settings, microphone=None):
        self.settings = settings
        self.hotkey = win.parse_hotkey(settings["hotkey"])
        self.hotkey_name = key_name(settings["hotkey"])
        self.meeting_hotkey = win.parse_hotkey(settings["meeting_hotkey"])
        self.meeting_hotkey_name = key_name(settings["meeting_hotkey"])  # empty if another program has it
        self.meetings = Meetings(HERE / settings["meetings_folder"], float(settings["keep_meeting_audio_days"]),
                                 self.say, self._transcribe_meeting)
        self.recordings = queue.Queue()  # finished meetings that need a transcript
        self.writing = None       # how far the current transcript is, 0 to 1
        self.microphone = microphone or Microphone()
        self.audio_jobs, self.speech_jobs = queue.Queue(), queue.Queue()
        self.recording = False    # owned by the hotkey thread
        self.listening = False    # the microphone is really open
        self.failed = False       # the microphone would not open
        self.pending = 0          # recordings still being turned into text
        self.notice = ("", 0.0)   # message, time it disappears
        self.last_text = ""
        self.target = None        # the window in use when the recording stopped
        self.hold_to_talk = bool(settings["hold_to_talk"])
        self.show_when_idle = bool(settings["show_when_idle"])
        self.copy_requested = self.quitting = False
        self.hotkey_error = None
        self.ready = threading.Event()

    @property
    def instruction(self):
        if self.hotkey_error:
            return f"{self.hotkey_error}. Pick another in Settings"
        return f"Hold {self.hotkey_name} and talk" if self.hold_to_talk else f"{self.hotkey_name} starts and stops"

    def start(self):
        for job in (self._hotkey_loop, self._audio_loop, self._speech_loop):
            threading.Thread(target=job, daemon=True, name=job.__name__).start()
        self.ready.wait()
        self.meetings.start()

    def say(self, message, seconds=4):
        self.notice = (message, time.monotonic() + seconds)

    # Hotkey thread -------------------------------------------------------------------------

    def _hotkey_loop(self):
        flags, vk = self.hotkey
        if not win.user32.RegisterHotKey(None, TALK, flags | win.MOD_NOREPEAT, vk):
            self.hotkey_error = f"{self.hotkey_name} is already used by another program"
        meeting_flags, meeting_vk = self.meeting_hotkey
        if not win.user32.RegisterHotKey(None, MEETING, meeting_flags | win.MOD_NOREPEAT, meeting_vk):
            log.warning("%s is already used by another program", self.meeting_hotkey_name)
            self.meeting_hotkey_name = ""  # the tray menu still works
        self.ready.set()
        msg = wintypes.MSG()
        # Keyboards repeat a held key. MOD_NOREPEAT should hide that, but Windows forgets the key
        # is down whenever a hotkey is added or removed, as Esc is below. So track it ourselves.
        down = meeting_down = False
        started = 0.0
        while True:
            if self.recording or down or meeting_down:
                got = win.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1)
            else:
                got = win.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if got <= 0:
                    return
            now = time.monotonic()
            if got and msg.message == win.WM_HOTKEY:
                if msg.wParam == CANCEL:
                    if self.recording:
                        self._end("cancel")
                elif msg.wParam == MEETING:
                    if not meeting_down:
                        meeting_down = True
                        self.meetings.toggle()
                elif not down:
                    down = True
                    if self.recording:
                        self._end("stop")
                    else:
                        self.recording, self.failed = True, False
                        started = now
                        self.audio_jobs.put("start")
                        win.user32.RegisterHotKey(None, CANCEL, win.MOD_NOREPEAT, win.VK_ESCAPE)
                continue
            meeting_down = meeting_down and win.key_down(meeting_vk)
            if down and not win.key_down(vk):
                down = False
                if self.recording and self.hold_to_talk and now - started >= HOLD_SECONDS:
                    self._end("stop")
            if self.recording and (self.failed or now - started > MAX_SECONDS):
                self._end("stop")
            time.sleep(0.01)

    def _end(self, how):
        self.recording = False
        self.target = win.foreground()
        win.user32.UnregisterHotKey(None, CANCEL)
        self.audio_jobs.put(how)

    # Audio thread --------------------------------------------------------------------------

    def _audio_loop(self):
        while True:
            job = self.audio_jobs.get()
            target = self.target
            try:
                if job == "start":
                    self.speech_jobs.put(None)  # load the model while the user talks
                    self.microphone.start(t3_preferences()["microphones"])
                    self.notice = ("", 0.0)
                    self.listening = True
                elif self.listening:
                    if job == "stop":
                        time.sleep(TAIL_SECONDS)
                    self.listening = False
                    pcm = self.microphone.stop()
                    log.info("Recorded %.1fs, ended by %s", len(pcm) / 16000, job)
                    if job == "cancel":
                        self.say("Cancelled", 1.2)
                    elif not len(pcm) or abs(pcm).max() < 1e-4:
                        self.say(f"No sound from {self.microphone.name}")
                    else:
                        self.pending += 1
                        self.speech_jobs.put((pcm, target))
            except Exception as error:
                self.listening, self.failed = False, True
                log.exception("Microphone problem")
                self.say(str(error) if isinstance(error, RuntimeError) else "The microphone stopped working")

    # Speech thread -------------------------------------------------------------------------

    def _speech_loop(self):
        transcriber = Transcriber()
        idle = max(0.1, float(self.settings["unload_after_minutes"])) * 60
        meeting = None  # done in small steps, with dictations going first
        while True:
            if not meeting and not self.recordings.empty():
                meeting = self._meeting_steps(self.recordings.get(), transcriber)
            try:
                job = self.speech_jobs.get(timeout=0 if meeting else idle)
            except queue.Empty:
                if not meeting:
                    transcriber.unload()
                elif next(meeting, "done") == "done":
                    meeting = None
                continue
            try:
                if job is None:
                    transcriber.load()
                    continue
                pcm, target = job
                prefs = t3_preferences()
                began = time.monotonic()
                text = transcriber.transcribe(pcm, prefs["language"], prefs["clean"])
                log.info("%.1fs of audio took %.2fs", len(pcm) / 16000, time.monotonic() - began)
                if text:
                    self.last_text = text
                    self._insert(text + (" " if self.settings["trailing_space"] else ""), target)
                else:
                    self.say("Heard no words", 2)
            except NoModel as error:
                self.say(str(error))
            except Exception:
                log.exception("Dictation failed")
                self.say("Something went wrong. Details are in write-anywhere.log")
            finally:
                if job is not None:
                    self.pending -= 1

    def _transcribe_meeting(self, path):
        self.recordings.put(path)
        self.speech_jobs.put(None)  # wakes the speech thread and loads the model

    def _meeting_steps(self, path, transcriber):
        prefs = t3_preferences()
        began = time.monotonic()
        self.writing = 0.0
        try:
            for self.writing in write_transcript(path, transcriber, prefs["language"], prefs["clean"],
                                                 self.meetings.keep_days):
                yield
            log.info("Meeting transcript took %.0fs", time.monotonic() - began)
            self.say("Transcript ready. Open it from the tray icon", 8)
        except NoModel as error:
            self.say(f"No transcript yet. {error}", 8)
        except Exception:
            log.exception("Meeting transcript failed")
            self.say("The transcript failed. It is tried again at the next start", 8)
        finally:
            self.writing = None

    def _insert(self, text, target):
        rescue = "Right-click the tray icon to copy the text"
        if not win.wait_for_modifiers_up(60):
            return self.say(f"A key is stuck. {rescue}", 6)
        if not target:
            self.say(f"No window to type in. {rescue}", 6)
        elif win.foreground() != target:  # do not put it in, say, the wrong chat
            self.say(f"The window changed. {rescue}", 6)
        elif win.blocks_typing(target):
            self.say(f"Can't type in an administrator window. {rescue}", 6)
        elif not win.type_text(text, target):
            self.say(f"The window changed. {rescue}", 6)


class Screen:
    """Runs on the main thread: shows what the app is doing, and owns the clipboard."""

    def __init__(self, app):
        self.app = app
        self.root = tk.Tk()  # never shown; it provides the timer and the clipboard
        self.root.withdraw()
        self.bubble = Bubble()

    def content(self):
        app = self.app
        message, until = app.notice
        if app.listening:
            if app.microphone.hearing:
                return "listening", "", app.microphone.level
            return "busy", "Wait…", 0.0
        if message and time.monotonic() < until:
            return "message", message, 0.0
        if app.pending:
            return "busy", "Writing", 0.0
        meeting = app.meetings.status
        if meeting:
            return "meeting", meeting, 0.0
        if app.writing is not None:
            return "busy", f"Transcript {app.writing:.0%}", 0.0
        return ("idle" if app.show_when_idle else None), "", 0.0

    def tick(self):
        app = self.app
        if app.quitting:
            return self.root.destroy()
        if app.copy_requested:
            app.copy_requested = False
            self.root.clipboard_clear()
            self.root.clipboard_append(app.last_text)
            app.say("Copied", 1.2)
        try:
            self.bubble.update(*self.content())
        except Exception:
            log.exception("Could not draw the bubble")  # dictation itself must go on
        self.root.after(33, self.tick)


def startup_command():
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{Path(__file__).resolve()}"'


def starts_with_windows(_=None):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, "Write Anywhere")[0] == startup_command()
    except OSError:
        return False


def toggle_startup(*_):
    enabled = starts_with_windows()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.DeleteValue(key, "Write Anywhere")
        else:
            winreg.SetValueEx(key, "Write Anywhere", 0, winreg.REG_SZ, startup_command())


def tray_image():
    image = Image.new("RGBA", (128, 128))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((4, 4, 124, 124), 26, fill="#ff6a4d")
    d.rounded_rectangle((50, 22, 78, 74), 14, fill="white")
    d.arc((36, 36, 92, 90), 0, 180, fill="white", width=8)
    d.line((64, 88, 64, 104), fill="white", width=8)
    d.line((46, 105, 82, 105), fill="white", width=8)
    return image.resize((64, 64), Image.LANCZOS)


class Tray(pystray.Icon):
    def _on_notify(self, wparam, lparam):
        if lparam == 0x0205:  # right-click: the menu is only rebuilt when asked
            self._update_menu()
        super()._on_notify(wparam, lparam)


def make_tray(app):
    item = pystray.MenuItem

    def copy(*_):
        app.copy_requested = True

    def switch(name):
        def flip(*_):
            setattr(app, name, not getattr(app, name))
            save_settings({**load_settings(), name: getattr(app, name)})
        return flip

    def meeting_label(_):
        label = "Stop recording the meeting" if app.meetings.recorder else "Record a meeting"
        return label + (f" ({app.meeting_hotkey_name})" if app.meeting_hotkey_name else "")

    def quit_app(icon, _):
        icon.stop()
        app.meetings.close()
        app.quitting = True

    return Tray("write-anywhere", tray_image(), f"Write Anywhere ({app.hotkey_name})", pystray.Menu(
        item(lambda _: app.instruction, None, enabled=False),
        pystray.Menu.SEPARATOR,
        item("Copy last dictation", copy, enabled=lambda _: bool(app.last_text)),
        pystray.Menu.SEPARATOR,
        item(meeting_label, lambda *_: app.meetings.toggle()),
        item("Open last transcript", lambda *_: os.startfile(app.meetings.newest()),
             enabled=lambda _: bool(app.meetings.newest())),
        item("Open meetings folder", lambda *_: app.meetings.open_folder()),
        pystray.Menu.SEPARATOR,
        item("Hold to talk", switch("hold_to_talk"), checked=lambda _: app.hold_to_talk),
        item("Always show the bubble", switch("show_when_idle"), checked=lambda _: app.show_when_idle),
        item("Start with Windows", toggle_startup, checked=starts_with_windows),
        item("Settings", lambda *_: os.startfile(SETTINGS)),
        item("Quit", quit_app)))


def main():
    win.use_real_pixels()
    try:
        handler = RotatingFileHandler(HERE / "write-anywhere.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    except OSError as error:
        fail(f"Write Anywhere can't save files in its own folder. Move the folder to a place where you can.\n\n{error}")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    if not win.claim_single_instance("write-anywhere-dictation"):
        fail("Write Anywhere is already running. Look for its icon in the system tray.")
    try:
        app = App(load_settings())
    except (ValueError, TypeError) as error:
        fail(f"settings.json has a mistake:\n\n{error}")
    app.start()
    log.info("Started")
    screen = Screen(app)
    tray = make_tray(app)
    tray.run_detached()
    problem = app.hotkey_error or startup_problem()
    app.say(problem or f"Ready. {app.instruction}", 10 if problem else 4)
    screen.tick()
    screen.root.mainloop()
    os._exit(0)  # tearing down the native speech library mid-run can crash


if __name__ == "__main__":
    main()
