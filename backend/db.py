"""Подключение к базе данных SQLite и общие помощники."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

from .config import settings

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def now_iso() -> str:
    """Текущее время в UTC, формат ISO 8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_after(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def connect() -> sqlite3.Connection:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(settings.database_path), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db() -> Iterator[sqlite3.Connection]:
    """Зависимость FastAPI: одно соединение на запрос.

    Изменения фиксируются явно (conn.commit()) в обработчиках, которые пишут данные.
    """
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    """Создаёт таблицы (если их ещё нет) и папку для фотографий."""
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.commit()
        _migrate(conn)
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Обновляет базу, созданную прошлой версией сервиса, не теряя данных."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'marks'").fetchone()
    if row and "'pending'" not in row[0]:
        # Добавилось состояние отметки «на проверке у модератора». Ограничение CHECK в SQLite
        # не меняется на месте, поэтому таблица пересоздаётся (рекомендованный способ SQLite).
        schema = SCHEMA_FILE.read_text(encoding="utf-8")
        start = schema.index("CREATE TABLE IF NOT EXISTS marks (")
        create = schema[start:schema.index(");", start) + 2].replace(
            "CREATE TABLE IF NOT EXISTS marks (", "CREATE TABLE marks_new (")
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN")
            conn.execute(create)
            conn.execute("INSERT INTO marks_new SELECT * FROM marks")
            conn.execute("DROP TABLE marks")
            conn.execute("ALTER TABLE marks_new RENAME TO marks")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_marks_place ON marks(place_id, created_at)")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")


def one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
    return conn.execute(sql, params).fetchone()


def scalar(conn: sqlite3.Connection, sql: str, params: tuple = ()):
    row = conn.execute(sql, params).fetchone()
    return row[0] if row else None
