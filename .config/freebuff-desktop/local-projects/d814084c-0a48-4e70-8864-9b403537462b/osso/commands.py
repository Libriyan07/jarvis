"""Perintah lokal Osso yang tidak perlu otak: aplikasi, status sistem, media, situs.

Bos cukup bilang "buka Chrome", "cek baterai", "bisukan suara", dan sebagainya.
Kalau bukan perintah, fungsi ini mengembalikan None supaya pertanyaan
diteruskan ke otak seperti biasa.
"""

from __future__ import annotations

import ctypes
import datetime
import os
import re
import socket
import subprocess
import time
import threading
import urllib.request
import webbrowser

try:
    from .config import load_env
except Exception:
    from osso.config import load_env
load_env()

SITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "email": "https://mail.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "tiktok": "https://www.tiktok.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "spotify": "https://open.spotify.com",
    "maps": "https://maps.google.com",
    "drive": "https://drive.google.com",
    "chatgpt": "https://chatgpt.com",
    "github": "https://github.com",
    "tokopedia": "https://www.tokopedia.com",
    "shopee": "https://shopee.co.id",
}

_HERMES_URL = os.getenv("HERMES_MINI_URL", "http://100.108.104.80:9120")

# Aplikasi lokal Windows yang bisa dibuka/ditutup.
_APPS = {
    "chrome": ("chrome", "chrome.exe"),
    "google chrome": ("chrome", "chrome.exe"),
    "vscode": ("code", "Code.exe"),
    "vs code": ("code", "Code.exe"),
    "visual studio code": ("code", "Code.exe"),
    "code": ("code", "Code.exe"),
    "explorer": ("explorer", "explorer.exe"),
    "file explorer": ("explorer", "explorer.exe"),
    "penjelajah": ("explorer", "explorer.exe"),
    "task manager": ("taskmgr", "Taskmgr.exe"),
    "taskmgr": ("taskmgr", "Taskmgr.exe"),
    "pengelola tugas": ("taskmgr", "Taskmgr.exe"),
    "notepad": ("notepad", "notepad.exe"),
    "catatan": ("notepad", "notepad.exe"),
    "terminal": ("powershell", "powershell.exe"),
    "powershell": ("powershell", "powershell.exe"),
    "cmd": ("cmd", "cmd.exe"),
    "command prompt": ("cmd", "cmd.exe"),
}

_APP_ALIASES = {
    "chrome": "chrome", "chrom": "chrome", "krom": "chrome", "gugel crom": "chrome",
    "code": "code", "kode": "code", "vscode": "code", "vs code": "code",
    "fs code": "code", "v s code": "code", "visual studio code": "code",
    "explorer": "explorer", "file explorer": "explorer", "penjelajah": "explorer",
    "taskmgr": "taskmgr", "task manager": "taskmgr", "pengelola tugas": "taskmgr",
    "text manager": "taskmgr",
    "notepad": "notepad", "catatan": "notepad",
    "terminal": "powershell", "powershell": "powershell",
    "cmd": "cmd", "command prompt": "cmd",
}

_OPEN = re.compile(
    r"^(?:tolong\s+)?(?:buka|buca)(?:\s?(?:kan|in|dong|ya))?[\s,]+(.+)$",
    re.IGNORECASE,
)
_CLOSE = re.compile(
    r"^(?:tolong\s+)?(?:tutup|close)(?:\s+(.+))?$", re.IGNORECASE
)

