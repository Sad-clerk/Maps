"""Общий HTTP-клиент для обращений к картографическим сервисам OpenStreetMap.

Используется httpx: он берёт корневые сертификаты из пакета certifi и не зависит
от настроек сертификатов и прокси Windows, из-за которых встроенный urllib
иногда не может подключиться к серверам маршрутизации.
"""
from __future__ import annotations

import logging
import threading
from typing import Optional

import httpx

log = logging.getLogger("walks.maps")

_client: Optional[httpx.Client] = None
_lock = threading.Lock()


class HttpError(Exception):
    def __init__(self, message: str, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


def client(client_id: str) -> httpx.Client:
    global _client
    with _lock:
        if _client is None:
            _client = httpx.Client(
                headers={
                    "User-Agent": f"{client_id}/1.0 (educational city walks project)",
                    "Accept": "application/json",
                },
                follow_redirects=True,
            )
        return _client


def get_json(url: str, client_id: str, timeout: float, params: Optional[dict] = None,
             payload: Optional[dict] = None):
    """GET (или POST, если передан payload) и разбор JSON. Любая ошибка — HttpError."""
    try:
        http = client(client_id)
        if payload is not None:
            response = http.post(url, json=payload, params=params, timeout=timeout)
        else:
            response = http.get(url, params=params, timeout=timeout)
    except httpx.TimeoutException as exc:
        raise HttpError(f"нет ответа за {timeout:g} с") from exc
    except httpx.HTTPError as exc:
        raise HttpError(f"{type(exc).__name__}: {exc}") from exc
    if response.status_code >= 400:
        raise HttpError(f"HTTP {response.status_code}", response.status_code)
    try:
        return response.json()
    except ValueError as exc:
        raise HttpError("ответ не является JSON") from exc
