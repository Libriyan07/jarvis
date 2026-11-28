import pyttsx3

engine = pyttsx3.init()
voices = engine.getProperty('voices')

print("=== DAFTAR SUARA TERSEDIA ===")
for index, voice in enumerate(voices):
    print(f"ID {index}: {voice.name} [{voice.languages}]")

# Coba gunakan suara pertama
engine.setProperty('voice', voices[0].id)
engine.setProperty('rate', 160) # Kecepatan bicara
engine.say("Halo Boss, ini adalah tes suara JARVIS.")
engine.runAndWait()