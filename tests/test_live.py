"""Live typing pieces: transcript segments, utterance joining, context corrector, vocabulary."""
import json
import queue
import time
from types import SimpleNamespace

import numpy as np

from lesson_recorder.audio import UtteranceJoiner
from lesson_recorder.corrector import LiveCorrector, build_prompt
from lesson_recorder.transcript import Transcript
from lesson_recorder.transcriber import TranscriptionWorker
from lesson_recorder.vocab import class_vocabulary

SR = 16000


def speech(sec):
    t = np.arange(int(sec * SR)) / SR
    return (0.2 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)


# ---------------------------------------------------------------- transcript
def test_transcript_views():
    t = Transcript()
    t.add("f equals m a")
    t.add("did you see the game")
    t.update(0, "F equals m a.", "teacher")
    t.update(1, "Did you see the game?", "chatter")
    t.update(5, "nope", "teacher")  # out of range -> ignored
    assert t.raw_text() == "f equals m a did you see the game"
    assert t.clean_text() == "F equals m a. Did you see the game?"
    assert t.labeled_text() == "[teacher] F equals m a.\n[chatter] Did you see the game?"
    assert all(s.corrected for s in t.snapshot())


def test_transcript_rejects_unknown_kind_and_empty_text():
    t = Transcript()
    t.add("hello")
    s = t.update(0, "  ", "gossip")
    assert s.text == "hello" and s.kind == ""


# ---------------------------------------------------------------- resampling
def test_stream_resampler_matches_length_and_frequency():
    from lesson_recorder.audio import StreamResampler
    src = 44100
    t = np.arange(src * 2) / src
    x = np.sin(2 * np.pi * 300 * t).astype(np.float32)
    r = StreamResampler(src)
    out = np.concatenate([r.process(x[i:i + 4410]) for i in range(0, len(x), 4410)])
    assert abs(len(out) - 2 * SR) <= 2
    spec = np.abs(np.fft.rfft(out[:SR]))
    assert abs(np.argmax(spec) - 300) <= 2      # 300 Hz tone survives, no pitch shift
    assert np.max(np.abs(np.diff(out))) < 0.2   # no clicks at block boundaries


# ---------------------------------------------------------------- utterance joining
def test_joiner_merges_short_pieces_and_releases_after_pause():
    j = UtteranceJoiner(SR, min_seconds=2.5, hold_seconds=1.0)
    assert j.add(speech(1.0), now=0.0) == []
    out = j.add(speech(2.0), now=0.5)
    assert len(out) == 1 and len(out[0]) == 3 * SR
    assert j.add(speech(0.8), now=1.0) == []
    assert j.tick(now=1.5) is None
    held = j.tick(now=2.1)
    assert held is not None and len(held) == int(0.8 * SR)
    assert j.flush() is None


class FakeVad:
    """Returns each fed block as one 'utterance' (stands in for Silero)."""
    speaking = False

    def __init__(self, sr):
        self.sr = sr

    def add(self, x):
        return [x] if np.abs(x).max() > 0.01 else []

    def flush(self):
        return []


class CountingEngine:
    def __init__(self):
        self.n = 0

    def transcribe(self, samples, sr):
        self.n += 1
        return f"sentence {self.n}"


def test_worker_live_mode_emits_each_utterance():
    q = queue.Queue()
    got = []
    w = TranscriptionWorker(q, lambda: SR, "base.en", "en", on_text=got.append,
                            engine_factory=CountingEngine, segmenter_factory=FakeVad)
    w.start()
    q.put(speech(3.0))          # long enough -> released immediately
    time.sleep(0.4)
    assert [s.raw for s in got] == ["sentence 1"]   # appeared while still "recording"
    q.put(speech(1.0))          # short: held until the speaker pauses
    time.sleep(1.6)
    assert len(got) == 2
    q.put(None)
    assert w.done.wait(5) and w.error is None and w.mode == "live"
    assert w.text == "sentence 1 sentence 2"


