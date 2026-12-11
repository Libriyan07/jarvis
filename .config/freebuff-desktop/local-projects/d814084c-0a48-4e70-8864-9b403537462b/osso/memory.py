"""Memori Osso di SQLite: riwayat pesan, fakta tentang pengguna, ringkasan sesi."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime
from pathlib import Path


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Memory:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self) -> None:
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                turns INTEGER DEFAULT 0,
                summary TEXT
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id)
            );
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL UNIQUE,
                value TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
            """
        )
        self._db.commit()

    # -- sesi -------------------------------------------------------------
    def start_session(self) -> str:
        session_id = uuid.uuid4().hex[:12]
        self._db.execute(
            "INSERT INTO sessions (id, started_at) VALUES (?, ?)", (session_id, _now())
        )
        self._db.commit()
        return session_id

    def end_session(self, session_id: str, summary: str, turns: int) -> None:
        self._db.execute(
            "UPDATE sessions SET ended_at = ?, summary = ?, turns = ? WHERE id = ?",
            (_now(), summary.strip(), turns, session_id),
        )
        self._db.commit()

    def last_summary(self) -> str:
        row = self._db.execute(
            "SELECT summary FROM sessions WHERE summary IS NOT NULL AND summary != '' "
            "ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return row["summary"] if row else ""

    # -- pesan ------------------------------------------------------------
    def add_message(self, session_id: str, role: str, content: str) -> None:
        self._db.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, _now()),
        )
        self._db.commit()

    def recent_messages(self, session_id: str, limit: int = 20) -> list[dict]:
        rows = self._db.execute(
            "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def transcript(self, session_id: str) -> str:
        rows = self._db.execute(
            "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
        label = {"user": "Bos", "assistant": "Osso"}
        return "\n".join(f"{label.get(r['role'], r['role'])}: {r['content']}" for r in rows)

    # -- fakta ------------------------------------------------------------
    def set_fact(self, key: str, value: str) -> None:
        stamp = _now()
        self._db.execute(
            "INSERT INTO facts (key, value, created_at, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, stamp, stamp),
        )
        self._db.commit()

    def remember(self, text: str) -> str:
        """Simpan catatan bebas. Kuncinya potongan awal teks supaya bisa diperbarui."""
        text = " ".join(text.split())
        key = text.lower()[:50]
        self.set_fact(key, text)
        return text

    def forget(self, keyword: str) -> int:
        cur = self._db.execute(
            "DELETE FROM facts WHERE key LIKE ? OR value LIKE ?",
            (f"%{keyword.lower()}%", f"%{keyword}%"),
        )
        self._db.commit()
        return cur.rowcount

    def facts(self, limit: int = 40) -> list[dict]:
        rows = self._db.execute(
            "SELECT key, value FROM facts ORDER BY updated_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [{"key": r["key"], "value": r["value"]} for r in reversed(rows)]

    def stats(self) -> dict:
        sessions = self._db.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]
        messages = self._db.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]
        facts = self._db.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"]
        return {"sessions": sessions, "messages": messages, "facts": facts}

    def close(self) -> None:
        self._db.close()
