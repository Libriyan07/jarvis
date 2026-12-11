"""Jembatan suara Osso ke Mini PC (Cortex receiver) — fail-closed."""

from __future__ import annotations

import json
import os
import socket
import urllib.request

try:
    from .config import load_env
except Exception:
    from osso.config import load_env

load_env()


def _ip() -> str:
    return (os.getenv("MINI_PC_TAILSCALE_IP") or "100.108.104.80").strip()


def _port() -> str:
    return (os.getenv("CORTEX_RECEIVER_PORT") or "8787").strip()


def _token() -> str:
    return (os.getenv("CORTEX_INGEST_TOKEN") or "").strip()


def _base() -> str:
    return f"http://{_ip()}:{_port()}"


def _headers() -> dict:
    h = {"Content-Type": "application/json"}
    tok = _token()
    if tok:
        h["X-Ingest-Token"] = tok
    return h


def _hermes_url() -> str:
    return (os.getenv("HERMES_MINI_URL") or "https://desktop-omba5hb.tail3e1495.ts.net").strip()


def check_mini_pc() -> str:
    url = f"{_base()}/api/cortex/status"
    req = urllib.request.Request(url, headers=_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            if 200 <= resp.status < 300:
                return f"Mini PC online di {_ip()}, Bos."
    except Exception:
        pass
    return f"Mini PC offline atau tidak terjangkau di {_ip()}, Bos."


def check_cctv() -> str:
    # Status receiver memuat info layanan; fallback ke go2rtc jika tersedia.
    url = f"{_base()}/api/cortex/status"
    req = urllib.request.Request(url, headers=_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            if 200 <= resp.status < 300:
                return "CCTV Mini PC aktif, Bos."
    except Exception:
        pass
    ip = _ip()
    for path in ("/api/streams", "/api"):
        url = f"http://{ip}:1984{path}"
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if 200 <= resp.status < 300:
                    return "CCTV Mini PC aktif, Bos."
        except Exception:
            continue
    return "CCTV Mini PC tidak terjangkau, Bos."


def open_hermes_dashboard() -> str:
    import webbrowser

    url = _hermes_url()
    try:
        webbrowser.open(url)
        return "Dashboard Hermes Mini PC dibuka, Bos."
    except Exception:
        return "Maaf Bos, dashboard tidak bisa dibuka."


def _post_privacy(payload: dict) -> tuple[bool, str]:
    url = f"{_base()}/api/cortex/camera/privacy"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers=_headers(),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return True, body
    except Exception as exc:
        return False, str(exc)


def disable_camera(name, user=None, start=None, end=None, duration_hours=None) -> str:
    payload = {
        "action": "disable",
        "camera": name,
        "user": user,
        "start": start,
        "end": end,
        "duration_hours": duration_hours,
    }
    ok, info = _post_privacy(payload)
    if ok:
        if duration_hours:
            return f"Kamera {name} dinonaktifkan selama {duration_hours} jam, Bos."
        if start and end:
            return f"Kamera {name} dinonaktifkan untuk {user or 'user'} jam {start} sampai {end}, Bos."
        return f"Kamera {name} dinonaktifkan, Bos."
    return (
        "Endpoint kontrol belum tersedia di Mini PC. "
        "Dibutuhkan POST /api/cortex/camera/privacy dengan JSON "
        "{action, camera, user, start, end, duration_hours}, Bos."
    )


def enable_camera(name=None, all_cameras=False) -> str:
    payload = {
        "action": "enable" if not all_cameras else "enable_all",
        "camera": "*" if all_cameras or not name else name,
        "all": bool(all_cameras),
    }
    ok, info = _post_privacy(payload)
    if ok:
        if all_cameras or not name:
            return "Semua kamera diaktifkan kembali, Bos."
        return f"Kamera {name} diaktifkan kembali, Bos."
    return (
        "Endpoint kontrol belum tersedia di Mini PC. "
        "Dibutuhkan POST /api/cortex/camera/privacy dengan JSON "
        "{action, camera, all}, Bos."
    )