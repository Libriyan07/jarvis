"""Penutup sesi: ringkas obrolan supaya Osso mengingatnya lain waktu."""

from __future__ import annotations

from .brain import Brain, BrainError
from .memory import Memory


def summarize_session(
    memory: Memory, session_id: str, brain: Brain, turns: int, demo: bool = False
) -> None:
    if turns == 0 or demo:
        # Sesi demo tidak diringkas: isinya jawaban palsu dan akan mengotori memori asli.
        memory.end_session(session_id, "", turns)
        return
    transcript = memory.transcript(session_id)
    system = (
        "Kamu merangkum obrolan agar asisten bisa mengingatnya lain waktu. "
        "Tulis 2 sampai 4 poin pendek dalam bahasa Indonesia berisi hal yang layak diingat: "
        "preferensi, rencana, keputusan, atau informasi pribadi yang disebut pengguna. "
        "Tanpa pembuka, tanpa markdown, tanpa basa-basi."
    )
    try:
        summary = brain.chat(system, [{"role": "user", "content": transcript[:6000]}])
    except BrainError:
        summary = transcript[:400]
    memory.end_session(session_id, summary, turns)
    print("\n[memori] ringkasan sesi disimpan:")
    for line in summary.splitlines():
        if line.strip():
            print(f"  {line.strip()}")
