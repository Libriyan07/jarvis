"""Antarmuka terminal Osso: loop percakapan, perintah, dan mode suara."""

from __future__ import annotations

import argparse
from datetime import datetime

from .brain import BrainError, build_brain, check_providers, describe_providers
from .config import Settings, load_settings
from .greeting import arrival_greeting
from .memory import Memory
from .persona import build_system_prompt
from .presence import describe_presence
from .session import summarize_session
from .stt import Ears, VoiceError, check_voice_ready
from .tts import Speaker, TtsError, check_tts_ready
from .wake import WakeError, build_wake_listener, check_wake_ready

DEBUG = False

BANNER = """
==========================================================
  OSSO - asisten suara pribadi
==========================================================
  Ketik pesan lalu Enter. Perintah yang tersedia:

    /suara      mode bicara (mikrofon)
    /teks       kembali ke mode ketik
    /bicara     nyalakan/matikan suara Osso
    /interupsi  nyalakan/matikan selaan saat Osso bicara
    /ingat X    simpan catatan tentang diri Anda
    /fakta      lihat semua catatan yang tersimpan
    /lupakan X  hapus catatan yang mengandung X
    /bantuan    tampilkan bantuan ini
    /keluar     akhiri sesi (ringkasan disimpan)

  Sesi: {session}
==========================================================
"""


def _show_facts(memory: Memory) -> None:
    facts = memory.facts()
    if not facts:
        print("[memori] belum ada catatan.")
        return
    print(f"[memori] {len(facts)} catatan:")
    for index, fact in enumerate(facts, start=1):
        print(f"  {index}. {fact['value']}")


def _make_speaker(settings: Settings) -> Speaker:
    return Speaker.from_settings(settings)


def wake_test(settings: Settings) -> int:
    """Dengar kata pemicu saja, tanpa membalas (--wake-test)."""
    reason = check_wake_ready(settings.wake_engine)
    if reason:
        print(f"[wake] belum bisa dipakai: {reason}")
        return 1
    listener = build_wake_listener(settings)
    listener.start()
    print(
        f"[wake] ucapkan \"{settings.wake_model}\" "
        f"(mesin {settings.wake_engine}, ambang {settings.wake_threshold:.2f}). "
        "Ctrl+C untuk berhenti."
    )
    try:
        while True:
            if listener.wait(timeout=2.0):
                print(f"[wake] TERDETEKSI (skor {listener.last_score:.2f})")
                listener.detected.clear()
            else:
                heard = getattr(listener, "last_text", "")
                extra = f" | terdengar: {heard!r}" if heard else ""
                print(
                    f"[wake] skor tertinggi: {listener.last_score:.2f}{extra}   ",
                    end="\r",
                    flush=True,
                )
    except WakeError as exc:
        print(f"\n[wake] gagal: {exc}")
        return 1
    except KeyboardInterrupt:
        print()
    finally:
        listener.stop()
    return 0


def list_devices(settings: Settings) -> int:
    """Tampilkan perangkat yang terlihat di jaringan, untuk mengisi OSSO_HOME_MAC."""
    from .presence import scan_arp

    table = scan_arp()
    rows = []
    for mac, ip in table.items():
        first = int(mac[0:2], 16)
        if mac == "ffffffffffff" or first & 1:  # broadcast / multicast
            continue
        pretty = "-".join(mac[i : i + 2] for i in range(0, 12, 2)).upper()
        rows.append((ip, pretty))
    if not rows:
        print("[jaringan] belum ada perangkat lain di tabel ARP.")
        print("           Buka WiFi HP sebentar, lalu jalankan --devices lagi.")
        return 0
    print("[jaringan] perangkat yang terlihat:")
    for ip, pretty in sorted(rows, key=lambda row: ip):
        print(f"  {ip:<15} {pretty}")
    print("\nSalin MAC HP Anda ke OSSO_HOME_MAC di .env (format bebas).")
    print("Kalau HP tidak muncul, isi juga OSSO_HOME_IP dengan IP HP-nya.")
    return 0


