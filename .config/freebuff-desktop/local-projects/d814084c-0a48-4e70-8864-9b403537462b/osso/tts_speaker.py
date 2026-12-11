"""TTS speaker for Osso edge client.

Primary: edge-tts (id-ID-GadisNeural) when online, played via ffplay.
Fallback: pyttsx3 (Windows SAPI5) offline.
VOICE_PROFILE_PATH in .env is reserved for future Paula voice cloning (empty for now).

speak()      -> non-blocking (background thread)
speak_blocking() -> returns when playback is finished (used to pause the mic)
is_speaking()    -> True while audio is still playing
"""
import os
import subprocess
import tempfile
import threading
import time

from osso.config import load_env

load_env()

VOICE_PROFILE_PATH = os.getenv("VOICE_PROFILE_PATH", "").strip()
# Tempo bicara edge-tts. Bisa diatur lewat OSSO_TTS_RATE di .env.
TTS_RATE = os.getenv("OSSO_TTS_RATE", "").strip() or "+22%"
# Tempo bicara pyttsx3 (kata per menit).
PYTTSX3_RATE = 210

_SPEAKING = threading.Event()


def is_speaking() -> bool:
    """True while TTS audio is playing."""
    return _SPEAKING.is_set()


def _play_ffplay(path: str) -> bool:
    try:
        r = subprocess.run(
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return r.returncode == 0
    except Exception:
        return False


def _play_winsound(path: str) -> bool:
    """Putar lewat perangkat bawaan Windows (winmm). MP3 diubah dulu ke WAV.

    ffplay memakai SDL dan di laptop ini kadang memutar tanpa suara
    (audio clock tidak maju). winmm selalu ikut perangkat bawaan Windows.
    """
    try:
        import winsound
    except Exception:
        return False

    wav = path
    temp = False
    if not path.lower().endswith(".wav"):
        wav = path + ".wav"
        temp = True
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", path, wav],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:
            return False
        if r.returncode != 0 or not os.path.exists(wav):
            return False

    try:
        winsound.PlaySound(wav, winsound.SND_FILENAME)
        return True
    except Exception:
        return False
    finally:
        if temp:
            try:
                os.remove(wav)
            except OSError:
                pass


def _play(path: str) -> bool:
    """Coba winmm dulu, lalu ffplay."""
    if _play_winsound(path):
        print("[tts] putar lewat winmm")
        return True
    print("[tts] winmm gagal, coba ffplay")
    if _play_ffplay(path):
        print("[tts] putar lewat ffplay")
        return True
    print("[tts] kedua pemutar gagal")
    return False


def _edge_tts_speak(text: str) -> bool:
    try:
        import asyncio
        import edge_tts
    except Exception:
        return False
    try:
        async def _run():
            communicate = edge_tts.Communicate(text, voice="id-ID-GadisNeural", rate=TTS_RATE)
            fd, path = tempfile.mkstemp(suffix=".mp3")
            os.close(fd)
            await communicate.save(path)
            return path

        path = asyncio.run(_run())
        _play(path)
        try:
            os.remove(path)
        except OSError:
            pass
        return True
    except Exception:
        return False


def _pyttsx3_speak(text: str) -> None:
    try:
        import pyttsx3
    except Exception:
        print("[tts] no engine available")
        return
    try:
        engine = pyttsx3.init()
        voices = engine.getProperty("voices")
        for v in voices:
            if "zira" in v.name.lower():
                engine.setProperty("voice", v.id)
                break
        engine.setProperty("rate", PYTTSX3_RATE)
        engine.setProperty("volume", 1.0)
        engine.say(text)
        engine.runAndWait()
        engine.stop()
    except Exception:
        print("[tts] pyttsx3 failed")


def _speak_blocking(text: str) -> None:
    if VOICE_PROFILE_PATH:
        # Slot reserved for future Paula voice cloning; not used yet.
        pass
    # Try edge-tts (online, natural Indonesian) first.
    if _edge_tts_speak(text):
        return
    # Fallback to offline pyttsx3.
    _pyttsx3_speak(text)


def speak_blocking(text: str, timeout: float = 60.0) -> None:
    """Speak and return when the playback has finished (or on timeout)."""
    _SPEAKING.set()
    try:
        t = threading.Thread(target=_speak_blocking, args=(text,), daemon=True)
        t.start()
        t.join(timeout)
        # Small tail so room echo dies down before the mic resumes.
        time.sleep(0.15)
    finally:
        _SPEAKING.clear()


def wait_done(timeout: float = 60.0) -> None:
    """Wait until any TTS playback started by speak() has finished."""
    deadline = time.time() + timeout
    while _SPEAKING.is_set() and time.time() < deadline:
        time.sleep(0.05)


def speak(text: str) -> None:
    """Speak text in a background thread (non-blocking for caller)."""
    _SPEAKING.set()

    def _worker() -> None:
        try:
            _speak_blocking(text)
        finally:
            _SPEAKING.clear()

    threading.Thread(target=_worker, daemon=True).start()


if __name__ == "__main__":
    speak("Sistem suara Osso di Laptop HYPE siap digunakan, Ebo.")
    # Keep process alive until speech finishes.
    wait_done(30)
