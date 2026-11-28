import os
import sys
import gc
import tempfile
import ctypes
import pyautogui
import psutil
import sounddevice as sd
import soundfile as sf
import speech_recognition as sr
import pyttsx3

# Inisialisasi Engine Text-to-Speech
engine = pyttsx3.init()
engine.setProperty('rate', 170)
engine.setProperty('volume', 1.0)

def speak(text):
    print(f"\n🤖 JARVIS: {text}")
    engine.say(text)
    engine.runAndWait()

def clean_system_memory():
    """Membebaskan memori RAM internal dan meminta Windows melepaskan Working Set."""
    speak("Memulai pembersihan dan optimasi memori sistem...")
    ram_before = psutil.virtual_memory().available / (1024**3)
    
    # 1. Python Garbage Collection
    gc.collect()
    
    # 2. Trim Working Set untuk semua proses yang bisa diakses di Windows
    for proc in psutil.process_iter(['pid', 'name']):
        try:
            # Membuka handle proses dan mengosongkan working set
            handle = ctypes.windll.kernel32.OpenProcess(0x1F0FFF, False, proc.info['pid'])
            if handle:
                ctypes.windll.psapi.EmptyWorkingSet(handle)
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            continue

    ram_after = psutil.virtual_memory().available / (1024**3)
    freed = round(ram_after - ram_before, 2)
    current_free = round(ram_after, 1)
    
    if freed > 0.05:
        speak(f"Optimasi selesai, Boss. Berhasil membebaskan {freed} Gigabyte RAM. Sisa RAM tersedia sekarang {current_free} Gigabyte.")
    else:
        speak(f"Sistem telah dioptimalkan maksimal, Boss. Sisa RAM tersedia saat ini {current_free} Gigabyte.")

def get_top_ram_users(limit=3):
    """Mencari aplikasi pemakan RAM terbesar."""
    processes = []
    for proc in psutil.process_iter(['name', 'memory_info']):
        try:
            mem = proc.info['memory_info'].rss / (1024**2) # Dalam MB
            processes.append((proc.info['name'], mem))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    
    # Kelompokkan berdasarkan nama aplikasi
    summary = {}
    for name, mem in processes:
        summary[name] = summary.get(name, 0) + mem
        
    sorted_procs = sorted(summary.items(), key=lambda x: x[1], reverse=True)[:limit]
    
    respon = "Aplikasi dengan pemakaian RAM terbesar saat ini adalah: "
    items = [f"{name} sekitar {round(mem/1024, 1)} Gigabyte" for name, mem in sorted_procs]
    respon += ", ".join(items)
    speak(respon)

def record_audio(duration=4, fs=16000):
    print("\n[🎙️ Mendengarkan... Bicara sekarang]")
    recording = sd.rec(int(duration * fs), samplerate=fs, channels=1, dtype='int16')
    sd.wait()
    
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.wav')
    sf.write(temp_file.name, recording, fs)
    return temp_file.name

def parse_and_execute(command):
    command = command.lower()
    print(f"🎯 Command diproses: '{command}'")

    # --- SAPAAN ---
    if "halo" in command or "hai" in command:
        speak("Halo Boss! Ada yang bisa JARVIS bantu?")

    # --- KONTROL LAPTOP ---
    elif "buka chrome" in command or "buka browser" in command:
        speak("Membuka Google Chrome.")
        os.system("start chrome")

    elif "buka rekordbox" in command:
        speak("Menyiapkan sesi Rekordbox...")
        os.system("start rekordbox")

    elif "buka code" in command or "buka vs code" in command:
        speak("Membuka Visual Studio Code.")
        os.system("code")

    # --- AUDIO ---
    elif "volume naik" in command or "perbesar volume" in command:
        pyautogui.press("volumeup", presses=5)
        speak("Volume dinaikkan.")

    elif "volume turun" in command or "kecilkan volume" in command:
        pyautogui.press("volumedown", presses=5)
        speak("Volume diturunkan.")

    elif "mute" in command or "senyap" in command:
        pyautogui.press("volumemute")
        speak("Audio di-mute.")

    # --- DIAGNOSTIK & OPTIMASI MEMORI ---
    elif any(k in command for k in ["bersihkan", "optimasi", "optimalkan", "ringankan", "clean"]) and "ram" in command:
        clean_system_memory()

    elif "pemakan ram" in command or "ram terbesar" in command or "aplikasi berat" in command:
        get_top_ram_users()

    elif "cek ram" in command or "sisa ram" in command or "info ram" in command:
        ram = psutil.virtual_memory()
        available_gb = round(ram.available / (1024**3), 1)
        speak(f"Sisa RAM saat ini adalah {available_gb} Gigabyte dari total {round(ram.total / (1024**3), 1)} Gigabyte, penggunaan memori {ram.percent} persen.")

    elif "matikan jarvis" in command or "keluar" in command:
        speak("JARVIS offline. Sampai jumpa Boss.")
        sys.exit()

    else:
        speak("Maaf Boss, perintah belum didaftarkan.")

def main():
    recognizer = sr.Recognizer()
    speak("JARVIS Phase 1 Online dengan Advanced RAM Optimizer. Silakan bicara perintah Anda...")

    while True:
        try:
            wav_path = record_audio(duration=4)
            
            with sr.AudioFile(wav_path) as source:
                audio_data = recognizer.record(source)
                text = recognizer.recognize_google(audio_data, language="id-ID")
                print(f"👤 Boss: {text}")
                parse_and_execute(text)
                
            if os.path.exists(wav_path):
                os.remove(wav_path)

        except sr.UnknownValueError:
            continue
        except sr.RequestError:
            speak("Koneksi pengenalan suara terganggu.")
        except KeyboardInterrupt:
            speak("JARVIS dihentikan manual.")
            break
        except Exception as e:
            print(f"Error: {e}")

if __name__ == "__main__":
    main()