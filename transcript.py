"""Turns a recorded meeting into a text file that says who said what, and when."""
import logging
import re
import wave
from datetime import datetime
from difflib import SequenceMatcher

import numpy as np

from meeting import OTHERS, STAMP, TODO, YOU, clock
from speech import RATE

WINDOW = 120 * RATE     # audio read at a time, so a long meeting does not fill the memory
PIECE = 28 * RATE       # longest stretch given to the model, which is also how long a dictation waits
PAUSE = RATE            # a longer silence starts a new piece
PARAGRAPH = 60 * RATE
ECHO = 0.75             # share of your words that must match theirs
NAMES = {YOU: "You", OTHERS: "Others"}
log = logging.getLogger("write-anywhere")


def write_transcript(path, transcriber, language, clean, keep_days):
    """A generator: does one piece per step and yields how far it is (0 to 1).

    The text file is written at the end, and only then does the recording lose its "not
    transcribed" name. So a meeting that was cut short is done again from the start.
    """
    transcriber.load()
    with wave.open(str(path)) as file:
        total = file.getnframes()

        def read(track, start, end):
            file.setpos(start)
            data = np.frombuffer(file.readframes(end - start), "<i2").reshape(-1, 2)
            return data[:, track].astype(np.float32) / 32768

        spans = {}
        for n, track in enumerate((OTHERS, YOU)):
            spans[track], start = [], 0
            while start < total:
                end = min(start + WINDOW, total)
                found, start_next = speech_in(transcriber, read(track, start, end), end == total)
                spans[track] += [(start + a, start + b) for a, b in found]
                start += start_next
                yield 0.1 * (n + start / total) / 2
        pieces = [(*span, OTHERS) for span in join(spans[OTHERS])]
        pieces += [(*span, YOU) for span in join(spans[YOU], spans[OTHERS])]
        turns = []
        for n, (start, end, track) in enumerate(sorted(pieces), 1):
            # A language guessed from a word or two is often wrong, so go by the meeting so far.
            spoken = language or (usual_language(turns) if end - start < 4 * RATE else None)
            text, heard = transcriber.recognise(read(track, start, end), spoken, clean)
            if text:
                turns.append((start, end, track, text, heard))
            yield 0.1 + 0.9 * n / len(pieces)

    turns = drop_echo(turns)
    name = path.stem.removesuffix(TODO)
    audio = path.with_name(f"{name}.wav")
    text = layout(turns, datetime.strptime(name, STAMP), total / RATE, audio.name, keep_days)
    (path.parent.parent / f"{name}.txt").write_text(text, "utf-8")
    path.rename(audio)


def speech_in(transcriber, pcm, last):
    """Spoken stretches in a window, and where the next window starts.

    Speech that runs into the end of the window is left for the next one.
    """
    found = transcriber.speech_spans(pcm)
    if last or not found or len(pcm) - found[-1][1] > PAUSE // 2 or found[-1][0] == 0:
        return found, len(pcm)
    return found[:-1], found[-1][0]


def join(spans, other=()):
    """Join stretches with short pauses, as the model does better with whole sentences.

    With `other`, what was said over the other side stays apart from what was said alone. That
    keeps your answer out of the echo when their voice comes from a loudspeaker.
    """
    def over_other(start, end):
        return sum(max(0, min(end, b) - max(start, a)) for a, b in other) * 2 > end - start

    joined = []
    for start, end in spans:
        kind = over_other(start, end)
        if joined and kind == joined[-1][2] and start - joined[-1][1] <= PAUSE and end - joined[-1][0] <= PIECE:
            joined[-1][1] = end
        else:
            joined.append([start, end, kind])
    return [(start, end) for start, end, _ in joined]


def usual_language(turns):
    seconds = {}
    for start, end, _, _, language in turns:
        if language:
            seconds[language] = seconds.get(language, 0) + end - start
    return max(seconds, key=seconds.get, default=None)


def drop_echo(turns):
    """Without a headset the microphone also hears the others. Drop those repeats."""
    words = lambda text: re.findall(r"\w+", text.lower())
    kept = []
    for turn in turns:
        start, end, track, text, _ = turn
        if track == YOU:
            mine = words(text)
            theirs = [w for a, b, who, said, _ in turns if who == OTHERS and a < end and b > start for w in words(said)]
            blocks = SequenceMatcher(None, mine, theirs, autojunk=False).get_matching_blocks()
            same = sum(m.size for m in blocks if m.size >= 3)  # loose words match by chance
            if len(mine) >= 4 and same >= ECHO * len(mine):
                continue
        kept.append(turn)
    return kept


def layout(turns, began, seconds, audio, keep_days):
    lines = [f"Meeting {began:%d-%m-%Y %H:%M}, {clock(seconds)} long",
             f"Audio: Audio\\{audio} (left is you, right is the others). Deleted after {keep_days:g} days."]
    speaker = began_at = None
    for start, _, track, text, _ in turns:
        if track != speaker or start - began_at > PARAGRAPH:
            speaker, began_at = track, start
            lines += ["", f"[{clock(start / RATE)}] {NAMES[track]}", text]
        else:
            lines[-1] += " " + text
    if not turns:
        lines += ["", "No speech was heard."]
    return "\n".join(lines) + "\n"
