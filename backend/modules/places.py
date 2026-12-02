"""Модуль «Каталог мест»: места, категории, время осмотра, статусы; поиск точек А и Б."""
from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..catalog import place_to_dict, status_details
from ..config import (CATEGORIES, CITY_BOUNDS, CITY_CENTER, CITY_NAME, PACE_TITLES, PACES, STATUSES,
                      in_city)
from ..db import get_db, one
from ..routing.geocoding import parse_coordinates
from ..security import optional_user
from .marks import marks_for_place

router = APIRouter(prefix="/api", tags=["Каталог мест"])


@router.get("/meta", summary="Справочники для интерфейса")
def meta():
    return {
        "city": {"name": CITY_NAME, "center": CITY_CENTER, "bounds": CITY_BOUNDS},
        "categories": [{"id": key, "title": title} for key, title in CATEGORIES.items()],
        "statuses": [{"id": key, "title": title} for key, title in STATUSES.items()],
        "paces": [{"id": key, "title": PACE_TITLES[key], "kmh": kmh} for key, kmh in PACES.items()],
    }


@router.get("/metro", summary="Станции метро (для выбора точки А или Б)")
def metro(request: Request):
    stations = sorted(request.app.state.metro, key=lambda s: s.name.casefold().replace("ё", "е"))
    return [{"name": s.name, "lat": s.lat, "lon": s.lon} for s in stations]


@router.get("/places", summary="Список мест каталога")
def list_places(
    q: str = Query(default="", max_length=100, description="Поиск по названию"),
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
):
    sql = "SELECT * FROM places WHERE is_active = 1"
    params: list = []
    if category:
        sql += " AND category = ?"
        params.append(category)
    if status:
        sql += " AND status = ?"
        params.append(status)
    rows = conn.execute(sql + " ORDER BY name COLLATE NOCASE", params).fetchall()
    if q.strip():
        # SQLite не умеет сравнивать кириллицу без учёта регистра, поэтому фильтруем здесь.
        needle = q.strip().casefold()
        rows = [r for r in rows if needle in r["name"].casefold()]
    details = status_details(conn)
    return [place_to_dict(r, details.get(r["id"])) for r in rows]


@router.get("/places/{place_id}", summary="Карточка места с отметками")
def get_place(place_id: int, conn: sqlite3.Connection = Depends(get_db),
              user: Optional[sqlite3.Row] = Depends(optional_user)):
    row = one(conn, "SELECT * FROM places WHERE id = ? AND is_active = 1", (place_id,))
    if row is None:
        raise HTTPException(status_code=404, detail="Место не найдено.")
    data = place_to_dict(row, status_details(conn, [place_id]).get(place_id))
    data["marks"] = marks_for_place(conn, place_id, user)
    return data


@router.get("/geocode", summary="Поиск точки по названию, адресу или координатам")
def geocode(request: Request, q: str = Query(min_length=2, max_length=120),
            conn: sqlite3.Connection = Depends(get_db)):
    query = q.strip()
    coords = parse_coordinates(query)
    if coords:
        lat, lon = coords
        if not in_city(lat, lon):
            raise HTTPException(status_code=400, detail="Координаты находятся за пределами Москвы.")
        return {"results": [{"name": f"Точка {lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon, "source": "coords"}],
                "external_ok": True}

    needle = query.casefold()
    # Станции метро: «м. Тверская», «метро тверская», просто «тверская»; «е» и «ё» не различаем.
    station_needle = needle.replace("ё", "е")
    for prefix in ("метро ", "м. ", "м "):
        if station_needle.startswith(prefix):
            station_needle = station_needle[len(prefix):].strip()
    stations = [
        {"name": s.name, "lat": s.lat, "lon": s.lon, "source": "metro"}
        for s in request.app.state.metro
        if station_needle and station_needle in s.name.casefold().replace("ё", "е")
    ][:3]
    results = stations + [
        {"name": r["name"], "lat": r["lat"], "lon": r["lon"], "source": "catalog"}
        for r in conn.execute("SELECT name, lat, lon FROM places WHERE is_active = 1 ORDER BY name").fetchall()
        if needle in r["name"].casefold()
    ][:5]

    external, ok = request.app.state.geocoder.search(query)
    known = {item["name"].casefold() for item in results}
    results += [item for item in external if item["name"].casefold() not in known]
    return {"results": results[:8], "external_ok": ok}
