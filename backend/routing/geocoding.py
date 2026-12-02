"""Поиск точки по адресу или названию (для точек А и Б).

Сначала ищем в собственном каталоге мест, затем — в Nominatim (OpenStreetMap).
Правила Nominatim: не чаще одного запроса в секунду и с указанием приложения,
поэтому ответы кешируются, а между запросами выдерживается пауза.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Dict, List, Tuple

from ..config import CITY_BOUNDS, in_city
from .http import HttpError, get_json

log = logging.getLogger("walks.maps")

_COORDS = re.compile(r"^\s*(-?\d{1,2}(?:[.,]\d+)?)\s*[;, ]\s*(-?\d{1,3}(?:[.,]\d+)?)\s*$")


def parse_coordinates(query: str):
    """«55.7539, 37.6208» -> (55.7539, 37.6208) или None."""
    match = _COORDS.match(query)
    if not match:
        return None
    lat = float(match.group(1).replace(",", "."))
    lon = float(match.group(2).replace(",", "."))
    return lat, lon


class Geocoder:
    def __init__(self, url: str, client_id: str, timeout: float = 5.0) -> None:
        self.url = url
        self.client_id = client_id
        self.timeout = timeout
        self._cache: Dict[str, List[dict]] = {}
        self._lock = threading.Lock()
        self._last_call = 0.0

    def search(self, query: str, limit: int = 5) -> Tuple[List[dict], bool]:
        """Возвращает (результаты, удалось_ли_связаться_с_сервисом)."""
        key = query.casefold().strip()
        if key in self._cache:
            return self._cache[key], True

        b = CITY_BOUNDS
        params = {
            "q": f"{query}, Москва",
            "format": "jsonv2",
            "limit": limit,
            "countrycodes": "ru",
            "accept-language": "ru",
            "viewbox": f"{b['west']},{b['north']},{b['east']},{b['south']}",
            "bounded": 1,
        }
        with self._lock:
            wait = 1.0 - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                raw = get_json(self.url, self.client_id, self.timeout, params=params)
            except HttpError as exc:
                log.warning("Поиск адреса (Nominatim) недоступен: %s", exc)
                return [], False
            finally:
                self._last_call = time.monotonic()

        results: List[dict] = []
        for item in raw if isinstance(raw, list) else []:
            try:
                lat, lon = float(item["lat"]), float(item["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if not in_city(lat, lon):
                continue
            name = str(item.get("display_name") or query)
            # Убираем хвост «…, Москва, Центральный федеральный округ, Россия».
            short = ", ".join(part.strip() for part in name.split(",")[:3])
            results.append({"name": short, "lat": lat, "lon": lon, "source": "osm"})
        self._cache[key] = results
        return results, True
