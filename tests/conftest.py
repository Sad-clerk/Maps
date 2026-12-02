"""Общая настройка тестов: отдельная база на каждый тест, без обращений в интернет."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Должно быть задано до импорта backend: настройки читаются при импорте.
os.environ["ROUTING_PROVIDERS"] = "offline"
os.environ["NOMINATIM_URL"] = "http://127.0.0.1:9/search"   # заведомо недоступный адрес
os.environ.setdefault("DATABASE_PATH", str(ROOT / "instance" / "pytest-import.sqlite3"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.config import settings  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    """Приложение с чистой базой и стартовым каталогом."""
    settings.database_path = tmp_path / "test.sqlite3"
    settings.upload_dir = tmp_path / "uploads"
    from backend.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def auth(client, username, password):
    """Входит в систему и возвращает заголовок авторизации."""
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def register(client, username, password="secret12"):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def place_id(client, name):
    for place in client.get("/api/places").json():
        if place["name"] == name:
            return place["id"]
    raise AssertionError(f"Нет места «{name}»")
