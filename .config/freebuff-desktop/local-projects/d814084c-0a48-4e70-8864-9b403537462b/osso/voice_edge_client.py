"""Edge voice client Laptop HYPE: Mic -> Hey Osso -> voice-lock -> STT -> Mini PC.

Jalankan: python -m osso.voice_edge_client [--dry-run] [--once]
Tanpa --once: mode siaga berkelanjutan (dengar -> jawab TTS -> dengar lagi).
Hanya mengirim teks terverifikasi; tidak membuka port inbound.
"""

from __future__ import annotations

import argparse
import json
import os
import atexit
import ctypes
import re
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import sounddevice as sd

try:
    from .config import ROOT, load_env
except Exception:
    from osso.config import ROOT, load_env

load_env()

try:
    from .tts_speaker import speak as tts_speak, speak_blocking as tts_speak_blocking
except Exception:
    try:
        from osso.tts_speaker import speak as tts_speak, speak_blocking as tts_speak_blocking
    except Exception:
        def tts_speak(_text):
            pass

        def tts_speak_blocking(_text):
            pass

SAMPLE_RATE = 16000
CHUNK = 1280
LOCK_FILE = ROOT / "logs" / "voice_edge.pid"
WAKE_MODEL = ROOT / "training" / "hey_osso.onnx"
VOICEPRINT = ROOT / "osso" / "models" / "ebo_voiceprint.npy"
EMBED_MODEL = ROOT / "osso" / "models" / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
MINI_PC_IP = os.getenv("MINI_PC_TAILSCALE_IP", "100.108.104.80")
INGEST_URL = f"http://{MINI_PC_IP}:8787/ingest"
VOICE_LOCK_THRESHOLD = float(os.getenv("OSSO_VOICE_LOCK_THRESHOLD", "0.25"))
WAKE_THRESHOLD = float(os.getenv("OSSO_WAKE_THRESHOLD", "0.35"))
MIC_GAIN = 3.0
# Jeda setelah chime wake-word: beri waktu Ebo mulai bicara.
SETTLE_TIMEOUT = 3.0
# Batas maksimum satu perintah.
MAX_CMD_SECONDS = 8.0
# Level RMS untuk awal bicara dan untuk hening.
SPEECH_LEVEL = 0.015
SILENCE_LEVEL = 0.01
# Polling balasan: Mini PC butuh ~2-3 detik untuk AI.
POLL_TOTAL = 45.0
POLL_REQUEST_TIMEOUT = 8.0
POLL_INTERVAL = 0.3
NO_REPLY_TEXT = "Maaf Ebo, balasan dari server belum siap. Coba lagi sebentar."
# Hening setelah bicara sebelum perintah dianggap selesai.
END_SILENCE = 0.75
# Perintah lokal untuk berhenti mendengarkan.
STOP_PHRASES = ("istirahat dulu", "matikan pendengaran")
STOP_REPLY = "Siap Ebo, saya istirahat dulu."

# Prompt STT. Jangan memuat frasa perintah berhenti: Whisper bisa
# memantulkannya ke transkrip dan Osso lalu keluar sendiri.
STT_PROMPT = (
    "Perintah suara untuk Osso: cek status CCTV, status kamera, "
    "laporan hari ini, cuaca, mode lokal."
)
STT_PROMPT_WORDS = frozenset(re.findall(r"[a-z]+", STT_PROMPT.lower()))


def _pid_alive(pid: int) -> bool:
    """True jika PID masih hidup (Windows)."""
    if pid <= 0:
        return False
    try:
        PROCESS_QUERY_INFORMATION = 0x0400
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _release_lock() -> None:
    try:
        if LOCK_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            LOCK_FILE.unlink()
    except (OSError, ValueError):
        pass


def _acquire_lock() -> bool:
    """Cegah dua proses voice_edge_client berjalan bersamaan."""
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = int(LOCK_FILE.read_text(encoding="utf-8").strip())
        if existing != os.getpid() and _pid_alive(existing):
            print(f"[edge] sudah berjalan (PID {existing}). Proses ganda dibatalkan.")
            return False
    except (OSError, ValueError):
        pass
    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    atexit.register(_release_lock)
    return True


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    na = np.linalg.norm(a)
    nb = np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _trim_silence(audio: np.ndarray) -> np.ndarray:
    if audio.size == 0:
        return audio
    peak = float(np.max(np.abs(audio)))
    thr = max(0.005, 0.05 * peak)
    mask = np.abs(audio) > thr
    if not mask.any():
        return audio
    idx = np.where(mask)[0]
    start = max(0, idx[0] - int(0.1 * SAMPLE_RATE))
    end = min(len(audio), idx[-1] + 1 + int(0.1 * SAMPLE_RATE))
    trimmed = audio[start:end]
    if trimmed.size < int(0.3 * SAMPLE_RATE):
        return audio
    return trimmed


