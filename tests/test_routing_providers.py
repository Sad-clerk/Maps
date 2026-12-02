"""Тесты работы с картографическими сервисами.

Настоящие Valhalla и OSRM в тестах не вызываются: вместо них поднимается локальный
HTTP-сервер, который отвечает в том же формате.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.routing.geo import haversine_km
from backend.routing.planner import Place, PlanParams, Point
from backend.routing.providers import (OfflineProvider, OsrmProvider, RouteResult, RoutingService,
                                       ValhallaProvider, decode_polyline)
from backend.routing.service import build


def encode_polyline(points, precision=6):
    factor = 10 ** precision
    result, prev_lat, prev_lon = [], 0, 0
    for lat, lon in points:
        ilat, ilon = round(lat * factor), round(lon * factor)
        for delta in (ilat - prev_lat, ilon - prev_lon):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                result.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            result.append(chr(value + 63))
        prev_lat, prev_lon = ilat, ilon
    return "".join(result)


class FakeMaps(BaseHTTPRequestHandler):
    """Отвечает как Valhalla (POST /route) и как OSRM (GET /route/v1/<профиль>/…)."""

    fail = False
    calls = []

    def log_message(self, *args):
        pass

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        FakeMaps.calls.append("valhalla")
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if FakeMaps.fail:
            return self._send(503, {"error": "перегрузка"})
        assert request["costing"] == "pedestrian"
        points = [(loc["lat"], loc["lon"]) for loc in request["locations"]]
        legs = []
        for a, b in zip(points, points[1:]):
            middle = ((a[0] + b[0]) / 2 + 0.0005, (a[1] + b[1]) / 2)
            legs.append({
                "summary": {"length": round(haversine_km(*a, *b) * 1.4, 3)},
                "shape": encode_polyline([a, middle, b]),
            })
        self._send(200, {"trip": {"legs": legs, "summary": {"length": sum(l["summary"]["length"] for l in legs)}}})

    def do_GET(self):
        FakeMaps.calls.append("osrm")
        coords = self.path.split("/route/v1/")[1].split("/", 1)[1].split("?")[0]
        points = [tuple(map(float, pair.split(","))) for pair in coords.split(";")]   # lon, lat
        legs = [{"distance": haversine_km(a[1], a[0], b[1], b[0]) * 1300} for a, b in zip(points, points[1:])]
        self._send(200, {
            "code": "Ok",
            "routes": [{"legs": legs, "geometry": {"type": "LineString", "coordinates": [list(p) for p in points]}}],
        })


@pytest.fixture()
def fake_maps():
    FakeMaps.fail = False
    FakeMaps.calls = []
    server = HTTPServer(("127.0.0.1", 0), FakeMaps)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


POINTS = [(55.7600, 37.6200), (55.7650, 37.6300), (55.7700, 37.6250)]


def test_decode_polyline_reference_example():
    # Пример из описания формата (точность 1e-5).
    decoded = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
    assert decoded == [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]]


def test_polyline_roundtrip_with_precision_six():
    assert decode_polyline(encode_polyline(POINTS), 6) == [list(p) for p in POINTS]


def test_valhalla_provider_parses_route(fake_maps):
    result = ValhallaProvider(f"{fake_maps}/route", "test", 3).route(POINTS)
    assert result.source == "valhalla"
    assert len(result.leg_km) == 2
    assert result.distance_km == pytest.approx(sum(result.leg_km))
    assert result.geometry[0] == list(POINTS[0]) and result.geometry[-1] == list(POINTS[-1])
    assert len(result.geometry) == 5   # общая точка двух отрезков не дублируется


def test_osrm_provider_parses_route(fake_maps):
    result = OsrmProvider(fake_maps, "test", 3).route(POINTS)
    assert result.source == "osrm"
    assert len(result.leg_km) == 2
    assert result.geometry == [list(p) for p in POINTS]   # координаты переведены в порядок [lat, lon]
    straight = haversine_km(*POINTS[0], *POINTS[1])
    assert result.leg_km[0] == pytest.approx(straight * 1.3, rel=1e-3)


def make_service(fake_maps, cooldown=60.0):
    return RoutingService(
        [ValhallaProvider(f"{fake_maps}/route", "test", 3), OsrmProvider(fake_maps, "test", 3)],
        OfflineProvider(1.3), cooldown,
    )


def test_service_falls_back_to_next_provider_and_remembers_failure(fake_maps):
    service = make_service(fake_maps)
    FakeMaps.fail = True
    assert service.route(POINTS).source == "osrm"
    assert FakeMaps.calls == ["valhalla", "osrm"]
    # Упавший сервис какое-то время не опрашивается.
    other = [(55.75, 37.60), (55.76, 37.61)]
    assert service.route(other).source == "osrm"
    assert FakeMaps.calls == ["valhalla", "osrm", "osrm"]


def test_service_caches_identical_requests(fake_maps):
    service = make_service(fake_maps)
    first = service.route(POINTS)
    second = service.route(POINTS)
    assert first is second
    assert FakeMaps.calls == ["valhalla"]


def test_service_goes_offline_when_nothing_answers():
    dead = "http://127.0.0.1:9"
    service = RoutingService(
        [ValhallaProvider(f"{dead}/route", "test", 0.5), OsrmProvider(dead, "test", 0.5)],
        OfflineProvider(1.3),
    )
    result = service.route(POINTS)
    assert result.source == "offline"
    assert result.geometry == [list(p) for p in POINTS]
    assert result.leg_km[0] == pytest.approx(haversine_km(*POINTS[0], *POINTS[1]) * 1.3)


def test_service_skips_external_calls_after_deadline(fake_maps):
    service = make_service(fake_maps)
    result = service.route(POINTS, deadline=time.monotonic() - 1)
    assert result.source == "offline"
    assert FakeMaps.calls == []


def test_same_point_route_is_zero():
    service = RoutingService([], OfflineProvider(1.3))
    assert service.route([(55.76, 37.62), (55.76, 37.62)]).distance_km == 0


# ---------- сборка вариантов с «настоящими» путями ----------

class LongerRoads:
    """Провайдер, у которого улицы в 1,7 раза длиннее прямой (алгоритм рассчитывал на 1,3)."""

    name = "valhalla"

    def route(self, points):
        legs = [haversine_km(*a, *b) * 1.7 for a, b in zip(points, points[1:])]
        return RouteResult(sum(legs), legs, [list(p) for p in points], self.name)


def small_catalog():
    catalog = {}
    for index in range(1, 26):
        row, col = divmod(index - 1, 5)
        catalog[index] = Place(index, f"Место {index}", ["park", "architecture", "embankment"][index % 3],
                               55.7600 + (row - 2) * 0.0027, 37.6200 + (col - 2) * 0.0048, 10)
    return catalog


def test_build_keeps_variants_within_limit_when_roads_are_longer():
    params = PlanParams(start=Point(55.76, 37.62), end=None, limit_mode="time", limit_value=90,
                        approx=False, speed_kmh=5.0)
    service = RoutingService([LongerRoads()], OfflineProvider(1.3))
    result = build(params, small_catalog(), service)
    assert result.status == "ok"
    assert result.routing_source == "valhalla"
    for variant in result.variants:
        assert variant.total_minutes <= 90 * 1.05 + 1e-6, variant.kind


def test_build_reports_limit_exceeded_using_real_distances():
    # Кольцо через два угловых места — около 3,4 км по прямой.
    # По оценке (×1,3, ≈4,4 км) оно помещается в 5 км, по реальным дорогам (×1,7, ≈5,8 км) — нет.
    catalog = small_catalog()
    params = PlanParams(start=Point(55.76, 37.62), end=None, limit_mode="distance", limit_value=5.0,
                        approx=False, speed_kmh=5.0, must_ids=[1, 25])
    offline = build(params, catalog, RoutingService([], OfflineProvider(1.3)))
    assert offline.status == "ok"
    real = build(params, catalog, RoutingService([LongerRoads()], OfflineProvider(1.3)))
    assert real.status == "limit_exceeded"
    assert any(s.type == "increase_limit" for s in real.outcome.suggestions)
