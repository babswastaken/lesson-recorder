"""Thread-safe live transcript: one Segment per spoken utterance.

Whisper writes `raw`; the live corrector later fills in `text` (vocabulary fixed
using class context) and `kind` (teacher / question / discussion / chatter).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, replace

KINDS = ("teacher", "question", "discussion", "chatter")


@dataclass(frozen=True)
class Segment:
    id: int
    raw: str
    text: str
    kind: str = ""          # "" until the corrector has looked at it
    corrected: bool = False


class Transcript:
    def __init__(self):
        self._segs: list[Segment] = []
        self._lock = threading.Lock()

    def add(self, raw: str) -> Segment:
        with self._lock:
            seg = Segment(len(self._segs), raw, raw)
            self._segs.append(seg)
            return seg

    def update(self, seg_id: int, text: str, kind: str = "") -> Segment | None:
        with self._lock:
            if not 0 <= seg_id < len(self._segs):
                return None
            old = self._segs[seg_id]
            new = replace(old, text=text.strip() or old.text,
                          kind=kind if kind in KINDS else old.kind, corrected=True)
            self._segs[seg_id] = new
            return new

    def snapshot(self) -> list[Segment]:
        with self._lock:
            return list(self._segs)

    def __len__(self) -> int:
        with self._lock:
            return len(self._segs)

    # ---- text views ------------------------------------------------------
    @staticmethod
    def _paragraphs(lines: list[str], per_para: int = 6) -> str:
        paras = [" ".join(lines[i:i + per_para]) for i in range(0, len(lines), per_para)]
        return "\n\n".join(p for p in paras if p.strip())

    def raw_text(self) -> str:
        """Verbatim Whisper output (goes in the note's raw-transcript callout)."""
        return self._paragraphs([s.raw for s in self.snapshot() if s.raw])

    def clean_text(self) -> str:
        """Vocabulary-corrected text, no labels (autosave, display)."""
        return self._paragraphs([s.text for s in self.snapshot() if s.text])

    def labeled_text(self) -> str:
        """Corrected text with speech-type labels, the best input for note writing."""
        out = []
        for s in self.snapshot():
            if s.text:
                out.append(f"[{s.kind}] {s.text}" if s.kind else s.text)
        return "\n".join(out)
