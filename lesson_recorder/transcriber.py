"""Local Whisper transcription via sherpa-onnx (native Windows ARM64 wheel).

faster-whisper/CTranslate2 and pywhispercpp publish no win_arm64 wheels, so the
Whisper models run as int8 ONNX through sherpa-onnx's ONNX Runtime backend.

Live mode: a Silero voice-activity detector cuts the audio at natural pauses
and each utterance is transcribed immediately, so text appears a second or two
after someone finishes a sentence.
"""
from __future__ import annotations

import queue
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

from .audio import (TARGET_RATE, ChunkAccumulator, StreamResampler, UtteranceJoiner, VadSegmenter,
                    rms)
from .config import MODELS_DIR
from .transcript import Segment, Transcript

HF_URL = "https://huggingface.co/csukuangfj/sherpa-onnx-whisper-{m}/resolve/main/{f}"
VAD_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
SILENCE_RMS = 0.004  # pieces quieter than this are skipped (Whisper hallucinates on silence)

# Phrases Whisper tends to invent on near-silent audio.
_HALLUCINATIONS = re.compile(
    r"^\s*(thank you\.?|thanks for watching!?|you|\.+|\[.*?\]|\(.*?\))\s*$", re.I)


def model_files(name: str) -> dict[str, str]:
    return {
        "encoder": f"{name}-encoder.int8.onnx",
        "decoder": f"{name}-decoder.int8.onnx",
        "tokens": f"{name}-tokens.txt",
    }


def model_dir(name: str) -> Path:
    return MODELS_DIR / name


def model_present(name: str) -> bool:
    d = model_dir(name)
    return all((d / f).exists() for f in model_files(name).values())


def _download(url: str, target: Path) -> None:
    tmp = target.with_suffix(target.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(target)


def ensure_model(name: str, progress: Callable[[str], None] | None = None) -> Path:
    """Download the int8 ONNX Whisper model once (~13-115 MB)."""
    d = model_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    for f in model_files(name).values():
        target = d / f
        if not target.exists():
            if progress:
                progress(f"Downloading speech model ({name}) ...")
            _download(HF_URL.format(m=name, f=f), target)
    return d


def ensure_vad(progress: Callable[[str], None] | None = None) -> Path:
    target = MODELS_DIR / "silero_vad.onnx"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        if progress:
            progress("Downloading voice detector ...")
        _download(VAD_URL, target)
    return target


class WhisperEngine:
    def __init__(self, model: str, language: str = "en", num_threads: int = 4):
        import sherpa_onnx

        d = model_dir(model)
        files = model_files(model)
        multilingual = not model.endswith(".en")
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=str(d / files["encoder"]),
            decoder=str(d / files["decoder"]),
            tokens=str(d / files["tokens"]),
            language=(language if multilingual else "en"),
            task="transcribe",
            num_threads=num_threads,
        )

    def transcribe(self, samples: np.ndarray, sample_rate: int) -> str:
        stream = self.recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        self.recognizer.decode_stream(stream)
        return clean_text(stream.result.text)


def clean_text(text: str) -> str:
    text = " ".join(text.split())
    if _HALLUCINATIONS.match(text):
        return ""
    return text


class TranscriptionWorker(threading.Thread):
    """Pulls audio from the recorder queue and transcribes it live.

    Runs until it receives the `None` sentinel, then transcribes what is left
    and sets `done`. Each utterance becomes a Segment in `transcript`.
    """

    def __init__(self, audio_queue: "queue.Queue", sample_rate_getter: Callable[[], int],
                 model: str, language: str, chunk_seconds: float = 30.0, num_threads: int = 4,
                 on_text: Callable[[Segment], None] | None = None,
                 on_status: Callable[[str], None] | None = None,
                 engine_factory: Callable[[], object] | None = None,
                 transcript: Transcript | None = None, live: bool = True,
                 segmenter_factory: Callable[[int], object] | None = None):
        super().__init__(daemon=True, name="transcriber")
        self.q = audio_queue
        self.sample_rate_getter = sample_rate_getter
        self.model, self.language = model, language
        self.chunk_seconds, self.num_threads = chunk_seconds, num_threads
        self.on_text = on_text or (lambda s: None)
        self.on_status = on_status or (lambda s: None)
        self.engine_factory = engine_factory
        self.segmenter_factory = segmenter_factory
        self.transcript = transcript if transcript is not None else Transcript()
        self.live = live
        self.mode = ""
        self.error: Exception | None = None
        self.done = threading.Event()

    @property
    def text(self) -> str:
        return self.transcript.raw_text()

    @property
    def segments(self) -> list[str]:
        return [s.raw for s in self.transcript.snapshot()]

    def _load_engine(self):
        if self.engine_factory:
            return self.engine_factory()
        ensure_model(self.model, self.on_status)
        self.on_status("Loading speech model ...")
        return WhisperEngine(self.model, self.language, self.num_threads)

    def _make_segmenter(self, sr: int):
        """VAD segmenter for live text; falls back to fixed 30 s chunks."""
        if self.segmenter_factory:
            return self.segmenter_factory(sr)
        if self.live and sr == TARGET_RATE:
            try:
                return VadSegmenter(str(ensure_vad(self.on_status)), sr)
            except Exception as e:
                self.on_status(f"Voice detector unavailable ({e}); using 30 s chunks.")
        return ChunkAccumulator(sr, self.chunk_seconds)

    def _do_piece(self, engine, piece: np.ndarray, sr: int) -> None:
        if len(piece) < int(0.4 * sr) or rms(piece) < SILENCE_RMS:
            return
        text = engine.transcribe(piece, sr)
        if text:
            self.on_text(self.transcript.add(text))

    def run(self) -> None:
        try:
            engine = self._load_engine()
            src_rate = self.sample_rate_getter()
            resampler = None
            if self.live and src_rate != TARGET_RATE and not self.segmenter_factory:
                resampler = StreamResampler(src_rate)   # VAD needs 16 kHz
            sr = TARGET_RATE if resampler else src_rate
            seg = self._make_segmenter(sr)
            vad = isinstance(seg, VadSegmenter) or hasattr(seg, "speaking")
            self.mode = "live" if vad else "chunks"
            joiner = UtteranceJoiner(sr) if vad else None
            self.on_status("Listening")
            while True:
                try:
                    item = self.q.get(timeout=0.25)
                except queue.Empty:
                    item = ...
                now = time.monotonic()
                if item is None:
                    rest = seg.flush()
                    pieces = rest if isinstance(rest, list) else ([rest] if rest is not None else [])
                    if joiner:
                        out = []
                        for p in pieces:
                            out += joiner.add(p, now)
                        tail = joiner.flush()
                        pieces = out + ([tail] if tail is not None else [])
                    for p in pieces:
                        self._do_piece(engine, p, sr)
                    break
                if item is not ... and resampler:
                    item = resampler.process(item)
                pieces = seg.add(item) if item is not ... else []
                if joiner:
                    out = []
                    for p in pieces:
                        out += joiner.add(p, now)
                    held = joiner.tick(now)
                    pieces = out + ([held] if held is not None else [])
                for p in pieces:
                    self._do_piece(engine, p, sr)
                del pieces  # audio is dropped as soon as it is transcribed
        except Exception as e:  # surfaced to the UI; transcript so far is kept
            self.error = e
            import logging
            logging.getLogger(__name__).exception("transcription failed")
            self.on_status(f"Transcription error: {e}")
            # Keep draining so the audio queue can't grow without bound in RAM.
            while self.q.get() is not None:
                pass
        finally:
            self.done.set()
