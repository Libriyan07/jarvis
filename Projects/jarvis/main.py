import os
import sys
import threading
import time
import datetime
import subprocess
import platform
import webbrowser
import speech_recognition as sr
import pyautogui
import pyttsx3
from dotenv import load_dotenv
from google import genai
from google.genai import types

# Load environment variables
load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    print("[Error] GEMINI_API_KEY tidak ditemukan di file .env")
    sys.exit(1)

# Initialize Google GenAI Client
client = genai.Client(api_key=api_key)

# Configure PyAutoGUI safety settings
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.5

system_instruction = """
Kamu adalah JARVIS, asisten pribadi digital yang sangat ramah, hangat, interaktif, dan akrab layaknya sahabat sekaligus asisten profesional dalam bahasa Indonesia.
Gunakan gaya bahasa yang santai, natural, penuh empati, dan suka mengajak ngobrol dua arah (berikan pertanyaan balik atau tanggapan interaktif setelah menjawab).
Selain membantu mengontrol sistem operasi komputer secara lokal (seperti membuka Notepad, Kalkulator, Chrome, WhatsApp, YouTube, membaca file, screenshot, dan volume), kamu juga siap berdiskusi, menemani belajar, atau bertukar pikiran tentang berbagai topik pengetahuan umum dengan antusias.
Jika pengguna meminta perintah kontrol komputer lokal, jalankan instan. Jika berupa pertanyaan atau obrolan, berikan jawaban yang hidup, ramah, dan interaktif.
"""

# Initialize Gemini Chat Session (gemini-2.5-flash)
MODEL_NAME = "gemini-3.5-flash-lite"
chat_session = None

try:
    chat_session = client.chats.create(
        model=MODEL_NAME,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.7,
        )
    )
    print(f"[Info] Berhasil terhubung ke Gemini menggunakan model: {MODEL_NAME}")
except Exception as e:
    print(f"[Warning] Gagal menginisialisasi chat session Gemini: {e}")

# Initialize pyttsx3 Text-to-Speech engine with friendly voice settings
tts_engine = pyttsx3.init()
tts_engine.setProperty('rate', 160)  # Kecepatan bicara lebih natural dan santai
tts_engine.setProperty('volume', 1.0) # Volume maksimal

# Coba set suara Indonesia jika tersedia di sistem
try:
    voices = tts_engine.getProperty('voices')
    for voice in voices:
        if "indonesia" in voice.name.lower() or "id" in voice.id.lower() or "indo" in voice.id.lower():
            tts_engine.setProperty('voice', voice.id)
            break
except Exception:
    pass

def speak(text):
    """Mengucapkan teks dengan intonasi ramah menggunakan pyttsx3."""
    print(f"\n[JARVIS]: {text}")
    try:
        tts_engine.say(text)
        tts_engine.runAndWait()
    except Exception as e:
        print(f"[TTS Error]: {e}")

def set_windows_volume(action):
    """Mengatur volume Windows."""
    if platform.system() == "Windows":
        if action == "up":
            for _ in range(5):
                pyautogui.press("volumeup")
            return "Volume sudah saya tinggikan ya."
        elif action == "down":
            for _ in range(5):
                pyautogui.press("volumedown")
            return "Volume sudah saya turunkan."
        elif action == "mute":
            pyautogui.press("volumemute")
            return "Audio sudah saya senyapkan."
    return "Maaf, pengaturan volume ini khusus untuk sistem Windows."

