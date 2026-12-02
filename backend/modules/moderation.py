"""Модуль «Модерация»: проверка отметок и жалоб, блокировка авторов,
ручное изменение статуса места (UC-16 … UC-18). Доступно модератору и администратору."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query

from ..catalog import recompute_place_status
from ..config import STATUSES
from ..db import get_db, now_iso, one
from ..schemas import BlockBody, PlaceStatusBody, ResolveBody, ReviewBody
from ..security import ROLE_LEVEL, require_moderator
from .marks import apply_mark_status

router = APIRouter(prefix="/api/moderation", tags=["Модерация"])


def _author(conn: sqlite3.Connection, user_id: int) -> dict:
    row = one(
        conn,
        """SELECT u.id, u.username, u.role, u.is_blocked,
                  (SELECT COUNT(*) FROM marks m WHERE m.user_id = u.id AND m.state = 'removed') AS removed_marks,
                  (SELECT COUNT(*) FROM marks m WHERE m.user_id = u.id AND m.state = 'published') AS published_marks
           FROM users u WHERE u.id = ?""",
        (user_id,),
    )
    return {
        "id": row["id"], "username": row["username"], "role": row["role"],
        "is_blocked": bool(row["is_blocked"]),
        "removed_marks": row["removed_marks"], "published_marks": row["published_marks"],
    }


def _mark_card(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "status": row["status"],
        "status_title": STATUSES[row["status"]],
        "text": row["text"],
        "photo_url": f"/uploads/{row['photo_file']}" if row["photo_file"] else None,
        "state": row["state"],
        "reject_reason": row["reject_reason"],
        "created_at": row["created_at"],
        "place": {"id": row["place_id"], "name": row["place_name"], "status": row["place_status"]},
        "author": _author(conn, row["user_id"]),
        "confirmations": row["confirmations"],
    }


MARK_SELECT = """
    SELECT m.*, p.name AS place_name, p.status AS place_status,
           (SELECT COUNT(*) FROM confirmations c WHERE c.mark_id = m.id) AS confirmations
    FROM marks m JOIN places p ON p.id = m.place_id
