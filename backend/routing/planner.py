"""Алгоритм построения вариантов маршрута (блок A3 модели IDEF0).

Вход: точки А и Б, лимит (время или километры), темп, выбранные места и интересы.
Выход: до трёх вариантов — «Короткий», «Оптимальный», «Максимум мест» — либо
сообщение о том, что обязательные места не помещаются в лимит.

Шаги (соответствуют A3.1–A3.4):
  1. Отбор доступных мест: статус «всё в порядке» и подходящая категория.
     Выбранное пользователем место на ремонте не включается молча — формируется
     предупреждение с предложением замены.
  2. Расстояния между точками. На этапе подбора используется быстрая оценка
     «прямая × коэффициент извилистости»; точные пешеходные пути запрашиваются
     у картографического сервиса позже, только для готовых вариантов.
  3. Подбор набора мест под лимит: жадные вставки «ценность / добавленные затраты»
     с последующим улучшением порядка обхода (2-opt).
  4. Формирование трёх вариантов с разными бюджетом и функцией ценности.

Модуль не зависит от базы данных и веб-сервера, поэтому легко тестируется.
"""
from __future__ import annotations

import itertools
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .geo import fmt_km, fmt_minutes, haversine_km

KIND_TITLES = {"short": "Короткий", "optimal": "Оптимальный", "max": "Максимум мест"}
KIND_HINTS = {
    "short": "Самый быстрый путь",
    "optimal": "Лучшие места в пределах лимита",
    "max": "Как можно больше остановок",
}

# Если интересы не выбраны, маршрут дополняется тем, что видно с улицы.
DEFAULT_INTERESTS = ("park", "architecture", "embankment")

APPROX_TOLERANCE = 0.15       # «примерно»: можно выйти за лимит на 15 %
REPLACEMENT_RADIUS_KM = 3.0   # дальше замену для места на ремонте не предлагаем
EXACT_PERMUTATIONS_UP_TO = 7  # до стольких обязательных мест порядок перебирается полностью
LIMIT_MAX = {"time": 480.0, "distance": 30.0}   # наибольший лимит: 8 часов или 30 км
MINUTES_PER_STOP = 15.0       # в обычных вариантах — одна остановка примерно на 15 минут
SAME_SPOT_KM = 0.1            # место ближе 100 м к точке А или Б не предлагается как остановка
SHORT_SHARE = 0.75            # «Короткий» вариант занимает около 75 % лимита
# Кафе по интересам: на прогулке до 5 часов — не больше одного, на более долгой — до двух
# (второе получает сильно пониженную ценность, поэтому попадает в маршрут редко).
LONG_WALK_MINUTES = 300.0
SECOND_FOOD_FACTOR = 0.25
# Если интересы не выбраны, на прогулку от 2 часов можно добавить одно кафе — передохнуть.
REST_STOP_MINUTES = 120.0


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float
    name: str = ""


@dataclass(frozen=True)
class Place:
    id: int
    name: str
    category: str
    lat: float
    lon: float
    visit_minutes: int
    popularity: int = 2
    status: str = "ok"


@dataclass
class PlanParams:
    start: Point
    end: Optional[Point]            # None — кольцевой маршрут (или свободный финиш, см. open_end)
    limit_mode: str                 # "time" (минуты) или "distance" (км)
    limit_value: float
    approx: bool
    speed_kmh: float
    must_ids: List[int] = field(default_factory=list)
    optional_ids: List[int] = field(default_factory=list)
    interests: List[str] = field(default_factory=list)
    forced_ids: Set[int] = field(default_factory=set)   # «всё равно включить», несмотря на статус
    detour_factor: float = 1.3
    max_stops: int = 12
    open_end: bool = False          # финиш «без разницы»: маршрут заканчивается у последней остановки

    @property
    def upper_limit(self) -> float:
        return self.limit_value * (1 + APPROX_TOLERANCE) if self.approx else self.limit_value

    def fmt(self, value: float) -> str:
        return fmt_minutes(value) if self.limit_mode == "time" else fmt_km(value)


@dataclass
class Stop:
    place: Place
    reason: str   # must — «обязательно», optional — «по пути», interest — «по интересам»


@dataclass
class VariantPlan:
    kind: str
    stops: List[Stop]
    est_distance_km: float
    est_walk_minutes: float
    visit_minutes: int
    notes: List[str] = field(default_factory=list)

    @property
    def place_ids(self) -> Tuple[int, ...]:
        return tuple(s.place.id for s in self.stops)


@dataclass
class UnavailableWarning:
    place: Place
    role: str                       # must | optional
    replacement: Optional[Place]
    replacement_km: Optional[float]


