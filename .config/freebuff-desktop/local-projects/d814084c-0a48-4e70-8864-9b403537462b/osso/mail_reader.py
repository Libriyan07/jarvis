"""Pembaca email masuk Osso (read-only).

Hanya membaca, tidak mengubah status unread, tidak menghapus email.
Konfigurasi lewat .env: OSSO_GMAIL_USER dan OSSO_GMAIL_APP_PASSWORD.
"""

from __future__ import annotations

import email
import imaplib
import os
from email.header import decode_header
from email.utils import parseaddr


def _decode_header(value: str) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    out = []
    for text, enc in parts:
        if isinstance(text, bytes):
            out.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(text))
    return " ".join(out).strip()


def unread_count() -> int | None:
    """Kembalikan jumlah email UNSEEN, atau None jika tidak terkonfigurasi/gagal."""
    user = (os.getenv("OSSO_GMAIL_USER") or "").strip()
    password = (os.getenv("OSSO_GMAIL_APP_PASSWORD") or "").strip()
    if not user or not password:
        return None
    try:
        with imaplib.IMAP4_SSL("imap.gmail.com", 993) as mail:
            mail.login(user, password)
            mail.select("INBOX", readonly=True)
            status, data = mail.search(None, "UNSEEN")
            if status != "OK" or not data or not data[0]:
                return 0
            return len(data[0].split())
    except Exception:
        return None


def read_unread() -> str:
    """Ambil ringkasan maksimal 3 email belum dibaca (UNSEEN)."""
    user = (os.getenv("OSSO_GMAIL_USER") or "").strip()
    password = (os.getenv("OSSO_GMAIL_APP_PASSWORD") or "").strip()
    if not user or not password:
        return "Akun email belum dihubungkan di pengaturan, Bos."

    try:
        with imaplib.IMAP4_SSL("imap.gmail.com", 993) as mail:
            mail.login(user, password)
            mail.select("INBOX", readonly=True)
            status, data = mail.search(None, "UNSEEN")
            if status != "OK" or not data or not data[0]:
                return "Tidak ada email belum dibaca, Bos."

            ids = data[0].split()
            total = len(ids)
            latest = ids[-3:]
            latest.reverse()

            items = []
            for num in latest:
                status, msg_data = mail.fetch(num, "(RFC822)")
                if status != "OK" or not msg_data:
                    continue
                raw = None
                for part in msg_data:
                    if isinstance(part, tuple):
                        raw = part[1]
                        break
                if not raw:
                    continue
                msg = email.message_from_bytes(raw)
                sender_name, sender_addr = parseaddr(_decode_header(msg.get("From", "")))
                sender = sender_name or sender_addr or "pengirim tidak dikenal"
                subject = _decode_header(msg.get("Subject", "")) or "(tanpa subjek)"
                items.append(f"dari {sender}, tentang {subject}")

            if not items:
                return "Tidak ada email belum dibaca, Bos."

            if total == 1:
                return f"Ada 1 email belum dibaca, Bos. {items[0]}."
            ringkas = ". ".join(
                f"{i + 1}. {it}" for i, it in enumerate(items)
            )
            return f"Ada {total} email belum dibaca, Bos. {ringkas}."
    except Exception:
        return "Maaf Bos, email tidak bisa dibaca sekarang."