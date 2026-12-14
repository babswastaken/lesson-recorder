"""Class vocabulary pulled from the vault, used to fix misheard words.

Sources (most specific first): your custom terms in Settings, bold Key Terms
from recent lesson notes for the class, unit names from assignment
frontmatter, and assignment/lesson note titles in the class folder.
"""
from __future__ import annotations

import re
from pathlib import Path

from .vault import parse_frontmatter

_PREFIX = re.compile(r"^(unit\s*\d+\s*)?(lesson|lab|day|assig(nment)?)?\s*[\d.]*\s*[-:]?\s*", re.I)
_LESSON_NOTE = re.compile(r"^\d{4}-\d{2}-\d{2} ")
_KEY_TERM = re.compile(r"^\s*[-*]\s+\*\*(.+?)\*\*\s*:", re.M)


def _clean_title(stem: str) -> str:
    t = _PREFIX.sub("", stem).strip(" -_")
    t = re.sub(r"\s+", " ", t)
    return t


def class_vocabulary(class_dir: Path, class_name: str, custom: list[str] | None = None,
                     limit: int = 120) -> list[str]:
    terms: list[str] = []

    def add(t: str):
        t = t.strip().strip("\"'")
        if 2 < len(t) <= 70 and t.lower() not in {x.lower() for x in terms}:
            terms.append(t)

    for t in custom or []:
        add(t)
    if not class_dir.is_dir():
        return terms[:limit]

    notes = sorted(class_dir.rglob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    lesson_notes = [p for p in notes if _LESSON_NOTE.match(p.stem)][:6]
    for p in lesson_notes:
        try:
            body = p.read_text(encoding="utf-8")
        except OSError:
            continue
        section = body.split("## Key Terms", 1)
        if len(section) == 2:
            for m in _KEY_TERM.finditer(section[1].split("\n## ", 1)[0]):
                add(m.group(1))

    for p in notes:
        if p.stem == class_name or _LESSON_NOTE.match(p.stem) or "Files" in p.parts:
            continue
        try:
            with open(p, encoding="utf-8") as f:
                fm, _ = parse_frontmatter(f.read(1500))
        except OSError:
            fm = {}
        if fm.get("unit"):
            add(re.sub(r"^unit\s*\d+\s*:\s*", "", fm["unit"], flags=re.I))
        title = _clean_title(p.stem)
        if len(title.split()) <= 9:
            add(title)
        if len(terms) >= limit:
            break
    return terms[:limit]
