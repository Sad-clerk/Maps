"""Запуск сервиса городских прогулок.

    python run.py               — запустить сервер и открыть сайт в браузере
    python run.py --no-browser  — не открывать браузер
    python run.py --reload      — перезапускать сервер при изменении кода (для разработки)
    python run.py --check-maps  — проверить связь с картографическими сервисами и выйти
"""
from __future__ import annotations

import logging
import sys
import threading
import webbrowser

import uvicorn

from backend.config import settings


def check_maps() -> None:
    """Пробует каждый сервис пешеходных путей и поиск адреса, печатает результат."""
    from backend.routing.geocoding import Geocoder
    from backend.routing.providers import OsrmProvider, RoutingError, ValhallaProvider

    points = [(55.7558, 37.6173), (55.7312, 37.6034)]   # Красная площадь → Парк Горького
    providers = {
        "osrm": OsrmProvider(settings.osrm_url, settings.client_id, 10),
        "valhalla": ValhallaProvider(settings.valhalla_url, settings.client_id, 10),
    }
    print("Проверка картографических сервисов (Красная площадь → Парк Горького)")
    for name, provider in providers.items():
        try:
            result = provider.route(points)
            print(f"  {name:9} OK: {result.distance_km:.2f} км, точек на линии: {len(result.geometry)}")
        except RoutingError as exc:
            print(f"  {name:9} ОШИБКА: {exc}")
    found, reachable = Geocoder(settings.nominatim_url, settings.client_id).search("Тверская улица", 1)
    print(f"  {'nominatim':9} " + ("OK" if reachable else "ОШИБКА: сервис не ответил"))
    print(f"Порядок провайдеров в настройках: {', '.join(settings.routing_providers)}")


def main() -> None:
    if "--check-maps" in sys.argv:
        check_maps()
        return
    # Сообщения о недоступности картографических сервисов видны в окне сервера.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    url = f"http://{settings.host}:{settings.port}"
    print("Сервис городских прогулок")
    print(f"  Сайт:             {url}")
    print(f"  Документация API: {url}/api/docs")
    print("  Остановить:       Ctrl+C")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload="--reload" in sys.argv,
    )


if __name__ == "__main__":
    main()
