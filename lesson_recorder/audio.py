"""Microphone capture (RAM only) and chunking into ~30 s pieces for Whisper.

Audio never touches disk: samples flow callback -> queue -> ChunkAccumulator ->
Whisper, and each chunk is dropped as soon as it has been transcribed.
"""
from __future__ import annotations

import queue
import threading

import numpy as np

TARGET_RATE = 16000


class ChunkAccumulator:
    """Collects samples and emits chunks of at most `chunk_seconds`.

    Each chunk is cut at the quietest 100 ms point in the last `search_seconds`
    before the limit, so words are rarely split between chunks.
    """

    def __init__(self, sample_rate: int = TARGET_RATE, chunk_seconds: float = 30.0,
                 search_seconds: float = 6.0):
        self.sr = sample_rate
        self.max_len = int(chunk_seconds * sample_rate)
        self.search_len = int(min(search_seconds, chunk_seconds / 2) * sample_rate)
        self._parts: list[np.ndarray] = []
        self._len = 0

    def __len__(self) -> int:
        return self._len

    def add(self, samples: np.ndarray) -> list[np.ndarray]:
        self._parts.append(np.asarray(samples, dtype=np.float32).reshape(-1))
        self._len += len(self._parts[-1])
        out = []
        while self._len >= self.max_len:
            buf = np.concatenate(self._parts)
            cut = self._find_cut(buf)
            out.append(buf[:cut])
            rest = buf[cut:]
            self._parts = [rest] if len(rest) else []
            self._len = len(rest)
        return out

    def flush(self) -> np.ndarray | None:
        if not self._len:
            return None
        buf = np.concatenate(self._parts)
        self._parts, self._len = [], 0
        return buf

    def _find_cut(self, buf: np.ndarray) -> int:
        frame = max(1, self.sr // 10)  # 100 ms
        start = self.max_len - self.search_len
        region = buf[start:self.max_len]
        n = len(region) // frame
        if n < 2:
            return self.max_len
        energy = (region[: n * frame].reshape(n, frame) ** 2).mean(axis=1)
        return start + int(np.argmin(energy)) * frame + frame // 2


class StreamResampler:
    """Streaming resampler to 16 kHz (box low-pass + linear interpolation).

    Lets voice detection work even when a mic only opens at 44.1/48 kHz.
    Keeps one sample of state so block boundaries stay continuous.
    """

    def __init__(self, src_rate: int, dst_rate: int = TARGET_RATE):
        self.src, self.dst = src_rate, dst_rate
        self.step = src_rate / dst_rate
        self.taps = max(1, int(round(self.step)))
        self._pos = 0.0            # next output position, in input samples (relative to _tail start)
        self._tail = np.zeros(0, dtype=np.float32)

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.src == self.dst:
            return np.asarray(x, dtype=np.float32)
        buf = np.concatenate([self._tail, np.asarray(x, dtype=np.float32).reshape(-1)])
        if self.taps > 1 and len(buf) >= self.taps:
            buf_f = np.convolve(buf, np.ones(self.taps, dtype=np.float32) / self.taps, mode="same")
        else:
            buf_f = buf
        n_out = int(max(0.0, (len(buf) - 1 - self._pos)) // self.step) + 1 if len(buf) > 1 else 0
        if n_out <= 0:
            self._tail = buf
            return np.zeros(0, dtype=np.float32)
        idx = self._pos + np.arange(n_out) * self.step
        out = np.interp(idx, np.arange(len(buf)), buf_f).astype(np.float32)
        nxt = self._pos + n_out * self.step
        keep = int(nxt) - 1 if int(nxt) >= 1 else 0
        self._tail = buf[keep:]
        self._pos = nxt - keep
        return out


class UtteranceJoiner:
    """Merges very short speech pieces so Whisper gets a few seconds of context.

    `add` returns a list of ready utterances; `tick(now)` releases a held
    piece once the speaker has been quiet for `hold_seconds`.
    """

    def __init__(self, sample_rate: int = TARGET_RATE, min_seconds: float = 2.5,
                 hold_seconds: float = 1.2, max_seconds: float = 28.0):
        self.sr = sample_rate
        self.min_len, self.max_len = int(min_seconds * sample_rate), int(max_seconds * sample_rate)
        self.hold = hold_seconds
        self._parts: list[np.ndarray] = []
        self._since = 0.0

    def _len(self) -> int:
        return sum(len(p) for p in self._parts)

    def add(self, seg: np.ndarray, now: float) -> list[np.ndarray]:
        out = []
        if self._parts and self._len() + len(seg) > self.max_len:
            out.append(self._take())
        self._parts.append(seg)
        self._since = now
        if self._len() >= self.min_len:
            out.append(self._take())
        return out

    def tick(self, now: float) -> np.ndarray | None:
        if self._parts and now - self._since >= self.hold:
            return self._take()
        return None

    def flush(self) -> np.ndarray | None:
        return self._take() if self._parts else None

    def _take(self) -> np.ndarray:
        buf = np.concatenate(self._parts)
        self._parts = []
        return buf


class VadSegmenter:
    """Silero VAD (via sherpa-onnx): emits each utterance as soon as the speaker pauses.

    This is what makes text appear live, sentence by sentence, instead of every
    30 seconds. Silence is never sent to Whisper, which also cuts hallucinations.
    """

    def __init__(self, model_path: str, sample_rate: int = TARGET_RATE, max_speech: float = 14.0):
        import sherpa_onnx

        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = model_path
        cfg.silero_vad.threshold = 0.45
        cfg.silero_vad.min_silence_duration = 0.45
        cfg.silero_vad.min_speech_duration = 0.25
        cfg.silero_vad.max_speech_duration = max_speech
        cfg.sample_rate = sample_rate
        self.window = cfg.silero_vad.window_size
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
        self.sr = sample_rate
        self._buf = np.zeros(0, dtype=np.float32)

    def add(self, samples: np.ndarray) -> list[np.ndarray]:
        self._buf = np.concatenate([self._buf, np.asarray(samples, dtype=np.float32).reshape(-1)])
        n = len(self._buf) // self.window * self.window
        for i in range(0, n, self.window):
            self.vad.accept_waveform(self._buf[i:i + self.window])
        self._buf = self._buf[n:]
        return self._drain()

    def flush(self) -> list[np.ndarray]:
        if len(self._buf):
            self.vad.accept_waveform(self._buf)
            self._buf = np.zeros(0, dtype=np.float32)
        self.vad.flush()
        return self._drain()

    @property
    def speaking(self) -> bool:
        return bool(self.vad.is_speech_detected())

    def _drain(self) -> list[np.ndarray]:
        out = []
        while not self.vad.empty():
            out.append(np.array(self.vad.front.samples, dtype=np.float32))
            self.vad.pop()
        return out


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


def list_input_devices() -> list[str]:
    import sounddevice as sd

    names = []
    try:
        default_api = sd.query_devices(kind="input")["hostapi"]
        for d in sd.query_devices():
            if d["max_input_channels"] > 0 and d["hostapi"] == default_api and d["name"] not in names:
                names.append(d["name"])
    except Exception:
        pass
    return names


class Recorder:
    """Captures the mic into an in-memory queue. Pause drops incoming audio."""

    def __init__(self, device: str = ""):
        self.device = device or None
        self.queue: "queue.Queue[np.ndarray | None]" = queue.Queue()
        self.sample_rate = TARGET_RATE
        self.level = 0.0  # 0..1, for the meter
        self._paused = threading.Event()
        self._stream = None

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def _callback(self, indata, frames, time_info, status):
        mono = indata[:, 0] if indata.ndim > 1 else indata
        # peak-ish level with a little smoothing for a readable meter
        lvl = min(1.0, rms(mono) * 8.0)
        self.level = max(lvl, self.level * 0.85)
        if not self._paused.is_set():
            self.queue.put(mono.astype(np.float32, copy=True))

    def start(self) -> None:
        import sounddevice as sd

        try:
            self._stream = sd.InputStream(samplerate=TARGET_RATE, channels=1, dtype="float32",
                                          device=self.device, callback=self._callback,
                                          blocksize=1600)
        except Exception:
            # Device refuses 16 kHz: record at its native rate; Whisper resamples.
            info = sd.query_devices(self.device, "input")
            self.sample_rate = int(info["default_samplerate"])
            self._stream = sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32",
                                          device=self.device, callback=self._callback)
        self._stream.start()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        self.level = 0.0
        self.queue.put(None)  # sentinel: end of audio
