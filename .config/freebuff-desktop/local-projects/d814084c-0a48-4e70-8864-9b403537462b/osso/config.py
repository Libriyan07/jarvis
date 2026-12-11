"""Konfigurasi Osso.

Membaca file .env (tanpa dependensi tambahan) lalu menyusun daftar otak
(provider) sesuai API key yang tersedia.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"

OPENWAKEWORD_MODELS = {"hey_jarvis", "alexa", "hey_mycroft", "weather", "timer"}
DEFAULT_WAKE_PHRASE = "hey osso"

DEFAULT_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
)


def load_env(path: Path = ENV_FILE) -> None:
    """Isi os.environ dari file .env. Variabel yang sudah ada tidak ditimpa."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def read_home_targets(path: Path = ENV_FILE) -> tuple[list[str], list[str]] | None:
    """Baca OSSO_HOME_MAC dan OSSO_HOME_IP langsung dari .env saat itu juga.

    Dipakai daemon supaya target kehadiran bisa diganti tanpa menyalakan ulang.
    Hasil None kalau kedua baris tidak ada: nilai saat mulai yang dipakai.
    """
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None

    macs: list[str] | None = None
    ips: list[str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key == "OSSO_HOME_MAC":
            macs = _split(value)
        elif key == "OSSO_HOME_IP":
            ips = _split(value)
    if macs is None and ips is None:
        return None
    return macs or [], ips or []


def _get(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _get_int(name: str, default: int) -> int:
    try:
        return int(_get(name) or default)
    except ValueError:
        return default


def _get_float(name: str, default: float) -> float:
    try:
        return float(_get(name) or default)
    except ValueError:
        return default


def _flag(name: str, default: bool) -> bool:
    value = _get(name).lower()
    if not value:
        return default
    return value in {"1", "true", "ya", "yes", "on"}


def _wake_engine(word: str, explicit: str) -> str:
    """Pilih mesin wake word: openWakeWord, Porcupine, atau pencocokan frasa."""
    if explicit in {"openwakeword", "phrase", "porcupine"}:
        return explicit
    lowered = word.lower()
    if lowered.endswith(".ppn"):
        return "porcupine"
    if lowered in OPENWAKEWORD_MODELS or lowered.endswith((".onnx", ".tflite")):
        return "openwakeword"
    return "phrase"


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


@dataclass
class ProviderSpec:
    """Bentuk mentah satu otak; diubah jadi provider di brain.py."""

    kind: str
    label: str
    api_key: str = ""
    base_url: str = ""
    models: list[str] = field(default_factory=list)


@dataclass
class Settings:
    db_path: Path
    user_name: str
    temperature: float
    max_tokens: int
    history_limit: int
    stt_model: str
    stt_language: str
    listen_silence: float
    tts_enabled: bool
    tts_voice: str
    tts_rate: str
    tts_volume: str
    barge_in: bool
    barge_level: float
    wake_enabled: bool
    wake_model: str
    wake_engine: str
    wake_stt_model: str
    wake_threshold: float
    picovoice_key: str
    home_macs: list[str]
    home_ips: list[str]
    greet_enabled: bool
    greet_debounce: float
    presence_poll: float
    away_grace: float
    providers: list[ProviderSpec]

    def has_brain(self) -> bool:
        return any(spec.api_key for spec in self.providers)


def load_settings() -> Settings:
    load_env()

    providers: list[ProviderSpec] = []

    # Groq dulu karena paling cepat untuk percakapan suara; Gemini/OpenRouter
    # jadi cadangan kalau Groq kena kuota.
    groq_key = _get("GROQ_API_KEY")
    if groq_key:
        providers.append(
            ProviderSpec(
                kind="openai",
                label="Groq (gratis)",
                api_key=groq_key,
                base_url=_get("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
                models=_split(_get("GROQ_MODELS")) or ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
            )
        )

    gemini_key = _get("GEMINI_API_KEY")
    gemini_models = _split(_get("GEMINI_MODELS")) or list(DEFAULT_GEMINI_MODELS)
    if gemini_key:
        providers.append(
            ProviderSpec(kind="gemini", label="Gemini (gratis)", api_key=gemini_key, models=gemini_models)
        )

    openrouter_key = _get("OPENROUTER_API_KEY")
    if openrouter_key:
        providers.append(
            ProviderSpec(
                kind="openai",
                label="OpenRouter (gratis)",
                api_key=openrouter_key,
                base_url=_get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                models=_split(_get("OPENROUTER_MODELS")) or ["openrouter/free"],
            )
        )

    if _get("OLLAMA_ENABLED").lower() in {"1", "true", "ya", "yes"}:
        providers.append(
            ProviderSpec(
                kind="openai",
                label="Ollama (lokal)",
                api_key=_get("OLLAMA_API_KEY", "ollama"),
                base_url=_get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"),
                models=_split(_get("OLLAMA_MODELS")) or ["gemma3:4b"],
            )
        )

    wake_word = _get("OSSO_WAKE_WORD", DEFAULT_WAKE_PHRASE)
    wake_engine = _wake_engine(wake_word, _get("OSSO_WAKE_ENGINE", "auto").lower())
    # openWakeWord memberi skor probabilitas, pencocokan frasa memberi rasio kemiripan,
    # Porcupine memakai angka ini sebagai sensitivitas (0,5 = seimbang).
    default_wake_threshold = {"openwakeword": 0.55, "porcupine": 0.5}.get(wake_engine, 0.80)

    db_path = Path(_get("OSSO_DB", str(ROOT / "data" / "osso.db")))
    if not db_path.is_absolute():
        db_path = ROOT / db_path

    return Settings(
        db_path=db_path,
        user_name=_get("OSSO_USER", "Bos"),
        temperature=_get_float("OSSO_TEMPERATURE", 0.75),
        max_tokens=_get_int("OSSO_MAX_TOKENS", 500),
        history_limit=_get_int("OSSO_HISTORY", 20),
        stt_model=_get("OSSO_STT_MODEL", "small"),
        stt_language=_get("OSSO_STT_LANGUAGE", "id"),
        listen_silence=_get_float("OSSO_LISTEN_SILENCE", 0.7),
        tts_enabled=_flag("OSSO_TTS", True),
        tts_voice=_get("OSSO_TTS_VOICE", "id-ID-ArdiNeural"),
        tts_rate=_get("OSSO_TTS_RATE", "+12%"),
        tts_volume=_get("OSSO_TTS_VOLUME", "+0%"),
        barge_in=_flag("OSSO_BARGEIN", True),
        barge_level=_get_float("OSSO_BARGEIN_LEVEL", 0.05),
        wake_enabled=_flag("OSSO_WAKE", True),
        wake_model=wake_word,
        wake_engine=wake_engine,
        wake_stt_model=_get("OSSO_WAKE_STT_MODEL", "small"),
        wake_threshold=_get_float("OSSO_WAKE_THRESHOLD", default_wake_threshold),
        picovoice_key=_get("OSSO_PICOVOICE_KEY"),
        home_macs=_split(_get("OSSO_HOME_MAC")),
        home_ips=_split(_get("OSSO_HOME_IP")),
        greet_enabled=_flag("OSSO_GREET", True),
        greet_debounce=_get_float("OSSO_GREET_DEBOUNCE", 7200),
        presence_poll=_get_float("OSSO_PRESENCE_POLL", 20),
        away_grace=_get_float("OSSO_AWAY_GRACE", 120),
        providers=providers,
    )
