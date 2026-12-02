"""Тесты алгоритма построения маршрута (без базы данных и сети)."""
from backend.routing.planner import APPROX_TOLERANCE, Place, PlanParams, Point, plan

START = Point(55.7600, 37.6200, "Старт")


def grid_catalog():
    """Сетка 5×5 мест с шагом около 300 м вокруг старта."""
    catalog = {}
    categories = ["park", "architecture", "embankment"]
    index = 1
    for row in range(5):
        for col in range(5):
            catalog[index] = Place(
                id=index, name=f"Место {index}", category=categories[index % 3],
                lat=55.7600 + (row - 2) * 0.0027, lon=37.6200 + (col - 2) * 0.0048,
                visit_minutes=10, popularity=2,
            )
            index += 1
    return catalog


def params(**overrides):
    base = dict(start=START, end=None, limit_mode="time", limit_value=90, approx=False, speed_kmh=5.0)
    base.update(overrides)
    return PlanParams(**base)


def total_minutes(variant):
    return variant.est_walk_minutes + variant.visit_minutes


def test_three_different_variants_within_limit():
    outcome = plan(params(), grid_catalog())
    assert outcome.status == "ok"
    assert [v.kind for v in outcome.variants] == ["short", "optimal", "max"]
    assert len({frozenset(v.place_ids) for v in outcome.variants}) == 3
    for variant in outcome.variants:
        assert variant.stops, "в кольцевом маршруте должна быть хотя бы одна остановка"
        assert total_minutes(variant) <= 90 + 1e-6


def test_max_variant_has_most_places():
    outcome = plan(params(), grid_catalog())
    counts = {v.kind: len(v.stops) for v in outcome.variants}
    assert counts["max"] >= counts["optimal"] >= counts["short"]


def test_short_variant_is_close_to_three_quarters_of_limit():
    outcome = plan(params(must_ids=[1, 25], limit_value=180), grid_catalog())
    short = outcome.variants[0]
    assert short.kind == "short"
    assert {1, 25} <= set(short.place_ids)
    total = short.est_walk_minutes + short.visit_minutes
    assert 0.6 * 180 <= total <= 0.8 * 180
    # обязательные места входят во все варианты
    for variant in outcome.variants:
        assert {1, 25} <= set(variant.place_ids)


def test_limit_exceeded_offers_to_remove_place_or_add_time():
    catalog = grid_catalog()
    catalog[100] = Place(100, "Далёкий музей", "museum", 55.8300, 37.6400, 90)
    outcome = plan(params(must_ids=[1, 100], limit_value=60), catalog)
    assert outcome.status == "limit_exceeded"
    assert not outcome.variants
    kinds = {s.type for s in outcome.suggestions}
    assert kinds == {"increase_limit", "remove_place"}
    increase = next(s for s in outcome.suggestions if s.type == "increase_limit")
    assert increase.value > 60
    # убрать далёкий музей — помогает, поэтому он первый в списке
    removal = [s for s in outcome.suggestions if s.type == "remove_place"][0]
    assert removal.place_id == 100 and removal.fits_after


def test_increased_limit_is_enough():
    catalog = grid_catalog()
    catalog[100] = Place(100, "Далёкий музей", "museum", 55.8300, 37.6400, 90)
    first = plan(params(must_ids=[100], limit_value=60), catalog)
    increase = next(s for s in first.suggestions if s.type == "increase_limit")
    second = plan(params(must_ids=[100], limit_value=increase.value), catalog)
    assert second.status == "ok"


def test_place_under_repair_is_not_included_silently():
    catalog = grid_catalog()
    broken = catalog[13]
    catalog[13] = Place(broken.id, broken.name, broken.category, broken.lat, broken.lon, 10, 2, status="repair")
    outcome = plan(params(must_ids=[13]), catalog)
    assert outcome.status == "ok"
    assert all(13 not in v.place_ids for v in outcome.variants)
    assert len(outcome.warnings) == 1
    warning = outcome.warnings[0]
    assert warning.place.id == 13 and warning.role == "must"
    # предложена замена: ближайшее доступное место той же категории
    assert warning.replacement is not None
    assert warning.replacement.category == broken.category
    assert warning.replacement.status == "ok"


def test_closed_place_never_appears_by_interest():
    catalog = grid_catalog()
    for pid in (7, 8, 12, 14, 17, 18):
        p = catalog[pid]
        catalog[pid] = Place(p.id, p.name, p.category, p.lat, p.lon, 10, 2, status="closed")
    outcome = plan(params(), catalog)
    used = {pid for v in outcome.variants for pid in v.place_ids}
    assert not used & {7, 8, 12, 14, 17, 18}
    assert not outcome.warnings   # эти места пользователь не выбирал — предупреждать не о чем


def test_forced_place_is_included_despite_status():
    catalog = grid_catalog()
    p = catalog[13]
    catalog[13] = Place(p.id, p.name, p.category, p.lat, p.lon, 10, 2, status="repair")
    outcome = plan(params(must_ids=[13], forced_ids={13}), catalog)
    assert not outcome.warnings
    assert all(13 in v.place_ids for v in outcome.variants)


def test_optional_place_has_priority_over_interest_places():
    catalog = grid_catalog()
    catalog[50] = Place(50, "Кафе по пути", "food", 55.7620, 37.6230, 40)
    outcome = plan(params(optional_ids=[50]), catalog)
    optimal = next(v for v in outcome.variants if v.kind == "optimal")
    reasons = {stop.place.id: stop.reason for stop in optimal.stops}
    assert reasons.get(50) == "optional"


