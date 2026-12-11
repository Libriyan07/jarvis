"""Enrollment suara Ebo untuk voice-lock (sherpa-onnx, CPU-only).

Jalankan: python -m osso.enroll_ebo_voice
Mode otomatis: python -m osso.enroll_ebo_voice --auto [--delay 20]
Rekam 5 sampel singkat; hasil disimpan ke osso/models/ebo_voiceprint.npy.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

try:
    from .config import ROOT
except Exception:
    from osso.config import ROOT

MODEL_PATH = ROOT / "osso" / "models" / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
OUT_PATH = ROOT / "osso" / "models" / "ebo_voiceprint.npy"
SAMPLE_RATE = 16000
DURATION = 3.0
N_SAMPLES = 5


def _beep(freq: float = 880.0, dur: float = 0.12) -> None:
    try:
        t = np.linspace(0, dur, int(SAMPLE_RATE * dur), endpoint=False)
        wave = 0.3 * np.sin(2 * np.pi * freq * t)
        sd.play(wave.astype(np.float32), SAMPLE_RATE, blocking=True)
    except Exception:
        pass


def _record(seconds: float) -> np.ndarray:
    print(f"  merekam {seconds:.1f} detik... bicara sekarang", flush=True)
    data = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
    sd.wait()
    return data.flatten()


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
    stream.accept_waveform(SAMPLE_RATE, audio.tolist())
    stream.input_finished()
    vec = np.array(extractor.compute(stream), dtype=np.float32)
    n = np.linalg.norm(vec)
    if n > 0:
        vec = vec / n
    return vec


def main() -> None:
    try:
        import sherpa_onnx
    except ImportError:
        raise SystemExit("sherpa-onnx belum terpasang.")

    if not MODEL_PATH.exists():
        raise SystemExit(f"Model tidak ditemukan: {MODEL_PATH}")

    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(MODEL_PATH), num_threads=1, provider="cpu"
    )
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)

    args = sys.argv[1:]
    auto = "--auto" in args
    delay = 20
    if "--delay" in args:
        try:
            delay = int(args[args.index("--delay") + 1])
        except (IndexError, ValueError):
            pass

    print("Enrollment suara Ebo (5 sampel).")
    print("Ucapkan kalimat pendek yang sama setiap sampel, mis. 'Hey Osso, ini Ebo'.", flush=True)

    if auto:
        print(f"Mulai otomatis dalam {delay} detik. Satu beep = satu sampel.", flush=True)
        time.sleep(delay)

    vecs = []
    for i in range(1, N_SAMPLES + 1):
        if auto:
            _beep()
        else:
            input(f"\nTekan Enter untuk sampel {i}/{N_SAMPLES}...")
        audio = _record(DURATION)
        _beep(420.0, 0.08)
        vec = _embed(extractor, audio)
        vecs.append(vec)
        print(f"  sampel {i} selesai, norm={np.linalg.norm(vec):.3f}", flush=True)
        if auto and i < N_SAMPLES:
            time.sleep(1.0)

    profile = np.mean(np.stack(vecs), axis=0)
    n = np.linalg.norm(profile)
    if n > 0:
        profile = profile / n
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Konsistensi antar sampel: makin tinggi makin baik (idealnya > 0.6).
    scores = []
    for a in range(len(vecs)):
        for b in range(a + 1, len(vecs)):
            scores.append(float(np.dot(vecs[a], vecs[b])))
    if scores:
        print(f"Konsistensi antar sampel: rata-rata {np.mean(scores):.3f}, terendah {np.min(scores):.3f}")
        if np.mean(scores) < 0.5:
            print(
                "Profil baru tidak disimpan: sampel terlalu berbeda. "
                "Ulangi dengan suara dan jarak yang sama.",
                flush=True,
            )
            return

    old = None
    if OUT_PATH.exists():
        old = np.load(OUT_PATH)

    np.save(OUT_PATH, profile)
    print(f"\nProfil tersimpan: {OUT_PATH} (dim={profile.shape[0]})")
    if old is not None and old.shape == profile.shape:
        n_old = np.linalg.norm(old)
        if n_old > 0:
            print(f"Kesamaan dengan profil lama: {float(np.dot(old / n_old, profile)):.3f}")


if __name__ == "__main__":
    main()