def greet_now(settings: Settings, demo: bool = False) -> int:
    """Uji sapaan pulang sekarang, tanpa menunggu HP terdeteksi (--greet)."""
    memory = Memory(settings.db_path)
    brain = build_brain(settings, demo=demo)
    text = arrival_greeting(
        settings.user_name, memory.facts(), memory.last_summary(), brain
    )
    memory.close()
    print(f"Osso> {text}")
    tts_reason = check_tts_ready()
    if tts_reason:
        print(f"[bicara] {tts_reason}")
        return 1
    try:
        Speaker.from_settings(settings).say(text, interruptible=False)
    except TtsError as exc:
        print(f"[bicara] gagal: {exc}")
        return 1
    return 0


def speak_text(settings: Settings, text: str) -> int:
    """Uji suara Osso tanpa memulai percakapan (--say)."""
    tts_reason = check_tts_ready()
    if tts_reason:
        print(f"[bicara] belum bisa dipakai: {tts_reason}")
        return 1
    speaker = _make_speaker(settings)
    try:
        speaker.say(text, interruptible=False)
    except TtsError as exc:
        print(f"[bicara] gagal: {exc}")
        return 1
    return 0


def interactive(
    settings: Settings, demo: bool = False, start_voice: bool = False, speak: bool | None = None
) -> int:
    memory = Memory(settings.db_path)
    session_id = memory.start_session()
    brain = build_brain(settings, demo=demo)
    last_summary = memory.last_summary()

    voice = start_voice
    ears: Ears | None = None
    if voice:
        reason = check_voice_ready()
        if reason:
            print(f"[suara] belum bisa dipakai: {reason}")
            print("[suara] lanjut dengan mode ketik dulu.\n")
            voice = False
        else:
            ears = Ears(settings.stt_model, settings.stt_language)

    speak_on = settings.tts_enabled if speak is None else speak
    speaker: Speaker | None = None
    if speak_on:
        tts_reason = check_tts_ready()
        if tts_reason:
            print(f"[bicara] belum bisa dipakai: {tts_reason}")
            speak_on = False
        else:
            speaker = _make_speaker(settings)
            if ears is not None:
                speaker.ears = ears

    print(BANNER.format(session=session_id))
    if speak_on and speaker is not None:
        print(
            f"[bicara] aktif - suara {speaker.voice}, "
            f"selaan {'aktif' if speaker.barge_in else 'mati'}"
            " (/bicara atau /interupsi untuk mengubah)\n"
        )
    if demo:
        print("[mode demo] belum memakai API key; jawaban hanya contoh.\n")
    elif DEBUG:
        print(f"[otak] urutan: {', '.join(p.name for p in brain._providers)}\n")

    turns = 0
    pending = ""
    tts_failures = 0
    try:
        while True:
            if pending:
                text = pending
                pending = ""
            elif voice and ears is not None:
                print("(mendengarkan... /teks untuk kembali mengetik)")
                try:
                    text = ears.listen(silence_seconds=settings.listen_silence)
                except VoiceError as exc:
                    print(f"[suara] gagal: {exc}")
                    voice = False
                    continue
                except KeyboardInterrupt:
                    raise
                if not text:
                    print("[suara] tidak ada suara yang terdeteksi.")
                    continue
                print(f"{settings.user_name}> {text}")
            else:
                text = input("> ").strip()

            if not text:
                continue

            if text.startswith("/"):
                command, _, argument = text[1:].partition(" ")
                command = command.lower().strip()
                argument = argument.strip()

                if command in {"keluar", "exit", "quit"}:
                    break
                if command in {"bantuan", "help"}:
                    print(BANNER.format(session=session_id))
                    continue
                if command == "suara":
                    reason = check_voice_ready()
                    if reason:
                        print(f"[suara] belum bisa dipakai: {reason}")
                        continue
                    ears = ears or Ears(settings.stt_model, settings.stt_language)
                    voice = True
                    if speaker is not None:
                        speaker.ears = ears
                    print("[suara] mode mikrofon aktif.")
                    continue
                if command in {"teks", "text"}:
                    voice = False
                    print("[teks] mode ketik aktif.")
                    continue
                if command in {"bicara", "tts"}:
                    if speak_on:
                        speak_on = False
                        print("[bicara] suara Osso dimatikan.")
                        continue
                    tts_reason = check_tts_ready()
                    if tts_reason:
                        print(f"[bicara] belum bisa dipakai: {tts_reason}")
                        continue
                    if speaker is None:
                        speaker = _make_speaker(settings)
                    speaker.ears = ears if voice else None
                    speak_on = True
                    tts_failures = 0
                    print(f"[bicara] aktif - suara {speaker.voice}.")
                    continue
                if command in {"interupsi", "sela"}:
                    if speaker is None or not speak_on:
                        print("[selaan] nyalakan dulu suara Osso dengan /bicara.")
                        continue
                    speaker.barge_in = not speaker.barge_in
                    print(f"[selaan] {'aktif' if speaker.barge_in else 'mati'}.")
                    continue
                if command == "ingat":
                    if not argument:
                        print("[memori] contoh: /ingat saya suka kopi tanpa gula")
                        continue
                    memory.remember(argument)
                    print(f"[memori] disimpan: {argument}")
                    continue
                if command == "fakta":
                    _show_facts(memory)
                    continue
                if command == "lupakan":
                    if not argument:
                        print("[memori] contoh: /lupakan kopi")
                        continue
                    removed = memory.forget(argument)
                    print(f"[memori] {removed} catatan dihapus.")
                    continue
                print(f"[perintah] '{command}' tidak dikenal. Ketik /bantuan.")
                continue

            messages = memory.recent_messages(session_id, settings.history_limit)
            messages.append({"role": "user", "content": text})
            memory.add_message(session_id, "user", text)

            system = build_system_prompt(settings.user_name, memory.facts(), last_summary)
            try:
                answer = brain.chat(system, messages)
            except BrainError as exc:
                print(f"[otak] {exc}")
                continue

            turns += 1
            print(f"Osso> {answer}")
            if DEBUG:
                print(f"       [{brain.last_provider}]")
            memory.add_message(session_id, "assistant", answer)

            if speak_on and speaker is not None:
                # Selaan butuh telinga; di mode ketik cukup lewati.
                speaker.ears = ears if voice else None
                try:
                    interjection = speaker.say(answer)
                except TtsError as exc:
                    tts_failures += 1
                    print(f"[bicara] gagal bersuara: {exc}")
                    if tts_failures >= 2:
                        speak_on = False
                        print("[bicara] dimatikan sementara; ketik /bicara untuk mencoba lagi.")
                    continue
                tts_failures = 0
                if interjection:
                    print(f"{settings.user_name}> {interjection}")
                    pending = interjection
                elif interjection == "":
                    print("[selaan] suara terdeteksi, tapi tidak ada kata yang jelas.")
    except (KeyboardInterrupt, EOFError):
        print()

    summarize_session(memory, session_id, brain, turns, demo=demo)
    memory.close()
    return 0


