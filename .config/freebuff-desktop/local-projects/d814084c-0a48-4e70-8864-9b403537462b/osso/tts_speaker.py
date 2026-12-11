"""Simple TTS speaker for Osso edge client.

Uses pyttsx3 (Windows SAPI5) offline by default. VOICE_PROFILE_PATH in .env
is reserved for a future Paula voice-cloning sample (kept empty for now).
"""
import os
import threading

from osso.config import load_env

load_env()

VOICE_PROFILE_PATH = os.getenv("VOICE_PROFILE_PATH", "").strip()


def _speak_blocking(text: str) -> None:
    try:
        import pyttsx3
    except Exception:
        # Fallback to edge-tts if pyttsx3 is unavailable.
        try:
            import asyncio
            import edge_tts
            import tempfile
            import sounddevice as sd
            import soundfile as sf

            async def _run():
                communicate = edge_tts.Communicate(text, voice="id-ID-GadisNeural")
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
                    path = f.name
                await communicate.save(path)
                return path

            path = asyncio.run(_run())
            data, sr = sf.read(path, dtype="float32")
            sd.play(data, sr)
            sd.wait()
            try:
                os.remove(path)
            except OSError:
                pass
            return
        except Exception:
            print("[tts] no engine available")
            return

    engine = pyttsx3.init()
    # Prefer a female voice if present.
    voices = engine.getProperty("voices")
    for v in voices:
        if "zira" in v.name.lower() or "female" in v.name.lower():
            engine.setProperty("voice", v.id)
            break
    engine.setProperty("rate", 175)
    engine.setProperty("volume", 1.0)
    if VOICE_PROFILE_PATH:
        # Slot reserved for future Paula voice cloning; not used yet.
        pass
    engine.say(text)
    engine.runAndWait()


def speak(text: str) -> None:
    """Speak text. Non-blocking: runs in a background thread."""
    t = threading.Thread(target=_speak_blocking, args=(text,), daemon=True)
    t.start()


if __name__ == "__main__":
    speak("Sistem suara Osso di Laptop HYPE siap digunakan, Ebo.")
    # Keep process alive until speech finishes.
    import time
    time.sleep(5)