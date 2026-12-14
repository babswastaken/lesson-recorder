"""Obsidian vault I/O: filenames, saving, home-note links, topic and assignment lookup."""
from __future__ import annotations

import os
import re
import urllib.parse
from datetime import date
from pathlib import Path

LESSON_NOTES_HEADING = "## Lesson Notes"
_LESSON_NOTE_RE = re.compile(r"^\d{4}-\d{2}-\d{2} ")
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "about", "lesson", "notes",
    "class", "unit", "day", "part", "intro", "introduction", "review", "what", "how", "why",
}


# ---------------------------------------------------------------- filenames
def sanitize_filename(text: str, max_len: int = 80) -> str:
    """Strip characters Windows or Obsidian links can't handle."""
    text = re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f]', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0].rstrip(" .-,")
    return text or "Lesson"


def note_filename(day: date, class_name: str, topic: str) -> str:
    return f"{day:%Y-%m-%d} {sanitize_filename(class_name)} - {sanitize_filename(topic, 60)}.md"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
        p = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not p.exists():
            return p
    raise RuntimeError(f"too many notes named {path.name}")


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def save_note(class_dir: Path, filename: str, content: str) -> Path:
    path = unique_path(class_dir / filename)
    if not content.endswith("\n"):
        content += "\n"
    write_text_atomic(path, content)
    return path


# ---------------------------------------------------------------- home note
def home_note_path(class_dir: Path, class_name: str) -> Path:
    return class_dir / f"{class_name}.md"


def add_link_to_home_note(home: Path, note_stem: str, class_name: str | None = None) -> bool:
    """Add `- [[note]]` under '## Lesson Notes' (newest first). Never removes content.

    Returns False if the link was already present.
    """
    link_line = f"- [[{note_stem}]]"
    if home.exists():
        with open(home, encoding="utf-8", newline="") as f:  # keep CRLF/LF exactly as-is
            raw = f.read()
    else:
        raw = f"# {class_name or home.stem}\n"
    nl = "\r\n" if "\r\n" in raw else "\n"
    if f"[[{note_stem}]]" in raw:
        return False
    lines = raw.split(nl)

    idx = next((i for i, l in enumerate(lines) if l.strip().lower() == LESSON_NOTES_HEADING.lower()), None)
    if idx is not None:
        insert_at = idx + 1
        # keep one blank line under the heading, then newest link first
        while insert_at < len(lines) and lines[insert_at].strip() == "":
            insert_at += 1
        if insert_at == idx + 1:
            lines.insert(insert_at, "")
            insert_at += 1
        lines.insert(insert_at, link_line)
    else:
        # New section goes just above the first existing "## " heading (near the top),
        # or at the end if the note has none.
        first_h2 = next((i for i, l in enumerate(lines) if l.startswith("## ")), None)
        block = [LESSON_NOTES_HEADING, "", link_line, ""]
        if first_h2 is None:
            while lines and lines[-1].strip() == "":
                lines.pop()
            lines += ["", *block]
        else:
            lines[first_h2:first_h2] = block
    out = nl.join(lines)
    if not out.endswith(nl):
        out += nl
    write_text_atomic(home, out)
    return True


# ---------------------------------------------------------------- classes
CLASSES_HEADING = "## Classes and clubs"


def _read_raw(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def clean_class_name(name: str) -> str:
    return sanitize_filename(name, 60) if name.strip() else ""


def ensure_class(school_dir: Path, class_name: str) -> dict:
    """Make sure a class exists in the vault, the way your other classes look:

    - folder  School 2026-27/<Class>/
    - home note <Class>/<Class>.md  ("# <Class>" + "Back to [[School 2026-27]]")
    - a link under "## Classes and clubs" in the school index note
    Only adds things; never changes or removes existing content.
    Returns what was created.
    """
    created = {"folder": False, "home": False, "index": False}
    class_dir = school_dir / class_name
    if not class_dir.exists():
        class_dir.mkdir(parents=True)
        created["folder"] = True
    home = home_note_path(class_dir, class_name)
    if not home.exists():
        write_text_atomic(home, f"# {class_name}\n\nBack to [[{school_dir.name}]]\n")
        created["home"] = True

    index = school_dir / f"{school_dir.name}.md"
    if index.exists():
        raw = _read_raw(index)
        linked = re.search(rf"\[\[(?:[^\]|]*/)?{re.escape(class_name)}(?:[|#][^\]]*)?\]\]", raw)
        if not linked:
            nl = "\r\n" if "\r\n" in raw else "\n"
            lines = raw.split(nl)
            idx = next((i for i, l in enumerate(lines) if l.strip().lower() == CLASSES_HEADING.lower()), None)
            if idx is None:
                while lines and not lines[-1].strip():
                    lines.pop()
                lines += ["", CLASSES_HEADING, "", f"- [[{class_name}]]", ""]
            else:
                # end of that section's bullet list
                j = idx + 1
                last_bullet = None
                while j < len(lines) and not lines[j].startswith("## "):
                    if lines[j].lstrip().startswith("- "):
                        last_bullet = j
                    j += 1
                at = (last_bullet + 1) if last_bullet is not None else idx + 2
                if last_bullet is None and (idx + 1 >= len(lines) or lines[idx + 1].strip()):
                    lines.insert(idx + 1, "")
                lines.insert(at, f"- [[{class_name}]]")
            write_text_atomic(index, nl.join(lines))
            created["index"] = True
    return created


# ---------------------------------------------------------------- lookups
def list_topic_notes(topics_dir: Path) -> list[str]:
    if not topics_dir.is_dir():
        return []
    return sorted(p.stem for p in topics_dir.glob("*.md"))


def _frontmatter(path: Path) -> dict[str, str]:
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(2000)
    except OSError:
        return {}
    return parse_frontmatter(head)[0]


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Minimal flat YAML frontmatter parser -> (fields, body)."""
    m = re.match(r"^﻿?---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.S)
    if not m:
        return {}, text
    fields = {}
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if km:
            fields[km.group(1).lower()] = km.group(2).strip().strip('"\'')
    return fields, text[m.end():]


def _date_tokens(day: date) -> list[str]:
    return [f"{day:%b} {day.day}".lower(), f"{day:%B} {day.day}".lower(), day.isoformat(),
            f"{day.month}/{day.day}"]


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) >= 4 and w not in _STOPWORDS}


def find_assignment_note(class_dir: Path, class_name: str, day: date, topic: str) -> str | None:
    """Best-matching assignment note in the class folder, by today's date or topic words."""
    if not class_dir.is_dir():
        return None
    tokens = _date_tokens(day)
    topic_words = _keywords(topic)
    best, best_score = None, 0
    for p in class_dir.rglob("*.md"):
        stem = p.stem
        if (stem == class_name or _LESSON_NOTE_RE.match(stem) or stem.endswith(" Stream")
                or stem.endswith(" Docs") or "Files" in p.relative_to(class_dir).parts[:-1]):
            continue
        score = 0
        fm = _frontmatter(p)
        for key, weight in (("posted", 10), ("due", 8), ("date", 10)):
            val = fm.get(key, "").lower()
            if val and any(re.search(rf"(?<![\w/]){re.escape(t)}(?!\d)", val) for t in tokens):
                score = max(score, weight)
        if any(t in stem.lower() for t in tokens[2:3]):
            score = max(score, 10)
        overlap = len(topic_words & _keywords(stem))
        score += 3 * overlap
        if score > best_score:
            best, best_score = stem, score
    return best if best_score >= 6 else None


def obsidian_uri(note_path: Path) -> str:
    return "obsidian://open?path=" + urllib.parse.quote(str(note_path), safe="")
