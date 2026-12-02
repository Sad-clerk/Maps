"""Модуль «Администрирование»: управление каталогом мест, роли пользователей
и статистика сервиса (UC-19, UC-20). Доступно только администратору."""
from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from ..catalog import place_to_dict, status_details
from ..db import get_db, now_iso, one, scalar
from ..schemas import PlaceBody, RoleBody
from ..security import public_user, require_admin

router = APIRouter(prefix="/api/admin", tags=["Администрирование"])

# Целевые значения из таблицы 1 отчёта.
TARGETS = {
    "places": 100,            # мест в каталоге, не менее
    "variants": 3,            # вариантов маршрута на запрос
    "build_seconds": 10,      # построение маршрута, не более
    "testers": 30,            # участников тестирования, не менее
    "marks": 50,              # отметок о местах, не менее
    "fit_share": 0.60,        # доля маршрутов с оценкой «подходящий», не менее
    "chosen_share": 0.50,     # доля запросов, после которых выбран вариант, не менее
    "time_deviation": 0.15,   # отклонение расчётного времени от фактического, не более
}


# ---------- каталог ----------

@router.get("/places", summary="Все места, включая скрытые")
def all_places(conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_admin)):
    rows = conn.execute("SELECT * FROM places ORDER BY is_active DESC, name COLLATE NOCASE").fetchall()
    details = status_details(conn)
    return [place_to_dict(r, details.get(r["id"])) for r in rows]


@router.post("/places", status_code=201, summary="Добавить место")
def create_place(body: PlaceBody, conn: sqlite3.Connection = Depends(get_db),
                 _: sqlite3.Row = Depends(require_admin)):
    now = now_iso()
    cursor = conn.execute(
        """INSERT INTO places (name, category, lat, lon, visit_minutes, description, address, popularity,
                               partner_note, source, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'admin', ?, ?)""",
        (body.name.strip(), body.category, body.lat, body.lon, body.visit_minutes, body.description.strip(),
         body.address.strip(), body.popularity, body.partner_note.strip(), now, now),
    )
    conn.commit()
    return place_to_dict(one(conn, "SELECT * FROM places WHERE id = ?", (cursor.lastrowid,)))


@router.put("/places/{place_id}", summary="Изменить место")
def update_place(place_id: int, body: PlaceBody, conn: sqlite3.Connection = Depends(get_db),
                 _: sqlite3.Row = Depends(require_admin)):
    if one(conn, "SELECT id FROM places WHERE id = ?", (place_id,)) is None:
        raise HTTPException(status_code=404, detail="Место не найдено.")
    conn.execute(
        """UPDATE places SET name = ?, category = ?, lat = ?, lon = ?, visit_minutes = ?, description = ?,
                             address = ?, popularity = ?, partner_note = ?, updated_at = ?
           WHERE id = ?""",
        (body.name.strip(), body.category, body.lat, body.lon, body.visit_minutes, body.description.strip(),
         body.address.strip(), body.popularity, body.partner_note.strip(), now_iso(), place_id),
    )
    conn.commit()
    row = one(conn, "SELECT * FROM places WHERE id = ?", (place_id,))
    return place_to_dict(row, status_details(conn, [place_id]).get(place_id))


@router.delete("/places/{place_id}", summary="Убрать место из каталога")
def delete_place(place_id: int, conn: sqlite3.Connection = Depends(get_db),
                 _: sqlite3.Row = Depends(require_admin)):
    """Место скрывается, а не стирается: его отметки и история статусов сохраняются."""
    if one(conn, "SELECT id FROM places WHERE id = ?", (place_id,)) is None:
        raise HTTPException(status_code=404, detail="Место не найдено.")
    conn.execute("UPDATE places SET is_active = 0, updated_at = ? WHERE id = ?", (now_iso(), place_id))
    conn.commit()
    return {"ok": True}


@router.post("/places/{place_id}/restore", summary="Вернуть место в каталог")
def restore_place(place_id: int, conn: sqlite3.Connection = Depends(get_db),
                  _: sqlite3.Row = Depends(require_admin)):
    if one(conn, "SELECT id FROM places WHERE id = ?", (place_id,)) is None:
        raise HTTPException(status_code=404, detail="Место не найдено.")
    conn.execute("UPDATE places SET is_active = 1, updated_at = ? WHERE id = ?", (now_iso(), place_id))
    conn.commit()
    return {"ok": True}


# ---------- пользователи ----------

@router.get("/users", summary="Пользователи и роли")
def list_users(conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_admin)):
    rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
    result = []
    for row in rows:
        item = public_user(row)
        item["created_at"] = row["created_at"]
        result.append(item)
    return result


@router.put("/users/{user_id}/role", summary="Назначить роль")
def set_role(user_id: int, body: RoleBody, conn: sqlite3.Connection = Depends(get_db),
             admin: sqlite3.Row = Depends(require_admin)):
    target = one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
    if target is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден.")
    if target["id"] == admin["id"] and body.role != "admin":
        raise HTTPException(status_code=400, detail="Нельзя снять роль администратора с самого себя.")
    conn.execute("UPDATE users SET role = ? WHERE id = ?", (body.role, user_id))
    conn.commit()
    return {"ok": True, "role": body.role}


# ---------- статистика ----------

def _share(part, total):
    return round(part / total, 3) if total else None