# ---------------------------------------------------------------- corrector
class FakeMessagesClient:
    def __init__(self, fn):
        self.fn, self.calls = fn, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        lines = self.fn(kw["messages"][0]["content"])
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps({"lines": lines}))])


def test_corrector_fixes_vocabulary_and_labels():
    t = Transcript()
    updates = []
    fixes = {"the force equals mass times acceleration in new tons": ("The force equals mass times acceleration, in newtons.", "teacher"),
             "is mass the same as wait": ("Is mass the same as weight?", "question"),
             "bro did you see the game": ("Bro, did you see the game?", "chatter")}

    def reply(prompt):
        assert "Class: Physics" in prompt and "Newton's Laws" in prompt
        new = prompt.split("New lines:\n", 1)[1].splitlines()
        return [{"i": int(l.split(":", 1)[0]), "text": fixes[l.split(": ", 1)[1]][0],
                 "kind": fixes[l.split(": ", 1)[1]][1]} for l in new]

    client = FakeMessagesClient(reply)
    c = LiveCorrector(t, "Physics", ["Newton's Laws", "newtons"], "claude-opus-5-5",
                      on_update=updates.append, client=client, batch_size=3)
    c.start()
    for raw in fixes:
        t.add(raw)
        c.notify()
    c.finish(5)
    assert [s.kind for s in t.snapshot()] == ["teacher", "question", "chatter"]
    assert "newtons" in t.snapshot()[0].text and "weight" in t.snapshot()[1].text
    assert len(updates) == 3
    call = client.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["model"] == "claude-opus-5-5"


def test_corrector_finish_flushes_partial_batch():
    t = Transcript()
    client = FakeMessagesClient(lambda p: [{"i": 0, "text": "Fixed.", "kind": "teacher"}])
    c = LiveCorrector(t, "Physics", [], "m", client=client, batch_size=10, max_wait=999)
    c.start()
    t.add("fixd")
    c.notify()
    c.finish(5)
    assert t.snapshot()[0].text == "Fixed."


def test_corrector_gives_up_quietly_after_repeated_errors(monkeypatch):
    import lesson_recorder.corrector as corr
    monkeypatch.setattr(corr.time, "sleep", lambda s: None)
    t = Transcript()
    msgs = []

    def boom(prompt):
        raise RuntimeError("offline")

    c = LiveCorrector(t, "Physics", [], "m", on_status=msgs.append,
                      client=FakeMessagesClient(boom), batch_size=1)
    c.start()
    t.add("hello")
    c.notify()
    c.finish(5)
    assert c.disabled and any("paused" in m for m in msgs)
    assert t.snapshot()[0].text == "hello"  # raw text kept


def test_build_prompt_includes_context_and_numbered_lines():
    t = Transcript()
    a, b = t.add("first"), t.add("second")
    p = build_prompt("AP US History", ["Jacksonian Democracy"], ["earlier words"], [a, b])
    assert "Jacksonian Democracy" in p and "earlier words" in p and "0: first\n1: second" in p


# ---------------------------------------------------------------- vocabulary
def test_class_vocabulary_from_vault(fake_vault):
    d = fake_vault.class_dir("Physics")
    (d / "2026-12-01 Physics - Inertia.md").write_text(
        "---\ntopic: Inertia\n---\n## Key Terms\n- **Inertia**: resistance\n- **Net force**: sum\n\n## Other\n",
        encoding="utf-8")
    (d / "Unit 03 Forces" / "Unit 03 Lesson 01- What is Force.md").write_text(
        '---\nunit: "Unit 03: Forces"\n---\n', encoding="utf-8")
    v = class_vocabulary(d, "Physics", ["Mr. Okafor"])
    assert v[0] == "Mr. Okafor"
    for term in ("Inertia", "Net force", "Forces", "What is Force", "Newton's 2nd Law"):
        assert term in v, term
    assert "Physics" not in v
    assert class_vocabulary(d.parent / "Missing", "Missing") == []
