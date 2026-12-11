"""Sapaan saat Bos pulang.

Kalau otak tersedia, sapaan dibuat oleh Osso sendiri supaya terasa hidup dan
sesuai konteks (jam, catatan tentang Bos, ringkasan obrolan terakhir). Kalau
otak sedang tidak bisa dihubungi, dipakai sapaan baku supaya Osso tetap
menyambut.
"""

from __future__ import annotations

from datetime import datetime

from .brain import Brain, BrainError
from .persona import build_system_prompt


def salam_waktu(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if 4 <= hour < 11:
        return "Selamat pagi"
    if 11 <= hour < 15:
        return "Selamat siang"
    if 15 <= hour < 18:
        return "Selamat sore"
    return "Selamat malam"


def fallback_greeting(user_name: str, now: datetime | None = None) -> str:
    now = now or datetime.now()
    return (
        f"{salam_waktu(now)}, {user_name}. Selamat datang di rumah, sekarang pukul "
        f"{now.strftime('%H.%M')}. Ada yang bisa saya bantu?"
    )


def arrival_greeting(
    user_name: str,
    facts: list[dict],
    last_summary: str,
    brain: Brain,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now()
    system = build_system_prompt(user_name, facts, last_summary, now)
    system += (
        "\n\nSITUASI: Komputer baru mendeteksi bahwa Bos baru saja tiba di rumah. "
        "Sambut dia dengan satu atau dua kalimat pendek: sebut jam bila berguna, "
        "sebut hal yang relevan dari catatan/ringkasan bila ada, lalu tutup dengan "
        "tawaran singkat untuk membantu. Jangan bertanya banyak hal sekaligus."
    )
    try:
        text = brain.chat(system, [{"role": "user", "content": "(aku baru sampai rumah)"}])
    except BrainError:
        return fallback_greeting(user_name, now)
    return " ".join(text.split()) or fallback_greeting(user_name, now)
