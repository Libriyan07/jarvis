"""Telinga siaga: deteksi kata pemicu tanpa internet (openWakeWord).

Model openWakeWord berjalan di CPU dan hanya perlu diunduh sekali. Kata
pemicu bawaan: hey_jarvis, alexa, hey_mycroft, weather. "Hey Jarvis" dipakai
sebagai default karena paling dekat dengan "Hey Osso"; ganti dengan
OSSO_WAKE_WORD bila ingin kata lain. Model khusus "Hey Osso" bisa dilatih
terpisah lalu dipakai lewat OSSO_WAKE_WORD=/path/ke/model.onnx.

Mikrofon dipakai bergantian: pendengar siaga di-pause (stream ditutup) saat
Osso sedang bicara atau merekam perintah, lalu di-resume setelahnya.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from .config import ROOT

CHUNK = 1280  # 80 ms pada 16 kHz, ukuran frame yang dipakai openWakeWord
SAMPLE_RATE = 16000
# Mikrofon laptop Bos lemah: "Hey Osso" yang diucapkan pelan hanya sampai
# sekitar 0,004 level, dan model tidak menyala. Audio dikuatkan dulu.
WAKE_GAIN = 6.0


class WakeError(RuntimeError):
    pass


def check_wake_ready(engine: str = "openwakeword") -> str:
    """Kosong kalau siap, atau alasan kalau belum."""
    if engine == "phrase":
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return (
                "faster-whisper belum terpasang untuk pendengar frasa. "
                "Jalankan: pip install -r requirements-voice.txt"
            )
        try:
            import sounddevice  # noqa: F401
        except ImportError:
            return (
                "sounddevice belum terpasang. Jalankan: pip install -r requirements-voice.txt"
            )
        return ""

    if engine == "porcupine":
        try:
            import pvporcupine  # noqa: F401
        except ImportError:
            return "pvporcupine belum terpasang. Jalankan: pip install pvporcupine"
        try:
            import sounddevice  # noqa: F401
        except ImportError:
            return (
                "sounddevice belum terpasang. Jalankan: pip install -r requirements-voice.txt"
            )
        return ""

    try:
        import openwakeword  # noqa: F401
    except ImportError:
        return (
            "openwakeword belum terpasang. Jalankan: pip install -r requirements-voice.txt"
        )
    try:
        import onnxruntime  # noqa: F401
        import sounddevice  # noqa: F401
    except ImportError as exc:
        return f"paket wake word belum lengkap ({exc.name}). Jalankan ulang: pip install -r requirements-voice.txt"
    return ""


def build_wake_listener(settings):
    """Pilih mesin kata pemicu sesuai konfigurasi."""
    if settings.wake_engine == "phrase":
        from .wake_phrase import PhraseWake

        return PhraseWake(
            settings.wake_model, settings.wake_stt_model, settings.wake_threshold
        )
    if settings.wake_engine == "porcupine":
        return PorcupineWake(
            settings.wake_model, settings.picovoice_key, settings.wake_threshold
        )
    return WakeListener(settings.wake_model, settings.wake_threshold)


class WakeListener:
    """Dengarkan kata pemicu di latar belakang, set `detected` bila terdengar."""

    def __init__(
        self,
        model: str = "hey_jarvis",
        threshold: float = 0.55,
        cooldown: float = 2.0,
        debug: bool = False,
    ) -> None:
        self.model_name = model
        self.threshold = threshold
        self.cooldown = cooldown
        self.debug = debug
        self.detected = threading.Event()
        self.last_score = 0.0
        self.error = ""  # gangguan mikrofon yang biasanya sementara
        self.fatal = ""  # kegagalan model: tidak akan pulih sendiri
        self._stop_event = threading.Event()
        self._pause = threading.Event()
        self._paused = threading.Event()
        self._paused.set()
        self._thread: threading.Thread | None = None
        self._model = None
        self._sd = None
        self._np = None

    # ------------------------------------------------------------------ #
    # kontrol
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="osso-wake", daemon=True)
        self._thread.start()
        self._paused.wait(timeout=1.0)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def pause(self) -> None:
        """Tutup mikrofon siaga supaya bisa dipakai Osso. Tunggu sampai benar-benar tertutup."""
        self._pause.set()
        self._paused.wait(timeout=5.0)

    def resume(self) -> None:
        self.detected.clear()
        self._pause.clear()

    def wait(self, timeout: float | None = None) -> bool:
        """Tunggu kata pemicu. True kalau terdengar."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if self.detected.wait(0.1):
                return True
            if self.fatal:
                raise WakeError(self.fatal)
            if deadline is not None and time.monotonic() >= deadline:
                return False

    # ------------------------------------------------------------------ #
    # internal
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        import numpy as np
        import sounddevice as sd

        self._np = np
        self._sd = sd

        from openwakeword.model import Model

        names = [self.model_name]
        try:
            self._model = Model(wakeword_models=names, inference_framework="onnx")
            return
        except Exception:
            if self.model_name.lower().endswith((".onnx", ".tflite")):
                raise

        print(f"[wake] mengunduh model '{self.model_name}' (sekali saja)...")
        try:
            from openwakeword.utils import download_models

            download_models(model_names=names)
            self._model = Model(wakeword_models=names, inference_framework="onnx")
        except Exception as exc:
            raise WakeError(
                f"model wake word '{self.model_name}' tidak bisa disiapkan ({exc}). "
                "Butuh internet sekali saat pertama; cek koneksi lalu coba lagi."
            ) from exc

    def _run(self) -> None:
        try:
            self._load()
        except Exception as exc:
            self.fatal = str(exc)
            return
        np = self._np
        print(f"[wake] siaga mendengar '{self.model_name}' (ambang {self.threshold:.2f}).")

        while not self._stop_event.is_set():
            if self._pause.is_set():
                self._paused.set()
                time.sleep(0.05)
                continue
            self._paused.clear()
            try:
                with self._sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=CHUNK,
                ) as mic:
                    while not self._stop_event.is_set() and not self._pause.is_set():
                        block, _overflow = mic.read(CHUNK)
                        block = np.clip(
                            block.reshape(-1).astype(np.int32) * WAKE_GAIN,
                            -32768,
                            32767,
                        ).astype(np.int16)
                        scores = self._model.predict(block)
                        score = max(scores.values()) if scores else 0.0
                        self.last_score = float(score)
                        self.error = ""
                        if score >= self.threshold:
                            self.detected.set()
                            try:
                                self._model.reset()
                            except Exception:
                                pass
                            break
            except Exception as exc:  # perangkat bermasalah: jangan matikan daemon
                message = f"mikrofon wake word: {exc}"
                if message != self.error:
                    print(f"[wake] {message}; mencoba lagi.")
                self.error = message
                time.sleep(1.0)
            finally:
                self._paused.set()
            if not self._pause.is_set() and not self._stop_event.is_set():
                time.sleep(self.cooldown)


