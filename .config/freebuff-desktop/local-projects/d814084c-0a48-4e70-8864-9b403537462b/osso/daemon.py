"""Mode siaga Osso: bangun dengan kata pemicu, menyapa saat Bos pulang.

Alurnya:

    siaga (mikrofon hanya untuk wake word)
      ├─ kata pemicu terdengar  -> "Ya, Bos?" -> percakapan suara
      └─ HP Bos muncul di WiFi -> sapaan pulang -> percakapan suara
    percakapan selesai saat Bos diam beberapa detik, lalu kembali siaga.

Jalankan: python run.py --daemon
"""

from __future__ import annotations

from datetime import datetime
import os
import socket
import threading
import time

from .brain import BrainError, build_brain
from .commands import handle_command
from .config import Settings, read_home_targets
from .greeting import arrival_greeting
from .memory import Memory
from .persona import build_system_prompt
from .presence import PresenceMonitor
from .session import summarize_session
from .stt import Ears, VoiceError, check_voice_ready
from .tts import Speaker, TtsError, check_tts_ready
from .wake import WakeError, build_wake_listener, check_wake_ready

# Ucapan yang menutup percakapan tanpa harus menunggu Osso diam sendiri.
STOP_WORDS = {
    "selesai",
    "sudah",
    "sudah cukup",
    "cukup",
    "berhenti",
    "sampai jumpa",
    "selamat tinggal",
    "terima kasih sudah",
}

# Ucapan yang mematikan Osso sepenuhnya (proses berhenti), bukan hanya
# mengakhiri percakapan. Osso menjawab dulu, baru berhenti.
EXIT_WORDS = {
    "keluar",
    "keluar osso",
    "matikan osso",
    "tutup osso",
    "matikan",
    "tutup",
    "berhenti total",
    "beristirahat",
    "istirahat",
}

ACK = "Ya, Bos?"

# Satu daemon saja boleh siaga. Dua daemon berebut mikrofon, sehingga kata
# pemicu terbaca dua kali dan sapaan bisa dobel. Kuncinya berupa soket lokal:
# soket otomatis lepas saat prosesnya mati, jadi tidak ada berkas kunci basi.
LOCK_HOST = "127.0.0.1"
LOCK_PORT = 47823


def _acquire_instance_lock() -> socket.socket | None:
    """Kembalikan soket kunci, atau None kalau daemon lain sudah memegangnya."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((LOCK_HOST, LOCK_PORT))
        sock.listen(1)
    except OSError:
        sock.close()
        return None
    return sock

BANNER = """
==========================================================
  OSSO - mode siaga
==========================================================
  Kata pemicu : {wake}
  Sapaan      : {greet}
  Suara       : {voice}
  Keluar      : Ctrl+C
