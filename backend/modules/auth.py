"""Модуль «Авторизация и профили»: регистрация, вход, определение роли (UC-11)."""
from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException

from ..db import get_db, now_iso, one
from ..schemas import Credentials, LoginBody
from ..security import (_extract_token, create_session, delete_session, hash_password,
                        public_user, require_user, verify_password)

router = APIRouter(prefix="/api/auth", tags=["Авторизация и профили"])


@router.post("/register", status_code=201, summary="Регистрация")
def register(body: Credentials, conn: sqlite3.Connection = Depends(get_db)):
    if one(conn, "SELECT id FROM users WHERE username = ?", (body.username,)):
        raise HTTPException(status_code=409, detail="Такой логин уже занят.")
    cursor = conn.execute(
        "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, 'user', ?)",
        (body.username, hash_password(body.password), now_iso()),
    )
    token = create_session(conn, cursor.lastrowid)
    conn.commit()
    user = one(conn, "SELECT * FROM users WHERE id = ?", (cursor.lastrowid,))
    return {"token": token, "user": public_user(user)}


@router.post("/login", summary="Вход по логину и паролю")
def login(body: LoginBody, conn: sqlite3.Connection = Depends(get_db)):
    user = one(conn, "SELECT * FROM users WHERE username = ?", (body.username,))
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Неверный логин или пароль.")
    token = create_session(conn, user["id"])
    conn.commit()
    # Роль определяется системой после входа и открывает доступные функции.
    return {"token": token, "user": public_user(user)}


@router.post("/logout", summary="Выход")
def logout(authorization: Optional[str] = Header(default=None),
           conn: sqlite3.Connection = Depends(get_db)):
    token = _extract_token(authorization)
    if token:
        delete_session(conn, token)
        conn.commit()
    return {"ok": True}


@router.get("/me", summary="Профиль текущего пользователя")
def me(user: sqlite3.Row = Depends(require_user), conn: sqlite3.Connection = Depends(get_db)):
    marks = one(
        conn,
        """SELECT COUNT(*) AS total,
                  SUM(state = 'published') AS published,
                  SUM(state = 'rejected') AS rejected,
                  SUM(state = 'removed') AS removed
           FROM marks WHERE user_id = ?""",
        (user["id"],),
    )
    walks = one(conn, "SELECT COUNT(*) AS total FROM walks WHERE user_id = ?", (user["id"],))
    profile = public_user(user)
    profile.update({
        "created_at": user["created_at"],
        "marks_total": marks["total"] or 0,
        "marks_published": marks["published"] or 0,
        "marks_rejected": marks["rejected"] or 0,
        "marks_removed": marks["removed"] or 0,
        "walks_total": walks["total"] or 0,
    })
    return profile