def single_turn(settings: Settings, text: str, demo: bool) -> int:
    memory = Memory(settings.db_path)
    session_id = memory.start_session()
    brain = build_brain(settings, demo=demo)
    system = build_system_prompt(settings.user_name, memory.facts(), memory.last_summary())
    try:
        answer = brain.chat(system, [{"role": "user", "content": text}])
    except BrainError as exc:
        print(f"[otak] {exc}")
        memory.close()
        return 1
    print(answer)
    if DEBUG:
        print(f"[{brain.last_provider}]")
    memory.add_message(session_id, "user", text)
    memory.add_message(session_id, "assistant", answer)
    memory.end_session(session_id, "", 1)
    memory.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    global DEBUG

    parser = argparse.ArgumentParser(
        prog="osso", description="Osso - asisten suara pribadi (tahap otak + telinga)"
    )
    parser.add_argument("--check", action="store_true", help="tes API key dan model yang tersedia")
    parser.add_argument("--demo", action="store_true", help="jalan tanpa API key (jawaban contoh)")
    parser.add_argument("--voice", action="store_true", help="langsung mulai dengan mikrofon")
    parser.add_argument("--once", metavar="TEKS", help="kirim satu pesan lalu keluar")
    parser.add_argument("--no-tts", action="store_true", help="jangan bersuara, hanya teks")
    parser.add_argument("--say", metavar="TEKS", help="uji suara Osso dengan satu kalimat")
    parser.add_argument(
        "--daemon", action="store_true", help="mode siaga: wake word + sapaan saat pulang"
    )
    parser.add_argument("--wake-test", action="store_true", help="uji deteksi kata pemicu saja")
    parser.add_argument("--greet", action="store_true", help="uji sapaan pulang sekarang")
    parser.add_argument(
        "--devices", action="store_true", help="lihat perangkat di jaringan (untuk OSSO_HOME_MAC)"
    )
    parser.add_argument("--debug", action="store_true", help="tampilkan provider yang menjawab")
    args = parser.parse_args(argv)

    DEBUG = args.debug
    settings = load_settings()

    if args.check:
        print(f"Waktu: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        print(f"Database: {settings.db_path}")
        print("Otak yang terpasang:")
        for line in describe_providers(settings):
            print(line)
        print()
        if not settings.providers:
            print("Belum ada API key. Isi GEMINI_API_KEY di file .env lalu ulangi.")
            return 1
        print("Menguji provider...")
        alive = check_providers(settings)
        print()
        print(f"Siap dipakai: {alive} dari {len(settings.providers)} provider.")
        reason = check_voice_ready()
        print(f"Suara masuk: {'siap' if not reason else reason}")
        tts_reason = check_tts_ready()
        if tts_reason:
            print(f"Suara keluar: {tts_reason}")
        else:
            barge = "aktif" if settings.barge_in else "mati"
            print(f"Suara keluar: siap (edge-tts {settings.tts_voice}, selaan {barge})")
        wake_reason = check_wake_ready(settings.wake_engine)
        if wake_reason:
            print(f"Kata pemicu: {wake_reason}")
        else:
            if settings.wake_engine == "openwakeword":
                mesin = "openWakeWord"
            elif settings.wake_engine == "porcupine":
                mesin = "Porcupine"
            else:
                mesin = f"pencocokan frasa, Whisper {settings.wake_stt_model}"
            print(
                f"Kata pemicu: siap ({mesin}: \"{settings.wake_model}\", "
                f"ambang {settings.wake_threshold:.2f})"
            )
        print(f"Kehadiran: {describe_presence(settings.home_macs, settings.home_ips)}")
        return 0 if alive else 1

    if args.devices:
        return list_devices(settings)

    if args.wake_test:
        return wake_test(settings)

    if args.greet:
        return greet_now(settings, demo=args.demo)

    if args.say:
        return speak_text(settings, args.say)

    if args.once:
        return single_turn(settings, args.once, args.demo)

    if not settings.has_brain() and not args.demo:
        print("Osso belum punya otak.")
        print("Isi GEMINI_API_KEY di file .env (kunci gratis: https://aistudio.google.com/apikey)")
        print("Untuk mencoba tanpa key: python run.py --demo")
        return 2

    if args.daemon:
        from .daemon import run_daemon

        return run_daemon(settings, demo=args.demo)

    return interactive(
        settings, demo=args.demo, start_voice=args.voice, speak=False if args.no_tts else None
    )
