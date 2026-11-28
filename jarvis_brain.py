import os
import sys
import gc
import tempfile
import ctypes
import webbrowser
import pyautogui
import psutil
import sounddevice as sd
import soundfile as sf
import speech_recognition as sr
from gtts import gTTS
import pygame
import ollama

def speak(text):
    """Fungsi pembaca suara gTTS Bahasa Indonesia (Super Natural & Manusiawi)."""
    print(f"\n🤖 JARVIS: {text}")
    try:
        tts = gTTS(text=text, lang='id')
        temp_audio = tempfile.NamedTemporaryFile(delete=False, suffix='.mp3')
        tts.save(temp_audio.name)
        temp_audio.close()
        
        pygame.mixer.init()
        pygame.mixer.music.load(temp_audio.name)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            pygame.time.Clock().tick(10)
        
        pygame.mixer.quit()
        os.remove(temp_audio.name)
    except Exception as e:
        print(f"⚠️ Error Audio gTTS: {e}")

def ask_ai_brain(prompt):
    """Otak AI Ollama Local Offline."""
    system_instruction = (
        "Kamu adalah JARVIS, asisten AI pribadi yang sopan, cerdas, dan responsif. "
        "Jawab pertanyaan pengguna dalam Bahasa Indonesia yang singkat, padat, dan jelas "
        "(maksimal 2-3 kalimat) agar nyaman didengar saat dibacakan suara TTS."
    )
    
    try:
        response = ollama.chat(
            model='llama3.2:1b',
            messages=[
                {'role': 'system', 'content': system_instruction},
                {'role': 'user', 'content': prompt}
            ]
        )
        return response['message']['content'].strip()
    except Exception as e:
        print(f"Error Ollama Local: {e}")
        return "Maaf Boss, layanan Ollama lokal belum aktif."

def clean_system_memory():
    speak("Memulai pembersihan dan optimasi memori sistem...")
    ram_before = psutil.virtual_memory().available / (1024**3)
    gc.collect()
    
    for proc in psutil.process_iter(['pid', 'name']):
        try:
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
    processes = []
    for proc in psutil.process_iter(['name', 'memory_info']):
        try:
            mem = proc.info['memory_info'].rss / (1024**2)
            processes.append((proc.info['name'], mem))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    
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
    command_lower = command.lower()
    print(f"🎯 Command diproses: '{command_lower}'")

    # --- KONTROL RAM LAPTOP ---
    if any(k in command_lower for k in ["bersihkan", "optimasi", "optimalkan", "ringankan", "clean"]) and "ram" in command_lower:
        clean_system_memory()

    elif "pemakan ram" in command_lower or "ram terbesar" in command_lower or "aplikasi berat" in command_lower:
        get_top_ram_users()

    elif "cek ram" in command_lower or "sisa ram" in command_lower or "info ram" in command_lower:
        ram = psutil.virtual_memory()
        available_gb = round(ram.available / (1024**3), 1)
        speak(f"Sisa RAM saat ini adalah {available_gb} Gigabyte dari total {round(ram.total / (1024**3), 1)} Gigabyte.")

    # --- KONTROL APLIKASI & WEB ---
    elif "buka youtube" in command_lower or "youtube" in command_lower:
        speak("Membuka YouTube.")
        webbrowser.open("https://www.youtube.com")

    elif "buka whatsapp" in command_lower or "buka wa" in command_lower:
        speak("Membuka WhatsApp Web.")
        webbrowser.open("https://web.whatsapp.com")

    elif "buka chrome" in command_lower or "buka browser" in command_lower:
        speak("Membuka Google Chrome.")
        os.system("start chrome")

    elif "buka code" in command_lower or "buka vs code" in command_lower:
        speak("Membuka Visual Studio Code.")
        os.system("code")

    # --- KONTROL BROWSER / TAB ---
    elif "buka tab baru" in command_lower or "tab baru" in command_lower:
        speak("Membuka tab baru.")
        pyautogui.hotkey("ctrl", "t")

    elif "tutup tab" in command_lower:
        speak("Menutup tab.")
        pyautogui.hotkey("ctrl", "w")

    # --- KONTROL KELUAR ---
    elif "matikan jarvis" in command_lower or "keluar" in command_lower:
        speak("JARVIS offline. Sampai jumpa Boss.")
        sys.exit()

    # --- OTOT AI OLLAMA ---
    else:
        print("🧠 Memproses dengan Ollama AI...")
        ai_response = ask_ai_brain(command)
        speak(ai_response)

def main():
    recognizer = sr.Recognizer()
    speak("JARVIS Suara Natural Online. Silakan bicara perintah Anda...")

    while True:
        try:
            wav_path = record_audio(duration=4)
            
            with sr.AudioFile(wav_path) as source:
                audio_data = recognizer.record(source)
                try:
                    text = recognizer.recognize_google(audio_data, language="id-ID")
                    print(f"👤 Boss: {text}")
                    parse_and_execute(text)
                except sr.UnknownValueError:
                    pass
                except sr.RequestError:
                    print("⚠️ Butuh koneksi internet dasar untuk modul Speech-to-Text.")
                
            if os.path.exists(wav_path):
                os.remove(wav_path)

        except KeyboardInterrupt:
            speak("JARVIS dihentikan manual.")
            break
        except Exception as e:
            print(f"Error: {e}")

if __name__ == "__main__":
    main()