_ALIASES = {
    "yutub": "youtube", "yutube": "youtube", "youtub": "youtube",
    "gugel": "google", "gogle": "google",
    "wa": "whatsapp", "watsapp": "whatsapp", "whatsap": "whatsapp",
    "ig": "instagram", "insta": "instagram", "instagram": "instagram",
    "tiktok": "tiktok", "tiktik": "tiktok", "tiktokk": "tiktok",
    "tokped": "tokopedia", "tokopedia": "tokopedia",
    "shope": "shopee", "shopee": "shopee",
    "githab": "github", "githup": "github", "github": "github",
    "chatgpt": "chatgpt", "chat gpt": "chatgpt", "chatcpt": "chatgpt",
    "gmail": "gmail", "g mail": "gmail", "gmeil": "gmail",
    "fb": "facebook", "facebok": "facebook", "facebook": "facebook",
    "twiter": "twitter", "twitter": "twitter", "x": "x",
    "spotify": "spotify", "spotifi": "spotify",
}
_FILLER = re.compile(
    r"\b(untuk saya|buat saya|untuk aku|di browser|di chrome|situs|website|"
    r"aplikasi|app|ya|dong|deh|sekarang)\b",
    re.IGNORECASE,
)

_VK_MUTE = 0xAD
_VK_UP = 0xAF
_VK_DOWN = 0xAE


def _launch(app_key: str) -> bool:
    cmd = {
        "chrome": "chrome",
        "code": "code",
        "explorer": "explorer",
        "taskmgr": "taskmgr",
        "notepad": "notepad",
        "powershell": "powershell",
        "cmd": "cmd",
    }.get(app_key)
    if not cmd:
        return False
    try:
        subprocess.Popen(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _close(app_key: str) -> bool:
    proc_name = {
        "chrome": "chrome.exe",
        "code": "Code.exe",
        "notepad": "notepad.exe",
        "powershell": "powershell.exe",
        "cmd": "cmd.exe",
        "taskmgr": "Taskmgr.exe",
    }.get(app_key)
    if not proc_name:
        return False
    try:
        subprocess.run(
            ["taskkill", "/IM", proc_name, "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return True
    except Exception:
        return False


def _normalize_app(target: str) -> str | None:
    t = _FILLER.sub(" ", target).strip().lower()
    t = " ".join(t.split())
    if t in _APP_ALIASES:
        return _APP_ALIASES[t]
    for key, val in _APP_ALIASES.items():
        if key and key in t:
            return val
    # fallback: direct app map
    if t in _APPS:
        return _APPS[t][0]
    return None


def _press_key(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)


def _battery_status() -> str:
    try:
        import psutil

        b = psutil.sensors_battery()
        if b is None:
            raise RuntimeError("no battery")
        pct = int(b.percent)
        charging = "sedang diisi daya" if b.power_plugged else "tidak diisi daya"
        return f"Baterai {pct} persen, {charging}, Bos."
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            [
                "powershell", "-NoProfile", "-Command",
                "(Get-CimInstance Win32_Battery | Select-Object -First 1 EstimatedChargeRemaining,BatteryStatus | ConvertTo-Json -Compress)",
            ],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        ).strip()
        import json

        data = json.loads(out)
        if isinstance(data, list):
            data = data[0] if data else {}
        pct = int(data.get("EstimatedChargeRemaining", 0))
        status = int(data.get("BatteryStatus", 0))
        charging = "sedang diisi daya" if status in (2, 6, 7, 8, 9) else "tidak diisi daya"
        return f"Baterai {pct} persen, {charging}, Bos."
    except Exception:
        return "Maaf Bos, status baterai tidak bisa dibaca."


def _internet_status() -> str:
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=1):
            return "Internet online, Bos."
    except OSError:
        return "Internet offline, Bos."


def _url_for(target: str) -> str | None:
    if target.startswith(("http://", "https://")):
        return target
    key = target.replace(" ", "").lower()
    if key in _ALIASES:
        key = _ALIASES[key]
    if key in SITES:
        return SITES[key]
    if " " not in target and "." in target and not target.endswith("."):
        return "https://" + target
    return None


def _date_full() -> tuple[str, str, str]:
    now = datetime.datetime.now()
    hari = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"][now.weekday()]
    bulan = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
             "Agustus", "September", "Oktober", "November", "Desember"][now.month - 1]
    return hari, bulan, now


def _weather() -> str:
    url = "https://wttr.in/Denpasar?format=%C+%t&lang=id"
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            data = resp.read().decode("utf-8", errors="replace").strip()
        if not data:
            raise RuntimeError("empty")
        return f"Cuaca Denpasar hari ini: {data}, Bos."
    except Exception:
        return "Maaf Bos, cuaca tidak bisa diambil sekarang."