@dataclass
class Suggestion:
    type: str                       # increase_limit | remove_place
    label: str
    value: Optional[float] = None   # новый лимит (для increase_limit)
    place_id: Optional[int] = None  # какое место убрать (для remove_place)
    fits_after: bool = True


@dataclass
class PlanOutcome:
    status: str                     # ok | limit_exceeded | no_places
    variants: List[VariantPlan] = field(default_factory=list)
    warnings: List[UnavailableWarning] = field(default_factory=list)
    suggestions: List[Suggestion] = field(default_factory=list)
    message: str = ""


class _Planner:
    """Рабочее состояние одного расчёта: узлы графа и матрица расстояний."""

    def __init__(self, params: PlanParams, catalog: Dict[int, Place]) -> None:
        self.p = params
        self.catalog = catalog
        self.warnings: List[UnavailableWarning] = []

        self.must: List[Place] = []
        self.optional: List[Place] = []
        self._split_selected()

        end = params.end or params.start
        selected_ids = {pl.id for pl in self.must} | {pl.id for pl in self.optional}
        pool = self._interest_pool(selected_ids, end)

        # Узлы: 0 — точка А, 1 — точка Б (или снова А), далее места.
        self.places: List[Place] = self.must + self.optional + pool
        self.coords: List[Tuple[float, float]] = [(params.start.lat, params.start.lon), (end.lat, end.lon)]
        self.coords += [(pl.lat, pl.lon) for pl in self.places]
        self.reason: Dict[int, str] = {}
        for offset, pl in enumerate(self.places):
            node = offset + 2
            if offset < len(self.must):
                self.reason[node] = "must"
            elif offset < len(self.must) + len(self.optional):
                self.reason[node] = "optional"
            else:
                self.reason[node] = "interest"
        self.must_nodes = [n for n, r in self.reason.items() if r == "must"]
        self.candidate_nodes = [n for n, r in self.reason.items() if r != "must"]

        size = len(self.coords)
        self.dist = [[0.0] * size for _ in range(size)]
        for i in range(size):
            for j in range(i + 1, size):
                d = haversine_km(*self.coords[i], *self.coords[j]) * params.detour_factor
                self.dist[i][j] = self.dist[j][i] = d
        if params.open_end:
            # Финиш где угодно: узел «Б» — фиктивный, дойти до него ничего не стоит.
            for i in range(size):
                self.dist[i][1] = self.dist[1][i] = 0.0

    # ---------- шаг 1: отбор мест ----------

    def _split_selected(self) -> None:
        seen: Set[int] = set()
        suggested: Set[int] = set()
        all_selected = set(self.p.must_ids) | set(self.p.optional_ids)
        for role, ids in (("must", self.p.must_ids), ("optional", self.p.optional_ids)):
            for place_id in ids:
                place = self.catalog.get(place_id)
                if place is None or place_id in seen:
                    continue
                seen.add(place_id)
                if place.status != "ok" and place_id not in self.p.forced_ids:
                    replacement, km = self._find_replacement(place, all_selected | suggested)
                    if replacement is not None:
                        suggested.add(replacement.id)
                    self.warnings.append(UnavailableWarning(place, role, replacement, km))
                    continue
                (self.must if role == "must" else self.optional).append(place)

    def _find_replacement(self, place: Place, exclude: Set[int]):
        """Ближайшее доступное место той же категории."""
        best, best_km = None, REPLACEMENT_RADIUS_KM
        for other in self.catalog.values():
            if other.id in exclude or other.id == place.id:
                continue
            if other.status != "ok" or other.category != place.category:
                continue
            km = haversine_km(place.lat, place.lon, other.lat, other.lon)
            if km < best_km:
                best, best_km = other, km
        return best, (round(best_km, 2) if best else None)

    def limit_minutes(self) -> float:
        """Лимит прогулки в минутах (для лимита в километрах — по темпу ходьбы)."""
        if self.p.limit_mode == "time":
            return self.p.limit_value
        return self.p.limit_value / self.p.speed_kmh * 60.0

    def food_cap(self) -> int:
        return 2 if self.limit_minutes() >= LONG_WALK_MINUTES else 1

    def _interest_pool(self, selected_ids: Set[int], end: Point) -> List[Place]:
        interests = set(self.p.interests) or set(DEFAULT_INTERESTS)
        if not self.p.interests and self.limit_minutes() >= REST_STOP_MINUTES:
            interests.add("food")
        if self.p.limit_mode == "time":
            reach_km = self.p.upper_limit / 60.0 * self.p.speed_kmh
        else:
            reach_km = self.p.upper_limit
        pool = []
        for place in self.catalog.values():
            if place.id in selected_ids or place.status != "ok" or place.category not in interests:
                continue
            # Место прямо в точке А или Б — не остановка: человек и так там находится.
            if min(haversine_km(self.p.start.lat, self.p.start.lon, place.lat, place.lon),
                   haversine_km(end.lat, end.lon, place.lat, place.lon)) < SAME_SPOT_KM:
                continue
            # Отсекаем места, до которых заведомо не дойти в пределах лимита.
            back = 0.0 if self.p.open_end else haversine_km(place.lat, place.lon, end.lat, end.lon)
            through = (
                haversine_km(self.p.start.lat, self.p.start.lon, place.lat, place.lon) + back
            ) * self.p.detour_factor
            if through <= reach_km:
                pool.append(place)
        return pool

    # ---------- шаг 2: затраты ----------

    def place_of(self, node: int) -> Place:
        return self.places[node - 2]

    def route_km(self, order: Sequence[int]) -> float:
        total, prev = 0.0, 0
        for node in order:
            total += self.dist[prev][node]
            prev = node
        return total + self.dist[prev][1]

    def visit_minutes(self, order: Sequence[int]) -> int:
        return sum(self.place_of(n).visit_minutes for n in order)

    def cost(self, order: Sequence[int]) -> float:
        """Затраты маршрута в единицах лимита: минуты или километры."""
        km = self.route_km(order)
        if self.p.limit_mode == "time":
            return km / self.p.speed_kmh * 60.0 + self.visit_minutes(order)
        return km

    # ---------- порядок обхода ----------

    def best_order(self, nodes: Sequence[int]) -> List[int]:
        nodes = list(nodes)
        if len(nodes) <= 1:
            return nodes
        if len(nodes) <= EXACT_PERMUTATIONS_UP_TO:
            return list(min(itertools.permutations(nodes), key=self.route_km))
        # Много мест: «ближайший сосед» и улучшение 2-opt.
        order, left, prev = [], set(nodes), 0
        while left:
            nxt = min(left, key=lambda n: self.dist[prev][n])
            order.append(nxt)
            left.remove(nxt)
            prev = nxt
        return self.two_opt(order)

    def two_opt(self, order: List[int]) -> List[int]:
        """Разворачивает участки маршрута, пока это сокращает путь (концы закреплены)."""
        order = list(order)
        improved = True
        while improved and len(order) >= 2:
            improved = False
            for i in range(len(order) - 1):
                for j in range(i + 1, len(order)):
                    a = order[i - 1] if i > 0 else 0
                    b, c = order[i], order[j]
                    d = order[j + 1] if j + 1 < len(order) else 1
                    delta = self.dist[a][c] + self.dist[b][d] - self.dist[a][b] - self.dist[c][d]
                    if delta < -1e-9:
                        order[i:j + 1] = reversed(order[i:j + 1])
                        improved = True
        return order

    # ---------- шаг 3: подбор набора мест ----------

    def _value(self, node: int, mode: str, categories: Counter) -> float:
        place = self.place_of(node)
        selected = self.reason[node] == "optional"
        second_food = (place.category == "food" and categories["food"] >= 1
                       and self.reason[node] == "interest")
        if mode == "max":
            value = 1.5 if selected else 1.0
            return value * SECOND_FOOD_FACTOR if second_food else value
        value = 1.0 + 0.25 * (place.popularity - 1)
        if selected:
            value += 3.0
        else:
            # Чем больше в маршруте мест той же категории, тем меньше ценность ещё одного.
            value *= 0.75 ** categories[place.category]
            if second_food:
                value *= SECOND_FOOD_FACTOR   # второе кафе — только если без него маршрут заметно хуже
        return value

    def _best_insertion(self, order: Sequence[int], node: int) -> Tuple[int, float]:
        best_pos, best_added, prev = 0, math.inf, 0
        for pos in range(len(order) + 1):
            nxt = order[pos] if pos < len(order) else 1
            added = self.dist[prev][node] + self.dist[node][nxt] - self.dist[prev][nxt]
            if added < best_added:
                best_pos, best_added = pos, added
            prev = nxt
        return best_pos, best_added

    def _slots(self, budget: float, mode: str) -> int:
        """Сколько остановок уместно в маршруте.

        «Максимум мест» ограничен только общим пределом. В остальных вариантах —
        примерно одна остановка на 15 минут прогулки, чтобы маршрут не превращался
        в перебежки от точки к точке.
        """
        if mode == "max":
            return self.p.max_stops
        minutes = budget if self.p.limit_mode == "time" else budget / self.p.speed_kmh * 60.0
        return max(2, min(self.p.max_stops, round(minutes / MINUTES_PER_STOP)))

    def _fill_from(self, order: List[int], budget: float, mode: str, nodes: Sequence[int],
                   max_len: int) -> None:
        """Жадно вставляет места из nodes, пока они помещаются в бюджет.

        На каждом шаге остаток бюджета делится на число свободных остановок — это
        «желаемый шаг». Выбирается место с наибольшей оценкой
            ценность × близость добавленных затрат к желаемому шагу.
        Когда бюджета мало, выигрывают самые «дешёвые» места; когда много —
        маршрут уходит дальше и действительно занимает заданные время или километры.
        """
        time_mode = self.p.limit_mode == "time"
        used = set(order)
        categories = Counter(self.place_of(n).category for n in order)
        while len(order) < max_len:
            current = self.cost(order)
            step = (budget - current) / (max_len - len(order))
            if step <= 0:
                break
            best = None
            for node in nodes:
                if node in used:
                    continue
                # Поесть за прогулку достаточно один раз. Кафе, выбранные пользователем
                # вручную, не ограничиваем — ограничение только для подбора по интересам.
                if (self.reason[node] == "interest" and self.place_of(node).category == "food"
                        and categories["food"] >= self.food_cap()):
                    continue
                pos, added_km = self._best_insertion(order, node)
                if time_mode:
                    added = added_km / self.p.speed_kmh * 60.0 + self.place_of(node).visit_minutes
                else:
                    added = added_km
                if current + added > budget + 1e-9:
                    continue
                effective = max(added, 0.02)
                closeness = min(effective, step) / max(effective, step)
                score = self._value(node, mode, categories) * closeness
                if best is None or score > best[0]:
                    best = (score, node, pos)
            if best is None:
                break
            _, node, pos = best
            order.insert(pos, node)
            used.add(node)
            categories[self.place_of(node).category] += 1

    def fill(self, order: Sequence[int], budget: float, mode: str) -> List[int]:
        """Дополняет маршрут местами, пока они помещаются в бюджет.

        Сначала места, которые пользователь отметил «по пути», затем — места по интересам.
        """
        slots = max(self._slots(budget, mode), len(order))
        # Жадный подбор с заданным числом остановок иногда набирает «дешёвых» мест рядом
        # и не оставляет бюджета на дальнее — маршрут выходит заметно короче лимита.
        # Поэтому пробуем разное число остановок и берём набор, который лучше заполняет лимит.
        best_order, best_key = None, None
        for max_len in range(len(order) + 1, slots + 1):
            candidate = self._fill_once(order, budget, mode, max_len)
            fill = self.cost(candidate) / budget if budget > 0 else 1.0
            value = sum(self._value(n, mode, Counter()) for n in candidate)
            fill = min(fill, 1.0)
            if mode == "max":
                # «Максимум мест»: больше остановок, при равенстве — лучше заполненный лимит.
                key = (len(candidate), fill)
            else:
                # Сначала — заполнить лимит хотя бы на 85 %, затем — ценность мест.
                key = (fill >= 0.85, value + 2.0 * fill)
            if best_key is None or key > best_key:
                best_order, best_key = candidate, key
        return best_order if best_order is not None else self._fill_once(order, budget, mode, slots)

    def _fill_once(self, order: Sequence[int], budget: float, mode: str, max_len: int) -> List[int]:
        order = list(order)
        max_len = max(max_len, len(order))
        chosen = [n for n in self.candidate_nodes if self.reason[n] == "optional"]
        by_interest = [n for n in self.candidate_nodes if self.reason[n] == "interest"]
        for _ in range(2):  # второй проход: после улучшения порядка может освободиться место
            self._fill_from(order, budget, mode, chosen, max(max_len, len(order) + len(chosen)))
            self._fill_from(order, budget, mode, by_interest, max_len)
            order = self.two_opt(order)
        return order

    # ---------- шаг 4: варианты ----------

    def variant(self, kind: str, order: Sequence[int], full_budget: bool = False) -> VariantPlan:
        km = self.route_km(order)
        stops = [Stop(self.place_of(n), self.reason[n]) for n in order]
        notes: List[str] = []
        included = {n for n in order}
        skipped = [self.place_of(n).name for n in self.candidate_nodes
                   if self.reason[n] == "optional" and n not in included]
        if skipped and kind != "short":
            notes.append("Не поместились в лимит: " + ", ".join(f"«{name}»" for name in skipped) + ".")
        if full_budget and self.cost(order) < 0.7 * self.p.limit_value:
            notes.append("Маршрут заметно короче лимита: больше подходящих мест поблизости в него не помещается.")
        return VariantPlan(
            kind=kind,
            stops=stops,
            est_distance_km=km,
            est_walk_minutes=km / self.p.speed_kmh * 60.0,
            visit_minutes=self.visit_minutes(order),
            notes=notes,
        )

    def limit_exceeded(self, must_order: List[int]) -> PlanOutcome:
        p = self.p
        need = self.cost(must_order)
        suggestions: List[Suggestion] = []

        if p.limit_mode == "time":
            new_limit = float(math.ceil(need * 1.03 / 5.0) * 5)
        else:
            new_limit = math.ceil(need * 1.03 * 2.0) / 2.0
        if new_limit <= LIMIT_MAX[p.limit_mode]:
            suggestions.append(Suggestion(
                type="increase_limit",
                label=f"Увеличить лимит до {p.fmt(new_limit)}",
                value=new_limit,
            ))

        removals = []
        for node in must_order:
            rest = self.best_order([n for n in must_order if n != node])
            rest_cost = self.cost(rest)
            removals.append((rest_cost <= p.upper_limit, need - rest_cost, node))
        removals.sort(key=lambda item: (not item[0], -item[1]))
        for fits, saved, node in removals[:3]:
            place = self.place_of(node)
            suggestions.append(Suggestion(
                type="remove_place",
                label=f"Убрать «{place.name}» (−{p.fmt(saved)})",
                place_id=place.id,
                fits_after=fits,
            ))

        if must_order:
            message = (f"Обязательные места не помещаются в лимит: нужно около {p.fmt(need)}, "
                       f"а задано {p.fmt(p.limit_value)}. Уберите место или добавьте "
                       f"{'время' if p.limit_mode == 'time' else 'километры'}.")
        else:
            message = (f"Путь от А до Б занимает около {p.fmt(need)} — это больше лимита "
                       f"{p.fmt(p.limit_value)}.")
        return PlanOutcome(status="limit_exceeded", warnings=self.warnings,
                           suggestions=suggestions, message=message)

    def run(self) -> PlanOutcome:
        p = self.p
        must_order = self.best_order(self.must_nodes)
        base_cost = self.cost(must_order)
        if base_cost > p.upper_limit + 1e-9:
            return self.limit_exceeded(must_order)

        # «Короткий»: обязательные места и немного мест по пути — около 75 % лимита.
        # Если обязательные места сами занимают больше, «Короткий» состоит только из них.
        short_budget = min(p.upper_limit, max(SHORT_SHARE * p.limit_value, base_cost))
        short = self.fill(must_order, short_budget, "optimal")

        optimal = self.fill(must_order, p.limit_value, "optimal")
        most = self.fill(must_order, p.upper_limit, "max")
        full_budget = {"optimal", "max"}
        if set(optimal) == set(most):
            # Варианты совпали — ищем «оптимальный» посвободнее, отличный от двух других.
            for share in (0.9, 0.8, 0.7):
                relaxed = self.fill(must_order, max(base_cost, share * p.limit_value), "optimal")
                if set(relaxed) not in (set(short), set(most)):
                    optimal = relaxed
                    full_budget.discard("optimal")
                    break

        variants: List[VariantPlan] = []
        seen: Set[frozenset] = set()
        # Одинаковый набор мест — это один и тот же вариант. При совпадении оставляем
        # «Оптимальный» (его интерфейс показывает первым), затем «Максимум мест»,
        # и только потом «Короткий» — чтобы не терять более длинный вариант.
        for kind, order in (("optimal", optimal), ("max", most), ("short", short)):
            key = frozenset(order)
            if key in seen:
                continue
            if not order and p.end is None:
                continue  # кольцевой маршрут без единой остановки — это не прогулка
            seen.add(key)
            variants.append(self.variant(kind, order, kind in full_budget))
        order_of = {"short": 0, "optimal": 1, "max": 2}
        variants.sort(key=lambda v: order_of[v.kind])
        if not variants:
            return PlanOutcome(
                status="no_places",
                warnings=self.warnings,
                message=("Рядом с точкой А нет подходящих мест в пределах лимита. Выберите другие "
                         "интересы, увеличьте лимит или укажите точку Б."),
            )
        return PlanOutcome(status="ok", variants=variants, warnings=self.warnings)


def plan(params: PlanParams, catalog: Dict[int, Place]) -> PlanOutcome:
    """Точка входа: строит варианты маршрута по параметрам и каталогу мест."""
    return _Planner(params, catalog).run()
