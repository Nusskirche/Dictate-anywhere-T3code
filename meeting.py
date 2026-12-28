"""Records meetings: your microphone on the left track, what the computer plays on the right."""
import logging
import os
import queue
import re
import threading
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from microphone import pick_devices
from speech import RATE, t3_preferences

YOU, OTHERS = 0, 1
TOLERANCE = RATE // 4     # a block this far from where it should be follows the clock again
DELAY = 2 * RATE          # sound is written this much later, so slower devices can still join in
SOUND = 1e-4              # below this peak a device is sending silence
SCAN_SECONDS = 2          # how often to look for a headset that was plugged in or switched
RETRY_SECONDS = 10
MAX_HOURS = 3             # stops a forgotten recording
STAMP = "%Y-%m-%d %H.%M.%S"
TODO = " (not transcribed yet)"
log = logging.getLogger("write-anywhere")


class Timeline:
    """Lines up and mixes sound from several devices. Positions are samples since the start."""

    def __init__(self):
        self.lock = threading.Lock()
        self.start = 0  # everything before this has been taken
        self.mix = np.zeros((0, 2), np.float32)
        self.heard = [None, None]  # per track, where the last real sound was

    def add(self, track, position, end, pcm):
        """Add a block that finished arriving at `end`, from a device whose previous block
        stopped at `position`. Returns where this block stops."""
        at = max(0, end - len(pcm))
        if abs(at - position) <= TOLERANCE:
            at = position  # normal jitter
        with self.lock:
            late = max(position, self.start) - at
            if late > 0:
                pcm, at = pcm[late:], at + late
            if not len(pcm):
                return position
            stop = at + len(pcm)
            missing = stop - self.start - len(self.mix)
            if missing > 0:
                self.mix = np.concatenate([self.mix, np.zeros((missing, 2), np.float32)])
            self.mix[at - self.start:stop - self.start, track] += pcm
            if abs(pcm).max() > SOUND:
                self.heard[track] = stop
        return stop

    def take(self, until):
        """Everything up to `until` as 16-bit samples. Gaps become silence."""
        with self.lock:
            count = max(0, until - self.start)
            out = self.mix[:count]
            if len(out) < count:
                out = np.concatenate([out, np.zeros((count - len(out), 2), np.float32)])
            self.mix = self.mix[count:]
            self.start += count
        return (np.clip(out, -1, 1) * 32767).astype("<i2")


def scan_devices(wanted):
    """Microphones, best first, and every output. An output is recorded as if it were a microphone."""
    import soundcard
    devices = soundcard.all_microphones(include_loopback=True)
    mics = {d.id: d for d in devices if not d.isloopback}
    default = soundcard.default_microphone().id if mics else None
    order = pick_devices(wanted, {i: d.name for i, d in mics.items()}, default)
    return [mics[i] for i in order], [d for d in devices if d.isloopback]


class Recorder:
    """Use it from one thread. Each device gets its own thread that feeds the timeline."""

    def __init__(self, path, scan=scan_devices):
        self.scan = scan
        self.timeline = Timeline()
        self.sources = {}   # device key -> Event that stops it
        self.failed = {}    # device key -> when to try it again
        self.open = set()   # device keys that are really recording
        self.next_scan = 0.0
        self.file = wave.open(str(path), "wb")
        self.file.setnchannels(2)
        self.file.setsampwidth(2)
        self.file.setframerate(RATE)
        self.began = self.asked = time.monotonic()
        self.clock_lock = threading.Lock()

    @property
    def seconds(self):
        """How long this has been recording, not counting time the computer was asleep."""
        with self.clock_lock:
            now = time.monotonic()
            if now - self.asked > 60:  # tick() asks every second, unless everything stood still
                self.began += now - self.asked
            self.asked = now
            return now - self.began

    def quiet(self, track):
        """Seconds without any sound, and whether there ever was some."""
        heard = self.timeline.heard[track]
        return self.seconds - (heard or 0) / RATE, heard is not None

    def connected(self, track):
        return any(key[0] == track for key in list(self.open))

    def tick(self):
        """Call about once a second: writes to disk and follows device changes."""
        if time.monotonic() >= self.next_scan:
            self.next_scan = time.monotonic() + SCAN_SECONDS
            try:
                self._follow_devices()
            except Exception:
                log.exception("Could not look for audio devices")
        self._write(int(self.seconds * RATE) - DELAY)

    def stop(self):
        for stop in self.sources.values():
            stop.set()
        end = int(self.seconds * RATE)
        time.sleep(0.15)  # let every device hand over its last sound
        self._write(end)
        self.file.close()

    def _write(self, until):
        block = self.timeline.take(until)
        if len(block):
            self.file.writeframes(block.tobytes())  # also updates the header, so a crash loses little

    def _follow_devices(self):
        mics, outputs = self.scan(t3_preferences()["microphones"])
        now = time.monotonic()
        usable = lambda track, device: self.failed.get((track, device.id), 0) <= now
        want = {(OTHERS, d.id): d for d in outputs if usable(OTHERS, d)}
        mic = next((d for d in mics if usable(YOU, d)), None)
        if mic:
            want[YOU, mic.id] = mic
        for key in [k for k in self.sources if k not in want]:
            self.sources.pop(key).set()
        for key, device in want.items():
            if key not in self.sources:
                stop = self.sources[key] = threading.Event()
                threading.Thread(target=self._listen, args=(key, device, stop), daemon=True).start()

    def _listen(self, key, device, stop):
        name = device.id
        try:
            name = device.name
            # A full second of buffer, so a busy computer does not cause gaps. Two channels, as
            # soundcard's documentation says a single one can give garbage on Windows.
            with device.recorder(samplerate=RATE, channels=2, blocksize=RATE) as stream:
                log.info("Meeting records %s", name)
                self.open.add(key)
                position, last_round = 0, False
                while not last_round:
                    last_round = stop.wait(0.05)
                    blocks = []
                    # An output that plays nothing sends nothing. soundcard's own record() would
                    # poll it nonstop, so read what is there; the timeline fills in the silence.
                    while stream._capture_available_frames():
                        blocks.append(stream._record_chunk())
                    if blocks:
                        end = int(self.seconds * RATE)
                        pcm = np.concatenate(blocks).reshape(-1, 2).mean(axis=1)
                        position = self.timeline.add(key[0], position, end, pcm)
        except Exception as error:  # unplugged, or in use by a program that wants it exclusively
            log.warning("Meeting lost %s: %s", name, error)
            self.failed[key] = time.monotonic() + RETRY_SECONDS
            if self.sources.get(key) is stop:
                del self.sources[key]
        finally:
            self.open.discard(key)


