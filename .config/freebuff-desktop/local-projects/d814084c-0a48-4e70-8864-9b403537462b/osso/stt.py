"""Telinga Osso: rekam dari mikrofon, transkrip lokal dengan faster-whisper.

Semua audio diproses di komputer ini; yang keluar hanya teksnya.
Import berat (faster_whisper, sounddevice) sengaja ditunda supaya Osso
tetap bisa jalan mode teks walau paket suara belum terpasang.
"""

from __future__ import annotations

import threading
import time

SAMPLE_RATE = 16000
BLOCK_SECONDS = 0.03
# Sebelum merekam, Osso membuang audio sampai mikrofon tenang: minimal 0,3
# detik tenang, paling lama 3 detik.
DRAIN_QUIET_SECONDS = 0.3
DRAIN_MAX_SECONDS = 3.0
# Di bawah level ini mikrofon dianggap tenang.
QUIET_LEVEL = 0.01
# Bunyi lebih pendek dari ini (gema, klik, batuk) bukan perintah.
MIN_SPEECH_SECONDS = 0.35
# Mikrofon laptop Bos lemah: suara bicara hanya sekitar 0,004. Semua audio
# dikalikan angka ini dulu supaya ucapan lolos ambang dan transkrip lebih jelas.
MIC_GAIN = 3.0

# Satu model Whisper dipakai bersama oleh telinga Osso dan pendengar kata
# pemicu, supaya memori tidak terpakai dua kali.
_MODELS: dict[tuple, object] = {}
_MODEL_LOCK = threading.Lock()


def load_whisper_model(model_size: str, device: str = "cpu", compute_type: str = "int8"):
    key = (model_size, device, compute_type)
    with _MODEL_LOCK:
        model = _MODELS.get(key)
        if model is None:
            from faster_whisper import WhisperModel

            print(f"[suara] memuat model STT '{model_size}' (sekali saja, mohon tunggu)...")
            model = WhisperModel(model_size, device=device, compute_type=compute_type)
            _MODELS[key] = model
        return model


class VoiceError(RuntimeError):
    pass


def check_voice_ready() -> str:
    """Kembalikan string kosong kalau siap, atau alasan kalau belum."""
    import sys

    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        hint = "pip install -r requirements-voice.txt"
        if sys.version_info >= (3, 14):
            hint = (
                "Python ini terlalu baru untuk onnxruntime (dipakai faster-whisper). "
                "Buat venv dengan Python 3.12/3.13: py -3.12 -m venv .venv"
            )
        return f"faster-whisper belum terpasang. {hint}"
    try:
        import sounddevice  # noqa: F401
    except ImportError:
        return (
            "sounddevice belum terpasang. Jalankan: "
            "pip install -r requirements-voice.txt"
        )
    return ""


