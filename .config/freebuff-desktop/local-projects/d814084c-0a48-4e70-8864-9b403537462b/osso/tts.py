"""Mulut Osso: teks jadi suara lewat edge-tts, diputar per kalimat.

Cara kerjanya:

1. Jawaban dipecah jadi kalimat pendek.
2. Kalimat pertama disintesis, langsung diputar.
3. Sementara kalimat itu berbunyi, kalimat berikutnya disintesis di latar
   belakang. Jadi Osso mulai bersuara setelah kalimat pertama siap, bukan
   setelah seluruh jawaban selesai dibuat suaranya.

Saat Osso bicara, mikrofon tetap dipantau. Kalau Bos menyela, suara langsung
berhenti dan ucapan Bos itu ditranskrip lalu dipakai sebagai pesan berikutnya.

Suara dibuat edge-tts (Microsoft Edge) sehingga butuh internet, tetapi gratis
dan tanpa API key. Teks yang dikirim hanya teks jawaban Osso.
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import io
import queue
import re
import threading
import time

SAMPLE_RATE = 24000  # edge-tts mengirim audio 24 kHz mono
MIC_RATE = 16000  # laju rekam untuk mendengar selaan
BLOCK_SECONDS = 0.03

# Kalimat baru dimulai setelah tanda baca diikuti huruf besar, supaya angka
# seperti "9.30" atau "3.5" tidak ikut terpotong.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+(?=[A-Z\"“'(\[]|$)|[\r\n]+")
_MARKDOWN = re.compile(r"[*_`#>]+")
# Daftar berbutir dan penomoran dibaca sebagai "minus" / "satu titik" oleh
# edge-tts, jadi penandanya dibuang sebelum kalimat diucapkan.
_BULLET = re.compile(r"^\s*(?:[-*•·–—]|\d+[.)])\s+", re.M)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_FENCE = re.compile(r"```.*?```", re.S)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\uFE0F]")
_SIMBOL = str.maketrans({"&": " dan ", "%": " persen ", "±": " kurang lebih ", "×": " kali "})

# Jeda antar potongan yang disengaja: cukup untuk tarikan napas, bukan ~1 detik
# hening yang dulu tertinggal di ujung setiap berkas edge-tts.
CHUNK_GAP = 0.06

# edge-tts memberi jeda ~0,9 detik setelah titik tetapi hanya ~0,35 detik setelah
# koma. Di dalam satu potongan (yang sudah berupa kalimat utuh), titik di tengah
# dilunakkan jadi koma agar Osso tidak terdengar berhenti lama di tiap kalimat.
# Tanda tanya dan seru dibiarkan karena membawa intonasi.
_INNER_STOP = re.compile(r"(?<=[a-z0-9])\.\s+(?=[A-ZÀ-Þ])")


def clean_for_speech(text: str) -> str:
    """Bersihkan teks markdown/simbol supaya tidak ada yang terucap aneh."""
    clean = _FENCE.sub(" ", text)
    clean = _LINK.sub(r"\1", clean)
    clean = _URL.sub(" ", clean)
    clean = _BULLET.sub("", clean)
    clean = _MARKDOWN.sub("", clean)
    clean = _EMOJI.sub("", clean)
    clean = clean.translate(_SIMBOL)
    clean = clean.replace("…", ".").replace("—", ", ").replace("–", ", ")
    clean = re.sub(r"([,.;:!?])\1+", r"\1", clean)
    clean = re.sub(r"\s+([,.;:!?])", r"\1", clean)
    clean = re.sub(r"[ \t]+", " ", clean)
    clean = re.sub(r"\n{2,}", "\n", clean)
    return clean.strip()


class TtsError(RuntimeError):
    pass


def check_tts_ready() -> str:
    """Kosong kalau siap bersuara, atau alasan kalau belum."""
    import sys

    try:
        import edge_tts  # noqa: F401
    except ImportError:
        hint = "pip install -r requirements-voice.txt"
        if sys.version_info >= (3, 14):
            hint = (
                "Python ini terlalu baru untuk paket suara. Buat venv dengan "
                "Python 3.12/3.13: py -3.12 -m venv .venv"
            )
        return f"edge-tts belum terpasang. {hint}"
    try:
        import av  # noqa: F401
    except ImportError:
        return (
            "PyAV (av) belum terpasang; dipakai membuka audio dari edge-tts. "
            "Jalankan: pip install -r requirements-voice.txt"
        )
    try:
        import sounddevice  # noqa: F401
    except ImportError:
        return "sounddevice belum terpasang. Jalankan: pip install -r requirements-voice.txt"
    return ""


def split_sentences(text: str, max_chars: int = 240, first_chars: int = 90) -> list[str]:
    """Pecah jawaban jadi potongan yang enak diucapkan satu per satu.

    Kalimat pendek digabung dulu (sampai `max_chars`) supaya intonasinya
    menyambung dan tidak ada jeda buatan di tiap titik. Potongan pertama
    sengaja pendek agar Osso cepat mulai bersuara.
    """
    clean = clean_for_speech(text)
    if not clean:
        return []
    pieces = [piece.strip() for piece in _SENTENCE_END.split(clean) if piece and piece.strip()]

    chunks: list[str] = []
    buffer = ""
    limit = first_chars
    for piece in pieces:
        candidate = f"{buffer} {piece}".strip() if buffer else piece
        if buffer and len(candidate) > limit:
            chunks.append(buffer)
            buffer = piece
            limit = max_chars
        else:
            buffer = candidate
    if buffer:
        chunks.append(buffer)

    result: list[str] = []
    for chunk in chunks:
        while len(chunk) > max_chars:
            cut = chunk.rfind(", ", 0, max_chars)
            if cut < 60:
                cut = chunk.rfind(" ", 0, max_chars)
            if cut < 60:
                cut = max_chars
            result.append(chunk[:cut].strip())
            chunk = chunk[cut:].strip(" ,")
        if chunk:
            result.append(_INNER_STOP.sub(", ", chunk))
    return result


def trim_silence(pcm, keep: float = 0.03):
    """Potong hening di awal/akhir berkas edge-tts.

    Setiap kalimat dari edge-tts membawa ~0,2 detik hening di depan dan ~0,8
    detik di belakang. Kalau dibiarkan, tiga kalimat berarti hampir 3 detik
    jeda mati — itulah yang membuat Osso terdengar melamun di tanda baca.
    """
    import numpy as np

    block = int(SAMPLE_RATE * 0.03)
    count = len(pcm) // block
    if count < 4:
        return pcm
    levels = np.array(
        [float(np.sqrt(np.mean(pcm[i * block : (i + 1) * block] ** 2))) for i in range(count)]
    )
    gate = max(0.004, float(np.percentile(levels, 20)) * 2.0)
    loud = np.where(levels > gate)[0]
    if len(loud) == 0:
        return pcm
    margin = int(keep / 0.03)
    start = max(0, (int(loud[0]) - margin) * block)
    end = min(len(pcm), (int(loud[-1]) + 1 + margin) * block)
    return pcm[start:end]


def decode_mp3(data: bytes):
    """MP3 dari edge-tts -> array float32 mono 24 kHz."""
    import av
    import numpy as np

    frames: list = []
    with av.open(io.BytesIO(data), format="mp3") as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for piece in resampler.resample(frame):
                frames.append(piece.to_ndarray().reshape(-1))
        for piece in resampler.resample(None):
            frames.append(piece.to_ndarray().reshape(-1))
    if not frames:
        raise TtsError("audio dari edge-tts kosong")
    return np.concatenate(frames).astype("float32")


class Speaker:
    """Suara Osso: streaming per kalimat, bisa dihentikan saat disela."""

    def __init__(
        self,
        voice: str = "id-ID-ArdiNeural",
        rate: str = "+12%",
        volume: str = "+0%",
        barge_in: bool = True,
        barge_level: float = 0.05,
        ears=None,
        cache_dir=None,
    ) -> None:
        self.voice = voice
        self.rate = rate
        self.volume = volume
        self.barge_in = barge_in
        self.barge_level = barge_level
        # Dipakai hanya untuk mengetik ulang ucapan yang menyela Osso.
        self.ears = ears
        # Kalimat yang pernah diucapkan disimpan, jadi sapaan berulang tidak
        # perlu menunggu edge-tts lagi.
        self.cache_dir = cache_dir
        self.last_error = ""
        self._np = None
        self._sd = None

    # ------------------------------------------------------------------ #
    # publik
    # ------------------------------------------------------------------ #
    @classmethod
    def from_settings(cls, settings) -> "Speaker":
        return cls(
            voice=settings.tts_voice,
            rate=settings.tts_rate,
            volume=settings.tts_volume,
            barge_in=settings.barge_in,
            barge_level=settings.barge_level,
            cache_dir=settings.db_path.parent / "tts-cache",
        )

    def warm(self, text: str) -> None:
        """Siapkan audio di cache tanpa memutar (untuk ucapan singkat berulang)."""
        for sentence in split_sentences(text):
            if self._read_cache(sentence):
                continue
            loop = asyncio.new_event_loop()
            try:
                raw = loop.run_until_complete(self._fetch(sentence))
            except Exception:
                return
            finally:
                loop.close()
            self._write_cache(sentence, raw)

    def say(self, text: str, interruptible: bool = True) -> str | None:
        """Ucapkan `text`.

        Kembalian:
          None -> selesai bicara tanpa disela
          ""   -> disela, tapi tidak ada kata yang jelas tertangkap
          str  -> disela, dan ini ucapan Bos yang menyela
        """
        sentences = split_sentences(text)
        if not sentences:
            return None

        self._load()
        self.last_error = ""
        stop = threading.Event()
        audio_queue: queue.Queue = queue.Queue()
        synth_done = threading.Event()
        playback_done = threading.Event()
        played = {"blocks": 0}

        threading.Thread(
            target=self._synth_worker,
            args=(sentences, audio_queue, stop, synth_done),
            daemon=True,
        ).start()
        threading.Thread(
            target=self._play_worker,
            args=(audio_queue, stop, synth_done, playback_done, played),
            daemon=True,
        ).start()

        interrupted: str | None = None
        if interruptible and self.barge_in and self.ears is not None:
            interrupted = self._watch_mic(stop, playback_done)
        else:
            playback_done.wait()
        stop.set()
        playback_done.wait(timeout=5.0)

        if self.last_error and played["blocks"] == 0:
            raise TtsError(self.last_error)
        return interrupted

    # ------------------------------------------------------------------ #
    # internal
    # ------------------------------------------------------------------ #
    def _load(self) -> None:
        if self._sd is not None:
            return
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError as exc:
            raise TtsError(check_tts_ready() or f"paket suara hilang: {exc}") from exc
        self._np = np
        self._sd = sd

    async def _fetch(self, text: str) -> bytes:
        import asyncio
        import edge_tts

        # Layanan edge-tts kadang menutup koneksi sebelum mengirim audio
        # (pembatasan laju atau gangguan sementara). Coba lagi beberapa kali
        # dengan jeda yang bertambah, supaya Osso tidak diam saat jawab.
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                communicate = edge_tts.Communicate(
                    text, self.voice, rate=self.rate, volume=self.volume
                )
                buffer = bytearray()
                async for chunk in communicate.stream():
                    if chunk.get("type") == "audio" and chunk.get("data"):
                        buffer.extend(chunk["data"])
                if not buffer:
                    raise TtsError("edge-tts tidak mengirim audio (cek koneksi internet)")
                return bytes(buffer)
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(1.0 * (attempt + 1))
        raise TtsError(str(last_exc))

    def _synth_worker(self, sentences, out_queue, stop, synth_done) -> None:
        loop = asyncio.new_event_loop()
        try:
            for sentence in sentences:
                if stop.is_set():
                    break
                try:
                    raw = self._read_cache(sentence)
                    if raw is None:
                        raw = loop.run_until_complete(self._fetch(sentence))
                        self._write_cache(sentence, raw)
                    pcm = trim_silence(decode_mp3(raw))
                    gap = self._np.zeros(int(SAMPLE_RATE * CHUNK_GAP), dtype="float32")
                    pcm = self._np.concatenate([pcm, gap])
                except Exception as exc:  # jaringan, edge-tts, atau av
                    self.last_error = f"{exc.__class__.__name__}: {exc}"
                    continue
                if stop.is_set():
                    break
                out_queue.put(pcm)
        finally:
            loop.close()
            synth_done.set()
            out_queue.put(None)

    def _cache_path(self, text: str):
        if self.cache_dir is None:
            return None
        key = f"{self.voice}|{self.rate}|{self.volume}|{text}"
        return self.cache_dir / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".mp3")

    def _read_cache(self, text: str) -> bytes | None:
        path = self._cache_path(text)
        if path is None or not path.exists():
            return None
        try:
            return path.read_bytes() or None
        except OSError:
            return None

    def _write_cache(self, text: str, data: bytes) -> None:
        path = self._cache_path(text)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError:
            pass

    def _play_worker(self, audio_queue, stop, synth_done, done, played) -> None:
        np, sd = self._np, self._sd
        block = int(SAMPLE_RATE * BLOCK_SECONDS)
        try:
            with sd.OutputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=block
            ) as out:
                while not stop.is_set():
                    try:
                        pcm = audio_queue.get(timeout=0.05)
                    except queue.Empty:
                        if synth_done.is_set():
                            break
                        continue
                    if pcm is None:
                        break
                    for start in range(0, len(pcm), block):
                        if stop.is_set():
                            break
                        out.write(pcm[start : start + block])
                        played["blocks"] += 1
        except Exception as exc:
            self.last_error = f"{exc.__class__.__name__}: {exc}"
        finally:
            done.set()

    def _watch_mic(self, stop, playback_done) -> str | None:
        """Dengar selaan sambil Osso bicara. Kembalikan transkrip selaan."""
        np, sd = self._np, self._sd
        block = int(MIC_RATE * BLOCK_SECONDS)
        preroll: collections.deque = collections.deque(maxlen=25)  # ~0,75 detik
        levels: collections.deque = collections.deque(maxlen=40)  # ~1,2 detik
        need_run = max(1, int(0.40 / BLOCK_SECONDS))
        warmup = 1.0  # abaikan awal playback: suara Osso sendiri sedang naik
        speech_run = 0
        started = time.monotonic()

        def capture(mic) -> str:
            chunks = list(preroll)
            silence_run = 0
            voiced = 0
            need_silence = int(1.0 / BLOCK_SECONDS)
            for _ in range(int(12 / BLOCK_SECONDS)):
                data, _overflow = mic.read(block)
                data = data.astype("float32").reshape(-1)
                chunks.append(data)
                level = float(np.sqrt(np.mean(data**2)))
                if level > self.barge_level:
                    voiced += 1
                    silence_run = 0
                else:
                    silence_run += 1
                    if silence_run >= need_silence:
                        break
            if voiced * BLOCK_SECONDS < 0.25:
                return ""
            return self.ears.transcribe(np.concatenate(chunks))

        try:
            with sd.InputStream(
                samplerate=MIC_RATE, channels=1, dtype="float32", blocksize=block
            ) as mic:
                while not playback_done.is_set() and not stop.is_set():
                    data, _overflow = mic.read(block)
                    data = data.astype("float32").reshape(-1)
                    preroll.append(data)
                    level = float(np.sqrt(np.mean(data**2)))

                    if time.monotonic() - started < warmup:
                        levels.append(level)
                        continue

                    baseline = sorted(levels)[len(levels) // 2] if levels else self.barge_level
                    levels.append(level)
                    limit = max(self.barge_level, baseline * 3.0)
                    if level > limit:
                        speech_run += 1
                        if speech_run >= need_run:
                            stop.set()
                            return capture(mic)
                    else:
                        speech_run = 0
        except Exception as exc:
            # Mikrofon tidak bisa dibuka: biarkan Osso menyelesaikan kalimatnya.
            self.last_error = self.last_error or f"mikrofon selaan: {exc}"
            playback_done.wait(timeout=180)
        return None
