"""Начальное наполнение базы: каталог мест Москвы и учётные записи для проверки.

Выполняется при запуске сервера. Если данные уже есть, ничего не меняет.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import List

from .config import CATEGORIES, in_city, settings
from .db import connect, now_iso, scalar
from .security import hash_password

# Учётные записи для локальной проверки ролей. Перед публикацией сервиса в интернете
# их нужно удалить или сменить пароли (или запустить с SEED_DEMO_USERS=0).
DEMO_USERS = [
    ("admin", "admin123", "admin"),
    ("moderator", "moder123", "moderator"),
    ("user", "user123", "user"),
]


def _read_places(path: Path) -> List[dict]:
    if not path.exists():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    valid = []
    for item in items:
        if item.get("category") not in CATEGORIES:
            raise ValueError(f"{path.name}: неизвестная категория у места «{item.get('name')}»")
        if not in_city(float(item["lat"]), float(item["lon"])):
            raise ValueError(f"{path.name}: место «{item.get('name')}» за пределами Москвы")
        valid.append(item)
    return valid


def _insert_places(conn: sqlite3.Connection, items: List[dict], source: str) -> int:
    now = now_iso()
    for item in items:
        conn.execute(
            """INSERT INTO places (name, category, lat, lon, visit_minutes, description, address, popularity,
                                   partner_note, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (item["name"], item["category"], float(item["lat"]), float(item["lon"]),
             int(item.get("visit_minutes", 10)), item.get("description", ""), item.get("address", ""),
             int(item.get("popularity", 2)), item.get("partner_note", ""), source, now, now),
        )
    return len(items)


def _missing(conn: sqlite3.Connection, items: List[dict]) -> List[dict]:
    """Места из файла, которых ещё нет в базе (совпадение по названию и точке в пределах ~100 м)."""
    existing = {}
    for row in conn.execute("SELECT name, lat, lon FROM places").fetchall():
        existing.setdefault(row["name"].casefold(), []).append((row["lat"], row["lon"]))
    result = []
    for item in items:
        points = existing.get(item["name"].casefold(), [])
        lat, lon = float(item["lat"]), float(item["lon"])
        if any(abs(lat - a) < 0.001 and abs(lon - b) < 0.0016 for a, b in points):
            continue
        result.append(item)
    return result


def seed() -> None:
    conn = connect()
    try:
        if scalar(conn, "SELECT COUNT(*) FROM places") == 0:
            _insert_places(conn, _read_places(settings.data_dir / "places.json"), "seed")
            # Данные партнёров (музеи, парки, кафе, отели) — необязательный файл того же формата.
            _insert_places(conn, _read_places(settings.data_dir / "partners.json"), "partner")
        else:
            # Каталог в data/places.json пополнился — добавляем в существующую базу недостающие места.
            # Места, которые администратор убрал из каталога, остаются в базе и не возвращаются.
            _insert_places(conn, _missing(conn, _read_places(settings.data_dir / "places.json")), "seed")
        if settings.seed_demo_users and scalar(conn, "SELECT COUNT(*) FROM users") == 0:
            for username, password, role in DEMO_USERS:
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                    (username, hash_password(password), role, now_iso()),
                )
        conn.commit()
    finally:
        conn.close()