def _lock_screen() -> str:
    def _do():
        time.sleep(1.5)
        try:
            ctypes.windll.user32.LockWorkStation()
        except Exception:
            pass
    threading.Thread(target=_do, daemon=True).start()
    return "Siap, layar dikunci, Bos."


def _screenshot() -> str:
    folder = os.path.join(os.path.expanduser("~"), "Pictures")
    os.makedirs(folder, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(folder, f"screenshot_{ts}.png")
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab()
        img.save(path)
        return "Screenshot sudah disimpan, Bos."
    except Exception:
        pass
    try:
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
            "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
            "$g=[System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
            f"$bmp.Save('{path}'); "
            "$g.Dispose(); $bmp.Dispose();"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=10,
        )
        if os.path.exists(path):
            return "Screenshot sudah disimpan, Bos."
    except Exception:
        pass
    return "Maaf Bos, screenshot tidak bisa diambil."


def _ram_status() -> str:
    try:
        import psutil

        m = psutil.virtual_memory()
        return f"RAM terpakai {m.percent} persen, Bos."
    except Exception:
        pass
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return f"RAM terpakai {stat.dwMemoryLoad} persen, Bos."
    except Exception:
        pass
    return "Maaf Bos, status RAM tidak bisa dibaca."


def _briefing() -> str:
    from concurrent.futures import ThreadPoolExecutor

    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    def _date_str():
        hari, bulan, n = _date_full()
        return f"Hari ini {hari}, {n.day} {bulan} {n.year}"

    def _mail_str():
        try:
            from osso import mail_reader

            c = mail_reader.unread_count()
        except Exception:
            c = None
        if c is None:
            return None
        if c == 0:
            return "Tidak ada email belum dibaca."
        return f"Ada {c} email belum dibaca."

    def _mini_str():
        try:
            from osso import cortex_bridge

            return cortex_bridge.check_mini_pc()
        except Exception:
            return "Mini PC tidak terjangkau."

    def _cctv_str():
        try:
            from osso import cortex_bridge

            return cortex_bridge.check_cctv()
        except Exception:
            return "CCTV tidak terjangkau."

    with ThreadPoolExecutor(max_workers=7) as ex:
        f_date = ex.submit(_date_str)
        f_weather = ex.submit(_weather)
        f_bat = ex.submit(_battery_status)
        f_ram = ex.submit(_ram_status)
        f_mail = ex.submit(_mail_str)
        f_mini = ex.submit(_mini_str)
        f_cctv = ex.submit(_cctv_str)

        def _get(f, default, timeout=3):
            try:
                return f.result(timeout=timeout)
            except Exception:
                return default

        date_s = _get(f_date, "Tanggal tidak tersedia.")
        weather_s = _get(f_weather, "Cuaca tidak tersedia.")
        bat_s = _get(f_bat, "Baterai tidak tersedia.")
        ram_s = _get(f_ram, "RAM tidak tersedia.")
        mail_s = _get(f_mail, None)
        mini_s = _get(f_mini, "Mini PC tidak terjangkau.")
        cctv_s = _get(f_cctv, "CCTV tidak terjangkau.")

    parts = [f"{date_s}, Bos.", weather_s, f"{bat_s} {ram_s}"]
    if mail_s:
        parts.append(mail_s)
    parts.append(f"{mini_s} {cctv_s}")
    return " ".join(p.strip() for p in parts if p).strip()


def _time_norm(s: str) -> str:
    s = s.strip().replace(".", ":")
    if ":" not in s:
        s = s + ":00"
    return s


