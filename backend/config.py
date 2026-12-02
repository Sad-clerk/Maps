"""Настройки сервиса.

Значения берутся из переменных окружения или из файла .env в корне проекта.
Все параметры имеют значения по умолчанию, поэтому для локального запуска
файл .env не обязателен.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    """Читает строки вида KEY=VALUE и кладёт их в окружение (не затирая уже заданные)."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(BASE_DIR / ".env")


def _str(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


class Settings:
    def __init__(self) -> None:
        # --- веб-сервер ---
        self.host = _str("HOST", "127.0.0.1")
        self.port = _int("PORT", 8000)

        # --- хранение данных ---
        self.database_path = Path(_str("DATABASE_PATH", str(BASE_DIR / "instance" / "walks.sqlite3")))
        self.upload_dir = Path(_str("UPLOAD_DIR", str(BASE_DIR / "uploads")))
        self.data_dir = BASE_DIR / "data"
        self.frontend_dir = BASE_DIR / "frontend"
        self.max_photo_bytes = _int("MAX_PHOTO_MB", 5) * 1024 * 1024

        # --- картографический сервис (OSM) ---
        # Порядок провайдеров пешеходных путей. Если ни один не ответил,
        # расстояния считаются по координатам (режим offline).
        self.routing_providers = [
            p.strip().lower() for p in _str("ROUTING_PROVIDERS", "osrm,valhalla").split(",") if p.strip()
        ]
        self.valhalla_url = _str("VALHALLA_URL", "https://valhalla1.openstreetmap.de/route")
        self.osrm_url = _str("OSRM_URL", "https://routing.openstreetmap.de/routed-foot")
        self.nominatim_url = _str("NOMINATIM_URL", "https://nominatim.openstreetmap.org/search")
        self.client_id = _str("CLIENT_ID", "city-walks-student-project")
        self.routing_timeout = _float("ROUTING_TIMEOUT", 4.0)      # секунд на один запрос
        self.routing_deadline = _float("ROUTING_DEADLINE", 7.0)    # секунд на все запросы одного построения
        self.provider_cooldown = _float("PROVIDER_COOLDOWN", 60.0)  # пауза после сбоя провайдера

        # --- алгоритм ---
        # Во сколько раз путь по улицам длиннее прямой (используется при подборе мест).
        self.detour_factor = _float("DETOUR_FACTOR", 1.3)
        self.max_stops = _int("MAX_STOPS", 12)

        # --- учётные записи ---
        self.session_days = _int("SESSION_DAYS", 30)
        self.seed_demo_users = _str("SEED_DEMO_USERS", "1") == "1"
        # Премодерация: отметка, меняющая статус места, ждёт решения модератора.
        # 0 — публиковать сразу после автоматической проверки (как в первой версии).
        self.premoderation = _str("PREMODERATION", "1") == "1"


settings = Settings()

# Границы первой версии сервиса: Москва.
CITY_NAME = "Москва"
CITY_CENTER = (55.7539, 37.6208)
CITY_BOUNDS = {"south": 55.48, "north": 56.02, "west": 37.25, "east": 37.98}

CATEGORIES = {
    "park": "Парки и скверы",
    "architecture": "Архитектура",
    "embankment": "Набережные и виды",
    "museum": "Музеи",
    "food": "Кафе и еда",
}

STATUSES = {
    "ok": "Всё в порядке",
    "repair": "Ремонт",
    "closed": "Закрыто",
}

# Темп ходьбы, км/ч.
PACES = {"calm": 4.0, "normal": 5.0, "fast": 6.0}
PACE_TITLES = {"calm": "Спокойный", "normal": "Обычный", "fast": "Быстрый"}


def in_city(lat: float, lon: float) -> bool:
    b = CITY_BOUNDS
    return b["south"] <= lat <= b["north"] and b["west"] <= lon <= b["east"]