class PorcupineWake(WakeListener):
    """Kata pemicu dari berkas `.ppn` Picovoice Porcupine.

    Modelnya dibuat tanpa pelatihan: frasa diketik di console.picovoice.ai, jadi
    tidak perlu Colab, GPU, atau data latihan. Butuh AccessKey gratis (pemakaian
    pribadi) dan berkas `.ppn` untuk Windows.
    """

    def __init__(
        self,
        keyword_path: str,
        access_key: str,
        sensitivity: float = 0.5,
        cooldown: float = 2.0,
    ) -> None:
        super().__init__(model=keyword_path, threshold=sensitivity, cooldown=cooldown)
        self.access_key = access_key
        self._engine = None

    def stop(self) -> None:
        super().stop()
        if self._engine is not None:
            try:
                self._engine.delete()
            except Exception:
                pass
            self._engine = None

    def _load(self) -> None:
        import sounddevice as sd

        try:
            import pvporcupine
        except ImportError as exc:
            raise WakeError(
                "pvporcupine belum terpasang. Jalankan: pip install pvporcupine"
            ) from exc

        if not self.access_key:
            raise WakeError(
                "OSSO_PICOVOICE_KEY belum diisi. Ambil AccessKey gratis di "
                "console.picovoice.ai lalu isi di .env."
            )

        path = Path(self.model_name).expanduser()
        if not path.is_absolute():
            path = ROOT / path
        if not path.exists():
            raise WakeError(
                f"berkas kata pemicu tidak ditemukan: {path}. Unduh .ppn untuk "
                "Windows dari console.picovoice.ai."
            )

        try:
            self._engine = pvporcupine.create(
                access_key=self.access_key,
                keyword_paths=[str(path)],
                sensitivities=[self.threshold],
            )
        except Exception as exc:
            raise WakeError(
                f"Porcupine gagal menyala ({exc}). Periksa AccessKey dan berkas .ppn."
            ) from exc
        self._sd = sd

    def _run(self) -> None:
        try:
            self._load()
        except Exception as exc:
            self.fatal = str(exc)
            return
        print(
            f"[wake] siaga mendengar {Path(self.model_name).name} "
            f"(Porcupine, sensitivitas {self.threshold:.2f})."
        )

        frame = self._engine.frame_length
        rate = self._engine.sample_rate
        while not self._stop_event.is_set():
            if self._pause.is_set():
                self._paused.set()
                time.sleep(0.05)
                continue
            self._paused.clear()
            try:
                with self._sd.InputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="int16",
                    blocksize=frame,
                ) as mic:
                    while not self._stop_event.is_set() and not self._pause.is_set():
                        block, _overflow = mic.read(frame)
                        found = self._engine.process(block.reshape(-1))
                        self.error = ""
                        if found >= 0:
                            self.last_score = 1.0
                            self.detected.set()
                            break
                        self.last_score = 0.0
            except Exception as exc:  # perangkat bermasalah: jangan matikan daemon
                message = f"mikrofon wake word: {exc}"
                if message != self.error:
                    print(f"[wake] {message}; mencoba lagi.")
                self.error = message
                time.sleep(1.0)
            finally:
                self._paused.set()
            if not self._pause.is_set() and not self._stop_event.is_set():
                time.sleep(self.cooldown)
