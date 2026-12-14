"""48-hour cleanup: old local transcripts go into Obsidian, then the local copy is deleted."""
import os
import time
from datetime import datetime

import pytest

from conftest import FAKE_CLAUDE_NOTE, FAKE_TRANSCRIPT, FakeClient

from lesson_recorder import autosave, notes
from lesson_recorder.config import Settings
from lesson_recorder.pipeline import save_leftover

HOUR = 3600


def make(dirpath, cls, text, hours_old):
    a = autosave.Autosaver(cls, datetime(2026, 12, 1, 9, 0), lambda: text, directory=dirpath)
    a.save()
    old = time.time() - hours_old * HOUR
    os.utime(a.path, (old, old))
    return a.path


def test_only_transcripts_older_than_48h_are_moved_and_deleted(tmp_path):
    old = make(tmp_path, "Physics", "old lesson", 49)
    new = make(tmp_path, "English 11", "recent lesson", 10)
    saved = []
    done = autosave.expire_old(lambda o: saved.append(o.class_name) or "ok", tmp_path)
    assert saved == ["Physics"] and [r for _, r in done] == ["ok"]
    assert not old.exists() and new.exists()


def test_failed_save_keeps_the_transcript(tmp_path):
    p = make(tmp_path, "Physics", "old lesson", 72)

    def boom(o):
        raise OSError("vault not reachable")
    assert autosave.expire_old(boom, tmp_path) == []
    assert p.exists()


def test_busy_and_empty_transcripts(tmp_path):
    busy = make(tmp_path, "Physics", "being saved right now", 50)
    empty = make(tmp_path, "Homeroom", "   ", 50)
    calls = []
    autosave.expire_old(lambda o: calls.append(o), tmp_path, skip={busy})
    assert calls == [] and busy.exists() and not empty.exists()


@pytest.fixture
def s(fake_vault, monkeypatch):
    monkeypatch.setattr(Settings, "save", lambda self, *a, **k: None)
    return fake_vault


def test_leftover_gets_full_notes_when_claude_answers(s, today):
    res = save_leftover(s, "Physics", FAKE_TRANSCRIPT, today, client=FakeClient(FAKE_CLAUDE_NOTE))
    assert res.notes_generated and res.path.exists()
    assert f"[[{res.path.stem}]]" in res.home_note.read_text(encoding="utf-8")


def test_leftover_falls_back_to_transcript_only(s, today, monkeypatch):
    def fail(*a, **k):
        raise notes.NoteGenerationError("usage limit")
    monkeypatch.setattr(notes, "generate_note_markdown", fail)
    res = save_leftover(s, "Physics", FAKE_TRANSCRIPT, today)
    assert not res.notes_generated
    assert "Raw transcript" in res.path.read_text(encoding="utf-8")
