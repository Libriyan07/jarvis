"""TTS speaker for Osso edge client.

Primary: edge-tts (id-ID-GadisNeural) when online, played via ffplay.
Fallback: pyttsx3 (Windows SAPI5) offline.
VOICE_PROFILE_PATH in .env is reserved for future Paula voice cloning (empty for now).
"""
import os
import subprocess
import tempfile
import threading

from osso.config import load_env

load_env()

VOICE_PROFILE_PATH = os.getenv("VOICE_PROFILE_PATH", "").strip()


def _play_ffplay(path: str) -> None:
    try:
        subprocess.run(
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass


def _edge_tts_speak(text: str) -> bool:
    try:
        import asyncio
        import edge_tts
    except Exception:
        return False
    try:
        async def _run():
            communicate = edge_tts.Communicate(text, voice="id-ID-GadisNeural")
            fd, path = tempfile.mkstemp(suffix=".mp3")
            os.close(fd)
            await communicate.save(path)
            return path

        path = asyncio.run(_run())
        _play_ffplay(path)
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
        engine.setProperty("rate", 175)
        engine.setProperty("volume", 1.0)
        engine.say(text)
        engine.runAndWait()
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


def speak(text: str) -> None:
    """Speak text in a background thread (non-blocking for caller)."""
    t = threading.Thread(target=_speak_blocking, args=(text,), daemon=True)
    t.start()


if __name__ == "__main__":
    speak("Sistem suara Osso di Laptop HYPE siap digunakan, Ebo.")
    # Keep process alive until speech finishes.
    import time
    time.sleep(8)