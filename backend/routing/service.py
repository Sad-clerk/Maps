"""Сборка готового ответа: варианты алгоритма + реальные пешеходные пути.

Алгоритм (planner.py) подбирает места по быстрой оценке расстояний. Здесь для
каждого готового варианта запрашивается настоящий путь у картографического
сервиса, пересчитываются километры и время, и при необходимости вариант
подрезается, чтобы уложиться в лимит.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional

from .geo import haversine_km
from .planner import (APPROX_TOLERANCE, KIND_HINTS, KIND_TITLES, Place, PlanOutcome, PlanParams,
                      Stop, VariantPlan, plan)
from .providers import RouteResult, RoutingService

EXACT_TOLERANCE = 0.05   # «точный» лимит: допускаем 5 % на расхождение оценки и реального пути
MAX_TRIMS = 4            # сколько остановок можно снять с одного варианта при подгонке
MAX_DETOUR_FACTOR = 2.5


@dataclass
class FinalVariant:
    kind: str
    stops: List[Stop]
    route: RouteResult
    distance_km: float
    walk_minutes: float
    visit_minutes: int
    notes: List[str] = field(default_factory=list)
    est_distance_km: float = 0.0

    @property
    def total_minutes(self) -> float:
        return self.walk_minutes + self.visit_minutes


@dataclass
class BuildResult:
    status: str
    message: str
    variants: List[FinalVariant]
    outcome: PlanOutcome      # предупреждения и предложения алгоритма
    routing_source: str


def _measure(params: PlanParams, kind: str, stops: List[Stop], notes: List[str],
             est_km: float, routing: RoutingService, deadline: float) -> FinalVariant:
    end = params.end or params.start
    points = [(params.start.lat, params.start.lon)]
    points += [(s.place.lat, s.place.lon) for s in stops]
    if not (params.open_end and stops):
        points.append((end.lat, end.lon))
    route = routing.route(points, deadline)
    return FinalVariant(
        kind=kind,
        stops=list(stops),
        route=route,
        distance_km=route.distance_km,
        walk_minutes=route.distance_km / params.speed_kmh * 60.0,
        visit_minutes=sum(s.place.visit_minutes for s in stops),
        notes=list(notes),
        est_distance_km=est_km,
    )


def _metric(params: PlanParams, variant: FinalVariant) -> float:
    return variant.total_minutes if params.limit_mode == "time" else variant.distance_km


def _bound(params: PlanParams) -> float:
    return params.limit_value * (1 + (APPROX_TOLERANCE if params.approx else EXACT_TOLERANCE))


def _trim(params: PlanParams, variant: FinalVariant, routing: RoutingService,
          deadline: float) -> FinalVariant:
    """Снимает необязательные остановки, пока вариант не уложится в лимит."""
    bound = _bound(params)
    removed: List[str] = []
    for _ in range(MAX_TRIMS):
        if _metric(params, variant) <= bound:
            break
        legs = variant.route.leg_km
        excess = _metric(params, variant) - bound
        candidates = []
        for index, stop in enumerate(variant.stops):
            if stop.reason == "must":
                continue
            # Экономия от снятия остановки: два прилегающих отрезка минус прямой путь в обход
            # (по оценке) плюс время осмотра.
            prev = (params.start.lat, params.start.lon) if index == 0 else \
                (variant.stops[index - 1].place.lat, variant.stops[index - 1].place.lon)
            is_last = index + 1 == len(variant.stops)
            if params.open_end and is_last:
                # Свободный финиш: без последней остановки маршрут просто кончается раньше.
                saved_km = legs[index]
            else:
                end = params.end or params.start
                nxt = (end.lat, end.lon) if is_last else \
                    (variant.stops[index + 1].place.lat, variant.stops[index + 1].place.lon)
                bypass = haversine_km(*prev, *nxt) * params.detour_factor
                saved_km = max(0.0, legs[index] + legs[index + 1] - bypass)
            saved = saved_km / params.speed_kmh * 60.0 + stop.place.visit_minutes \
                if params.limit_mode == "time" else saved_km
            # Снимаем остановку, которой хватает, чтобы уложиться, но с наименьшей потерей;
            # если ни одной не хватает — ту, что экономит больше всего.
            # Места, выбранные пользователем «по пути», — в последнюю очередь.
            enough = saved >= excess
            candidates.append((stop.reason == "optional", not enough, saved if enough else -saved, index))
        if not candidates:
            break
        *_, index = min(candidates)
        if params.open_end and len(variant.stops) == 1:
            break   # без остановок прогулки со свободным финишем не остаётся
        removed.append(variant.stops[index].place.name)
        stops = variant.stops[:index] + variant.stops[index + 1:]
        variant = _measure(params, variant.kind, stops, variant.notes, variant.est_distance_km,
                           routing, deadline)
    if removed:
        variant.notes.append(
            "По пешеходным дорожкам путь оказался длиннее оценки, поэтому убраны: "
            + ", ".join(f"«{name}»" for name in removed) + "."
        )
    if _metric(params, variant) > bound:
        variant.notes.append("Маршрут немного превышает лимит: короче пройти через обязательные места нельзя.")
    return variant


def build(params: PlanParams, catalog: Dict[int, Place], routing: RoutingService,
          deadline_seconds: float = 7.0) -> BuildResult:
    deadline = time.monotonic() + deadline_seconds
    outcome = plan(params, catalog)
    if outcome.status != "ok":
        return BuildResult(outcome.status, outcome.message, [], outcome, "")

    def measure_all(current: PlanOutcome, current_params: PlanParams) -> List[FinalVariant]:
        return [
            _measure(current_params, v.kind, v.stops, v.notes, v.est_distance_km, routing, deadline)
            for v in current.variants
        ]

    variants = measure_all(outcome, params)
    bound = _bound(params)

    # Если реальные пути заметно длиннее оценки и вариант не помещается в лимит,
    # один раз пересчитываем подбор мест с уточнённым коэффициентом извилистости.
    if any(_metric(params, v) > bound for v in variants):
        ratios = [
            v.distance_km / v.est_distance_km
            for v in variants
            if v.route.source != "offline" and v.est_distance_km > 0.3
        ]
        ratio = max(ratios) if ratios else 1.0
        if ratio > 1.03:
            calibrated = replace(params, detour_factor=min(MAX_DETOUR_FACTOR, params.detour_factor * ratio))
            outcome2 = plan(calibrated, catalog)
            if outcome2.status != "ok":
                return BuildResult(outcome2.status, outcome2.message, [], outcome2, "")
            outcome = outcome2
            variants = measure_all(outcome2, calibrated)

    variants = [_trim(params, v, routing, deadline) for v in variants]

    # После подгонки варианты могли совпасть — оставляем только разные.
    unique: List[FinalVariant] = []
    seen = set()
    for v in variants:
        key = frozenset(s.place.id for s in v.stops)
        if key in seen:
            continue
        seen.add(key)
        unique.append(v)

    sources = {v.route.source for v in unique}
    if sources == {"offline"}:
        routing_source = "offline"
    elif "offline" in sources:
        routing_source = "mixed"
    else:
        routing_source = sorted(sources)[0] if sources else "offline"
    return BuildResult("ok", "", unique, outcome, routing_source)


def variant_to_dict(params: PlanParams, variant: FinalVariant) -> dict:
    """Готовит вариант к отдаче клиенту (JSON)."""
    legs = variant.route.leg_km
    stops = []
    for index, stop in enumerate(variant.stops):
        leg_km = legs[index] if index < len(legs) else 0.0
        stops.append({
            "order": index + 1,
            "reason": stop.reason,
            "leg_km": round(leg_km, 2),
            "leg_minutes": round(leg_km / params.speed_kmh * 60.0),
            "place": {
                "id": stop.place.id,
                "name": stop.place.name,
                "category": stop.place.category,
                "lat": stop.place.lat,
                "lon": stop.place.lon,
                "visit_minutes": stop.place.visit_minutes,
                "status": stop.place.status,
            },
        })
    # При свободном финише маршрут кончается у последней остановки — последнего перегона нет.
    final_leg = 0.0 if (params.open_end and variant.stops) else (legs[-1] if legs else 0.0)
    walk = round(variant.walk_minutes)
    return {
        "kind": variant.kind,
        "title": KIND_TITLES[variant.kind],
        "hint": KIND_HINTS[variant.kind],
        "distance_km": round(variant.distance_km, 2),
        "walk_minutes": walk,
        "visit_minutes": variant.visit_minutes,
        "total_minutes": walk + variant.visit_minutes,
        "stops": stops,
        "final_leg_km": round(final_leg, 2),
        "final_leg_minutes": round(final_leg / params.speed_kmh * 60.0),
        "geometry": [[round(lat, 6), round(lon, 6)] for lat, lon in variant.route.geometry],
        "geometry_source": variant.route.source,
        "notes": variant.notes,
    }