"""


@router.get("/pending", summary="Отметки, меняющие статус места, — ждут проверки")
def pending(conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_moderator)):
    rows = conn.execute(MARK_SELECT + " WHERE m.state = 'pending' ORDER BY m.id").fetchall()
    return [_mark_card(conn, row) for row in rows]


@router.post("/marks/{mark_id}/review", summary="Одобрить или отклонить отметку на проверке")
def review(mark_id: int, body: ReviewBody, conn: sqlite3.Connection = Depends(get_db),
           moderator: sqlite3.Row = Depends(require_moderator)):
    mark = one(conn, "SELECT * FROM marks WHERE id = ?", (mark_id,))
    if mark is None:
        raise HTTPException(status_code=404, detail="Отметка не найдена.")
    if mark["state"] != "pending":
        raise HTTPException(status_code=409, detail="Эта отметка уже проверена.")
    now = now_iso()
    if body.action == "approve":
        conn.execute("UPDATE marks SET state = 'published', moderated_by = ?, moderated_at = ? WHERE id = ?",
                     (moderator["id"], now, mark_id))
        # Статус места меняется в момент одобрения: событие датируется временем отметки.
        apply_mark_status(conn, mark["place_id"], mark["status"], mark_id, mark["user_id"], mark["created_at"])
    else:
        reason = body.reason.strip() or "Не подтверждена модератором"
        conn.execute(
            """UPDATE marks SET state = 'rejected', reject_reason = ?, moderated_by = ?, moderated_at = ?
               WHERE id = ?""",
            (f"Отклонена модератором: {reason}", moderator["id"], now, mark_id),
        )
    if body.block_author:
        _set_blocked(conn, mark["user_id"], True, "Недостоверные отметки", moderator)
    conn.commit()
    place = one(conn, "SELECT status FROM places WHERE id = ?", (mark["place_id"],))
    return {"ok": True, "place_status": place["status"]}


@router.get("/queue", summary="Очередь: отметки с открытыми жалобами")
def queue(conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_moderator)):
    rows = conn.execute(
        MARK_SELECT + """
        WHERE m.state = 'published'
          AND EXISTS (SELECT 1 FROM complaints k WHERE k.mark_id = m.id AND k.state = 'open')
        ORDER BY m.id"""
    ).fetchall()
    result = []
    for row in rows:
        card = _mark_card(conn, row)
        card["complaints"] = [
            {"id": k["id"], "reason": k["reason"], "created_at": k["created_at"], "user": k["username"]}
            for k in conn.execute(
                """SELECT k.*, u.username FROM complaints k JOIN users u ON u.id = k.user_id
                   WHERE k.mark_id = ? AND k.state = 'open' ORDER BY k.id""",
                (row["id"],),
            ).fetchall()
        ]
        result.append(card)
    return result


@router.get("/marks", summary="Последние отметки (все состояния)")
def recent_marks(limit: int = Query(default=50, ge=1, le=200),
                 conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_moderator)):
    rows = conn.execute(MARK_SELECT + " ORDER BY m.id DESC LIMIT ?", (limit,)).fetchall()
    return [_mark_card(conn, row) for row in rows]


def _remove_mark(conn: sqlite3.Connection, mark: sqlite3.Row, moderator_id: int) -> None:
    now = now_iso()
    conn.execute("UPDATE marks SET state = 'removed', moderated_by = ?, moderated_at = ? WHERE id = ?",
                 (moderator_id, now, mark["id"]))
    # Событие статуса от снятой отметки перестаёт действовать — статус места пересчитывается.
    conn.execute("UPDATE status_events SET is_active = 0 WHERE mark_id = ?", (mark["id"],))
    recompute_place_status(conn, mark["place_id"])


def _set_blocked(conn: sqlite3.Connection, user_id: int, blocked: bool, reason: str, actor: sqlite3.Row) -> None:
    target = one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
    if target is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден.")
    if ROLE_LEVEL[target["role"]] >= ROLE_LEVEL[actor["role"]]:
        raise HTTPException(status_code=403, detail="Нельзя блокировать пользователя с такой же или более высокой ролью.")
    conn.execute("UPDATE users SET is_blocked = ?, blocked_reason = ? WHERE id = ?",
                 (1 if blocked else 0, reason if blocked else None, user_id))


@router.post("/marks/{mark_id}/resolve", summary="Решение по отметке: снять или оставить")
def resolve(mark_id: int, body: ResolveBody, conn: sqlite3.Connection = Depends(get_db),
            moderator: sqlite3.Row = Depends(require_moderator)):
    mark = one(conn, "SELECT * FROM marks WHERE id = ?", (mark_id,))
    if mark is None:
        raise HTTPException(status_code=404, detail="Отметка не найдена.")
    if mark["state"] != "published":
        raise HTTPException(status_code=409, detail="Отметка уже снята или была отклонена.")
    now = now_iso()
    if body.action == "remove":
        _remove_mark(conn, mark, moderator["id"])
        complaint_state = "accepted"
    else:
        conn.execute("UPDATE marks SET moderated_by = ?, moderated_at = ? WHERE id = ?",
                     (moderator["id"], now, mark_id))
        complaint_state = "declined"
    conn.execute(
        "UPDATE complaints SET state = ?, resolved_by = ?, resolved_at = ? WHERE mark_id = ? AND state = 'open'",
        (complaint_state, moderator["id"], now, mark_id),
    )
    if body.block_author:
        _set_blocked(conn, mark["user_id"], True, "Недостоверные отметки", moderator)
    conn.commit()
    place = one(conn, "SELECT status FROM places WHERE id = ?", (mark["place_id"],))
    return {"ok": True, "place_status": place["status"]}


@router.put("/places/{place_id}/status", summary="Изменить статус места вручную")
def set_place_status(place_id: int, body: PlaceStatusBody, conn: sqlite3.Connection = Depends(get_db),
                     moderator: sqlite3.Row = Depends(require_moderator)):
    if one(conn, "SELECT id FROM places WHERE id = ? AND is_active = 1", (place_id,)) is None:
        raise HTTPException(status_code=404, detail="Место не найдено.")
    conn.execute(
        """INSERT INTO status_events (place_id, status, source, actor_id, comment, created_at)
           VALUES (?, ?, 'moderator', ?, ?, ?)""",
        (place_id, body.status, moderator["id"], body.comment.strip(), now_iso()),
    )
    status = recompute_place_status(conn, place_id)
    conn.commit()
    return {"ok": True, "status": status}


@router.get("/users", summary="Авторы отметок и заблокированные пользователи")
def users(conn: sqlite3.Connection = Depends(get_db), _: sqlite3.Row = Depends(require_moderator)):
    rows = conn.execute(
        """SELECT u.id FROM users u
           WHERE u.is_blocked = 1 OR EXISTS (SELECT 1 FROM marks m WHERE m.user_id = u.id)
           ORDER BY u.is_blocked DESC, u.username COLLATE NOCASE"""
    ).fetchall()
    return [_author(conn, row["id"]) for row in rows]


@router.post("/users/{user_id}/block", summary="Заблокировать или разблокировать автора")
def block_user(user_id: int, body: BlockBody, conn: sqlite3.Connection = Depends(get_db),
               moderator: sqlite3.Row = Depends(require_moderator)):
    _set_blocked(conn, user_id, body.blocked, body.reason.strip() or "Решение модератора", moderator)
    conn.commit()
    return {"ok": True, "blocked": body.blocked}