def test_optional_place_that_does_not_fit_is_reported():
    catalog = grid_catalog()
    catalog[60] = Place(60, "Большой музей", "museum", 55.7610, 37.6210, 240)
    outcome = plan(params(optional_ids=[60], limit_value=60), catalog)
    assert outcome.status == "ok"
    full = outcome.variants[-1]
    assert 60 not in full.place_ids
    assert any("Большой музей" in note for note in full.notes)


def test_only_selected_interests_are_used():
    outcome = plan(params(interests=["park"]), grid_catalog())
    for variant in outcome.variants:
        assert all(stop.place.category == "park" for stop in variant.stops)


def test_distance_mode_uses_most_of_the_budget():
    outcome = plan(params(limit_mode="distance", limit_value=4.0), grid_catalog())
    optimal = next(v for v in outcome.variants if v.kind == "optimal")
    assert optimal.est_distance_km <= 4.0 + 1e-6
    assert optimal.est_distance_km >= 0.7 * 4.0


def test_approx_allows_fifteen_percent_over():
    exact = plan(params(limit_value=60), grid_catalog())
    approx = plan(params(limit_value=60, approx=True), grid_catalog())
    biggest_exact = max(total_minutes(v) for v in exact.variants)
    biggest_approx = max(total_minutes(v) for v in approx.variants)
    assert biggest_exact <= 60 + 1e-6
    assert biggest_approx <= 60 * (1 + APPROX_TOLERANCE) + 1e-6
    assert biggest_approx >= biggest_exact


def test_route_from_a_to_b():
    end = Point(55.7654, 37.6296, "Финиш")
    outcome = plan(params(end=end, limit_value=60), grid_catalog())
    assert outcome.status == "ok"
    for variant in outcome.variants:
        assert total_minutes(variant) <= 60 + 1e-6


def test_direct_path_longer_than_limit():
    end = Point(55.7000, 37.5000, "Далеко")
    outcome = plan(params(end=end, limit_value=30), grid_catalog())
    assert outcome.status == "limit_exceeded"
    assert [s.type for s in outcome.suggestions] == ["increase_limit"]


def test_no_places_nearby():
    far_start = Point(55.6000, 37.4000, "Окраина")
    outcome = plan(params(start=far_start, limit_value=30), grid_catalog())
    assert outcome.status == "no_places"


def test_faster_pace_fits_more():
    slow = plan(params(speed_kmh=4.0, limit_value=60), grid_catalog())
    fast = plan(params(speed_kmh=6.0, limit_value=60), grid_catalog())
    assert max(len(v.stops) for v in fast.variants) >= max(len(v.stops) for v in slow.variants)


def test_many_must_places_are_ordered_without_exhaustive_search():
    outcome = plan(params(must_ids=list(range(1, 11)), limit_value=480), grid_catalog())
    assert outcome.status == "ok"
    assert set(range(1, 11)) <= set(outcome.variants[0].place_ids)


def test_long_walk_has_at_most_two_cafes():
    catalog = grid_catalog()
    for index in range(200, 230):
        catalog[index] = Place(index, f"Кафе {index}", "food",
                               55.7480 + (index - 200) * 0.0009, 37.6050 + (index % 5) * 0.006, 20)
    outcome = plan(params(interests=["food", "park"], limit_value=360), catalog)
    assert outcome.status == "ok"
    for variant in outcome.variants:
        assert sum(stop.place.category == "food" for stop in variant.stops) <= 2, variant.kind


def test_rest_stop_cafe_without_interests_on_long_walk():
    catalog = grid_catalog()
    catalog[300] = Place(300, "Кафе у сквера", "food", 55.7610, 37.6230, 20)
    long_walk = plan(params(limit_value=150), catalog)
    short_walk = plan(params(limit_value=60), catalog)
    for variant in short_walk.variants:
        assert all(stop.place.category != "food" for stop in variant.stops)
    for variant in long_walk.variants:
        assert sum(stop.place.category == "food" for stop in variant.stops) <= 1


def test_only_one_cafe_is_added_by_interests():
    catalog = grid_catalog()
    for index in range(200, 210):
        catalog[index] = Place(index, f"Кафе {index}", "food",
                               55.7560 + (index - 200) * 0.0012, 37.6150 + (index % 3) * 0.003, 20)
    # Прогулка короче 4 часов — не больше одного кафе.
    outcome = plan(params(interests=["food", "park"], limit_value=200), catalog)
    assert outcome.status == "ok"
    for variant in outcome.variants:
        assert sum(stop.place.category == "food" for stop in variant.stops) <= 1, variant.kind


def test_cafes_chosen_by_user_are_not_limited():
    catalog = grid_catalog()
    catalog[300] = Place(300, "Кафе 1", "food", 55.7610, 37.6220, 20)
    catalog[301] = Place(301, "Кафе 2", "food", 55.7590, 37.6180, 20)
    outcome = plan(params(must_ids=[300, 301], limit_value=180), catalog)
    for variant in outcome.variants:
        assert {300, 301} <= set(variant.place_ids)


def test_long_limit_variants_are_not_much_shorter_than_limit():
    outcome = plan(params(limit_value=180), grid_catalog())
    optimal = next(v for v in outcome.variants if v.kind == "optimal")
    assert optimal.est_walk_minutes + optimal.visit_minutes >= 0.85 * 180
    for variant in outcome.variants:
        assert variant.est_walk_minutes + variant.visit_minutes >= 0.6 * 180, variant.kind


def test_identical_variants_keep_the_longer_one():
    # Мест мало: все варианты совпадают — должен остаться не «Короткий».
    catalog = {1: Place(1, "Сквер", "park", 55.7620, 37.6230, 15)}
    outcome = plan(params(limit_value=240), catalog)
    assert outcome.status == "ok"
    assert [v.kind for v in outcome.variants] == ["optimal"]
