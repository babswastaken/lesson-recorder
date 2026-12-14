"""Transcript -> note -> vault. Shared by the GUI, the e2e script and the tests."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from . import notes, vault
from .config import AUTO_CLASS, Settings

log = logging.getLogger(__name__)


@dataclass
class SaveResult:
    path: Path
    uri: str
    topic: str
    home_note: Path
    assignment: str | None
    notes_generated: bool
    class_name: str = ""
    new_class: bool = False      # auto-detect created a class that wasn't in your list


def save_leftover(settings: Settings, class_name: str, text: str, day: date, client=None) -> SaveResult:
    """Put an old unsaved transcript into the vault: full notes if Claude answers,
    otherwise a transcript-only note so the lesson is never lost."""
    try:
        return build_and_save(settings, class_name, text, day, client=client)
    except notes.NoteGenerationError as e:
        log.warning("notes failed for leftover %s transcript (%s); saving transcript only", class_name, e)
        return build_and_save(settings, class_name, text, day, transcript_only=True)


def build_and_save(settings: Settings, class_name: str, transcript: str, day: date | None = None,
                   client=None, on_status: Callable[[str], None] | None = None,
                   transcript_only: bool = False, raw_transcript: str | None = None,
                   vocabulary: list[str] | None = None) -> SaveResult:
    """`transcript` is what Claude reads (ideally corrected + labeled);
    `raw_transcript` is Whisper's verbatim text for the note's bottom callout.
    `class_name` may be AUTO_CLASS: Claude then decides the class (or names a new one)."""
    say = on_status or (lambda s: None)
    day = day or date.today()
    raw = raw_transcript if raw_transcript and raw_transcript.strip() else transcript
    if not transcript.strip():
        raise notes.NoteGenerationError("The transcript is empty: nothing was heard. "
                                        "Check the microphone in Settings.")
    auto = class_name == AUTO_CLASS
    topic_notes = vault.list_topic_notes(settings.topics_dir)
    new_class = False

    if transcript_only:
        resolved = "Unsorted" if auto else class_name
        md = notes.transcript_only_note(resolved, day, raw)
    else:
        say("Figuring out the class and writing your notes ..." if auto else "Writing your study notes ...")
        req = notes.NoteRequest(class_name, day, transcript, topic_notes,
                                settings.is_multilingual(class_name), vocabulary or [],
                                class_options=list(settings.classes) if auto else [])
        md = notes.generate_note_markdown(req, settings.claude_model, settings.claude_effort, client,
                                          settings.notes_backend)
        resolved = class_name
        if auto:
            resolved, new_class = notes.detect_class(md, settings.classes)
            log.info("auto-detected class %r (new=%s)", resolved, new_class)

    # Folder, home note and index link exist for every class we save into.
    vault.ensure_class(settings.school_dir, resolved)
    if new_class and resolved not in settings.classes:
        settings.classes.append(resolved)
        settings.save()

    class_dir = settings.class_dir(resolved)
    topic = notes.topic_from_note(md)
    assignment = vault.find_assignment_note(class_dir, resolved, day, topic)
    final = notes.finalize_note(md, resolved, day, raw, topic_notes, assignment)

    say("Saving to your vault ...")
    path = vault.save_note(class_dir, vault.note_filename(day, resolved, topic), final)
    home = vault.home_note_path(class_dir, resolved)
    vault.add_link_to_home_note(home, path.stem, resolved)
    log.info("saved note %s", path)
    return SaveResult(path, vault.obsidian_uri(path), topic, home, assignment, not transcript_only,
                      resolved, new_class)
