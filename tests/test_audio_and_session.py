import queue
import time
from datetime import datetime

import numpy as np
import pytest

from lesson_recorder import autosave, winutils
from lesson_recorder.audio import ChunkAccumulator
from lesson_recorder.config import Settings
from lesson_recorder.session import LessonSession
from lesson_recorder.transcriber import TranscriptionWorker, clean_text

SR = 16000


def tone(sec, amp=0.2):
    t = np.arange(int(sec * SR)) / SR
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_chunk_cut_at_silence():
    acc = ChunkAccumulator(SR, chunk_seconds=10, search_seconds=4)
    audio = np.concatenate([tone(7.5), np.zeros(int(0.5 * SR), np.float32), tone(4)])
    chunks = []
    for i in range(0, len(audio), 1600):
        chunks += acc.add(audio[i:i + 1600])
    assert len(chunks) == 1
    assert 7.5 * SR <= len(chunks[0]) <= 8.0 * SR  # cut inside the quiet gap
    rest = acc.flush()
    assert len(chunks[0]) + len(rest) == len(audio)
    assert acc.flush() is None


def test_chunks_never_exceed_limit():
    acc = ChunkAccumulator(SR, chunk_seconds=5)
    out = acc.add(tone(23))
    assert len(out) >= 4 and all(len(c) <= 5 * SR for c in out)


class FakeEngine:
    def __init__(self):
        self.n = 0

    def transcribe(self, samples, sr):
        self.n += 1
        return f"chunk {self.n} {len(samples) / sr:.0f}s"


def test_worker_rolling_transcription_and_silence_skip():
    q = queue.Queue()
    got = []
    w = TranscriptionWorker(q, lambda: SR, "base.en", "en", chunk_seconds=5,
                            on_text=got.append, engine_factory=FakeEngine, live=False)
    w.start()
    for i in range(0, 12 * SR, 1600):
        q.put(tone(0.1))
    q.put(np.zeros(3 * SR, np.float32))  # silence -> skipped
    q.put(None)
    assert w.done.wait(5)
    assert w.error is None
    assert len(got) == len(w.segments) >= 2
    assert w.text.startswith("chunk 1")


def test_clean_text_drops_hallucinations():
    assert clean_text(" Thank you. ") == ""
    assert clean_text("[BLANK_AUDIO]") == ""
    assert clean_text("Newton's  second   law") == "Newton's second law"


def test_autosave_and_recovery(tmp_path):
    text = {"t": "first part"}
    a = autosave.Autosaver("Spanish 3", datetime(2026, 12, 3, 9, 0), lambda: text["t"],
                           directory=tmp_path, interval=0.05)
    a.start()
    text["t"] = "first part\n\nsecond part"
    time.sleep(0.2)
    orphans = autosave.find_orphans(tmp_path)
    assert len(orphans) == 1
    o = orphans[0]
    assert o.class_name == "Spanish 3" and "second part" in o.text
    assert o.started == datetime(2026, 12, 3, 9, 0)
    assert not list(tmp_path.glob("*.wav")) and not list(tmp_path.glob("*.tmp"))
    a.discard()
    assert autosave.find_orphans(tmp_path) == []


class FakeRecorder:
    def __init__(self):
        self.queue = queue.Queue()
        self.sample_rate = SR
        self.level = 0.5
        self.paused = False

    def start(self):
        for _ in range(60):
            self.queue.put(tone(0.1))

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def stop(self):
        self.queue.put(None)


def test_session_lifecycle(tmp_path):
    s = Settings(chunk_seconds=5, live_typing=False, live_corrections=False)
    sess = LessonSession(s, "Physics", recorder=FakeRecorder(), engine_factory=FakeEngine,
                         autosave_dir=tmp_path)
    assert sess.corrector is None
    sess.start()
    sess.pause()
    p1 = sess.elapsed
    time.sleep(0.15)
    assert abs(sess.elapsed - p1) < 0.01  # timer frozen while paused
    sess.resume()
    sess.stop()
    text = sess.wait_transcript(5)
    assert "chunk 1" in text
    assert autosave.find_orphans(tmp_path)[0].text == text


def test_spanish_class_uses_multilingual_model():
    s = Settings()
    assert s.whisper_for("Spanish") == ("base", "")
    assert s.whisper_for("Physics") == ("base.en", "en")


def test_settings_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    s = Settings(classes=["A", "B"], hotkey="Ctrl+Shift+L")
    s.save(p)
    s2 = Settings.load(p)
    assert s2.classes == ["A", "B"] and s2.hotkey == "Ctrl+Shift+L"


@pytest.mark.parametrize("spec,mods,vk", [
    ("Ctrl+Alt+R", winutils.MOD_CONTROL | winutils.MOD_ALT, ord("R")),
    ("ctrl+shift+F9", winutils.MOD_CONTROL | winutils.MOD_SHIFT, 0x78),
])
def test_parse_hotkey(spec, mods, vk):
    assert winutils.parse_hotkey(spec) == (mods, vk)


@pytest.mark.parametrize("bad", ["R", "Ctrl+", "Hyper+R", "Ctrl+Alt+Banana"])
def test_parse_hotkey_rejects(bad):
    with pytest.raises(ValueError):
        winutils.parse_hotkey(bad)
