"""Где закончить прогулку: кольцо, точка Б, ближайшее подходящее метро или «без разницы».

Для финиша «до метро» алгоритм сам выбирает станцию: пробует несколько станций
рядом с тем местом, куда естественно уводит прогулка, и рядом с точкой А,
и берёт ту, с которой маршрут лучше всего заполняет лимит.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .geo import haversine_km
from .planner import Place, PlanOutcome, PlanParams, Point, plan

FINISH_TYPES = ("loop", "metro", "point", "any")
FINISH_TITLES = {
    "loop": "Кольцевой маршрут",
    "metro": "До метро",
    "point": "До точки Б",
    "any": "Без разницы",
}
MAX_METRO_CANDIDATES = 8


def load_stations(path: Path) -> List[Point]:
    if not path.exists():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    return [Point(float(i["lat"]), float(i["lon"]), f"м. {i['name']}") for i in items]


def _nearest(stations: Sequence[Point], lat: float, lon: float, count: int) -> List[Point]:
    return sorted(stations, key=lambda s: haversine_km(lat, lon, s.lat, s.lon))[:count]


def _score(params: PlanParams, outcome: PlanOutcome) -> Tuple:
    """Чем больше, тем лучше: маршрут построен, лимит заполнен, мест больше."""
    if outcome.status != "ok" or not outcome.variants:
        return (0, 0.0, 0)
    best_fill, best_stops = 0.0, 0
    for v in outcome.variants:
        used = v.est_walk_minutes + v.visit_minutes if params.limit_mode == "time" else v.est_distance_km
        fill = min(used / params.limit_value, 1.0)
        if (round(fill * 20), len(v.stops)) > (round(best_fill * 20), best_stops):
            best_fill, best_stops = fill, len(v.stops)
    return (1, round(best_fill * 20), best_stops)


def choose_metro(params: PlanParams, catalog: Dict[int, Place],
                 stations: Sequence[Point]) -> Optional[Point]:
    """Станция метро, до которой прогулка получается лучше всего."""
    if not stations:
        return None
    candidates: List[Point] = []

    def add(points):
        for p in points:
            if p not in candidates:
                candidates.append(p)

    # Куда уводит прогулка со свободным финишем — рядом и ищем метро.
    open_outcome = plan(replace(params, end=None, open_end=True), catalog)
    for v in sorted(open_outcome.variants, key=lambda v: -len(v.stops)):
        if v.stops:
            last = v.stops[-1].place
            add(_nearest(stations, last.lat, last.lon, 2))
    # И станции рядом с началом — на случай, если лимит небольшой.
    add(_nearest(stations, params.start.lat, params.start.lon, 3))

    best, best_score = None, None
    for station in candidates[:MAX_METRO_CANDIDATES]:
        score = _score(params, plan(replace(params, end=station, open_end=False), catalog))
        if best_score is None or score > best_score:
            best, best_score = station, score
    return best
