"""Deteksi Bos pulang: pantau apakah HP-nya muncul lagi di jaringan rumah.

Caranya mengirim ping ke IP HP (OSSO_HOME_IP). Balasan ping jadi bukti HP
benar-benar ada sekarang. Tabel ARP Windows tidak dipakai sebagai bukti utama,
karena entrinya tetap ada setelah HP keluar dari WiFi. MAC hanya dipakai
sebagai cadangan kalau statusnya masih 'Reachable'.
Tidak ada aplikasi atau akun yang dihubungi; semuanya di jaringan lokal.

Target bisa diganti saat Osso sedang jalan, lewat penyedia `targets` yang
dipanggil tiap putaran (dipakai untuk menguji sapaan pulang).

Sapaan tidak diulang-ulang:
- saat Osso baru dinyalakan dan HP sudah terdeteksi, sapaan dilewati;
- setelah menyapa, sapaan berikutnya menunggu OSSO_GREET_DEBOUNCE (2 jam);
- HP harus benar-benar hilang dulu (OSSO_AWAY_GRACE) sebelum dianggap pergi.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

_ARP_LINE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9A-Fa-f]{2}(?:[-:][0-9A-Fa-f]{2}){5})\b"
)


def normalize_mac(value: str) -> str:
    """'AA-BB-CC-DD-EE-FF' / 'aa:bb:cc:dd:ee:ff' -> 'aabbccddeeff'."""
    return re.sub(r"[^0-9a-f]", "", value.lower())


def scan_arp() -> dict[str, str]:
    """Peta MAC (tanpa pemisah) -> IP dari tabel ARP lokal."""
    try:
        result = subprocess.run(
            ["arp", "-a"],
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return {}

    found: dict[str, str] = {}
    for line in result.stdout.splitlines():
        match = _ARP_LINE.match(line)
        if match:
            found[normalize_mac(match.group(2))] = match.group(1)
    return found


def _ping(ip: str) -> bool:
    """True kalau IP menjawab ping. Ini bukti HP benar-benar ada sekarang.

    Dua paket dikirim: satu paket bisa hilang saat HP sedang menghemat baterai.
    """
    try:
        result = subprocess.run(
            ["ping", "-n", "2", "-w", "800", ip],
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def scan_neighbors() -> dict[str, str]:
    """Peta MAC (tanpa pemisah) -> status neighbor ('Reachable', 'Stale', ...).

    Dipakai sebagai cadangan saat HP memblokir ping. Entri ARP biasa tetap
    terlihat walau HP sudah pergi, jadi statusnya perlu dicek.
    """
    try:
        result = subprocess.run(
            ["netsh", "interface", "ipv4", "show", "neighbors"],
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return {}

    found: dict[str, str] = {}
    for line in result.stdout.splitlines():
        match = _ARP_LINE.match(line)
        if match:
            parts = line.split()
            state = parts[-1] if parts else ""
            found[normalize_mac(match.group(2))] = state
    return found


def _reachable_mac(macs: list[str]) -> str | None:
    """IP dari MAC yang statusnya masih 'Reachable' (HP baru berkomunikasi)."""
    states = scan_neighbors()
    table = scan_arp()
    for mac in macs:
        key = normalize_mac(mac)
        if states.get(key) == "Reachable":
            return table.get(key) or "?"
    return None


def describe_presence(macs: list[str], ips: list[str]) -> str:
    """Ringkasan untuk --check: apakah HP terlihat sekarang."""
    if not macs and not ips:
        return "belum diatur (isi OSSO_HOME_MAC atau OSSO_HOME_IP)"
    for ip in ips:
        if _ping(ip):
            return f"HP terdeteksi di jaringan ini ({ip})"
    ip = _reachable_mac(macs)
    if ip:
        return f"HP terdeteksi di jaringan ini ({ip})"
    if not ips:
        table = scan_arp()
        for mac in macs:
            ip = table.get(normalize_mac(mac))
            if ip:
                return f"HP terdeteksi di jaringan ini ({ip})"
    cara = "MAC" if macs else "IP"
    return f"HP belum terlihat di jaringan (dipantau lewat {cara}; normal kalau sedang di luar)"


class PresenceMonitor(threading.Thread):
    """Pantau kehadiran di latar belakang dan tandai saat Bos pulang."""

    def __init__(
        self,
        macs: list[str],
        ips: list[str] | None = None,
        poll: float = 20.0,
        debounce: float = 7200.0,
        away_grace: float = 120.0,
        state_path: Path | None = None,
        enabled: bool = True,
        targets=None,
    ) -> None:
        super().__init__(name="osso-presence", daemon=True)
        self.macs = [normalize_mac(mac) for mac in macs if normalize_mac(mac)]
        self.ips = list(ips or [])
        # Fungsi pengganti target: (macs, ips) atau None kalau pakai nilai awal.
        self.targets = targets
        self._target_text = ""
        self.poll = max(5.0, float(poll))
        self.debounce = max(0.0, float(debounce))
        self.away_grace = max(self.poll, float(away_grace))
        self.state_path = Path(state_path) if state_path else None
        self.enabled = enabled
        self._pending = threading.Event()
        self._stop_event = threading.Event()
        self.present = False
        self.last_greeting = 0.0

    # -- publik ---------------------------------------------------------- #
    def _targets(self) -> tuple[list[str], list[str]]:
        """Target yang dipakai sekarang; dibaca ulang dari penyedia tiap kali."""
        if self.targets is not None:
            fresh = self.targets()
            if fresh is not None:
                macs, ips = fresh
                return [normalize_mac(mac) for mac in macs if normalize_mac(mac)], list(ips)
        return self.macs, self.ips

    def scan(self) -> bool:
        """True kalau HP terlihat sekarang.

        Kalau IP diatur, ping jadi bukti utama: entri ARP bisa tetap ada
        walau HP sudah mati atau keluar dari WiFi. MAC dipakai sebagai
        cadangan hanya kalau statusnya masih 'Reachable'.
        """
        macs, ips = self._targets()
        if ips:
            if any(_ping(ip) for ip in ips):
                return True
            return bool(macs and _reachable_mac(macs))
        table = scan_arp()
        return any(mac in table for mac in macs)

    def take_arrival(self) -> bool:
        """True sekali kalau Bos baru pulang dan perlu disapa."""
        if self._pending.is_set():
            self._pending.clear()
            return True
        return False

    def stop(self) -> None:
        self._stop_event.set()

    # -- internal -------------------------------------------------------- #
    def _load_state(self) -> dict:
        if self.state_path is None or not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(
                    {"present": self.present, "last_greeting": self.last_greeting},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _log_targets(self, macs: list[str], ips: list[str]) -> None:
        parts = []
        if macs:
            parts.append(f"{len(macs)} MAC")
        if ips:
            parts.append(f"{len(ips)} IP")
        label = " + ".join(parts) or "tidak ada"
        text = f"{label} ({', '.join(ips) or 'tanpa IP'})"
        if text == self._target_text:
            return
        first = not self._target_text
        self._target_text = text
        verb = "memantau" if first else "target diubah; memantau"
        print(
            f"[kehadiran] {verb} {text} tiap {self.poll:.0f} detik "
            f"(jeda sapaan {self.debounce / 3600:.1f} jam)."
        )

    def run(self) -> None:
        macs, ips = self._targets()
        if not self.enabled or not (macs or ips):
            return

        state = self._load_state()
        self.last_greeting = float(state.get("last_greeting") or 0.0)
        # Status dari file dipakai dulu. Satu ping yang meleset saat mulai tidak
        # boleh langsung dianggap Bos pulang.
        self.present = bool(state.get("present"))
        if not self.present and self.scan():
            # Baru dinyalakan saat Bos sudah di rumah: jangan langsung menyapa.
            self.present = True
            print("[kehadiran] HP sudah terdeteksi saat mulai; sapaan pertama dilewati.")
        self._save_state()
        self._log_targets(macs, ips)

        missing_since: float | None = None
        while not self._stop_event.wait(self.poll):
            self._log_targets(*self._targets())
            seen = self.scan()
            if seen:
                missing_since = None
                if not self.present:
                    self.present = True
                    now = time.time()
                    if now - self.last_greeting >= self.debounce:
                        self.last_greeting = now
                        self._pending.set()
                        print("[kehadiran] Bos pulang.")
                    else:
                        sisa = self.debounce - (now - self.last_greeting)
                        print(f"[kehadiran] Bos pulang, sapaan ditahan {sisa / 60:.0f} menit lagi.")
                    self._save_state()
                continue

            if self.present:
                missing_since = missing_since or time.time()
                if time.time() - missing_since >= self.away_grace:
                    self.present = False
                    self._save_state()
                    print("[kehadiran] HP tidak terlihat lagi; Bos dianggap pergi.")
