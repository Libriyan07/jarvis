import os
import sys
import threading
import time
from datetime import datetime

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

import speech_recognition as sr
import pyttsx3
from groq import Groq

# ==========================================
# 1. INISIALISASI GROQ CLIENT & TTS
# ==========================================
# API key diambil dari environment variable (GROQ_API_KEY), bukan hardcode.
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")

client = None
if GROQ_API_KEY:
    try:
        client = Groq(api_key=GROQ_API_KEY, timeout=20, max_retries=1)
        print("Groq API Key berhasil dimuat.")
    except Exception as e:
        print(f"Gagal inisialisasi Groq Client: {e}")
else:
    print("WARNING: GROQ_API_KEY belum diisi di environment variable!")

# Inisialisasi Suara (TTS)
engine = pyttsx3.init()
engine.setProperty('rate', 170)
voices = engine.getProperty('voices')
for voice in voices:
    if "indonesia" in voice.name.lower() or "zira" in voice.name.lower():
        engine.setProperty('voice', voice.id)
        break

TTS_TIMEOUT = 15.0

def speak(text):
    print(f"JARVIS: {text}")
    def _run():
        try:
            engine.say(text)
            engine.runAndWait()
        except Exception as e:
            print(f"Error TTS: {e}")
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout=TTS_TIMEOUT)
    if t.is_alive():
        print("TTS timeout, fallback: cetak teks saja.")

# ==========================================
# 2. FUNGSI PERINTAH LOKAL WINDOWS
# ==========================================
def take_screenshot():
    if not os.path.exists('screenshots'):
        os.makedirs('screenshots')
    filename = datetime.now().strftime("screenshots/screenshot_%Y%m%d_%H%M%S.png")
    import pyautogui
    pyautogui.screenshot(filename)
    return f"Screenshot berhasil disimpan di {filename}"

def process_local_command(command):
    cmd = command.lower()

    if "screenshot" in cmd or "tangkap layar" in cmd:
        import pyautogui
        return take_screenshot()
    elif "buka chrome" in cmd:
        os.system("start chrome")
        return "Membuka Google Chrome."
    elif "buka notepad" in cmd:
        os.system("start notepad")
        return "Membuka Notepad."
    elif "keluar" in cmd or "exit" in cmd or "stop" in cmd:
        speak("Sistem JARVIS dihentikan. Sampai jumpa Boss!")
        sys.exit()

    return None

# ==========================================
# 3. KECERDASAN GROQ AI
# ==========================================
def ask_groq(prompt_text):
    if not client:
        return "Maaf Boss, GROQ_API_KEY belum terpasang dengan benar."

    system_instruction = (
        "Kamu adalah JARVIS, asisten AI pintar yang responsif, cerdas, "
        "dan membantu Boss (Libriyan). Jawablah dalam bahasa Indonesia dengan singkat, "
        "jelas, padat, dan seperti teman bicaranya."
    )

    # Model aktif Groq yang valid (Groq SDK 1.7.0)
    models_to_try = [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "gemma2-9b-it",
    ]

    for model_name in models_to_try:
        try:
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": prompt_text}
                ],
                timeout=20,
            )
            return response.choices[0].message.content
        except Exception as e:
            print(f"Model Groq {model_name} gagal: {e}")
            continue

    return "Maaf Boss, semua model Groq Cloud sedang tidak merespons."

# ==========================================
# 4. ALUR UTAMA (MAIN LOOP)
# ==========================================
def listen_microphone():
    recognizer = sr.Recognizer()
    try:
        with sr.Microphone() as source:
            print("\n[Mendengarkan... Bicara sekarang]")
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            try:
                audio = recognizer.listen(source, timeout=5, phrase_time_limit=8)
                text = recognizer.recognize_google(audio, language="id-ID")
                print(f"Boss: {text}")
                return text
            except sr.WaitTimeoutError:
                return ""
            except sr.UnknownValueError:
                return ""
            except Exception as e:
                print(f"Error mic: {e}")
                return ""
    except Exception as e:
        print(f"Mic tidak tersedia: {e}")
        time.sleep(1)
        return ""

if __name__ == "__main__":
    speak("Sistem JARVIS Groq Ultra-Fast siap digunakan, Boss.")

    try:
        while True:
            command = listen_microphone()

            if not command:
                time.sleep(0.2)
                continue

            local_response = process_local_command(command)
            if local_response:
                speak(local_response)
            else:
                print("Memproses dengan Groq AI...")
                ai_response = ask_groq(command)
                speak(ai_response)
    except KeyboardInterrupt:
        speak("Sistem JARVIS dihentikan. Sampai jumpa Boss!")
        sys.exit(0)