def handle_command(text: str) -> str | None:
    """Jalankan perintah lokal. Kembalikan jawaban, atau None kalau bukan perintah."""
    cleaned = text.strip().strip(".!?")
    low = cleaned.lower()

    # Briefing pagi / laporan harian.
    if any(k in low for k in ("briefing pagi", "laporan pagi", "status lengkap", "laporan jarvis")):
        return _briefing()

    # Waktu/tanggal lokal: dijawab langsung tanpa otak.
    if any(k in low for k in ("jam berapa", "pukul berapa", "hari apa", "hari ini hari apa")):
        now = datetime.datetime.now()
        if "hari" in low and "jam" not in low and "pukul" not in low:
            hari, bulan, n = _date_full()
            return f"Hari ini {hari}, {n.day} {bulan} {n.year}, Bos."
        return f"Pukul {now.strftime('%H:%M')}, Bos."
    if any(k in low for k in ("tanggal berapa", "tanggal hari ini")):
        hari, bulan, n = _date_full()
        return f"Hari ini {hari}, {n.day} {bulan} {n.year}, Bos."

    # Kontrol media & audio Windows.
    if any(k in low for k in ("nyalakan suara", "unmute", "hidupkan suara")):
        _press_key(_VK_MUTE, 1)
        return "Suara dihidupkan, Bos."
    if any(k in low for k in ("bisukan suara", "bisukan", "mute")):
        _press_key(_VK_MUTE, 1)
        return "Suara dibisukan, Bos."
    if any(k in low for k in ("besarkan volume", "keraskan suara", "volume up")):
        _press_key(_VK_UP, 5)
        return "Volume dibesarkan, Bos."
    if any(k in low for k in ("kecilkan volume", "pelankan suara", "volume down")):
        _press_key(_VK_DOWN, 5)
        return "Volume diperkecil, Bos."

    # Cek status sistem.
    if "baterai" in low:
        return _battery_status()
    if any(k in low for k in ("cek internet", "cek koneksi", "status internet", "status koneksi")):
        return _internet_status()

    # Cuaca.
    if "cuaca" in low or "cek cuaca" in low:
        return _weather()

    # Kunci layar.
    if any(k in low for k in ("kunci layar", "lock laptop", "kunci laptop")):
        return _lock_screen()

    # Screenshot.
    if any(k in low for k in ("ambil screenshot", "tangkap layar", "screenshot")):
        return _screenshot()

    # RAM.
    if any(k in low for k in ("cek ram", "cek memori", "penggunaan ram", "penggunaan memori")):
        return _ram_status()

    # Kontrol privasi kamera via Mini PC.
    if "nyalakan semua kamera" in low or "aktifkan semua kamera" in low:
        try:
            from osso import cortex_bridge

            return cortex_bridge.enable_camera(None, all_cameras=True)
        except Exception:
            return "Maaf Bos, kamera tidak bisa diaktifkan."
    m_all = None
    m_enable = re.search(r"(?:aktifkan kembali|nyalakan kembali)\s+kamera\s+(\S+)", low)
    if m_enable:
        name = m_enable.group(1)
        try:
            from osso import cortex_bridge

            return cortex_bridge.enable_camera(name)
        except Exception:
            return "Maaf Bos, kamera tidak bisa diaktifkan."
    m_disable_hours = re.search(r"matikan\s+kamera\s+(\S+)\s+selama\s+(\d+)\s+jam", low)
    if m_disable_hours:
        name = m_disable_hours.group(1)
        hours = int(m_disable_hours.group(2))
        try:
            from osso import cortex_bridge

            return cortex_bridge.disable_camera(name, duration_hours=hours)
        except Exception:
            return "Maaf Bos, kamera tidak bisa dinonaktifkan."
    m_disable = re.search(
        r"(?:nonaktifkan|matikan)\s+kamera\s+(\S+)(?:\s+untuk\s+(\S+))?(?:\s+jam\s+(\S+)\s*(?:sampai|s/d|sd)\s*(\S+))?",
        low,
    )
    if m_disable and ("kamera" in low):
        name = m_disable.group(1)
        user = m_disable.group(2)
        start = _time_norm(m_disable.group(3)) if m_disable.group(3) else None
        end = _time_norm(m_disable.group(4)) if m_disable.group(4) else None
        try:
            from osso import cortex_bridge

            return cortex_bridge.disable_camera(name, user=user, start=start, end=end)
        except Exception:
            return "Maaf Bos, kamera tidak bisa dinonaktifkan."

    # Email (read-only).
    if any(k in low for k in ("bacakan email", "cek email", "ada email baru", "baca email", "check email", "email check")):
        try:
            from osso import mail_reader

            return mail_reader.read_unread()
        except Exception:
            return "Maaf Bos, modul email tidak bisa dijalankan."

    # Tutup aplikasi lokal.
    close_match = _CLOSE.match(cleaned)
    if close_match:
        what = (close_match.group(1) or "").strip()
        if what:
            low_what = what.lower()
            if "hermes" in low_what:
                return "Dashboard Hermes tidak bisa ditutup dari sini, Bos."
            app_key = _normalize_app(what)
            if app_key:
                if app_key == "explorer":
                    return "Explorer tidak bisa ditutup otomatis, Bos."
                ok = _close(app_key)
                if ok:
                    return f"{what.capitalize()} ditutup, Bos."
                return f"Maaf Bos, {what} tidak bisa ditutup."
        # fallthrough to generic close message for unknown targets
        # (keep below)

    # Jembatan Mini PC (fail-closed).
    if any(k in low for k in ("cek mini pc", "cek server", "cek koneksi server", "cek mini")):
        try:
            from osso import cortex_bridge

            return cortex_bridge.check_mini_pc()
        except Exception:
            return "Maaf Bos, jembatan Mini PC tidak bisa dijalankan."
    if any(k in low for k in ("cek status cctv", "status kamera", "cek cctv", "status cctv")):
        try:
            from osso import cortex_bridge

            return cortex_bridge.check_cctv()
        except Exception:
            return "Maaf Bos, status CCTV tidak bisa dibaca."

    # Buka aplikasi lokal / dashboard hermes.
    open_match = _OPEN.match(cleaned)
    if open_match:
        target = _FILLER.sub(" ", open_match.group(1)).strip()
        tlow = target.lower()
        if "hermes" in tlow or "dashboard" in tlow:
            try:
                webbrowser.open(_HERMES_URL)
            except Exception:
                pass
            return "Sudah saya buka dashboard Hermes, Bos."
        app_key = _normalize_app(target)
        if app_key:
            ok = _launch(app_key)
            nice = {
                "chrome": "Chrome", "code": "VS Code", "explorer": "Explorer",
                "taskmgr": "Task Manager", "notepad": "Notepad",
                "powershell": "Terminal", "cmd": "Command Prompt",
            }.get(app_key, target.capitalize())
            if ok:
                return f"Sudah saya buka {nice}, Bos."
            return f"Maaf Bos, {nice} tidak bisa dibuka."

    # Tutup generik (situs/aplikasi tidak dikenal) - pesan lama.
    close_match2 = _CLOSE.match(cleaned)
    if close_match2:
        what = (close_match2.group(1) or "").strip()
        if what:
            return f"Osso belum bisa menutup {what} otomatis, Bos. Tutup manual ya."
        return "Osso belum bisa menutup aplikasi otomatis, Bos. Tutup manual ya."

    # Buka situs (logika lama).
    match = _OPEN.match(cleaned)
    if not match:
        return None
    target = _FILLER.sub(" ", match.group(1)).strip()
    if not target:
        return None
    url = _url_for(target)
    if url is None:
        return None
    try:
        opened = webbrowser.open(url)
    except Exception:
        opened = False
    key = target.replace(" ", "").lower()
    labels = {"youtube": "YouTube", "gmail": "Gmail", "whatsapp": "WhatsApp",
              "tiktok": "TikTok", "github": "GitHub", "chatgpt": "ChatGPT"}
    nice = labels.get(key, target.split(".")[0].strip().capitalize())
    if opened:
        return f"Sudah saya buka {nice}, Bos."
    return f"Maaf Bos, browser tidak mau terbuka. Alamatnya {url}."
