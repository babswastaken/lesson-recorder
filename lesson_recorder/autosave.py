"""Crash safety: transcript text (never audio) is written to a temp file every minute."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import AUTOSAVE_DIR

HEADER_PREFIX = "#lesson-recorder "
MAX_AGE_HOURS = 48     # local transcripts older than this are moved into Obsidian and deleted
log = logging.getLogger(__name__)


@dataclass
class Orphan:
    path: Path
    class_name: str
    started: datetime
    text: str


class Autosaver:
    def __init__(self, class_name: str, started: datetime, get_text: Callable[[], str],
                 directory: Path = AUTOSAVE_DIR, interval: float = 60.0):
        self.class_name, self.started = class_name, started
        self.get_text, self.interval = get_text, interval
        directory.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() else "_" for c in class_name)
        self.path = directory / f"{started:%Y%m%d-%H%M%S}_{safe}.txt"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="autosave")

    def start(self) -> None:
        self.save()
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.save()

    def save(self) -> None:
        meta = json.dumps({"class": self.class_name, "started": self.started.isoformat()})
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(f"{HEADER_PREFIX}{meta}\n{self.get_text()}", encoding="utf-8")
        os.replace(tmp, self.path)

    def stop(self, final_save: bool = True) -> None:
        self._stop.set()
        if final_save:
            self.save()

    def discard(self) -> None:
        """Call once the note is safely in the vault."""
        self._stop.set()
        self.path.unlink(missing_ok=True)


def age_hours(o: Orphan, now: float | None = None) -> float:
    """Hours since the transcript file was last written (i.e. since the recording ended)."""
    try:
        return ((now or time.time()) - o.path.stat().st_mtime) / 3600
    except OSError:
        return 0.0


def expire_old(save: Callable[[Orphan], object], directory: Path = AUTOSAVE_DIR,
               max_age_hours: float = MAX_AGE_HOURS, skip: set[Path] | None = None,
               now: float | None = None) -> list[tuple[Orphan, object]]:
    """Move transcripts older than `max_age_hours` into the vault, then delete the local copy.

    `save(orphan)` must put the lesson in Obsidian (raising on failure). A transcript is only
    deleted after its note is saved, so a failure keeps it for the next attempt.
    Returns (orphan, save result) for every transcript that was moved.
    """
    done = []
    skip = {p.resolve() for p in (skip or set())}
    for o in find_orphans(directory):
        if o.path.resolve() in skip or age_hours(o, now) < max_age_hours:
            continue
        if not o.text.strip():
            o.path.unlink(missing_ok=True)
            continue
        try:
            result = save(o)
        except Exception:
            log.exception("couldn't move old transcript %s to the vault; keeping it", o.path.name)
            continue
        o.path.unlink(missing_ok=True)
        log.info("moved %s to the vault and deleted the local copy", o.path.name)
        done.append((o, result))
    return done


def find_orphans(directory: Path = AUTOSAVE_DIR) -> list[Orphan]:
    out = []
    if not directory.exists():
        return out
    for p in sorted(directory.glob("*.txt")):
        try:
            raw = p.read_text(encoding="utf-8")
            first, _, text = raw.partition("\n")
            meta = json.loads(first[len(HEADER_PREFIX):]) if first.startswith(HEADER_PREFIX) else {}
            started = datetime.fromisoformat(meta.get("started")) if meta.get("started") \
                else datetime.fromtimestamp(p.stat().st_mtime)
            out.append(Orphan(p, meta.get("class", "Unknown"), started, text.strip()))
        except (OSError, ValueError):
            continue
    return out
