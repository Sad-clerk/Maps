"""Пароли, сессии и проверка ролей.

Пароли хранятся только в виде хеша PBKDF2-SHA256 с солью. Сессия — случайный
токен: клиент хранит сам токен, сервер — только его SHA-256.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from typing import Callable, Optional

from fastapi import Depends, Header, HTTPException

from .config import settings
from .db import get_db, iso_after, now_iso, one

PBKDF2_ITERATIONS = 200_000
ROLE_LEVEL = {"user": 1, "moderator": 2, "admin": 3}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (_token_hash(token), user_id, now_iso(), iso_after(settings.session_days)),
    )
    return token


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def _extract_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def public_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "is_blocked": bool(row["is_blocked"]),
    }


def optional_user(
    authorization: Optional[str] = Header(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> Optional[sqlite3.Row]:
    """Текущий пользователь или None, если запрос без входа (гость)."""
    token = _extract_token(authorization)
    if not token:
        return None
    return one(
        conn,
        """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ? AND s.expires_at > ?""",
        (_token_hash(token), now_iso()),
    )


def require_user(user: Optional[sqlite3.Row] = Depends(optional_user)) -> sqlite3.Row:
    if user is None:
        raise HTTPException(status_code=401, detail="Войдите в систему, чтобы выполнить это действие.")
    return user


def require_active_user(user: sqlite3.Row = Depends(require_user)) -> sqlite3.Row:
    """Вошедший и не заблокированный пользователь (для отметок, подтверждений, жалоб)."""
    if user["is_blocked"]:
        raise HTTPException(status_code=403, detail="Аккаунт заблокирован модератором: отметки и жалобы недоступны.")
    return user


def require_role(role: str) -> Callable:
    """Роль не ниже указанной: администратор наследует права модератора."""

    def dependency(user: sqlite3.Row = Depends(require_user)) -> sqlite3.Row:
        if ROLE_LEVEL[user["role"]] < ROLE_LEVEL[role]:
            raise HTTPException(status_code=403, detail="Недостаточно прав для этого действия.")
        return user

    return dependency


require_moderator = require_role("moderator")
require_admin = require_role("admin")