==========================================================
"""


class OssoDaemon:
    def __init__(self, settings: Settings, demo: bool = False) -> None:
        self.settings = settings
        self.demo = demo
        self.memory = Memory(settings.db_path)
        self.brain = build_brain(settings, demo=demo)
        self.ears = Ears(settings.stt_model, settings.stt_language)
        self.speaker = Speaker.from_settings(settings)
        self.speaker.ears = self.ears
        self.wake = None
        self.presence: PresenceMonitor | None = None
        self._stop = threading.Event()

    # ------------------------------------------------------------------ #
    # siklus hidup
    # ------------------------------------------------------------------ #
    def run(self) -> int:
        lock = _acquire_instance_lock()
        if lock is None:
            print(
                "[daemon] sudah ada daemon lain yang siaga. Proses ini berhenti "
                "supaya mikrofon tidak dipakai dua proses."
            )
            return 1
        print(f"[daemon] mulai sebagai PID {os.getpid()}.")
        try:
            return self._run()
        finally:
            lock.close()

    def _run(self) -> int:
        reason = (
            check_voice_ready()
            or check_tts_ready()
            or check_wake_ready(self.settings.wake_engine)
        )
        if reason:
            print(f"[daemon] belum bisa siaga: {reason}")
            return 1

        if not self.settings.wake_enabled and not (
            self.settings.home_macs or self.settings.home_ips
        ):
            print(
                "[daemon] tidak ada yang bisa dipantau. Nyalakan OSSO_WAKE=1 "
                "atau isi OSSO_HOME_MAC."
            )
            return 1

        if self.settings.wake_enabled:
            self.wake = build_wake_listener(self.settings)
            try:
                self.wake.start()
            except Exception as exc:
                print(f"[daemon] wake word gagal dinyalakan: {exc}")
                return 1

        if self.settings.home_macs or self.settings.home_ips:
            self.presence = PresenceMonitor(
                self.settings.home_macs,
                ips=self.settings.home_ips,
                poll=self.settings.presence_poll,
                debounce=self.settings.greet_debounce,
                away_grace=self.settings.away_grace,
                state_path=self.settings.db_path.parent / "presence.json",
                enabled=self.settings.greet_enabled,
                # Dibaca ulang tiap putaran: target bisa diganti tanpa restart.
                targets=read_home_targets,
            )
            self.presence.start()
        else:
            print(
                "[daemon] OSSO_HOME_MAC/OSSO_HOME_IP belum diisi; "
                "sapaan saat pulang dilewati."
            )

        print(
            BANNER.format(
                wake=f"'{self.settings.wake_model}' [{self.settings.wake_engine}] "
                f"(ambang {self.settings.wake_threshold:.2f})"
                if self.wake
                else "mati",
                greet="aktif" if self.presence and self.settings.greet_enabled else "mati",
                voice=self.settings.tts_voice,
            )
        )

        # Siapkan "Ya, Bos?" di latar belakang supaya saat kata pemicu
        # terdengar, Osso bisa langsung menyahut tanpa menunggu sintesis.
        threading.Thread(target=self.speaker.warm, args=(ACK,), daemon=True).start()
        # Siapkan frasa berulang di cache lokal supaya diputar dari disk
        # (~0,05s) tanpa memanggil jaringan edge-tts.
        def _warm_common() -> None:
            for phrase in (
                "Siap, Bos. Saya siaga lagi.",
                "Siap, Bos. Osso beristirahat sekarang. Sampai jumpa.",
                "Maaf Bos, otak saya sedang tidak bisa dihubungi.",
                "Sudah saya buka YouTube, Bos.",
            ):
                try:
                    self.speaker.warm(phrase)
                except Exception:
                    pass

        threading.Thread(target=_warm_common, daemon=True).start()
        # Model STT butuh beberapa detik saat pertama dimuat; muat sekarang
        # supaya perintah pertama setelah "Ya, Bos?" tidak terpotong.
        threading.Thread(target=self.ears.warm, daemon=True).start()

        try:
            while not self._stop.is_set():
                if self.presence is not None and self.presence.take_arrival():
                    self._guard(self._arrival)
                    continue
                if self.wake is None:
                    self._stop.wait(0.5)
                    continue
                try:
                    if self.wake.wait(timeout=1.0):
                        self._guard(self._after_wake)
                except WakeError as exc:
                    print(f"[daemon] wake word berhenti: {exc}")
                    return 1
        except KeyboardInterrupt:
            print()
        finally:
            self._shutdown()
        return 0

    def _shutdown(self) -> None:
        self._stop.set()
        if self.wake is not None:
            self.wake.stop()
        if self.presence is not None:
            self.presence.stop()
        self.memory.close()
        print("[daemon] berhenti.")

    # ------------------------------------------------------------------ #
    # alur
    # ------------------------------------------------------------------ #
    def _guard(self, action) -> None:
        """Tutup mikrofon siaga selama Osso memakai mikrofon untuk percakapan."""
        if self.wake is not None:
            self.wake.pause()
        try:
            action()
        except VoiceError as exc:
            print(f"[daemon] telinga gagal: {exc}")
        finally:
            if self.wake is not None:
                self.wake.resume()

    def _after_wake(self) -> None:
        print("[daemon] kata pemicu terdengar.")
        self._say(ACK)
        self._conversation()

    def _arrival(self) -> None:
        text = arrival_greeting(
            self.settings.user_name,
            self.memory.facts(),
            self.memory.last_summary(),
            self.brain,
        )
        print(f"Osso> {text}")
        interrupted = self._say(text, interruptible=True)
        self._conversation(interrupted or "")

    def _conversation(self, first_text: str = "") -> None:
        session_id = self.memory.start_session()
        last_summary = self.memory.last_summary()
        turns = 0
        text = first_text

        while not self._stop.is_set():
            if not text:
                print(f"  ({datetime.now():%H.%M} mendengarkan... diam sebentar untuk berhenti)")
                _t = time.monotonic()
                try:
                    text = self.ears.listen(silence_seconds=self.settings.listen_silence)
                except VoiceError as exc:
                    print(f"[daemon] telinga gagal: {exc}")
                    break
                _listen_dt = time.monotonic() - _t
            else:
                _listen_dt = 0.0
            if not text:
                print("[daemon] tidak ada suara; kembali siaga.")
                break

            print(f"{self.settings.user_name}> {text}")
            lowered = text.strip().lower().strip(".!?")
            if lowered in EXIT_WORDS:
                # Jawab dulu secara utuh, baru matikan daemon.
                self._say("Siap, Bos. Osso beristirahat sekarang. Sampai jumpa.", interruptible=False)
                self._stop.set()
                break
            if lowered in STOP_WORDS:
                self._say("Siap, Bos. Saya siaga lagi.")
                break

            messages = self.memory.recent_messages(session_id, self.settings.history_limit)
            messages.append({"role": "user", "content": text})
            self.memory.add_message(session_id, "user", text)

            # Perintah sederhana seperti "buka YouTube" dijalankan langsung,
            # tanpa menunggu otak.
            _t = time.monotonic()
            answer = handle_command(text)
            _brain_dt = 0.0
            if answer is None:
                system = build_system_prompt(
                    self.settings.user_name, self.memory.facts(), last_summary
                )
                try:
                    answer = self.brain.chat(system, messages)
                except BrainError as exc:
                    print(f"[daemon] otak gagal: {exc}")
                    self._say("Maaf Bos, otak saya sedang tidak bisa dihubungi.")
                    break
                _brain_dt = time.monotonic() - _t
            else:
                _brain_dt = time.monotonic() - _t

            turns += 1
            print(f"Osso> {answer}")
            print(f"[waktu] dengar {_listen_dt:.1f}s | otak {_brain_dt:.1f}s")
            self.memory.add_message(session_id, "assistant", answer)

            text = ""
            _t = time.monotonic()
            interjection = self._say(answer, interruptible=True)
            _say_dt = time.monotonic() - _t
            print(f"[waktu] suara {_say_dt:.1f}s")
            if interjection:
                print(f"{self.settings.user_name}> {interjection}")
                text = interjection

        summarize_session(self.memory, session_id, self.brain, turns, demo=self.demo)

    def _say(self, text: str, interruptible: bool = False) -> str | None:
        try:
            return self.speaker.say(text, interruptible=interruptible)
        except TtsError as exc:
            print(f"[daemon] gagal bersuara: {exc}")
            return None


def run_daemon(settings: Settings, demo: bool = False) -> int:
    return OssoDaemon(settings, demo=demo).run()