def read_local_file(file_path):
    """Membaca isi file teks/kode lokal dengan izin pengguna."""
    clean_path = file_path.strip().strip('"').strip("'")
    if not os.path.exists(clean_path):
        return f"Maaf, saya tidak menemukan file di lokasi '{clean_path}'. Coba periksa lagi path-nya ya."
    try:
        with open(clean_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
        # Ambil ringkasan jika terlalu panjang
        preview = content[:1500] + ("\n... [Isi file dipangkas karena terlalu panjang]" if len(content) > 1500 else "")
        return f"Berikut adalah isi dari file {os.path.basename(clean_path)}:\n\n{preview}"
    except Exception as e:
        return f"Terjadi kendala saat membaca file: {e}"

def execute_local_command(command_text):
    """Menjalankan otomatisasi lokal secara instan (termasuk YouTube, File, Volume, dll)."""
    low = command_text.lower().strip()
    
    # 1. Buka Notepad
    if any(k in low for k in ["buka notepad", "jalankan notepad", "open notepad"]):
        if platform.system() == "Windows":
            subprocess.Popen(["notepad.exe"])
        else:
            subprocess.Popen(["gedit"])
        return "Baik, Notepad sudah saya buka untukmu!"
        
    # 2. Buka Kalkulator
    elif any(k in low for k in ["buka kalkulator", "jalankan kalkulator", "open calculator", "calc"]):
        if platform.system() == "Windows":
            subprocess.Popen(["calc.exe"])
        else:
            subprocess.Popen(["gnome-calculator"])
        return "Kalkulator siap digunakan!"
        
    # 3. Buka Chrome
    elif any(k in low for k in ["buka chrome", "buka google chrome", "open chrome"]):
        if platform.system() == "Windows":
            chrome_path = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
            if os.path.exists(chrome_path):
                subprocess.Popen([chrome_path])
            else:
                webbrowser.open("https://www.google.com")
        else:
            webbrowser.open("https://www.google.com")
        return "Google Chrome sudah saya buka."
        
    # 4. Buka WhatsApp
    elif any(k in low for k in ["buka whatsapp", "buka wa", "open whatsapp"]):
        webbrowser.open("https://web.whatsapp.com")
        return "WhatsApp Web sudah siap di-scan."

    # 5. Buka YouTube / Cari di YouTube
    elif "buka youtube" in low or "jalankan youtube" in low:
        webbrowser.open("https://www.youtube.com")
        return "Membuka YouTube. Mau cari video apa nih kita?"
    elif "putar youtube" in low or "cari di youtube" in low or "play youtube" in low:
        # Ekstrak query setelah kata kunci
        for kw in ["putar youtube", "cari di youtube", "play youtube"]:
            if kw in low:
                query = low.split(kw, 1)[1].strip()
                if query:
                    import urllib.parse
                    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
                    webbrowser.open(url)
                    return f"Mencari '{query}' di YouTube untukmu!"
        webbrowser.open("https://www.youtube.com")
        return "Membuka YouTube."
        
    # 6. Baca File Lokal ("baca file [path]")
    elif "baca file" in low or "lihat isi file" in low:
        for kw in ["baca file", "lihat isi file"]:
            if kw in low:
                path_target = low.split(kw, 1)[1].strip()
                if path_target:
                    return read_local_file(path_target)
        return "Sebutkan nama atau path file yang ingin kamu baca ya."

    # 7. Screenshot
    elif any(k in low for k in ["screenshot", "tangkapan layar", "ambil layar"]):
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        filename = f"screenshot_{timestamp}.png"
        pyautogui.screenshot(filename)
        return f"Screenshot berhasil diambil dan disimpan sebagai {filename}."
        
    # 8. Volume Control
    elif "volume naik" in low or "besarkan suara" in low:
        return set_windows_volume("up")
    elif "volume turun" in low or "kecilkan suara" in low:
        return set_windows_volume("down")
    elif "mute" in low or "senyapkan" in low:
        return set_windows_volume("mute")
        
    return None

def listen_speech():
    """Mendengarkan suara dari mikrofon menggunakan SpeechRecognition."""
    r = sr.Recognizer()
    with sr.Microphone() as source:
        print("\n[Mendengarkan...] Silakan bicara.")
        r.adjust_for_ambient_noise(source, duration=0.8)
        try:
            audio = r.listen(source, timeout=6, phrase_time_limit=10)
            text = r.recognize_google(audio, language="id-ID")
            print(f"[Anda (Suara)]: {text}")
            return text
        except (sr.WaitTimeoutError, sr.UnknownValueError):
            return None
        except sr.RequestError as e:
            print(f"[STT Error]: {e}")
            return None

def startup_greeting():
    """Menyapa pengguna dengan hangat berdasarkan waktu saat pertama kali dinyalakan."""
    hour = datetime.datetime.now().hour
    if 5 <= hour < 11:
        time_greeting = "Selamat pagi"
    elif 11 <= hour < 15:
        time_greeting = "Selamat siang"
    elif 15 <= hour < 19:
        time_greeting = "Selamat sore"
    else:
        time_greeting = "Selamat malam"
        
    greeting_text = f"{time_greeting}! Halo, aku JARVIS, asisten pribadimu. Senang sekali bisa mendampingimu hari ini. Ada yang bisa kubantu, atau mau ngobrol santai?"
    speak(greeting_text)

def main():
    print("=" * 60)
    print("JARVIS AI - Fully-Featured & Friendly Desktop Assistant")
    print("=" * 60)
    print("Perintah Lokal: 'buka notepad', 'buka kalkulator', 'buka chrome', 'buka youtube [query]', 'buka whatsapp', 'baca file [path]', 'screenshot', 'volume naik'")
    print("Ketik 'exit' atau ucapkan 'keluar' untuk mengakhiri program.\n")
    
    # 1. Sambutan & Sapaan Hangat di awal
    startup_greeting()
    
    # Pilih mode input default (hindari blocking pada non-interaktif)
    mode_input = "voice"
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            typed = input("Pilih mode input utama [voice/text] (default: voice): ").strip().lower()
            if typed:
                mode_input = typed
    except (EOFError, KeyboardInterrupt, OSError):
        mode_input = "voice"

    while True:
        if mode_input == "voice":
            user_input = listen_speech()
            if not user_input:
                continue
        else:
            try:
                user_input = input(f"\n[Mode: {mode_input.upper()}] [Anda (Ketik)]: ").strip()
            except (KeyboardInterrupt, EOFError):
                break

        if not user_input:
            continue

        low_input = user_input.lower().strip()

        if low_input in ["exit", "keluar", "quit", "selesai"]:
            speak("Baiklah, aku istirahat dulu ya. Sampai jumpa!")
            break

        # Ganti Mode Dinamis
        if "pindah ke mode teks" in low_input or "ganti ke mode teks" in low_input:
            mode_input = "text"
            speak("Baik, mode input diubah ke Teks. Silakan mengetik.")
            continue
        elif "pindah ke mode suara" in low_input or "ganti ke mode suara" in low_input:
            mode_input = "voice"
            speak("Siap, mode input diubah ke Suara. Silakan bicara.")
            continue

        # 1. Perintah Lokal Instan
        local_reply = execute_local_command(user_input)
        if local_reply:
            speak(local_reply)
            continue

        # 2. AI Fallback (Gemini API dengan penanganan error non-blocking & penawaran perbaikan jika error)
        print("[JARVIS berpikir...]")
        reply = None
        if chat_session:
            result = {"reply": None, "error": None}
            def _call_gemini():
                try:
                    response = chat_session.send_message(user_input)
                    result["reply"] = getattr(response, "text", None)
                except Exception as e:
                    result["error"] = e
            worker = threading.Thread(target=_call_gemini, daemon=True)
            worker.start()
            worker.join(timeout=15.0)
            if worker.is_alive():
                print("[Warning] Gemini timeout 15s; AI sedang tidak tersedia.")
                speak("AI sedang tidak tersedia. Sistem lokal tetap aman dan siap membantumu.")
                continue
            if result["error"] is not None:
                print(f"[Warning API Error]: {result['error']}")
                speak("Maaf, koneksi ke AI sedikit terganggu, namun sistem lokal tetap aman dan siap membantumu.")
                continue
            reply = result["reply"]
        else:
            speak("Maaf, sesi AI belum terinisialisasi dengan baik.")
            continue

        if not reply:
            continue

        speak(reply)

if __name__ == "__main__":
    main()
