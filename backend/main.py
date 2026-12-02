"""Веб-сервер сервиса городских прогулок.

Отдаёт клиентскую часть (папка frontend) и API прикладных модулей:
авторизация, построение маршрутов, каталог мест, отметки, модерация, администрирование.
Документация API открывается по адресу /api/docs.
"""
from __future__ import annotations

import mimetypes

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import init_db
from .modules import admin, auth, marks, moderation, places, routes
from .routing.finish import load_stations
from .routing.geocoding import Geocoder
from .routing.providers import build_routing_service
from .seed import seed

# В Windows тип файлов .js иногда записан в реестре как text/plain, и тогда браузер
# отказывается выполнять скрипты-модули. Задаём типы явно.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")

# Понятные сообщения для стандартных ошибок проверки полей.
FIELD_MESSAGES = {
    "username": "Логин: от 3 до 30 символов — буквы, цифры, точка, дефис или подчёркивание.",
    "password": "Пароль: не короче 6 символов.",
    "reason": "Опишите причину: от 3 до 500 символов.",
    "name": "Название: от 2 до 120 символов.",
    "visit_minutes": "Время осмотра: от 0 до 240 минут.",
    "popularity": "Известность места: от 1 до 3.",
    "lat": "Широта должна быть числом.",
    "lon": "Долгота должна быть числом.",
    "value": "Укажите длину прогулки числом.",
    "must_place_ids": "Обязательных мест может быть не больше 10.",
    "optional_place_ids": "Мест «по пути» может быть не больше 20.",
    "actual_minutes": "Фактическое время: от 1 минуты до 24 часов.",
    "q": "Введите не меньше двух символов.",
}


def create_app() -> FastAPI:
    init_db()
    seed()

    app = FastAPI(
        title="Сервис городских прогулок",
        description="Пешеходные маршруты по Москве под время или километры, места и интересы.",
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.routing = build_routing_service(settings)
    app.state.geocoder = Geocoder(settings.nominatim_url, settings.client_id)
    app.state.metro = load_stations(settings.data_dir / "metro_stations.json")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        messages = []
        for error in exc.errors():
            field = str(error["loc"][-1]) if error.get("loc") else ""
            text = str(error.get("msg", ""))
            if error.get("type") == "value_error":
                text = text.replace("Value error, ", "")
            else:
                text = FIELD_MESSAGES.get(field, f"Проверьте поле «{field}».")
            if text not in messages:
                messages.append(text)
        return JSONResponse(status_code=422, content={"detail": " ".join(messages)})

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if not request.url.path.startswith("/api/"):
            # При локальной разработке браузер всегда проверяет, не изменились ли файлы интерфейса.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.get("/api/health", tags=["Служебное"], summary="Проверка, что сервер работает")
    def health():
        return {"status": "ok", "routing_providers": settings.routing_providers}

    for module in (auth, routes, places, marks, moderation, admin):
        app.include_router(module.router)

    app.mount("/uploads", StaticFiles(directory=str(settings.upload_dir)), name="uploads")
    app.mount("/", StaticFiles(directory=str(settings.frontend_dir), html=True), name="frontend")
    return app


app = create_app()
