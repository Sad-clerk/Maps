"""Модуль «Построение маршрутов»: отбор мест, расчёт км и времени, варианты (UC-01 … UC-10)."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from ..catalog import load_catalog, status_details
from ..config import PACES, STATUSES, settings
from ..db import get_db, now_iso, one, parse_iso
from ..routing.finish import FINISH_TITLES, choose_metro
from ..routing.planner import PlanParams, Point
from ..routing.service import build, variant_to_dict
from ..schemas import BuildBody, FinishWalkBody, StartWalkBody
from ..security import optional_user

router = APIRouter(prefix="/api", tags=["Построение маршрутов"])


def _place_brief(place) -> dict:
    return {
        "id": place.id, "name": place.name, "category": place.category,
        "lat": place.lat, "lon": place.lon, "visit_minutes": place.visit_minutes,
        "status": place.status,
    }


@router.post("/routes/build", summary="Построить варианты маршрута")
def build_route(body: BuildBody, request: Request, conn: sqlite3.Connection = Depends(get_db),
                user: Optional[sqlite3.Row] = Depends(optional_user)):
    started = time.perf_counter()
    catalog = load_catalog(conn)

    finish = body.finish
    params = PlanParams(
        start=Point(body.start.lat, body.start.lon, body.start.name),
        end=Point(body.end.lat, body.end.lon, body.end.name) if finish == "point" else None,
        open_end=finish == "any",
        limit_mode=body.limit.mode,
        limit_value=body.limit.value,
        approx=body.limit.approx,
        speed_kmh=PACES[body.pace],
        must_ids=body.must_place_ids,
        # Место не может быть одновременно «обязательно» и «по пути».
        optional_ids=[i for i in body.optional_place_ids if i not in body.must_place_ids],
        interests=body.interests,
        forced_ids=set(body.force_place_ids),
        detour_factor=settings.detour_factor,
        max_stops=settings.max_stops,
    )
    finish_point = None
    if finish == "metro":
        station = choose_metro(params, catalog, request.app.state.metro)
        if station is None:
            raise HTTPException(status_code=503, detail="Список станций метро недоступен. Выберите другой финиш.")
        params.end = station
    if params.end is not None:
        finish_point = {"name": params.end.name or "Точка Б", "lat": params.end.lat, "lon": params.end.lon}
    result = build(params, catalog, request.app.state.routing, settings.routing_deadline)

    # Предупреждения о местах на ремонте или закрытых: показываем дату и подтверждения.
    unavailable = result.outcome.warnings
    details = status_details(conn, [w.place.id for w in unavailable])
    warnings = []
    for w in unavailable:
        info = details.get(w.place.id, {})
        warnings.append({
            "type": "place_unavailable",
            "role": w.role,
            "place": _place_brief(w.place),
            "status_title": STATUSES[w.place.status],
            "since": info.get("since"),
            "text": info.get("text"),
            "confirmations": info.get("confirmations", 0),
            "replacement": _place_brief(w.replacement) if w.replacement else None,
            "replacement_km": w.replacement_km,
        })

    variants = [variant_to_dict(params, v) for v in result.variants]
    suggestions = [
        {"type": s.type, "label": s.label, "value": s.value, "place_id": s.place_id, "fits_after": s.fits_after}
        for s in result.outcome.suggestions
    ]
    build_ms = int((time.perf_counter() - started) * 1000)

    # В журнале храним варианты без геометрии — её незачем копить.
    stored = [{k: v for k, v in variant.items() if k != "geometry"} for variant in variants]
    cursor = conn.execute(
        """INSERT INTO route_requests (user_id, created_at, params_json, status, build_ms, routing_source, variants_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (user["id"] if user else None, now_iso(), body.model_dump_json(), result.status, build_ms,
         result.routing_source, json.dumps(stored, ensure_ascii=False)),
    )
    conn.commit()

    return {
        "request_id": cursor.lastrowid,
        "status": result.status,
        "message": result.message,
        "variants": variants,
        "warnings": warnings,
        "suggestions": suggestions,
        "routing_source": result.routing_source,
        "build_ms": build_ms,
        "is_loop": finish == "loop",
        "finish": {"type": finish, "title": FINISH_TITLES[finish], "point": finish_point},
    }


@router.post("/routes/{request_id}/start", status_code=201, summary="«Иду по этому маршруту»")
def start_walk(request_id: int, body: StartWalkBody, conn: sqlite3.Connection = Depends(get_db),
               user: Optional[sqlite3.Row] = Depends(optional_user)):
    record = one(conn, "SELECT * FROM route_requests WHERE id = ?", (request_id,))
    if record is None:
        raise HTTPException(status_code=404, detail="Запрос на маршрут не найден. Постройте маршрут заново.")
    variants = {v["kind"]: v for v in json.loads(record["variants_json"])}
    variant = variants.get(body.kind)
    if variant is None:
        raise HTTPException(status_code=400, detail="Такого варианта нет в этом запросе.")
    public_id = uuid.uuid4().hex
    now = now_iso()
    conn.execute(
        """INSERT INTO walks (public_id, request_id, user_id, kind, est_distance_km, est_total_minutes, started_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (public_id, request_id, user["id"] if user else None, body.kind,
         variant["distance_km"], variant["total_minutes"], now),
    )
    conn.execute("UPDATE route_requests SET chosen_kind = ?, chosen_at = ? WHERE id = ?",
                 (body.kind, now, request_id))
    conn.commit()
    return {"walk_id": public_id, "started_at": now}


@router.post("/walks/{walk_id}/finish", summary="Завершить прогулку и оценить маршрут")
def finish_walk(walk_id: str, body: FinishWalkBody, conn: sqlite3.Connection = Depends(get_db)):
    walk = one(conn, "SELECT * FROM walks WHERE public_id = ?", (walk_id,))
    if walk is None:
        raise HTTPException(status_code=404, detail="Прогулка не найдена.")
    if walk["finished_at"]:
        raise HTTPException(status_code=409, detail="Эта прогулка уже завершена.")
    now = now_iso()
    actual = body.actual_minutes
    if actual is None:
        elapsed = (parse_iso(now) - parse_iso(walk["started_at"])).total_seconds() / 60.0
        actual = max(1, round(elapsed))
    conn.execute(
        "UPDATE walks SET finished_at = ?, actual_minutes = ?, rating = ? WHERE id = ?",
        (now, actual, body.rating, walk["id"]),
    )
    conn.commit()
    return {"ok": True, "actual_minutes": actual, "estimated_minutes": walk["est_total_minutes"]}
