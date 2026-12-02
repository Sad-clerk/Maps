"""Модуль «Отметки и статусы»: приём отметок, автоматическая проверка,
подтверждения «всё ещё так», жалобы (UC-12 … UC-15, процесс «Актуализация статуса места»)."""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from ..catalog import recompute_place_status
from ..config import STATUSES, settings
from ..db import get_db, now_iso, one, scalar
from ..schemas import ComplaintBody
from ..security import ROLE_LEVEL, require_active_user, require_user

router = APIRouter(prefix="/api", tags=["Отметки и статусы"])

TEXT_MIN, TEXT_MAX = 5, 1000
DUPLICATE_WINDOW_MINUTES = 10
MARKS_PER_DAY = 20
LINK_PATTERN = re.compile(r"(https?://|www\.|\.ru/|\.com/|t\.me/)", re.IGNORECASE)
# Слова, типичные для рекламного спама. Список можно расширять.
SPAM_WORDS = ("казино", "ставки на спорт", "заработок в интернете", "промокод", "кредит без отказа")

# Допустимые форматы фото: сигнатура файла -> расширение.
IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
)


def _ago(minutes: int = 0, hours: int = 0) -> str:
    moment = datetime.now(timezone.utc) - timedelta(minutes=minutes, hours=hours)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def auto_check(conn: sqlite3.Connection, user_id: int, place_id: int, status: str, text: str) -> Optional[str]:
    """Автоматическая проверка отметки. Возвращает причину отклонения или None."""
    if LINK_PATTERN.search(text):
        return "В отметке есть ссылка. Отметки со ссылками не публикуются."
    lowered = text.casefold()
    if any(word in lowered for word in SPAM_WORDS):
        return "Текст похож на рекламу."
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < 3 or len(set(lowered.replace(" ", ""))) < 3:
        return "Текст не похож на описание места. Напишите, что именно вы увидели."
    duplicate = scalar(
        conn,
        """SELECT COUNT(*) FROM marks
           WHERE user_id = ? AND place_id = ? AND status = ? AND state IN ('published', 'pending')
             AND created_at > ?""",
        (user_id, place_id, status, _ago(minutes=DUPLICATE_WINDOW_MINUTES)),
    )
    if duplicate:
        return "Вы только что оставили такую же отметку об этом месте."
    today = scalar(conn, "SELECT COUNT(*) FROM marks WHERE user_id = ? AND created_at > ?",
                   (user_id, _ago(hours=24)))
    if today >= MARKS_PER_DAY:
        return f"Слишком много отметок за сутки (не больше {MARKS_PER_DAY})."
    return None


def needs_review(user: sqlite3.Row, current_status: str, new_status: str) -> bool:
    """Нужна ли проверка модератором перед публикацией.

    Проверяются отметки, которые меняют статус места (например, «закрыто» у открытого места):
    от них зависит, попадёт ли место в маршруты. Отметки, подтверждающие текущий статус,
    и отметки модераторов и администраторов публикуются сразу.
    """
    if not settings.premoderation:
        return False
    if ROLE_LEVEL[user["role"]] >= ROLE_LEVEL["moderator"]:
        return False
    return new_status != current_status


def apply_mark_status(conn: sqlite3.Connection, place_id: int, status: str, mark_id: int,
                      actor_id: int, created: str) -> str:
    conn.execute(
        """INSERT INTO status_events (place_id, status, source, mark_id, actor_id, created_at)
           VALUES (?, ?, 'mark', ?, ?, ?)""",
        (place_id, status, mark_id, actor_id, created),
    )
    return recompute_place_status(conn, place_id)


def _detect_image(data: bytes) -> Optional[str]:
    for signature, extension in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return extension
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def marks_for_place(conn: sqlite3.Connection, place_id: int, user: Optional[sqlite3.Row]) -> List[dict]:
    """Опубликованные отметки о месте, новые сверху."""
    user_id = user["id"] if user else 0
    rows = conn.execute(
        """SELECT m.*, u.username,
                  (SELECT COUNT(*) FROM confirmations c WHERE c.mark_id = m.id) AS confirmations,
                  (SELECT COUNT(*) FROM confirmations c WHERE c.mark_id = m.id AND c.user_id = ?) AS confirmed_by_me,
                  (SELECT COUNT(*) FROM complaints k WHERE k.mark_id = m.id AND k.user_id = ?) AS reported_by_me,
                  (SELECT COUNT(*) FROM complaints k WHERE k.mark_id = m.id AND k.state = 'open') AS open_complaints
           FROM marks m JOIN users u ON u.id = m.user_id
           WHERE m.place_id = ? AND m.state = 'published'
           ORDER BY m.id DESC LIMIT 50""",
        (user_id, user_id, place_id),
    ).fetchall()
    current = one(
        conn,
        "SELECT mark_id FROM status_events WHERE place_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (place_id,),
    )
    current_mark = current["mark_id"] if current else None
    return [mark_to_dict(r, user_id, current_mark) for r in rows]


def mark_to_dict(row: sqlite3.Row, user_id: int = 0, current_mark: Optional[int] = None) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "place_id": row["place_id"],
        "status": row["status"],
        "status_title": STATUSES[row["status"]],
        "text": row["text"],
        "photo_url": f"/uploads/{row['photo_file']}" if row["photo_file"] else None,
        "state": row["state"],
        "reject_reason": row["reject_reason"],
        "created_at": row["created_at"],
        "author": row["username"] if "username" in keys else None,
        "is_mine": row["user_id"] == user_id,
        "confirmations": row["confirmations"] if "confirmations" in keys else 0,
        "confirmed_by_me": bool(row["confirmed_by_me"]) if "confirmed_by_me" in keys else False,
        "reported_by_me": bool(row["reported_by_me"]) if "reported_by_me" in keys else False,
        "under_review": bool(row["open_complaints"]) if "open_complaints" in keys else False,
        "is_current": current_mark is not None and row["id"] == current_mark,
    }


