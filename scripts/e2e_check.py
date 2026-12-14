"""End-to-end check: real mic -> real Whisper -> Claude -> real vault.

Plays a short spoken "lesson" through the speakers with Windows text-to-speech
while LessonSession records it from the default microphone, then writes the note.

    python scripts\\e2e_check.py --class Physics            # mic + speakers
    python scripts\\e2e_check.py --class Physics --inject   # TTS fed straight into the
                                                           # pipeline in RAM (no mic)
    python scripts\\e2e_check.py --skip-claude               # stop after transcription
"""
from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import time
import wave
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lesson_recorder import notes  # noqa: E402
from lesson_recorder.config import Settings, load_env  # noqa: E402
from lesson_recorder.pipeline import build_and_save  # noqa: E402
from lesson_recorder.session import LessonSession  # noqa: E402
from lesson_recorder.vault import parse_frontmatter  # noqa: E402

LESSON = (
    "Good morning everyone, please take out your notebooks. Today we are starting Newton's second law. "
    "The net force on an object equals its mass times its acceleration, so F equals m times a. "
    "Force is measured in newtons, and one newton is one kilogram meter per second squared. "
    "Yes, question in the back? Is mass the same thing as weight? Good question. No, mass is how much "
    "matter something has, in kilograms, and weight is the force of gravity on it, in newtons. "
    "Dude did you see the game last night, that last play was insane. Yeah bro I can't believe it. "
    "Okay guys, eyes up here please. "
    "Here is an example. A two kilogram cart is pushed with a net force of ten newtons. "
    "The acceleration is ten divided by two, which is five meters per second squared. "
    "Notice that if you double the mass and keep the force the same, the acceleration is cut in half. "
    "Second example. A five kilogram box accelerates at three meters per second squared. "
    "The net force is five times three, which is fifteen newtons. "
    "Remember, always draw a free body diagram first, add up the forces to find the net force, "
    "and then divide by the mass. "
    "For homework, read lesson two A in the Physics Classroom, due Friday. "
    "And the unit three quiz on forces and Newton's laws is next Wednesday, so study your free body diagrams."
)

PS_SPEAK = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate=0; $s.Volume=100; $s.Speak([Console]::In.ReadToEnd())")
PS_TO_STDOUT = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$m=New-Object System.IO.MemoryStream; $s.SetOutputToWaveStream($m); "
                "$s.Speak([Console]::In.ReadToEnd()); $o=[Console]::OpenStandardOutput(); $m.WriteTo($o); $o.Flush()")


def tts_to_ram(text: str) -> tuple[np.ndarray, int]:
    out = subprocess.run(["powershell", "-NoProfile", "-Command", PS_TO_STDOUT], input=text.encode(),
                         capture_output=True, check=True).stdout
    with wave.open(io.BytesIO(out)) as w:
        sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        pcm = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768
    return (pcm.reshape(-1, ch)[:, 0] if ch > 1 else pcm), sr