@router.get("/stats", summary="Показатели сервиса (таблица 1 отчёта)")
def stats(conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_admin)):
    places_total = scalar(conn, "SELECT COUNT(*) FROM places WHERE is_active = 1")
    by_category = {r["category"]: r["n"] for r in conn.execute(
        "SELECT category, COUNT(*) AS n FROM places WHERE is_active = 1 GROUP BY category")}
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM places WHERE is_active = 1 GROUP BY status")}

    requests_total = scalar(conn, "SELECT COUNT(*) FROM route_requests")
    requests_ok = scalar(conn, "SELECT COUNT(*) FROM route_requests WHERE status = 'ok'")
    requests_exceeded = scalar(conn, "SELECT COUNT(*) FROM route_requests WHERE status = 'limit_exceeded'")
    requests_chosen = scalar(conn, "SELECT COUNT(*) FROM route_requests WHERE chosen_kind IS NOT NULL")
    build = one(conn, "SELECT AVG(build_ms) AS avg_ms, MAX(build_ms) AS max_ms FROM route_requests")
    within_target = scalar(conn, "SELECT COUNT(*) FROM route_requests WHERE build_ms <= ?",
                           (TARGETS["build_seconds"] * 1000,))
    three_variants = 0
    for row in conn.execute("SELECT variants_json FROM route_requests WHERE status = 'ok'"):
        if len(json.loads(row["variants_json"])) >= TARGETS["variants"]:
            three_variants += 1
    sources = {r["routing_source"] or "—": r["n"] for r in conn.execute(
        "SELECT routing_source, COUNT(*) AS n FROM route_requests WHERE status = 'ok' GROUP BY routing_source")}
    chosen_kinds = {r["chosen_kind"]: r["n"] for r in conn.execute(
        "SELECT chosen_kind, COUNT(*) AS n FROM route_requests WHERE chosen_kind IS NOT NULL GROUP BY chosen_kind")}

    walks_total = scalar(conn, "SELECT COUNT(*) FROM walks")
    walks_finished = scalar(conn, "SELECT COUNT(*) FROM walks WHERE finished_at IS NOT NULL")
    rated = scalar(conn, "SELECT COUNT(*) FROM walks WHERE rating IS NOT NULL")
    fit = scalar(conn, "SELECT COUNT(*) FROM walks WHERE rating = 'fit'")
    deviation = scalar(
        conn,
        """SELECT AVG(ABS(actual_minutes - est_total_minutes) * 1.0 / est_total_minutes)
           FROM walks WHERE actual_minutes IS NOT NULL AND est_total_minutes > 0""",
    )

    marks_published = scalar(conn, "SELECT COUNT(*) FROM marks WHERE state = 'published'")
    marks_rejected = scalar(conn, "SELECT COUNT(*) FROM marks WHERE state = 'rejected' AND moderated_by IS NULL")
    marks_rejected_by_moderator = scalar(
        conn, "SELECT COUNT(*) FROM marks WHERE state = 'rejected' AND moderated_by IS NOT NULL")
    marks_pending = scalar(conn, "SELECT COUNT(*) FROM marks WHERE state = 'pending'")
    marks_removed = scalar(conn, "SELECT COUNT(*) FROM marks WHERE state = 'removed'")
    confirmations = scalar(conn, "SELECT COUNT(*) FROM confirmations")
    complaints_open = scalar(conn, "SELECT COUNT(*) FROM complaints WHERE state = 'open'")

    users_total = scalar(conn, "SELECT COUNT(*) FROM users")
    users_blocked = scalar(conn, "SELECT COUNT(*) FROM users WHERE is_blocked = 1")
    # Участники тестирования — зарегистрированные пользователи, которые строили маршруты или оставляли отметки.
    testers = scalar(
        conn,
        """SELECT COUNT(*) FROM users u
           WHERE EXISTS (SELECT 1 FROM route_requests r WHERE r.user_id = u.id)
              OR EXISTS (SELECT 1 FROM marks m WHERE m.user_id = u.id)""",
    )

    return {
        "targets": TARGETS,
        "catalog": {"places": places_total, "by_category": by_category, "by_status": by_status},
        "requests": {
            "total": requests_total,
            "ok": requests_ok,
            "limit_exceeded": requests_exceeded,
            "chosen": requests_chosen,
            "chosen_share": _share(requests_chosen, requests_ok),
            "three_variants_share": _share(three_variants, requests_ok),
            "avg_build_ms": round(build["avg_ms"]) if build["avg_ms"] is not None else None,
            "max_build_ms": build["max_ms"],
            "within_target_share": _share(within_target, requests_total),
            "routing_sources": sources,
            "chosen_kinds": chosen_kinds,
        },
        "walks": {
            "total": walks_total,
            "finished": walks_finished,
            "rated": rated,
            "fit": fit,
            "fit_share": _share(fit, rated),
            "time_deviation": round(deviation, 3) if deviation is not None else None,
        },
        "marks": {
            "published": marks_published,
            "rejected": marks_rejected,
            "rejected_by_moderator": marks_rejected_by_moderator,
            "pending": marks_pending,
            "removed": marks_removed,
            "confirmations": confirmations,
            "complaints_open": complaints_open,
        },
        "users": {"total": users_total, "blocked": users_blocked, "testers": testers},
    }
