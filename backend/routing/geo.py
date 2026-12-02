"""Простая география: расстояние по прямой и форматирование величин."""
from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Расстояние между двумя точками по дуге большого круга, км."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    d_lat = p2 - p1
    d_lon = math.radians(lon2 - lon1)
    a = math.sin(d_lat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(d_lon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def fmt_minutes(minutes: float) -> str:
    """95 -> «1 ч 35 мин»."""
    total = max(0, int(round(minutes)))
    hours, rest = divmod(total, 60)
    if hours and rest:
        return f"{hours} ч {rest} мин"
    if hours:
        return f"{hours} ч"
    return f"{rest} мин"


def fmt_km(km: float) -> str:
    """5.92 -> «5,9 км»."""
    return f"{km:.1f}".replace(".", ",") + " км"
