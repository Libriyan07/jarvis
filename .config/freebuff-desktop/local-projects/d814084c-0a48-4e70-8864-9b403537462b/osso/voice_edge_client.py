"""Edge voice client Laptop HYPE: Mic -> Hey Osso -> voice-lock -> STT -> Mini PC.

Jalankan: python -m osso.voice_edge_client [--dry-run] [--once]
Tanpa --once: mode siaga berkelanjutan (dengar -> jawab TTS -> dengar lagi).
Hanya mengirim teks terverifikasi; tidak membuka port inbound.
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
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
WAKE_MODEL = ROOT / "training" / "hey_osso.onnx"
VOICEPRINT = ROOT / "osso" / "models" / "ebo_voiceprint.npy"
EMBED_MODEL = ROOT / "osso" / "models" / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
MINI_PC_IP = os.getenv("MINI_PC_TAILSCALE_IP", "100.108.104.80")
INGEST_URL = f"http://{MINI_PC_IP}:8787/ingest"
VOICE_LOCK_THRESHOLD = 0.25
WAKE_THRESHOLD = float(os.getenv("OSSO_WAKE_THRESHOLD", "0.35"))
MIC_GAIN = 3.0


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


def _transcribe(model, audio: np.ndarray) -> str:
    segments, _ = model.transcribe(
        audio,
        language="id",
        beam_size=1,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments).strip()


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
        with urllib.request.urlopen(req, timeout=3) as resp:
            body = resp.read().decode('utf-8', errors='replace')
            print(f"[ingest] {resp.status} {body}")
            event_id = ""
            try:
                data = json.loads(body)
                event_id = data.get("event_id", "")
            except json.JSONDecodeError:
                pass
            return resp.status == 200, event_id
    except Exception as exc:
        print(f"[ingest] gagal: {exc}")
        return False, ""


def _poll_voice_reply(event_id: str) -> str:
    """Poll GET /voice_reply until ready or timeout. Return reply text or empty."""
    token = os.getenv("CORTEX_INGEST_TOKEN", "")
    url = f"http://{MINI_PC_IP}:8787/voice_reply?event_id={event_id}"
    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            req = urllib.request.Request(url, headers={"X-Ingest-Token": token}, method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("ready") and data.get("reply"):
                return str(data.get("reply"))
        except Exception:
            pass
        time.sleep(0.5)
    return ""


def _run_loop(args, wake, extractor, profile, stt) -> None:
    print("[edge] siaga. Ucapkan 'Hey Osso'.")
    audio_chunks: list[np.ndarray] = []
    recorded = False
    silence_run = 0
    silence_needed = int(1.3 / (CHUNK / SAMPLE_RATE))
    min_chunks = int(1.5 * SAMPLE_RATE / CHUNK)

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK) as mic:
        while True:
            block, _ = mic.read(CHUNK)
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
                    audio_chunks = []
                    silence_run = 0
                continue

            # recording command
            audio_chunks.append(raw.copy())
            level = float(np.sqrt(np.mean(raw ** 2)))
            if level < 0.01:
                silence_run += 1
            else:
                silence_run = 0
            enough = len(audio_chunks) >= min_chunks
            if not (enough and (silence_run >= silence_needed or len(audio_chunks) >= int(6.0 * SAMPLE_RATE / CHUNK))):
                continue

            recorded = False
            audio = np.concatenate(audio_chunks).astype(np.float32)
            if audio.size < SAMPLE_RATE * 1.5:
                print("[edge] audio terlalu pendek, diabaikan.")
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
            ok, event_id = _post_text(text, v_score, args.dry_run)
            if not ok:
                _chime(300, 0.2)
                if args.once:
                    return
                continue

            _chime(880, 0.12, count=2)
            if not args.dry_run and event_id:
                reply = _poll_voice_reply(event_id)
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

    import openwakeword
    from openwakeword.model import Model as WakeModel
    from faster_whisper import WhisperModel
    import sherpa_onnx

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
