"""Settings, paths and .env loading."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LessonRecorder"
SETTINGS_PATH = APP_DIR / "settings.json"
MODELS_DIR = APP_DIR / "models"
AUTOSAVE_DIR = APP_DIR / "autosave"

# Starter list: change it in Settings, or add classes with the + button.
DEFAULT_CLASSES = [
    "Math",
    "English",
    "History",
    "Science",
    "Spanish",
    "Homeroom",
]

# Dropdown choice that lets Claude decide the class from what was said.
AUTO_CLASS = "Auto-detect class"

ENGLISH_MODELS = ["tiny.en", "base.en", "small.en"]
MULTILINGUAL_MODELS = ["tiny", "base", "small"]
CLAUDE_MODELS = ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"]
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


@dataclass
class Settings:
    # Your Obsidian vault folder. Empty until you pick it: the app asks on first start.
    vault_path: str = ""
    school_folder: str = "School 2026-27"
    topics_folder: str = "Topics"
    classes: list[str] = field(default_factory=lambda: list(DEFAULT_CLASSES))
    # Classes that get the multilingual Whisper model (auto language detection per chunk).
    multilingual_classes: list[str] = field(default_factory=lambda: ["Spanish"])
    whisper_model: str = "base.en"
    whisper_multilingual_model: str = "base"
    # "" = auto-detect per chunk (good for mixed English/Spanish class), or e.g. "es".
    multilingual_language: str = ""
    # "subscription": notes via Claude Code on your Claude plan (no extra cost).
    # "api": notes via ANTHROPIC_API_KEY (pay per use; also enables live word-fixing).
    notes_backend: str = "subscription"
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"
    hotkey: str = "Ctrl+Alt+R"
    mic_device: str = ""  # "" = system default input
    chunk_seconds: float = 30.0
    num_threads: int = 4
    last_class: str = ""
    # Text appears sentence-by-sentence while recording (voice-activity detection).
    live_typing: bool = True
    # While recording, Claude fixes misheard words using class context and labels
    # teacher / question / discussion / chatter.
    live_corrections: bool = True
    # Extra terms you want spelled right (names, places, jargon), any class.
    custom_vocabulary: list[str] = field(default_factory=list)

    # ---- derived paths -------------------------------------------------
    @property
    def school_dir(self) -> Path:
        return Path(self.vault_path) / self.school_folder

    @property
    def topics_dir(self) -> Path:
        return self.school_dir / self.topics_folder

    def class_dir(self, class_name: str) -> Path:
        return self.school_dir / class_name

    def is_multilingual(self, class_name: str) -> bool:
        return class_name in self.multilingual_classes

    def whisper_for(self, class_name: str) -> tuple[str, str]:
        """(model name, language) to use for a class."""
        if self.is_multilingual(class_name):
            return self.whisper_multilingual_model, self.multilingual_language
        return self.whisper_model, "en"

    # ---- persistence -----------------------------------------------------
    @classmethod
    def load(cls, path: Path = SETTINGS_PATH) -> "Settings":
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                known = {f.name for f in fields(cls)}
                for k, v in data.items():
                    if k in known:
                        setattr(s, k, v)
            except (OSError, ValueError):
                pass  # corrupt settings -> defaults
        return s

    def save(self, path: Path = SETTINGS_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, path)


def load_env() -> None:
    """Load ANTHROPIC_API_KEY from a .env next to run.bat (or in the app data dir)."""
    from dotenv import load_dotenv

    for p in (PROJECT_DIR / ".env", APP_DIR / ".env"):
        if p.exists():
            load_dotenv(p, override=False)