class Meetings:
    """Starts and stops recordings, and looks after the files. Runs on its own thread."""

    def __init__(self, folder, keep_days, say, transcribe, scan=scan_devices):
        self.folder, self.audio = Path(folder), Path(folder) / "Audio"
        self.keep_days = keep_days
        self.say = say
        self.transcribe = transcribe  # called with the path of each finished recording
        self.scan = scan
        self.jobs = queue.Queue()
        self.recorder = None
        self.closed = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="meetings").start()

    def toggle(self):
        self.jobs.put("toggle")

    def close(self):
        """Finish the file of a running recording. It is transcribed at the next start."""
        self.jobs.put("close")
        self.closed.wait(5)

    @property
    def status(self):
        """Text for the bubble, or None when nothing is being recorded."""
        recorder = self.recorder
        if not recorder:
            return None
        text = clock(recorder.seconds)
        for track, name in ((YOU, "your microphone"), (OTHERS, "the computer")):
            if not recorder.connected(track) and recorder.seconds > 4:
                return f"{text}  Can't record {name}"
            seconds, ever = recorder.quiet(track)
            if seconds > (300 if ever else 30):
                return f"{text}  No sound from {name}"
        return text

    def open_folder(self):
        self.audio.mkdir(parents=True, exist_ok=True)
        os.startfile(self.folder)

    def newest(self):
        return max(self.folder.glob("????-??-?? ??.??.??.txt"), default=None)

    def _loop(self):
        for path in sorted(self.audio.glob(f"*{TODO}.wav")):  # the app stopped before these were done
            self.transcribe(path)
        while True:
            try:
                job = self.jobs.get(timeout=1 if self.recorder else 3600)
            except queue.Empty:
                job = None
            try:
                if job == "toggle" and not self.recorder:
                    self._begin()
                elif self.recorder and (job or self.recorder.seconds > MAX_HOURS * 3600):
                    self._finish(transcribe=job != "close")
                if self.recorder:
                    self.recorder.tick()
                else:
                    self._delete_old_audio()
            except Exception:
                log.exception("Meeting problem")
                self.say("The meeting recording stopped. Details are in write-anywhere.log", 8)
                self._abandon()
            if job == "close":
                return self.closed.set()

    def _begin(self):
        self.audio.mkdir(parents=True, exist_ok=True)
        self.path = self.audio / f"{datetime.now().strftime(STAMP)}{TODO}.wav"
        self.recorder = Recorder(self.path, self.scan)
        self.say("Recording the meeting. Let the others know", 5)

    def _finish(self, transcribe):
        recorder, self.recorder = self.recorder, None
        recorder.stop()
        log.info("Recorded a meeting of %s", clock(recorder.seconds))
        if transcribe:
            self.transcribe(self.path)

    def _abandon(self):
        """After an error, such as a full disk: keep and transcribe what was saved."""
        if self.recorder:
            try:
                self._finish(transcribe=True)
            except Exception:
                log.exception("Could not close the meeting recording")
                self.transcribe(self.path)

    def _delete_old_audio(self):
        """Only transcribed recordings that still have the name this app gave them."""
        oldest = datetime.now() - timedelta(days=self.keep_days)
        for path in self.audio.glob("*.wav"):
            if not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d", path.stem):
                continue
            if datetime.strptime(path.stem, STAMP) < oldest:
                path.unlink(missing_ok=True)
                log.info("Deleted old meeting audio %s", path.name)


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