class InjectRecorder:
    """Stands in for the mic: streams in-memory TTS audio in real time-ish (4x)."""

    def __init__(self, samples, sr):
        import queue
        import threading
        self.queue, self.sample_rate, self.level = queue.Queue(), sr, 0.0
        self._samples = samples
        self.speed_factor = 1.0  # real time, so live typing behaves like a real class
        self._done = threading.Event()
        self._t = threading.Thread(target=self._feed, daemon=True)

    def _feed(self):
        blk = self.sample_rate // 10
        for i in range(0, len(self._samples), blk):
            self.queue.put(self._samples[i:i + blk].copy())
            time.sleep(0.1 * self.speed_factor)
        self._done.set()

    def start(self):
        self._t.start()

    def pause(self): ...
    def resume(self): ...

    def stop(self):
        self._done.wait()
        self.queue.put(None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--class", dest="cls", default="Physics")
    ap.add_argument("--inject", action="store_true")
    ap.add_argument("--skip-claude", action="store_true")
    ap.add_argument("--chunk", type=float, default=30.0)
    ap.add_argument("--vault", help="write into this vault instead of the configured one (for trial runs)")
    a = ap.parse_args()

    load_env()
    s = Settings.load()
    if a.vault:
        s.vault_path = a.vault
        s.school_dir.mkdir(parents=True, exist_ok=True)
        Settings.save = lambda self, *x, **k: None   # keep the real settings untouched
    s.chunk_seconds = a.chunk
    status = lambda m: print(f"  [status] {m}", flush=True)  # noqa: E731
    texts = []

    rec = None
    if a.inject:
        samples, sr = tts_to_ram(LESSON)
        print(f"TTS audio in RAM: {len(samples) / sr:.1f}s @ {sr} Hz")
        rec = InjectRecorder(samples, sr)

    t_start = time.time()
    sess = LessonSession(
        s, a.cls, recorder=rec, autosave_interval=10, on_status=status,
        on_text=lambda g: (texts.append(g), print(f"  [{time.time() - t_start:5.1f}s live] {g.raw}", flush=True)),
        on_update=lambda g: print(f"  [{time.time() - t_start:5.1f}s fixed:{g.kind}] {g.text}", flush=True))
    print(f"Recording '{a.cls}' with Whisper {s.whisper_for(a.cls)} ...")
    sess.start()
    if a.inject:
        rec._done.wait()
    else:
        speaker = subprocess.Popen(["powershell", "-NoProfile", "-Command", PS_SPEAK], stdin=subprocess.PIPE)
        speaker.communicate(LESSON.encode())
        time.sleep(1.0)
    print(f"Sentences typed live while recording: {len(texts)}  (elapsed {sess.elapsed:.1f}s, "
          f"mode={sess.worker.mode})")
    t_stop = time.time()
    sess.stop()
    transcript = sess.wait_transcript(300)
    print(f"Transcript ready {time.time() - t_stop:.1f}s after Stop. Worker error: {sess.worker.error}")
    print("----- TRANSCRIPT -----\n" + transcript + "\n----------------------")
    if not transcript.strip():
        print("FAIL: empty transcript")
        return 1
    if a.skip_claude:
        return 0

    t0 = time.time()
    print("----- CORRECTED + LABELED -----\n" + sess.transcript.labeled_text())
    res = build_and_save(s, a.cls, sess.transcript.labeled_text(), date.today(), on_status=status,
                         raw_transcript=transcript, vocabulary=sess.vocabulary)
    sess.autosaver.discard()
    print(f"Notes written in {time.time() - t0:.1f}s -> {res.path}  (class: {res.class_name}, "
          f"new: {res.new_class})")
    md = res.path.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(md)
    checks = {
        "frontmatter date/class/topic/tags": all(k in fm for k in ("date", "class", "topic", "tags")),
        "first line is Class link": body.startswith(f"Class: [[{res.class_name}]]"),
        "summary / key terms / homework / review": all(h in md for h in (
            "Summary", "## Key Terms", "## Homework and Due Dates", "## Questions to Review")),
        "practice callouts": "[!example]-" in md and "[!success]- Answer" in md,
        "LaTeX present": "$" in md,
        "mermaid diagrams present": len(notes.mermaid_blocks(md)) > 0,
        "mermaid structural check clean": notes.mermaid_problems(md) == [],
        "raw transcript callout last": md.rstrip().split("\n> [!quote]- Raw transcript")[-1] != md.rstrip(),
        "off-topic chatter cut from notes": not re.search(
            r"game last night|insane|\bbro\b", md.split("> [!quote]- Raw transcript")[0], re.I),
        "student question kept": "weight" in md.split("> [!quote]- Raw transcript")[0].lower(),
        "home note links note": f"[[{res.path.stem}]]" in res.home_note.read_text(encoding="utf-8"),
    }
    for k, v in checks.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    print(f"Assignment linked: {res.assignment}")
    print(f"Open: {res.uri}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
