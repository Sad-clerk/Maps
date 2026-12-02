"""Общие функции работы с каталогом мест и статусами.

Используются несколькими прикладными модулями (каталог, маршруты, отметки, модерация).
"""
from __future__ import annotations

import sqlite3
from typing import Dict, Iterable, Optional

from .config import CATEGORIES, STATUSES
from .db import one
from .routing.planner import Place


def load_catalog(conn: sqlite3.Connection) -> Dict[int, Place]:
    """Активные места в виде объектов алгоритма."""
    rows = conn.execute(
        "SELECT id, name, category, lat, lon, visit_minutes, popularity, status FROM places WHERE is_active = 1"
    ).fetchall()
    return {
        r["id"]: Place(r["id"], r["name"], r["category"], r["lat"], r["lon"],
                       r["visit_minutes"], r["popularity"], r["status"])
        for r in rows
    }


def status_details(conn: sqlite3.Connection, place_ids: Optional[Iterable[int]] = None) -> Dict[int, dict]:
    """Откуда взялся текущий статус места: отметка или решение модератора, дата, подтверждения."""
    sql = """
        SELECT e.place_id, e.status, e.source, e.comment, e.created_at, e.mark_id,
               m.text AS mark_text, u.username AS author,
               (SELECT COUNT(*) FROM confirmations c WHERE c.mark_id = e.mark_id) AS confirmations,
               (SELECT MAX(c.created_at) FROM confirmations c WHERE c.mark_id = e.mark_id) AS last_confirmed_at
        FROM status_events e
        LEFT JOIN marks m ON m.id = e.mark_id
        LEFT JOIN users u ON u.id = m.user_id
        WHERE e.is_active = 1
          AND e.id = (SELECT MAX(e2.id) FROM status_events e2 WHERE e2.place_id = e.place_id AND e2.is_active = 1)
    """
    params: tuple = ()
    if place_ids is not None:
        ids = list(place_ids)
        if not ids:
            return {}
        sql += f" AND e.place_id IN ({','.join('?' * len(ids))})"
        params = tuple(ids)
    result = {}
    for r in conn.execute(sql, params).fetchall():
        result[r["place_id"]] = {
            "status": r["status"],
            "source": r["source"],
            "since": r["created_at"],
            "text": r["mark_text"] if r["source"] == "mark" else r["comment"],
            "author": r["author"],
            "mark_id": r["mark_id"],
            "confirmations": r["confirmations"] or 0,
            "last_confirmed_at": r["last_confirmed_at"],
        }
    return result


def place_to_dict(row: sqlite3.Row, details: Optional[dict] = None) -> dict:
    data = {
        "id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "category_title": CATEGORIES.get(row["category"], row["category"]),
        "lat": row["lat"],
        "lon": row["lon"],
        "visit_minutes": row["visit_minutes"],
        "description": row["description"],
        "address": row["address"],
        "popularity": row["popularity"],
        "status": row["status"],
        "status_title": STATUSES.get(row["status"], row["status"]),
        "status_updated_at": row["status_updated_at"],
        "partner_note": row["partner_note"],
        "source": row["source"],
        "is_active": bool(row["is_active"]),
    }
    data["status_details"] = details
    return data


def recompute_place_status(conn: sqlite3.Connection, place_id: int) -> str:
    """Текущий статус места = последнее активное событие (или «всё в порядке», если их нет)."""
    event = one(
        conn,
        "SELECT status, created_at FROM status_events WHERE place_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (place_id,),
    )
    status = event["status"] if event else "ok"
    updated = event["created_at"] if event else None
    conn.execute("UPDATE places SET status = ?, status_updated_at = ? WHERE id = ?", (status, updated, place_id))
    return status
