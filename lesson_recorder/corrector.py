"""Live context correction while recording.

Every few new sentences, Claude reads them with the class vocabulary and the
recent (already corrected) context, fixes misheard words ("new tons" -> "newtons",
"jack sony an" -> "Jacksonian"), and labels each one as teacher / question /
discussion / chatter. The live view and the final notes use the result.
Whisper's verbatim text is kept separately for the raw transcript.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Callable

from .transcript import KINDS, Segment, Transcript

SYSTEM = """\
You fix live speech-to-text from a high-school class, a few sentences at a time.
For each numbered line, return the same line with misheard words corrected using the class, \
the class vocabulary and the earlier context: subject terms, names, places, dates, numbers and \
units. Keep the speaker's wording otherwise: do not summarize, paraphrase, translate or add \
content. Fix only obvious punctuation and capitalization. If a line is already right, return it \
unchanged.
Also label each line with who is talking and why:
- teacher: explanation, example, instruction, announcement
- question: a student asking about the material (or the teacher answering a student's question)
- discussion: on-topic group or class work, students working through the material
- chatter: off-topic talk, jokes, side conversations, classroom management
Return one entry per input line, with the same index i."""

SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": list(KINDS)},
                },
                "required": ["i", "text", "kind"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["lines"],
    "additionalProperties": False,
}


def build_prompt(class_name: str, vocabulary: list[str], context: list[str], batch: list[Segment]) -> str:
    vocab = "; ".join(vocabulary) if vocabulary else "(none)"
    ctx = " ".join(context)[-2500:] or "(start of class)"
    lines = "\n".join(f"{i}: {s.raw}" for i, s in enumerate(batch))
    return (f"Class: {class_name}\nClass vocabulary: {vocab}\n\n"
            f"Earlier in this class:\n{ctx}\n\nNew lines:\n{lines}")


class LiveCorrector(threading.Thread):
    """Background thread: batches new segments and sends them for correction."""

    def __init__(self, transcript: Transcript, class_name: str, vocabulary: list[str],
                 model: str, on_update: Callable[[Segment], None] | None = None,
                 on_status: Callable[[str], None] | None = None, client=None,
                 batch_size: int = 4, max_wait: float = 20.0):
        super().__init__(daemon=True, name="corrector")
        self.t, self.class_name, self.vocab = transcript, class_name, vocabulary
        self.model, self.client = model, client
        self.on_update = on_update or (lambda s: None)
        self.on_status = on_status or (lambda s: None)
        self.batch_size, self.max_wait = batch_size, max_wait
        self._next = 0
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self.failures = 0
        self.disabled = False

    def notify(self) -> None:
        self._wake.set()

    def finish(self, timeout: float = 60.0) -> None:
        """Correct whatever is left, then stop (called after Stop)."""
        self._stopping.set()
        self._wake.set()
        self.join(timeout)

    def run(self) -> None:
        last = time.monotonic()
        while True:
            self._wake.wait(2.0)
            self._wake.clear()
            pending = len(self.t) - self._next
            stopping = self._stopping.is_set()
            due = pending >= self.batch_size or (pending and time.monotonic() - last >= self.max_wait)
            if pending and (due or stopping) and not self.disabled:
                self._correct_batch()
                last = time.monotonic()
                continue  # there may be more waiting
            if stopping:
                return

    def _correct_batch(self) -> None:
        segs = self.t.snapshot()
        batch = segs[self._next:self._next + 12]
        context = [s.text for s in segs[max(0, self._next - 30):self._next]]
        try:
            result = self._call(build_prompt(self.class_name, self.vocab, context, batch))
        except Exception as e:
            self.failures += 1
            if self.failures >= 3:
                self.disabled = True
                self.on_status(f"Live corrections paused ({type(e).__name__}). Notes will still be written.")
            time.sleep(min(10, 2 ** self.failures))
            return
        self.failures = 0
        for item in result:
            i = item.get("i")
            if isinstance(i, int) and 0 <= i < len(batch):
                new = self.t.update(batch[i].id, str(item.get("text", "")), str(item.get("kind", "")))
                if new:
                    self.on_update(new)
        self._next += len(batch)

    def _call(self, prompt: str) -> list[dict]:
        if self.client is None:
            import anthropic

            self.client = anthropic.Anthropic(max_retries=1, timeout=60)
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=4000,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
        if msg.stop_reason == "refusal":
            return []
        text = "".join(b.text for b in msg.content if b.type == "text")
        return json.loads(text).get("lines", [])
