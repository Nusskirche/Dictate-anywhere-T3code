"""Runs the speech model T3 Code has selected, with T3's own model files."""
import json
import logging
from pathlib import Path

import numpy as np

T3 = Path.home() / ".t3" / "userdata"
MODELS = T3 / "speech" / "models"
RATE = 16000
log = logging.getLogger("write-anywhere")


class NoModel(Exception):
    pass


def _json(path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def t3_preferences():
    """Dictation settings from T3's Settings screen, so both behave the same."""
    s = _json(T3 / "client-settings.json")
    mics = [("default" if m.get("kind") == "default" else m.get("label", ""))
            for m in s.get("voiceMicrophones") or [] if isinstance(m, dict)]
    language = s.get("speechLanguage", "auto")
    return {"microphones": [m for m in mics if m],
            "language": None if language == "auto" else language,
            "clean": s.get("speechRemoveFillerWords", True)}


def model_path():
    """'handy-computer/cohere-transcribe-2.0-nano-gguf' -> its downloaded .gguf file."""
    model_id = _json(T3 / "settings.json").get("speechModelId")
    if not model_id:
        raise NoModel("Pick a dictation model in T3 Code's settings first")
    name = model_id.split("/")[-1].removesuffix("-gguf")
    found = sorted(MODELS.glob(f"{name}-*.gguf"))
    if not found:
        raise NoModel(f"T3 Code has not downloaded {name}")
    return found[0]


def startup_problem():
    """What would keep dictation from working, in words for the user, or None."""
    try:
        model_path()
        import transcribe_cpp  # noqa: F401  (loads the speech engine's program files)
    except NoModel as error:
        return str(error)
    except Exception:
        log.exception("The speech engine does not load")
        return "The speech engine can't start. Run \"Check this computer\""


class Transcriber:
    """Not thread-safe: use it from one thread."""

    def __init__(self):
        self.path = self.model = self.session = self.vad_model = self.vad = None

    def load(self):
        path = model_path()
        if self.model and path == self.path:
            return
        try:
            self._load(path, "auto")
        except Exception:
            log.exception("Could not use the graphics card; using the CPU")
            self._load(path, "cpu")

    def _load(self, path, backend):
        self.unload()
        import transcribe_cpp
        self.model = transcribe_cpp.Model(str(path), backend=backend)
        self.session = self.model.session()
        self.path = path
        try:
            vad = next(iter(sorted(MODELS.glob("silero-vad-*.gguf"))), None)
            if vad:
                self.vad_model = transcribe_cpp.Model(str(vad), backend="cpu")
                self.vad = self.vad_model.vad_session(n_threads=1)
        except Exception:
            log.exception("Silence detection unavailable")
        # The first run compiles GPU shaders. Pay for that while the user is still talking.
        self._run(np.random.default_rng(0).normal(0, 0.003, 2 * RATE).astype(np.float32), {})
        log.info("Loaded %s on %s", path.name, self.model.device.description)

    def unload(self):
        for thing in (self.vad, self.vad_model, self.session, self.model):
            if thing:
                thing.close()
        self.path = self.model = self.session = self.vad_model = self.vad = None

    def transcribe(self, pcm, language=None, clean=True):
        self.load()
        texts = [self.recognise(chunk, language, clean)[0] for chunk in self._speech(pcm)]
        return " ".join(text for text in texts if text)

    def recognise(self, pcm, language=None, clean=True):
        """(text, language) of one stretch of speech."""
        self.load()
        options = {}
        if language:
            options["language"] = language
        if clean and self.model.supports("transcript_style"):
            options["transcript_style"] = "clean"
        try:
            result = self._run(pcm, options)
        except Exception:
            log.exception("Transcription failed; trying again on the CPU")
            self._load(self.path, "cpu")
            result = self._run(pcm, options)
        # One line: a line break would press Enter in chat apps.
        return " ".join(result.text.split()), result.language or language

    def _run(self, pcm, options):
        return self.session.run(pcm, timestamps="none", **options)

    def speech_spans(self, pcm):
        """(start, end) of each spoken stretch, at most 28 seconds long. Needs load() first."""
        if not self.vad:
            return [(at, min(at + 28 * RATE, len(pcm))) for at in range(0, len(pcm), 28 * RATE)]
        return [(s.start_sample, s.end_sample)
                for s in self.vad.run(pcm, speech_pad_ms=200, max_speech_ms=28000).segments]

    def _speech(self, pcm):
        """The spoken part, split at pauses if the model cannot take it in one go."""
        if not self.vad:
            return [pcm] if len(pcm) else []
        spans = self.speech_spans(pcm)
        if not spans:
            return []
        limit = self.model.capabilities.max_audio_ms * RATE // 1000
        if not limit:
            limit = len(pcm) if self.model.supports("long_form") else 30 * RATE
        chunks = [list(spans[0])]
        for start, end in spans[1:]:
            if end - chunks[-1][0] <= limit:
                chunks[-1][1] = end
            else:
                chunks.append([start, end])
        return [pcm[start:end] for start, end in chunks]
