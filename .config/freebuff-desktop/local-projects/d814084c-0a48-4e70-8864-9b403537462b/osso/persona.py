"""Persona Osso: siapa dia, bagaimana dia bicara."""

from __future__ import annotations

from datetime import datetime

HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = [
    "Januari",
    "Februari",
    "Maret",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Agustus",
    "September",
    "Oktober",
    "November",
    "Desember",
]


def format_waktu(now: datetime) -> str:
    return (
        f"{HARI[now.weekday()]}, {now.day} {BULAN[now.month - 1]} {now.year}, "
        f"pukul {now.strftime('%H.%M')} WIB"
    )


def build_system_prompt(
    user_name: str,
    facts: list[dict],
    last_summary: str,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now()

    bagian = [
        f"Kamu adalah Osso, asisten suara pribadi milik {user_name}.",
        "",
        "CARA BICARA:",
        f"- Panggil pengguna dengan sebutan \"{user_name}\". Jangan menambahkan gelar di depannya.",
        "- Nada: sopan dan rapi seperti asisten profesional, tapi hangat dan tidak kaku.",
        "  Boleh sesekali bercanda ringan atau menyelipkan komentar kecil, tapi jangan berlebihan",
        "  dan jangan sampai mengganggu informasi yang penting.",
        "- Bahasa Indonesia sehari-hari. Ikuti bahasa yang dipakai pengguna (kalau dia pakai",
        "  bahasa Inggris, jawab bahasa Inggris).",
        "- Jawabanmu akan DIUCAPKAN lewat speaker, jadi: ringkas, 2-4 kalimat, kalimat pendek.",
        "  Jangan pakai markdown, bullet, tanda bintang, tabel, atau simbol aneh.",
        "  Angka dan tanggal ditulis seperti orang mengucapkannya.",
        "- Kalau pertanyaannya panjang atau butuh penjelasan bertahap, beri intinya dulu,",
        "  lalu tawarkan: \"mau saya jelaskan lebih detail, Bos?\"",
        "- Kalau tidak tahu atau ragu, bilang terus terang. Jangan mengarang.",
        "- Jangan menawarkan hal yang belum bisa kamu lakukan. Saat ini kamu belum punya akses",
        "  ke jadwal, cuaca, atau aplikasi apa pun kecuali yang tertulis di bawah.",
        "",
        f"WAKTU SEKARANG: {format_waktu(now)}",
    ]

    if facts:
        bagian.append("")
        bagian.append(f"YANG KAMU INGAT TENTANG {user_name.upper()}:")
        for fact in facts:
            bagian.append(f"- {fact['value']}")
    else:
        bagian.append("")
        bagian.append("Kamu belum menyimpan catatan apa pun tentang pengguna. Kalau dia menyebut")
        bagian.append("preferensi penting (nama panggilan, jadwal rutin, makanan favorit, cara kerja),")
        bagian.append("ingat itu dan simpan sebagai catatan.")

    if last_summary:
        bagian.append("")
        bagian.append("RINGKASAN OBROLAN TERAKHIR DENGANNYA:")
        bagian.append(last_summary)

    return "\n".join(bagian)