@router.post("/places/{place_id}/marks", status_code=201, summary="Оставить отметку о месте")
def create_mark(
    place_id: int,
    status: str = Form(...),
    text: str = Form(...),
    photo: Optional[UploadFile] = File(default=None),
    conn: sqlite3.Connection = Depends(get_db),
    user: sqlite3.Row = Depends(require_active_user),
):
    place = one(conn, "SELECT id, status FROM places WHERE id = ? AND is_active = 1", (place_id,))
    if place is None:
        raise HTTPException(status_code=404, detail="Место не найдено.")
    if status not in STATUSES:
        raise HTTPException(status_code=400, detail="Выберите статус: всё в порядке, ремонт или закрыто.")
    text = " ".join(text.split())
    if not TEXT_MIN <= len(text) <= TEXT_MAX:
        raise HTTPException(status_code=400,
                            detail=f"Текст отметки: от {TEXT_MIN} до {TEXT_MAX} символов.")

    photo_file = None
    photo_bytes = None
    if photo is not None and photo.filename:
        photo_bytes = photo.file.read(settings.max_photo_bytes + 1)
        if len(photo_bytes) > settings.max_photo_bytes:
            raise HTTPException(status_code=413,
                                detail=f"Фото больше {settings.max_photo_bytes // (1024 * 1024)} МБ.")
        extension = _detect_image(photo_bytes)
        if extension is None:
            raise HTTPException(status_code=400, detail="Фото должно быть в формате JPEG, PNG или WebP.")
        photo_file = f"{uuid.uuid4().hex}.{extension}"

    reason = auto_check(conn, user["id"], place_id, status, text)
    if reason:
        state = "rejected"
        photo_file = None  # фото отклонённой отметки не сохраняем
    elif needs_review(user, place["status"], status):
        state = "pending"
    else:
        state = "published"

    created = now_iso()
    cursor = conn.execute(
        """INSERT INTO marks (place_id, user_id, status, text, photo_file, state, reject_reason, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (place_id, user["id"], status, text, photo_file, state, reason, created),
    )
    mark_id = cursor.lastrowid

    place_status = None
    if state in ("published", "pending") and photo_file and photo_bytes is not None:
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        (settings.upload_dir / photo_file).write_bytes(photo_bytes)
    if state == "published":
        # Опубликованная отметка сразу обновляет статус места в каталоге.
        place_status = apply_mark_status(conn, place_id, status, mark_id, user["id"], created)
    conn.commit()

    row = one(conn, "SELECT m.*, u.username FROM marks m JOIN users u ON u.id = m.user_id WHERE m.id = ?",
              (mark_id,))
    return {"mark": mark_to_dict(row, user["id"]), "place_status": place_status}


def _published_mark(conn: sqlite3.Connection, mark_id: int) -> sqlite3.Row:
    mark = one(conn, "SELECT * FROM marks WHERE id = ? AND state = 'published'", (mark_id,))
    if mark is None:
        raise HTTPException(status_code=404, detail="Отметка не найдена или уже снята.")
    return mark


@router.post("/marks/{mark_id}/confirm", summary="Подтвердить статус «всё ещё так»")
def confirm_mark(mark_id: int, conn: sqlite3.Connection = Depends(get_db),
                 user: sqlite3.Row = Depends(require_active_user)):
    mark = _published_mark(conn, mark_id)
    if mark["user_id"] == user["id"]:
        raise HTTPException(status_code=400, detail="Свою отметку подтвердить нельзя.")
    conn.execute(
        "INSERT OR IGNORE INTO confirmations (mark_id, user_id, created_at) VALUES (?, ?, ?)",
        (mark_id, user["id"], now_iso()),
    )
    conn.commit()
    return {"confirmations": scalar(conn, "SELECT COUNT(*) FROM confirmations WHERE mark_id = ?", (mark_id,))}


@router.post("/marks/{mark_id}/complaints", status_code=201, summary="Пожаловаться на отметку")
def complain(mark_id: int, body: ComplaintBody, conn: sqlite3.Connection = Depends(get_db),
             user: sqlite3.Row = Depends(require_active_user)):
    mark = _published_mark(conn, mark_id)
    if mark["user_id"] == user["id"]:
        raise HTTPException(status_code=400, detail="На свою отметку пожаловаться нельзя.")
    if one(conn, "SELECT id FROM complaints WHERE mark_id = ? AND user_id = ?", (mark_id, user["id"])):
        raise HTTPException(status_code=409, detail="Вы уже пожаловались на эту отметку.")
    conn.execute(
        "INSERT INTO complaints (mark_id, user_id, reason, state, created_at) VALUES (?, ?, ?, 'open', ?)",
        (mark_id, user["id"], body.reason.strip(), now_iso()),
    )
    conn.commit()
    # Отметка остаётся видимой, но попадает в очередь модератора.
    return {"ok": True}


@router.get("/marks/mine", summary="Мои отметки, включая отклонённые")
def my_marks(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(require_user)):
    rows = conn.execute(
        """SELECT m.*, u.username, p.name AS place_name,
                  (SELECT COUNT(*) FROM confirmations c WHERE c.mark_id = m.id) AS confirmations
           FROM marks m JOIN users u ON u.id = m.user_id JOIN places p ON p.id = m.place_id
           WHERE m.user_id = ? ORDER BY m.id DESC LIMIT 100""",
        (user["id"],),
    ).fetchall()
    result = []
    for r in rows:
        item = mark_to_dict(r, user["id"])
        item["place_name"] = r["place_name"]
        result.append(item)
    return result
