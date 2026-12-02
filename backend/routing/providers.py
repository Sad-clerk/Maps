"""Картографический сервис (OSM): пешеходные пути между точками.

Поддерживаются два открытых сервиса на данных OpenStreetMap — Valhalla и OSRM.
Если ни один не отвечает, расстояние оценивается по координатам (режим offline),
а на карте рисуются прямые отрезки. Интерфейс сообщает об этом пользователю.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .geo import haversine_km
from .http import HttpError, get_json

log = logging.getLogger("walks.maps")

LatLon = Tuple[float, float]


class RoutingError(Exception):
    """Провайдер не смог построить путь.

    transient=True — сбой самого сервиса (нет сети, таймаут, перегрузка): его стоит
    какое-то время не опрашивать. transient=False — сервис работает, но не смог
    построить именно этот путь (например, точка в реке).
    """

    def __init__(self, message: str, transient: bool = True) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass
class RouteResult:
    distance_km: float            # длина всего пути
    leg_km: List[float]           # длина каждого отрезка между соседними точками
    geometry: List[List[float]]   # линия для карты: [[lat, lon], ...]
    source: str                   # valhalla | osrm | offline


def _http_json(url: str, payload: Optional[dict], timeout: float, client_id: str) -> dict:
    try:
        return get_json(url, client_id, timeout, payload=payload)
    except HttpError as exc:
        status = exc.status
        # 4xx (кроме 429) — сервис жив, но этот запрос выполнить не может.
        transient = status is None or status >= 500 or status == 429
        raise RoutingError(str(exc), transient=transient) from exc


def decode_polyline(encoded: str, precision: int = 6) -> List[List[float]]:
    """Расшифровывает закодированную ломаную (Valhalla отдаёт точность 1e-6)."""
    factor = float(10 ** precision)
    points: List[List[float]] = []
    index = lat = lon = 0
    length = len(encoded)
    while index < length:
        deltas = []
        for _ in range(2):
            result = shift = 0
            while True:
                if index >= length:
                    raise RoutingError("Повреждённая геометрия маршрута", transient=False)
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else (result >> 1))
        lat += deltas[0]
        lon += deltas[1]
        points.append([lat / factor, lon / factor])
    return points


class ValhallaProvider:
    name = "valhalla"

    def __init__(self, url: str, client_id: str, timeout: float) -> None:
        self.url = url
        self.client_id = client_id
        self.timeout = timeout

    def route(self, points: Sequence[LatLon]) -> RouteResult:
        payload = {
            "locations": [{"lat": lat, "lon": lon, "type": "break"} for lat, lon in points],
            "costing": "pedestrian",
            "units": "kilometers",
            "shape_format": "polyline6",
        }
        data = _http_json(self.url, payload, self.timeout, self.client_id)
        try:
            legs = data["trip"]["legs"]
            leg_km = [float(leg["summary"]["length"]) for leg in legs]
            geometry: List[List[float]] = []
            for leg in legs:
                part = decode_polyline(leg["shape"], 6)
                if geometry and part and geometry[-1] == part[0]:
                    part = part[1:]
                geometry.extend(part)
        except (KeyError, TypeError, ValueError) as exc:
            raise RoutingError(f"Неожиданный ответ Valhalla: {exc}", transient=False) from exc
        if len(leg_km) != len(points) - 1 or not geometry:
            raise RoutingError("Valhalla вернул неполный маршрут", transient=False)
        return RouteResult(sum(leg_km), leg_km, geometry, self.name)


class OsrmProvider:
    name = "osrm"

    def __init__(self, url: str, client_id: str, timeout: float) -> None:
        self.url = url.rstrip("/")
        self.client_id = client_id
        self.timeout = timeout

    def route(self, points: Sequence[LatLon]) -> RouteResult:
        coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
        # У публичного сервера FOSSGIS профиль задаётся адресом сервера (routed-foot),
        # а в пути запроса принято писать driving — так и делаем.
        url = f"{self.url}/route/v1/driving/{coords}?overview=full&geometries=geojson&steps=false"
        data = _http_json(url, None, self.timeout, self.client_id)
        try:
            if data.get("code") != "Ok":
                raise RoutingError(f"OSRM: {data.get('code')}", transient=False)
            route = data["routes"][0]
            leg_km = [float(leg["distance"]) / 1000.0 for leg in route["legs"]]
            geometry = [[float(lat), float(lon)] for lon, lat in route["geometry"]["coordinates"]]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RoutingError(f"Неожиданный ответ OSRM: {exc}", transient=False) from exc
        if len(leg_km) != len(points) - 1 or not geometry:
            raise RoutingError("OSRM вернул неполный маршрут", transient=False)
        return RouteResult(sum(leg_km), leg_km, geometry, self.name)


class OfflineProvider:
    """Запасной расчёт без интернета: прямая × коэффициент извилистости улиц."""

    name = "offline"

    def __init__(self, detour_factor: float) -> None:
        self.detour_factor = detour_factor

    def route(self, points: Sequence[LatLon]) -> RouteResult:
        leg_km = [
            haversine_km(a[0], a[1], b[0], b[1]) * self.detour_factor
            for a, b in zip(points, points[1:])
        ]
        geometry = [[lat, lon] for lat, lon in points]
        return RouteResult(sum(leg_km), leg_km, geometry, self.name)


class RoutingService:
    """Перебирает провайдеров по порядку, кеширует ответы и не ждёт упавший сервис."""

    def __init__(self, providers: Sequence, offline: OfflineProvider, cooldown: float = 60.0,
                 cache_size: int = 256) -> None:
        self.providers = list(providers)
        self.offline = offline
        self.cooldown = cooldown
        self._down_until: Dict[str, float] = {}
        self._cache: "OrderedDict[tuple, RouteResult]" = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def route(self, points: Sequence[LatLon], deadline: Optional[float] = None) -> RouteResult:
        """Путь через точки по порядку. deadline — момент time.monotonic(), после
        которого внешние сервисы уже не опрашиваются (чтобы уложиться в 10 секунд)."""
        points = [(round(lat, 6), round(lon, 6)) for lat, lon in points]
        if len(points) < 2:
            return RouteResult(0.0, [], [list(p) for p in points], "offline")
        if all(p == points[0] for p in points):
            return RouteResult(0.0, [0.0] * (len(points) - 1), [list(points[0])], "offline")

        key = tuple(points)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        for provider in self.providers:
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                break
            if self._down_until.get(provider.name, 0.0) > now:
                continue
            try:
                result = provider.route(points)
            except RoutingError as exc:
                log.warning("Картографический сервис %s: %s — пробую следующий", provider.name, exc)
                if exc.transient:
                    self._down_until[provider.name] = time.monotonic() + self.cooldown
                continue
            with self._lock:
                self._cache[key] = result
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
            return result

        log.warning("Пешеходные пути недоступны — расстояние оценено по прямой")
        return self.offline.route(points)


def build_routing_service(settings) -> RoutingService:
    providers = []
    for name in settings.routing_providers:
        if name == "valhalla":
            providers.append(ValhallaProvider(settings.valhalla_url, settings.client_id, settings.routing_timeout))
        elif name == "osrm":
            providers.append(OsrmProvider(settings.osrm_url, settings.client_id, settings.routing_timeout))
        # «offline» и неизвестные имена пропускаем: offline используется всегда как запасной
    return RoutingService(providers, OfflineProvider(settings.detour_factor), settings.provider_cooldown)
