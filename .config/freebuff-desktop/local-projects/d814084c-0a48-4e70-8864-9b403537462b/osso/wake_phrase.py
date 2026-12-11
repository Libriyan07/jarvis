"""Kata pemicu bebas ("Hey Osso") tanpa melatih model.

openWakeWord hanya menyediakan beberapa frasa bawaan. Untuk frasa pilihan
sendiri dipakai pendekatan lain:

1. Mikrofon dijaga gerbang energi. Selama ruangan hening, CPU hampir tidak
   terpakai karena tidak ada yang ditranskrip.
2. Begitu ada suara, potongan pendek (sampai beberapa detik) ditranskrip
   dengan faster-whisper model "tiny" yang sudah dipakai telinga Osso.
3. Hasil transkrip dicocokkan longgar dengan frasa target, jadi "Hey Osso",
   "Hei Osso", "hey oso" semuanya kena.

Konsekuensinya: ada tambahan sekitar 0,2-0,5 detik untuk transkripsi sebelum
Osso menyahut, dan lebih banyak salah-deteksi dibanding model khusus seperti
openWakeWord. Kalau ingin paling ringan, pakai OSSO_WAKE_WORD=hey_jarvis.
"""

from __future__ import annotations

import difflib
import re
import threading
import time

SAMPLE_RATE = 16000
BLOCK_SECONDS = 0.03
_BERSIH = re.compile(r"[^a-z0-9\s]")


def normalize(text: str) -> str:
    return " ".join(_BERSIH.sub(" ", text.lower()).split())


def prepare_audio(audio):
    """Naikkan volume rekaman pelan agar Whisper tidak salah dengar.

    Mikrofon di laptop ini sering merekam frasa pemicu dengan puncak hanya
    0,03-0,08. Whisper menafsirkannya sebagai kata lain. Penguatan dibatasi
    agar noise ruangan tidak ikut membesar tanpa batas.
    """
    import numpy as np

    peak = float(np.abs(audio).max()) if len(audio) else 0.0
    if peak <= 0.0:
        return audio
    gain = min(0.9 / peak, 40.0)
    return audio * gain


def prompt_for(phrase: str) -> str:
    """Petunjuk untuk Whisper agar nama pemicu ditulis konsisten."""
    return f"{phrase.title()}. Halo Bos."


# Whisper sering menulis bunyi yang sama dengan huruf berbeda ("Osol" untuk
# "Osso", "Hai" untuk "Hey"). Bentuk "kerangka" ini menyamakan ejaan yang
# mirip bunyi sebelum dibandingkan.
_FONETIK = str.maketrans({"z": "s", "v": "f", "q": "k", "x": "s", "y": "i"})


# Ejaan lain yang sering dihasilkan Whisper untuk frasa pemicu. Dibandingkan
# setelah dinormalisasi (huruf kecil, tanpa tanda baca), jadi "Hey, Osso!" dan
# "hei osso" sama-sama kena tanpa mengandalkan skor kemiripan.
_VARIANTS: dict[str, tuple[str, ...]] = {
    "hey osso": (
        "hey osso",
        "hei osso",
        "hai osso",
        "hay osso",
        "hey oso",
        "hei oso",
        "hai oso",
        "he osso",
        "hi osso",
        "ei osso",
        "heyo so",
        "hey o sso",
        "hey ossoo",
        "hey ossow",
        "hey asso",
        "hey also",
        "hei also",
        "hai also",
        "hey alsoo",
        "hey osoh",
        "hei osol",
        "hey osol",
        "hei osow",
        "hey so",
    ),
}


# Kata kunci boleh dikenali tanpa "hey", tapi hanya kalau bunyinya hampir
# sama persis. Tanpa batas ini kata lain ikut membangunkan Osso: "Oslo"
# mirip "osso" sebesar 0,857. Dengan batas 0,90, "Osso"/"Oso" tetap 1,0
# (kerangkanya sama-sama "oso") sedangkan "Oslo" ditolak.
KEYWORD_RATIO = 0.90

# Sapaan yang boleh mendahului kata kunci: "Halo Osso", "Bangun Osso".
_SAPAAN = (
    "halo",
    "hallo",
    "hai",
    "hey",
    "hei",
    "hi",
    "bangun",
    "pagi",
    "siang",
    "malam",
    "woi",
    "oi",
)


def skeleton(text: str) -> str:
    flat = normalize(text).replace(" ", "").translate(_FONETIK)
    ringkas = []
    for char in flat:
        if not ringkas or ringkas[-1] != char:
            ringkas.append(char)
    return "".join(ringkas)


def matches(transcript: str, phrase: str) -> float:
    """Skor 0..1: seberapa mirip transkrip dengan frasa pemicu."""
    target = normalize(phrase)
    words = normalize(transcript).split()
    if not target or not words:
        return 0.0
    joined = " ".join(words)
    if target in joined or joined == target:
        return 1.0
    # Ejaan yang sudah dikenal pasti cocok, tidak perlu dihitung lagi.
    # Awalan juga diterima: "Hey also, di mana?" tetap dihitung sebagai panggilan.
    for variant in _VARIANTS.get(target, ()):
        if joined == variant or joined.startswith(variant + " "):
            return 1.0

    parts = target.split()
    span = len(parts)
    best = 0.0
    # Bandingkan jendela kata sepanjang frasa ("hei osso" vs "hey osso").
    target_sk = skeleton(phrase)
    for start in range(max(1, len(words) - span + 1)):
        window = " ".join(words[start : start + span])
        best = max(best, difflib.SequenceMatcher(None, skeleton(window), target_sk).ratio())
    # Kata kunci ("osso") boleh muncul tanpa "hey", tapi hanya saat Osso
    # benar-benar dipanggil: di awal kalimat ("Osso, buka...") atau tepat
    # setelah sapaan ("Halo Osso"). Nama yang cuma disebut di tengah obrolan
    # ("...bereskan Osso") tidak membangunkan Osso.
    keyword_sk = skeleton(parts[-1])
    for index, word in enumerate(words):
        ratio = difflib.SequenceMatcher(None, skeleton(word), keyword_sk).ratio()
        if ratio < KEYWORD_RATIO:
            continue
        if index == 0 or (index > 0 and words[index - 1] in _SAPAAN):
            best = max(best, ratio)
    return round(best, 3)