class Ears:
    """Rekam sampai pengguna berhenti bicara, lalu transkrip ke teks."""

    def __init__(self, model_size: str = "small", language: str = "id") -> None:
        self.model_size = model_size
        self.language = language
        self._model = None
        self._np = None
        self._sd = None

    def _lazy_load(self):
        if self._model is not None:
            return
        try:
            import numpy as np
            import sounddevice as sd
            import faster_whisper  # noqa: F401
        except ImportError as exc:
            raise VoiceError(check_voice_ready() or f"paket suara hilang: {exc}") from exc

        self._np = np
        self._sd = sd
        self._model = load_whisper_model(self.model_size)
        print("[suara] siap. Silakan bicara.")

    def warm(self) -> None:
        """Muat model lebih awal supaya perintah pertama tidak terpotong."""
        try:
            self._lazy_load()
        except VoiceError:
            pass

    @staticmethod
    def _rms(data) -> float:
        return float(((data.astype("float32") ** 2).mean()) ** 0.5)

    def listen(self, max_seconds: float = 8.0, silence_seconds: float = 1.0) -> str:
        """Rekam sampai ada ucapan yang bisa ditranskrip, atau waktu habis.

        Potongan yang hanya berisi gema atau bunyi pendek diabaikan, lalu Osso
        tetap mendengarkan. Jadi satu gema tidak membuat Osso berhenti mendengar
        sebelum Bos sempat bicara.
        """
        self._lazy_load()
        deadline = time.monotonic() + max_seconds
        announce = True
        while True:
            sisa = deadline - time.monotonic()
            if sisa <= 0.2:
                print(f"[suara] tidak ada perintah dalam {max_seconds:.0f} detik.")
                return ""
            text = self._listen_once(sisa, silence_seconds, announce=announce)
            announce = False
            if text.strip():
                return text
            time.sleep(0.15)

    def _listen_once(
        self, max_seconds: float, silence_seconds: float, announce: bool = True
    ) -> str:
        self._lazy_load()
        np, sd = self._np, self._sd

        block = int(SAMPLE_RATE * BLOCK_SECONDS)
        silence_blocks_needed = int(silence_seconds / BLOCK_SECONDS)

        chunks: list = []
        silence_run = 0
        started = False
        speech_blocks = 0
        min_speech_blocks = max(int(MIN_SPEECH_SECONDS / BLOCK_SECONDS), 1)
        peak = 0.0
        max_blocks = int(max_seconds / BLOCK_SECONDS)

        # Satu aliran mikrofon untuk membuang sisa suara, mengukur latar, dan
        # merekam. Membuka-tutup aliran berkali-kali membuat Windows kadang
        # mengembalikan hening total, sehingga perintah Bos tidak terdengar.
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=block) as stream:
            # 1) Buang sisa kata pemicu dan gema "Ya, Bos?" sampai tenang.
            quiet_run = 0
            quiet_needed = max(int(DRAIN_QUIET_SECONDS / BLOCK_SECONDS), 1)
            for _ in range(max(int(DRAIN_MAX_SECONDS / BLOCK_SECONDS), 1)):
                data, _ = stream.read(block)
                data = np.clip(data * MIC_GAIN, -1.0, 1.0)
                if self._rms(data) < QUIET_LEVEL:
                    quiet_run += 1
                    if quiet_run >= quiet_needed:
                        break
                else:
                    quiet_run = 0

            # 2) Ukur latar sebentar, lalu tentukan ambang.
            ambience_blocks = max(int(0.4 / BLOCK_SECONDS), 1)
            ambience = 0.0
            for _ in range(ambience_blocks):
                data, _ = stream.read(block)
                data = np.clip(data * MIC_GAIN, -1.0, 1.0)
                ambience += self._rms(data)
            ambience /= ambience_blocks
            # Dibatasi 0,02: gema suara Osso tidak boleh menaikkan ambang
            # sampai ucapan Bos tidak terdengar. Batas bawah bisa diatur lewat
            # OSSO_MIN_THRESHOLD (default 0,003) agar suara Bos yang pelan tetap
            # terdeteksi.
            import os

            min_threshold = float(os.getenv("OSSO_MIN_THRESHOLD", "0.003"))
            threshold = min(0.02, max(min_threshold, ambience * 2.5))
            if announce:
                print(f"[suara] ambang dengar {threshold:.3f} (latar {ambience:.3f})")

            # 3) Rekam perintah.
            for _ in range(max_blocks):
                data, _ = stream.read(block)
                data = np.clip(data.astype("float32") * MIC_GAIN, -1.0, 1.0)
                level = float(np.sqrt(np.mean(data ** 2)))
                peak = max(peak, level)
                if level > threshold:
                    started = True
                    speech_blocks += 1
                    silence_run = 0
                    chunks.append(data.copy())
                    continue
                if started:
                    silence_run += 1
                    chunks.append(data.copy())
                    if silence_run >= silence_blocks_needed:
                        if speech_blocks < min_speech_blocks:
                            # Bunyi pendek seperti gema atau klik bukan perintah.
                            # Buang, lalu tetap mendengarkan sampai batas waktu.
                            started = False
                            speech_blocks = 0
                            silence_run = 0
                            chunks = []
                            peak = 0.0
                            continue
                        break

        if not started or not chunks:
            if announce:
                print(
                    f"[suara] belum ada suara di atas ambang {threshold:.3f} "
                    f"(puncak {peak:.3f})."
                )
            if peak <= 0.0:
                # Hening total bukan mungkin di ruangan nyata: aliran mati.
                print("[suara] mikrofon hening total; aliran dibuka ulang.")
            return ""

        return self.transcribe(np.concatenate(chunks).flatten())

    def transcribe(self, audio) -> str:
        """Transkrip audio numpy (mono, 16 kHz) jadi teks."""
        self._lazy_load()
        try:
            segments, _info = self._model.transcribe(
                audio,
                language=self.language,
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt=(
                    "Perintah asisten suara Bahasa Indonesia: Hey Osso, jam berapa "
                    "sekarang, buka YouTube, tutup, keluar."
                ),
                no_speech_threshold=0.6,
            )
            return " ".join(segment.text.strip() for segment in segments).strip()
        except Exception:
            # VAD butuh onnxruntime. Kalau tidak tersedia, transkrip tanpa VAD.
            segments, _info = self._model.transcribe(
                audio,
                language=self.language,
                beam_size=1,
                vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=(
                    "Perintah asisten suara Bahasa Indonesia: Hey Osso, jam berapa "
                    "sekarang, buka YouTube, tutup, keluar."
                ),
                no_speech_threshold=0.6,
            )
            return " ".join(segment.text.strip() for segment in segments).strip()