def _embed(extractor, audio: np.ndarray) -> np.ndarray:
    audio = _trim_silence(audio)
    stream = extractor.create_stream()
    stream.accept_waveform(SAMPLE_RATE, audio.astype(np.float32).tolist())
    stream.input_finished()
    vec = np.array(extractor.compute(stream), dtype=np.float32)
    n = np.linalg.norm(vec)
    if n > 0:
        vec = vec / n
    return vec


def _looks_latin(text: str) -> bool:
    """Tolak hasil deteksi bahasa yang meleset (misal aksara Hindi)."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return False
    non_ascii = [ch for ch in letters if ord(ch) > 127]
    return len(non_ascii) <= max(1, len(letters) // 10)


def _is_prompt_leak(text: str) -> bool:
    """True bila transkrip panjang tapi isinya hampir semua kata prompt STT."""
    words = re.findall(r"[a-z]+", text.lower())
    if len(words) < 7:
        return False
    hit = sum(1 for w in words if w in STT_PROMPT_WORDS)
    return hit / len(words) >= 0.6


def _is_stop_command(text: str) -> bool:
    """Perintah berhenti harus kalimat pendek, bukan potongan kalimat panjang."""
    words = re.findall(r"[a-z]+", text.lower())
    if not words or len(words) > 6:
        return False
    joined = " ".join(words)
    return any(phrase in joined for phrase in STOP_PHRASES)


def _transcribe(model, audio: np.ndarray) -> str:
    """Transkripsi: deteksi bahasa otomatis, lalu paksa Indonesia bila aneh."""
    def _run(vad: bool, lang: str | None, use_prompt: bool) -> str:
        segments, _ = model.transcribe(
            audio,
            language=lang,
            beam_size=1,
            vad_filter=vad,
            condition_on_previous_text=False,
            initial_prompt=STT_PROMPT if use_prompt else None,
        )
        return " ".join(s.text.strip() for s in segments).strip()

    # Coba deteksi otomatis dulu (Ebo campur Indonesia-Inggris),
    # lalu paksa Bahasa Indonesia kalau hasilnya bukan huruf Latin.
    # Tanpa prompt dipakai sebagai cadangan bila prompt terpantul.
    attempts = (
        (True, None, True),
        (False, None, True),
        (True, None, False),
        (False, None, False),
        (True, "id", False),
        (False, "id", False),
    )
    for vad, lang, use_prompt in attempts:
        try:
            text = _run(vad, lang, use_prompt)
        except Exception as exc:
            print(f"[stt] error (vad={vad}, lang={lang}): {exc}")
            continue
        if text and _is_prompt_leak(text):
            print(f"[stt] pantulan prompt, diulang tanpa prompt: {text[:50]}")
            continue
        if text and _looks_latin(text):
            return text
        if text:
            print(f"[stt] hasil meleset, diulang: {text[:50]}")
    return ""


def _chime(freq: float, dur: float, count: int = 1) -> None:
    """Non-blocking tone generator using numpy + sounddevice."""
    try:
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        wave = 0.3 * np.sin(2 * np.pi * freq * t)
        # fade to avoid clicks
        fade = int(0.01 * SAMPLE_RATE)
        if fade > 0 and wave.size > 2 * fade:
            wave[:fade] *= np.linspace(0, 1, fade)
            wave[-fade:] *= np.linspace(1, 0, fade)
        sd.play(wave.astype(np.float32), SAMPLE_RATE, blocking=False)
        if count > 1:
            # schedule second tone shortly after
            def _second():
                time.sleep(dur + 0.05)
                t2 = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
                w2 = 0.3 * np.sin(2 * np.pi * (freq * 1.25) * t2)
                if fade > 0 and w2.size > 2 * fade:
                    w2[:fade] *= np.linspace(0, 1, fade)
                    w2[-fade:] *= np.linspace(1, 0, fade)
                sd.play(w2.astype(np.float32), SAMPLE_RATE, blocking=False)

            threading.Thread(target=_second, daemon=True).start()
    except Exception:
        pass


def _pause_mic(mic) -> None:
    """Hentikan input mic selama TTS berbicara (cegah self-trigger)."""
    try:
        mic.stop()
    except Exception:
        pass


def _resume_mic(mic, seconds: float = 0.6) -> None:
    """Nyalakan mic lagi lalu buang sisa audio (gema speaker)."""
    try:
        mic.start()
    except Exception:
        pass
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if hasattr(mic, "read_available") and mic.read_available > 0:
                mic.read(mic.read_available)
            else:
                time.sleep(0.02)
        except Exception:
            break


def _post_text(text: str, score: float, dry_run: bool) -> tuple[bool, str]:
    payload = {
        "event": "voice_command",
        "source": "laptop-hype-edge",
        "user": "Ebo",
        "text": text,
        "voice_lock": {"profile": "ebo", "score": round(score, 3)},
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    if dry_run:
        print(f"[dry-run] payload: {json.dumps(payload, ensure_ascii=False)}")
        return True, ""
    token = os.getenv("CORTEX_INGEST_TOKEN", "")
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        INGEST_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "X-Ingest-Token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read().decode('utf-8', errors='replace')
            print(f"[ingest] {resp.status} {body}")
            event_id = ""
            try:
                data = json.loads(body)
                event_id = data.get("event_id", "")
            except json.JSONDecodeError:
                pass
            return resp.status == 200, event_id
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"[ingest] HTTP {exc.code} dari {INGEST_URL}: {detail}")
        return False, ""
    except urllib.error.URLError as exc:
        print(f"[ingest] koneksi ke {INGEST_URL} gagal: {exc.reason}")
        return False, ""
    except Exception as exc:
        print(f"[ingest] gagal: {exc}")
        return False, ""


def _poll_voice_reply(event_id: str) -> str:
    """Poll GET /voice_reply sampai siap, atau berhenti setelah POLL_TOTAL detik."""
    token = os.getenv("CORTEX_INGEST_TOKEN", "")
    url = f"http://{MINI_PC_IP}:8787/voice_reply?event_id={event_id}"
    start = time.time()
    deadline = start + POLL_TOTAL
    next_report = 5.0
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, headers={"X-Ingest-Token": token}, method="GET")
            with urllib.request.urlopen(req, timeout=POLL_REQUEST_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("ready") and data.get("reply"):
                print(
                    f"[voice_reply] siap setelah {time.time() - start:.1f} detik "
                    f"(route {data.get('ai_route', '?')})"
                )
                return str(data.get("reply"))
        except urllib.error.HTTPError as exc:
            print(f"[voice_reply] HTTP {exc.code} untuk event {event_id}")
            return ""
        except Exception as exc:
            print(f"[voice_reply] belum siap: {exc}")
        waited = time.time() - start
        if waited >= next_report:
            print(f"[voice_reply] masih menunggu balasan ({waited:.0f} detik)...")
            next_report += 5.0
        time.sleep(POLL_INTERVAL)
    print(f"[voice_reply] timeout {POLL_TOTAL:.0f} detik tanpa balasan untuk event {event_id}")
    return ""


def _run_loop(args, wake, extractor, profile, stt) -> None:
    print("[edge] siaga. Ucapkan 'Hey Osso'.")
    audio_chunks: list[np.ndarray] = []
    recorded = False
    heard = False
    silence_run = 0
    voiced = 0
    chunk_seconds = CHUNK / SAMPLE_RATE
    silence_needed = int(END_SILENCE / chunk_seconds)
    settle_chunks = int(SETTLE_TIMEOUT / chunk_seconds)
    max_chunks_total = int(MAX_CMD_SECONDS / chunk_seconds)
    # Suara harus cukup panjang sebelum hening boleh mengakhiri rekaman.
    min_voiced = int(0.8 / chunk_seconds)
    # Windows/WASAPI kadang berhenti mengirim audio (semua sampel nol).
    # Bila terjadi 5 detik, aliran mic dimulai ulang.
    stall_limit = max(int(5.0 / chunk_seconds), 1)
    zero_run = 0

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK) as mic:
        while True:
            block, _ = mic.read(CHUNK)
            if int(np.max(np.abs(block))) == 0:
                zero_run += 1
            else:
                zero_run = 0
            if zero_run >= stall_limit:
                print("[edge] mikrofon hening total, mulai ulang aliran mic...")
                zero_run = 0
                recorded = False
                audio_chunks = []
                wake.reset()
                _pause_mic(mic)
                time.sleep(0.3)
                _resume_mic(mic, 0.3)
                continue
            block = block.reshape(-1).astype(np.int32)
            gained = np.clip(block * 6, -32768, 32767).astype(np.int16)
            raw = block.astype(np.float32) / 32768.0

            if not recorded:
                scores = wake.predict(gained)
                score = max(scores.values()) if scores else 0.0
                if score >= WAKE_THRESHOLD:
                    print(f"[wake] terdeteksi (skor {score:.2f})")
                    _chime(880, 0.12)
                    wake.reset()
                    recorded = True
                    heard = False
                    voiced = 0
                    audio_chunks = []
                    silence_run = 0
                continue

            # recording command: tunggu bicara mulai, lalu rekam sampai hening
            audio_chunks.append(raw.copy())
            level = float(np.sqrt(np.mean(raw ** 2)))

            if not heard:
                if level >= SPEECH_LEVEL:
                    heard = True
                    silence_run = 0
                    print("[edge] perintah mulai terekam...")
                elif len(audio_chunks) >= settle_chunks:
                    recorded = False
                    print(f"[edge] tidak ada perintah dalam {SETTLE_TIMEOUT:.0f} detik, kembali siaga.")
                    _chime(300, 0.2)
                    if args.once:
                        return
                continue

            if level < SILENCE_LEVEL:
                silence_run += 1
            else:
                silence_run = 0
                voiced += 1
            end_by_silence = silence_run >= silence_needed and voiced >= min_voiced
            if not (end_by_silence or len(audio_chunks) >= max_chunks_total):
                continue

            recorded = False
            audio = _trim_silence(np.concatenate(audio_chunks).astype(np.float32))
            print(f"[edge] audio perintah {audio.size / SAMPLE_RATE:.1f} detik")
            if audio.size < int(0.8 * SAMPLE_RATE):
                print("[edge] audio terlalu pendek, diabaikan.")
                _chime(300, 0.2)
                if args.once:
                    return
                continue

            # voice lock (embedding pada audio yang sudah dipangkas heningnya)
            vec = _embed(extractor, audio)
            v_score = _cosine(vec, profile)
            print(f"[voice-lock] skor {v_score:.3f}")
            if v_score < VOICE_LOCK_THRESHOLD:
                print("[voice-lock] suara tidak cocok, diabaikan.")
                _chime(300, 0.2)
                if args.once:
                    return
                continue

            # STT
            text = _transcribe(stt, audio)
            if not text:
                print("[stt] tidak ada teks.")
                _chime(300, 0.2)
                if args.once:
                    return
                continue
            print(f"[stt] {text}")

            # Perintah lokal: istirahat/berhenti mendengarkan.
            if _is_stop_command(text):
                print("[edge] perintah berhenti diterima.")
                _pause_mic(mic)
                try:
                    tts_speak_blocking(STOP_REPLY)
                finally:
                    _chime(880, 0.12, count=2)
                print("[edge] keluar dengan bersih (exit 0).")
                raise SystemExit(0)

            ok, event_id = _post_text(text, v_score, args.dry_run)
            if not ok:
                _chime(300, 0.2)
                if args.once:
                    return
                continue

            _chime(880, 0.12, count=2)
            if not args.dry_run and event_id:
                print(f"[voice_reply] menunggu balasan untuk event {event_id}...")
                reply = _poll_voice_reply(event_id)
                if not reply:
                    # Beri tahu Ebo supaya tidak menunggu dalam diam.
                    reply = NO_REPLY_TEXT
                if reply:
                    print(f"[reply] {reply}")
                    # Jeda mic selama TTS: suara Osso tidak boleh memicu
                    # wake-word "Hey Osso" sendiri (pencegah gema).
                    _pause_mic(mic)
                    try:
                        tts_speak_blocking(reply)
                    finally:
                        _resume_mic(mic)
                    wake.reset()
                    audio_chunks = []
                    print("[edge] siaga lagi. Ucapkan 'Hey Osso'.")
            if args.once:
                return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    if not WAKE_MODEL.exists():
        raise SystemExit(f"Model wake word tidak ditemukan: {WAKE_MODEL}")
    if not VOICEPRINT.exists():
        raise SystemExit(f"Voiceprint belum ada. Jalankan: python -m osso.enroll_ebo_voice")
    if not EMBED_MODEL.exists():
        raise SystemExit(f"Model embedding tidak ditemukan: {EMBED_MODEL}")

    if not _acquire_lock():
        raise SystemExit(0)

    import openwakeword
    from openwakeword.model import Model as WakeModel
    from faster_whisper import WhisperModel
    import sherpa_onnx

    try:
        print(f"[edge] mic: {sd.query_devices(kind='input')['name']}")
        print(f"[edge] speaker: {sd.query_devices(kind='output')['name']}")
    except Exception as exc:
        print(f"[edge] perangkat audio tidak terbaca: {exc}")

    print("[edge] memuat wake word...")
    wake = WakeModel(wakeword_models=[str(WAKE_MODEL)], inference_framework="onnx")

    print("[edge] memuat voice-lock...")
    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(EMBED_MODEL), num_threads=1, provider="cpu"
    )
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
    profile = np.load(VOICEPRINT)

    print("[edge] memuat STT...")
    stt = WhisperModel("small", device="cpu", compute_type="int8")

    mode = "sekali jalan" if args.once else "siaga berkelanjutan"
    print(f"[edge] mode: {mode} (Ctrl+C untuk berhenti).")
    try:
        _run_loop(args, wake, extractor, profile, stt)
    except KeyboardInterrupt:
        print("\n[edge] dihentikan dengan Ctrl+C. Mode siaga berhenti.")
    except Exception as exc:
        print(f"\n[edge] berhenti karena error: {exc}")
        raise
    if args.once:
        print("[edge] --once selesai.")


if __name__ == "__main__":
    main()
