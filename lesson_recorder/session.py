"""One recording session: mic -> live transcription -> context correction -> autosave.

GUI-agnostic, so the e2e script and tests drive exactly what the window does.
"""
from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Callable

from .audio import Recorder
from .autosave import Autosaver
from .config import Settings
from .corrector import LiveCorrector
from .transcript import Segment, Transcript
from .transcriber import TranscriptionWorker
from .vocab import class_vocabulary


class LessonSession:
    def __init__(self, settings: Settings, class_name: str,
                 on_text: Callable[[Segment], None] | None = None,
                 on_update: Callable[[Segment], None] | None = None,
                 on_status: Callable[[str], None] | None = None,
                 recorder: Recorder | None = None, engine_factory=None,
                 autosave_dir=None, autosave_interval: float = 60.0,
                 corrector_client=None, segmenter_factory=None):
        self.settings, self.class_name = settings, class_name
        self.started = datetime.now()
        self.transcript = Transcript()
        self.recorder = recorder or Recorder(settings.mic_device)
        self.vocabulary = class_vocabulary(settings.class_dir(class_name), class_name,
                                           settings.custom_vocabulary)
        self.corrector: LiveCorrector | None = None
        # Live word-fixing calls Claude every few sentences, so it only runs on the
        # pay-per-use API; on a subscription it would burn through the plan's limits.
        if settings.live_corrections and (corrector_client or (
                settings.notes_backend == "api" and os.environ.get("ANTHROPIC_API_KEY"))):
            self.corrector = LiveCorrector(self.transcript, class_name, self.vocabulary,
                                           settings.claude_model, on_update, on_status,
                                           client=corrector_client)

        def _on_text(seg: Segment):
            if on_text:
                on_text(seg)
            if self.corrector:
                self.corrector.notify()

        model, lang = settings.whisper_for(class_name)
        self.worker = TranscriptionWorker(
            self.recorder.queue, lambda: self.recorder.sample_rate, model, lang,
            settings.chunk_seconds, settings.num_threads, _on_text, on_status, engine_factory,
            transcript=self.transcript, live=settings.live_typing,
            segmenter_factory=segmenter_factory)
        kw = {"directory": autosave_dir} if autosave_dir else {}
        self.autosaver = Autosaver(class_name, self.started, self.transcript.clean_text,
                                   interval=autosave_interval, **kw)
        self._t0 = 0.0
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._elapsed_final = 0.0
        self.stopped = False

    # -------------------------------------------------------------- control
    def start(self) -> None:
        self.recorder.start()
        self.worker.start()
        if self.corrector:
            self.corrector.start()
        self.autosaver.start()
        self._t0 = time.monotonic()

    def pause(self) -> None:
        if self._paused_at is None and not self.stopped:
            self.recorder.pause()
            self._paused_at = time.monotonic()

    def resume(self) -> None:
        if self._paused_at is not None:
            self._paused_total += time.monotonic() - self._paused_at
            self._paused_at = None
            self.recorder.resume()

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    def stop(self) -> None:
        """Stop the mic. The last sentence is still transcribed in the background."""
        if self.stopped:
            return
        self.resume()
        self._elapsed_final = self.elapsed
        self.stopped = True
        self.recorder.stop()

    def wait_transcript(self, timeout: float | None = None) -> str:
        """Wait for Whisper and the corrector to finish; returns the raw transcript."""
        self.worker.done.wait(timeout)
        if self.corrector:
            self.corrector.finish(60)
        self.autosaver.stop(final_save=True)
        return self.transcript.raw_text()

    # -------------------------------------------------------------- state
    @property
    def elapsed(self) -> float:
        if self.stopped:
            return self._elapsed_final
        if not self._t0:
            return 0.0
        now = self._paused_at if self._paused_at is not None else time.monotonic()
        return now - self._t0 - self._paused_total

    @property
    def level(self) -> float:
        return self.recorder.level

    @property
    def text(self) -> str:
        return self.transcript.clean_text()