class PhraseWake:
    """Dengarkan frasa pemicu bebas di latar belakang."""

    def __init__(
        self,
        phrase: str = "hey osso",
        model_size: str = "tiny",
        threshold: float = 0.80,
        cooldown: float = 2.0,
        language: str = "id",
        debug: bool = False,
    ) -> None:
        self.phrase = phrase
        self.model_size = model_size
        self.threshold = threshold
        self.cooldown = cooldown
        self.language = language
        self.debug = debug
        self.detected = threading.Event()
        self.last_score = 0.0
        self.last_text = ""
        self.error = ""
        self.fatal = ""
        self._stop_event = threading.Event()
        self._pause = threading.Event()
        self._paused = threading.Event()
        self._paused.set()
        self._thread: threading.Thread | None = None
        self._model = None
        self._np = None
        self._sd = None

    # ------------------------------------------------------------------ #
    # kontrol (sama dengan WakeListener supaya bisa ditukar)
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="osso-wake-phrase", daemon=True)
        self._thread.start()
        self._paused.wait(timeout=1.0)

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def pause(self) -> None:
        self._pause.set()
        self._paused.wait(timeout=5.0)

    def resume(self) -> None:
        self.detected.clear()
        self._pause.clear()

    def wait(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if self.detected.wait(0.1):
                return True
            if self.fatal:
                from .wake import WakeError

                raise WakeError(self.fatal)
            if deadline is not None and time.monotonic() >= deadline:
                return False

    # ------------------------------------------------------------------ #
    # internal
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        import numpy as np
        import sounddevice as sd

        from .stt import load_whisper_model

        self._np = np
        self._sd = sd
        self._model = load_whisper_model(self.model_size)

    def _transcribe(self, audio) -> str:
        segments, _info = self._model.transcribe(
            prepare_audio(audio),
            language=self.language,
            beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,
            initial_prompt=prompt_for(self.phrase),
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

    def _floor_level(self, mic, block: int) -> float:
        np = self._np
        levels = []
        for _ in range(int(0.4 / BLOCK_SECONDS)):
            data, _overflow = mic.read(block)
            audio = (data.astype("float32") / 32768.0).reshape(-1)
            levels.append(float(np.sqrt(np.mean(audio**2))))
        levels.sort()
        return levels[len(levels) // 2] if levels else 0.0

    def _capture(self, mic, block: int, floor: float):
        """Rekam jendela tetap 3 detik; None kalau hening.

        Jendela tetap lebih andal daripada gerbang energi untuk mic yang
        pelan: asalkan ada suara di 3 detik itu, Whisper akan mencoba
        menranskripnya.
        """
        np = self._np
        chunks = []
        for _ in range(int(3.0 / BLOCK_SECONDS)):
            if self._stop_event.is_set() or self._pause.is_set():
                return None
            data, _overflow = mic.read(block)
            audio = (data.astype("float32") / 32768.0).reshape(-1)
            chunks.append(audio)
        audio = np.concatenate(chunks)
        if float(np.abs(audio).max()) < 0.008:
            if self.debug:
                print("[wake] jendela 3s hening, diabaikan")
            return None
        if self.debug:
            print(f"[wake] merekam 3s (level max {float(np.abs(audio).max()):.4f})")
        return audio

    def _run(self) -> None:
        try:
            self._load()
        except Exception as exc:
            self.fatal = f"pendengar frasa gagal dimuat: {exc}"
            return

        print(
            f"[wake] siaga mendengar frasa \"{self.phrase}\" "
            f"(ambang {self.threshold:.2f})."
        )
        block = int(SAMPLE_RATE * BLOCK_SECONDS)

        while not self._stop_event.is_set():
            if self._pause.is_set():
                self._paused.set()
                time.sleep(0.05)
                continue
            self._paused.clear()
            try:
                with self._sd.InputStream(
                    samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=block
                ) as mic:
                    floor = self._floor_level(mic, block)
                    if self.debug:
                        print(
                            f"[wake] floor={floor:.4f} "
                            f"limit={max(0.004, floor * 2.0):.4f}"
                        )
                    while not self._stop_event.is_set() and not self._pause.is_set():
                        audio = self._capture(mic, block, floor)
                        if audio is None:
                            continue
                        text = self._transcribe(audio)
                        self.error = ""
                        if self.debug:
                            print(f"[wake] dengar: {text!r}")
                        if not text:
                            continue
                        score = matches(text, self.phrase)
                        self.last_text = text
                        self.last_score = score
                        if self.debug:
                            print(f"[wake] dengar: {text!r} skor {score:.2f}")
                        if score >= self.threshold:
                            self.detected.set()
                            break
            except Exception as exc:
                message = f"mikrofon pendengar frasa: {exc}"
                if message != self.error:
                    print(f"[wake] {message}; mencoba lagi.")
                self.error = message
                time.sleep(1.0)
            finally:
                self._paused.set()
            if not self._pause.is_set() and not self._stop_event.is_set():
                time.sleep(self.cooldown)
