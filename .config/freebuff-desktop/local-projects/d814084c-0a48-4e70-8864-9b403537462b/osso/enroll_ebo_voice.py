"""Enrollment suara Ebo untuk voice-lock (sherpa-onnx, CPU-only).

Jalankan: python -m osso.enroll_ebo_voice
Rekam 5 sampel singkat; hasil disimpan ke osso/models/ebo_voiceprint.npy.
"""

from __future__ import annotations

import os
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


def _record(seconds: float) -> np.ndarray:
    print(f"  merekam {seconds:.1f} detik... bicara sekarang")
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

    print("Enrollment suara Ebo (5 sampel).")
    print("Ucapkan kalimat pendek yang sama setiap sampel, mis. 'Hey Osso, ini Ebo'.")
    vecs = []
    for i in range(1, N_SAMPLES + 1):
        input(f"\nTekan Enter untuk sampel {i}/{N_SAMPLES}...")
        audio = _record(DURATION)
        vec = _embed(extractor, audio)
        vecs.append(vec)
        print(f"  sampel {i} selesai, norm={np.linalg.norm(vec):.3f}")

    profile = np.mean(np.stack(vecs), axis=0)
    n = np.linalg.norm(profile)
    if n > 0:
        profile = profile / n
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.save(OUT_PATH, profile)
    print(f"\nProfil tersimpan: {OUT_PATH} (dim={profile.shape[0]})")


if __name__ == "__main__":
    main()