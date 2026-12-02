"""Тесты API: сценарии из отчёта от запроса маршрута до модерации."""
import struct
import zlib

from conftest import auth, place_id, register

PUSHKIN = {"lat": 55.7655, "lon": 37.6055, "name": "Пушкинская площадь"}


def build(client, headers=None, **overrides):
    body = {"start": PUSHKIN, "limit": {"mode": "time", "value": 90, "approx": False}, "pace": "normal"}
    body.update(overrides)
    return client.post("/api/routes/build", json=body, headers=headers or {})


def tiny_png():
    raw = b"".join(b"\x00" + bytes([200, 120, 60]) * 4 for _ in range(4))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class _Approved:
    """Ответ на создание отметки после того, как модератор её одобрил."""

    def __init__(self, response, data):
        self.status_code = response.status_code
        self.text = response.text
        self._data = data

    def json(self):
        return self._data


def add_mark(client, headers, place, status="repair", text="Всё перекопано, проход закрыт забором", photo=None,
             approve=True):
    """Оставляет отметку. Если она ушла на проверку, по умолчанию сразу одобряет её модератором,
    чтобы тесты дальнейших сценариев (жалобы, снятие, маршруты) работали с опубликованной отметкой."""
    files = {"photo": ("photo.png", photo, "image/png")} if photo else None
    response = client.post(f"/api/places/{place}/marks", data={"status": status, "text": text},
                           files=files, headers=headers)
    if not approve or response.status_code != 201 or response.json()["mark"]["state"] != "pending":
        return response
    data = response.json()
    moderator = auth(client, "moderator", "moder123")
    reviewed = client.post(f"/api/moderation/marks/{data['mark']['id']}/review",
                           json={"action": "approve"}, headers=moderator)
    assert reviewed.status_code == 200, reviewed.text
    data["mark"]["state"] = "published"
    data["place_status"] = reviewed.json()["place_status"]
    return _Approved(response, data)


# ---------- каталог ----------

def test_catalog_has_at_least_100_places(client):
    places = client.get("/api/places").json()
    assert len(places) >= 100
    assert {p["category"] for p in places} == {"park", "architecture", "embankment", "museum", "food"}
    assert all(p["status"] == "ok" for p in places)


def test_catalog_search_ignores_case(client):
    found = client.get("/api/places", params={"q": "зарядье"}).json()
    names = {p["name"] for p in found}
    assert {"Парк «Зарядье»", "Парящий мост в Зарядье"} <= names
    assert all("зарядье" in name.casefold() for name in names)


def test_meta_lists_categories_and_paces(client):
    meta = client.get("/api/meta").json()
    assert len(meta["categories"]) == 5
    assert {p["id"]: p["kmh"] for p in meta["paces"]} == {"calm": 4.0, "normal": 5.0, "fast": 6.0}


def test_geocode_finds_catalog_place_without_internet(client):
    data = client.get("/api/geocode", params={"q": "большой театр"}).json()
    assert data["results"][0]["name"] == "Большой театр"
    assert data["external_ok"] is False      # в тестах внешний поиск недоступен — это не ошибка


def test_geocode_accepts_coordinates(client):
    data = client.get("/api/geocode", params={"q": "55.7539, 37.6208"}).json()
    assert data["results"][0]["lat"] == 55.7539
    assert client.get("/api/geocode", params={"q": "59.93, 30.33"}).status_code == 400


# ---------- построение маршрута ----------

def test_guest_builds_route_with_three_variants(client):
    data = build(client).json()
    assert data["status"] == "ok"
    assert [v["kind"] for v in data["variants"]] == ["short", "optimal", "max"]
    assert data["is_loop"] is True
    for variant in data["variants"]:
        assert variant["total_minutes"] == variant["walk_minutes"] + variant["visit_minutes"]
        assert variant["total_minutes"] <= 90 * 1.05
        assert variant["distance_km"] > 0 and len(variant["geometry"]) >= 2
        # и километры, и время показаны всегда
        assert {"distance_km", "walk_minutes", "total_minutes"} <= variant.keys()
    assert data["build_ms"] < 10_000


def test_route_by_distance_from_a_to_b(client):
    end = {"lat": 55.7496, "lon": 37.6298, "name": "Зарядье"}
    data = build(client, end=end, limit={"mode": "distance", "value": 5, "approx": True}).json()
    assert data["status"] == "ok" and data["is_loop"] is False
    for variant in data["variants"]:
        assert variant["distance_km"] <= 5 * 1.15 + 0.01


def test_pace_changes_walking_time(client):
    calm = build(client, pace="calm", limit={"mode": "distance", "value": 4, "approx": False}).json()
    fast = build(client, pace="fast", limit={"mode": "distance", "value": 4, "approx": False}).json()
    calm_v, fast_v = calm["variants"][-1], fast["variants"][-1]
    assert calm_v["walk_minutes"] / calm_v["distance_km"] > fast_v["walk_minutes"] / fast_v["distance_km"]


def test_route_validation_errors_are_readable(client):
    outside = build(client, start={"lat": 59.93, "lon": 30.33})
    assert outside.status_code == 422 and "за пределами Москвы" in outside.json()["detail"]
    short = build(client, limit={"mode": "time", "value": 5})
    assert short.status_code == 422 and "от 15 минут" in short.json()["detail"]


def test_limit_exceeded_returns_suggestions(client):
    far = place_id(client, "Музей космонавтики")
    data = build(client, must_place_ids=[far], limit={"mode": "time", "value": 60, "approx": False}).json()
    assert data["status"] == "limit_exceeded"
    assert data["variants"] == []
    assert {s["type"] for s in data["suggestions"]} == {"increase_limit", "remove_place"}


# ---------- авторизация ----------

def test_register_login_logout(client):
    headers = register(client, "walker")
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["username"] == "walker" and me["role"] == "user"
    assert client.post("/api/auth/register", json={"username": "Walker", "password": "secret12"}).status_code == 409
    assert client.post("/api/auth/login", json={"username": "walker", "password": "wrong-pass"}).status_code == 401
    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_weak_credentials_are_rejected(client):
    response = client.post("/api/auth/register", json={"username": "ab", "password": "123"})
    assert response.status_code == 422
    assert "Логин" in response.json()["detail"] and "Пароль" in response.json()["detail"]


def test_role_is_determined_after_login(client):
    for username, password, role in [("admin", "admin123", "admin"), ("moderator", "moder123", "moderator")]:
        user = client.post("/api/auth/login", json={"username": username, "password": password}).json()["user"]
        assert user["role"] == role


def test_access_by_role(client):
    user = register(client, "plainuser")
    moderator = auth(client, "moderator", "moder123")
    admin = auth(client, "admin", "admin123")
    assert client.get("/api/moderation/queue").status_code == 401
    assert client.get("/api/moderation/queue", headers=user).status_code == 403
    assert client.get("/api/moderation/queue", headers=moderator).status_code == 200
    assert client.get("/api/admin/stats", headers=moderator).status_code == 403
    assert client.get("/api/admin/stats", headers=admin).status_code == 200
    assert client.get("/api/moderation/queue", headers=admin).status_code == 200   # администратор наследует права модератора


# ---------- отметки и статусы ----------

def test_marks_require_login(client):
    zaryadye = place_id(client, "Парк «Зарядье»")
    assert add_mark(client, {}, zaryadye).status_code == 401


def test_mark_updates_status_and_route_warns_with_replacement(client):
    author = register(client, "author")
    zaryadye = place_id(client, "Парк «Зарядье»")
    response = add_mark(client, author, zaryadye, photo=tiny_png())
    assert response.status_code == 201
    mark = response.json()["mark"]
    assert mark["state"] == "published" and response.json()["place_status"] == "repair"
    assert client.get(mark["photo_url"]).status_code == 200

    place = client.get(f"/api/places/{zaryadye}").json()
    assert place["status"] == "repair"
    assert place["status_details"]["source"] == "mark" and place["status_details"]["author"] == "author"
    assert place["marks"][0]["is_current"] is True

    # Место на ремонте не включается в маршрут молча.
    data = build(client, must_place_ids=[zaryadye], limit={"mode": "time", "value": 180, "approx": False}).json()
    assert data["status"] == "ok"
    assert all(zaryadye not in [s["place"]["id"] for s in v["stops"]] for v in data["variants"])
    warning = data["warnings"][0]
    assert warning["place"]["id"] == zaryadye and warning["status_title"] == "Ремонт"
    assert warning["replacement"]["category"] == "park"

    # «Всё равно включить».
    forced = build(client, must_place_ids=[zaryadye], force_place_ids=[zaryadye],
                   limit={"mode": "time", "value": 180, "approx": False}).json()
    assert forced["warnings"] == []
    assert all(zaryadye in [s["place"]["id"] for s in v["stops"]] for v in forced["variants"])


def test_new_ok_mark_returns_place_to_routes(client):
    author = register(client, "author")
    place = place_id(client, "Сад «Эрмитаж»")
    add_mark(client, author, place, status="closed", text="Сад закрыт на мероприятие до вечера")
    assert client.get(f"/api/places/{place}").json()["status"] == "closed"
    other = register(client, "other")
    add_mark(client, other, place, status="ok", text="Сад снова открыт, всё работает")
    assert client.get(f"/api/places/{place}").json()["status"] == "ok"


def test_auto_check_rejects_spam_and_duplicates(client):
    author = register(client, "author")
    place = place_id(client, "Чистые пруды")
    spam = add_mark(client, author, place, text="Отличные скидки тут http://spam.example").json()["mark"]
    assert spam["state"] == "rejected" and "ссылк" in spam["reject_reason"]
    assert client.get(f"/api/places/{place}").json()["status"] == "ok"   # отклонённая отметка статус не меняет

    assert add_mark(client, author, place).json()["mark"]["state"] == "published"
    duplicate = add_mark(client, author, place).json()["mark"]
    assert duplicate["state"] == "rejected"

    mine = client.get("/api/marks/mine", headers=author).json()
    assert [m["state"] for m in mine] == ["rejected", "published", "rejected"]   # автор видит причины отказа


def test_mark_input_validation(client):
    author = register(client, "author")
    place = place_id(client, "Чистые пруды")
    assert add_mark(client, author, place, text="эх").status_code == 400
    assert add_mark(client, author, place, status="unknown").status_code == 400
    assert add_mark(client, author, 999999).status_code == 404
    assert add_mark(client, author, place, photo=b"not an image at all").status_code == 400


def test_confirmation_and_complaint_rules(client):
    author = register(client, "author")
    visitor = register(client, "visitor")
    place = place_id(client, "Чистые пруды")
    mark = add_mark(client, author, place).json()["mark"]["id"]

    assert client.post(f"/api/marks/{mark}/confirm", headers=author).status_code == 400     # не своя отметка
    assert client.post(f"/api/marks/{mark}/confirm", headers=visitor).json()["confirmations"] == 1
    assert client.post(f"/api/marks/{mark}/confirm", headers=visitor).json()["confirmations"] == 1   # не дважды

    complaint = {"reason": "Ограждений уже нет"}
    assert client.post(f"/api/marks/{mark}/complaints", json=complaint, headers=author).status_code == 400
    assert client.post(f"/api/marks/{mark}/complaints", json=complaint, headers=visitor).status_code == 201
    assert client.post(f"/api/marks/{mark}/complaints", json=complaint, headers=visitor).status_code == 409

    seen = client.get(f"/api/places/{place}", headers=visitor).json()["marks"][0]
    assert seen["confirmed_by_me"] and seen["reported_by_me"] and seen["under_review"]


# ---------- модерация ----------

def test_moderator_removes_mark_and_status_is_recalculated(client):
    author = register(client, "author")
    visitor = register(client, "visitor")
    moderator = auth(client, "moderator", "moder123")
    place = place_id(client, "Чистые пруды")
    mark = add_mark(client, author, place).json()["mark"]["id"]
    client.post(f"/api/marks/{mark}/complaints", json={"reason": "Это неправда"}, headers=visitor)

    queue = client.get("/api/moderation/queue", headers=moderator).json()
    assert len(queue) == 1 and queue[0]["id"] == mark
    assert queue[0]["complaints"][0]["user"] == "visitor"

    result = client.post(f"/api/moderation/marks/{mark}/resolve",
                         json={"action": "remove", "block_author": True}, headers=moderator).json()
    assert result["place_status"] == "ok"
    assert client.get("/api/moderation/queue", headers=moderator).json() == []
    assert client.get(f"/api/places/{place}").json()["marks"] == []

    # Автор заблокирован: новые отметки недоступны.
    assert add_mark(client, author, place).status_code == 403
    assert client.post(f"/api/moderation/users/{queue[0]['author']['id']}/block",
                       json={"blocked": False}, headers=moderator).status_code == 200
    assert add_mark(client, author, place).status_code == 201


def test_moderator_keeps_mark(client):
    author = register(client, "author")
    visitor = register(client, "visitor")
    moderator = auth(client, "moderator", "moder123")
    place = place_id(client, "Чистые пруды")
    mark = add_mark(client, author, place).json()["mark"]["id"]
    client.post(f"/api/marks/{mark}/complaints", json={"reason": "Сомневаюсь"}, headers=visitor)
    client.post(f"/api/moderation/marks/{mark}/resolve", json={"action": "keep"}, headers=moderator)
    assert client.get("/api/moderation/queue", headers=moderator).json() == []
    assert client.get(f"/api/places/{place}").json()["status"] == "repair"


def test_moderator_sets_status_manually(client):
    moderator = auth(client, "moderator", "moder123")
    place = place_id(client, "Крымский мост")
    response = client.put(f"/api/moderation/places/{place}/status",
                          json={"status": "closed", "comment": "Перекрыт на время забега"}, headers=moderator)
    assert response.json()["status"] == "closed"
    details = client.get(f"/api/places/{place}").json()["status_details"]
    assert details["source"] == "moderator" and details["text"] == "Перекрыт на время забега"


def test_moderator_cannot_block_staff(client):
    moderator = auth(client, "moderator", "moder123")
    admin_id = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["user"]["id"]
    response = client.post(f"/api/moderation/users/{admin_id}/block", json={"blocked": True}, headers=moderator)
    assert response.status_code == 403


# ---------- администрирование ----------

def test_admin_manages_catalog(client):
    admin = auth(client, "admin", "admin123")
    new_place = {"name": "Сквер у Никитских ворот", "category": "park", "lat": 55.7577, "lon": 37.5985,
                 "visit_minutes": 10}
    created = client.post("/api/admin/places", json=new_place, headers=admin)
    assert created.status_code == 201
    pid = created.json()["id"]
    assert any(p["id"] == pid for p in client.get("/api/places").json())

    updated = client.put(f"/api/admin/places/{pid}", json={**new_place, "visit_minutes": 20}, headers=admin)
    assert updated.json()["visit_minutes"] == 20

    assert client.delete(f"/api/admin/places/{pid}", headers=admin).status_code == 200
    assert all(p["id"] != pid for p in client.get("/api/places").json())
    assert client.get(f"/api/places/{pid}").status_code == 404
    client.post(f"/api/admin/places/{pid}/restore", headers=admin)
    assert any(p["id"] == pid for p in client.get("/api/places").json())

    outside = client.post("/api/admin/places", json={**new_place, "lat": 59.93, "lon": 30.33}, headers=admin)
    assert outside.status_code == 422


def test_admin_assigns_roles(client):
    admin = auth(client, "admin", "admin123")
    register(client, "helper")
    helper_id = next(u["id"] for u in client.get("/api/admin/users", headers=admin).json() if u["username"] == "helper")
    client.put(f"/api/admin/users/{helper_id}/role", json={"role": "moderator"}, headers=admin)
    helper = auth(client, "helper", "secret12")
    assert client.get("/api/moderation/queue", headers=helper).status_code == 200
    me = client.get("/api/auth/me", headers=admin).json()
    assert client.put(f"/api/admin/users/{me['id']}/role", json={"role": "user"}, headers=admin).status_code == 400


def test_walk_and_statistics(client):
    admin = auth(client, "admin", "admin123")
    tester = register(client, "tester")

    first = build(client, headers=tester).json()
    build(client)                                  # второй запрос — без выбора варианта
    started = client.post(f"/api/routes/{first['request_id']}/start", json={"kind": "optimal"}, headers=tester)
    assert started.status_code == 201
    walk = started.json()["walk_id"]
    estimated = next(v for v in first["variants"] if v["kind"] == "optimal")["total_minutes"]

    finished = client.post(f"/api/walks/{walk}/finish", json={"rating": "fit", "actual_minutes": estimated + 9})
    assert finished.status_code == 200
    assert client.post(f"/api/walks/{walk}/finish", json={"rating": "fit"}).status_code == 409
    assert client.post(f"/api/routes/{first['request_id']}/start", json={"kind": "nope"}).status_code == 422

    add_mark(client, tester, place_id(client, "Чистые пруды"))

    stats = client.get("/api/admin/stats", headers=admin).json()
    assert stats["catalog"]["places"] >= stats["targets"]["places"]
    assert stats["requests"]["total"] == 2 and stats["requests"]["chosen"] == 1
    assert stats["requests"]["chosen_share"] == 0.5
    assert stats["requests"]["three_variants_share"] == 1.0
    assert stats["walks"]["fit_share"] == 1.0
    assert abs(stats["walks"]["time_deviation"] - 9 / estimated) < 0.002
    assert stats["marks"]["published"] == 1
    assert stats["users"]["testers"] == 1
    assert stats["catalog"]["by_status"]["repair"] == 1


# ---------- где закончить прогулку ----------

def test_default_finish_is_loop_without_point_b(client):
    data = build(client).json()
    assert data["status"] == "ok"
    assert data["finish"]["type"] == "loop"
    assert data["is_loop"] is True


def test_finish_at_point_b_requires_point(client):
    response = build(client, finish="point")
    assert response.status_code == 422
    assert "точку Б" in response.json()["detail"]


def test_finish_at_point_b(client):
    data = build(client, finish="point", end={"lat": 55.7520, "lon": 37.6175, "name": "Кремль"}).json()
    assert data["status"] == "ok"
    assert data["finish"]["type"] == "point"
    assert data["finish"]["point"]["name"] == "Кремль"


def test_finish_at_metro_picks_a_station(client):
    data = build(client, finish="metro", limit={"mode": "time", "value": 120, "approx": False}).json()
    assert data["status"] == "ok"
    station = data["finish"]["point"]
    assert station["name"].startswith("м. ")
    for variant in data["variants"]:
        # маршрут заканчивается у выбранной станции
        assert variant["geometry"][-1] == [round(station["lat"], 6), round(station["lon"], 6)]


def test_free_finish_ends_at_last_stop(client):
    data = build(client, finish="any", limit={"mode": "time", "value": 120, "approx": False}).json()
    assert data["status"] == "ok"
    assert data["finish"]["type"] == "any"
    assert data["finish"]["point"] is None
    for variant in data["variants"]:
        last = variant["stops"][-1]["place"]
        assert variant["geometry"][-1] == [round(last["lat"], 6), round(last["lon"], 6)]
        assert variant["final_leg_km"] == 0
        assert variant["total_minutes"] <= 120 * 1.05 + 1



# ---------- премодерация отметок ----------

def test_status_change_waits_for_moderator(client):
    author = register(client, "walker")
    place = place_id(client, "Парк «Зарядье»")
    data = add_mark(client, author, place, status="closed", text="Парк закрыт, ворота заперты", approve=False).json()
    assert data["mark"]["state"] == "pending"
    assert data["place_status"] is None
    # Пока модератор не проверил, статус места не меняется и отметку не видно в карточке.
    card = client.get(f"/api/places/{place}").json()
    assert card["status"] == "ok"
    assert all(m["id"] != data["mark"]["id"] for m in card["marks"])
    # Автор видит отметку у себя как «на проверке».
    mine = client.get("/api/marks/mine", headers=author).json()
    assert mine[0]["state"] == "pending"

    moderator = auth(client, "moderator", "moder123")
    queue = client.get("/api/moderation/pending", headers=moderator).json()
    assert [m["id"] for m in queue] == [data["mark"]["id"]]
    response = client.post(f"/api/moderation/marks/{data['mark']['id']}/review",
                           json={"action": "approve"}, headers=moderator)
    assert response.json()["place_status"] == "closed"
    assert client.get(f"/api/places/{place}").json()["status"] == "closed"
    assert client.get("/api/moderation/pending", headers=moderator).json() == []
    # Повторно проверить нельзя.
    again = client.post(f"/api/moderation/marks/{data['mark']['id']}/review",
                        json={"action": "approve"}, headers=moderator)
    assert again.status_code == 409


def test_moderator_rejects_status_change(client):
    author = register(client, "walker")
    place = place_id(client, "Парк «Зарядье»")
    mark = add_mark(client, author, place, status="repair", text="Всё перекопано, не пройти",
                    approve=False).json()["mark"]
    moderator = auth(client, "moderator", "moder123")
    response = client.post(f"/api/moderation/marks/{mark['id']}/review",
                           json={"action": "reject", "reason": "На фото другое место"}, headers=moderator)
    assert response.status_code == 200
    assert client.get(f"/api/places/{place}").json()["status"] == "ok"
    mine = client.get("/api/marks/mine", headers=author).json()
    assert mine[0]["state"] == "rejected"
    assert "На фото другое место" in mine[0]["reject_reason"]


def test_mark_confirming_current_status_is_published_at_once(client):
    author = register(client, "walker")
    place = place_id(client, "Парк «Зарядье»")
    mark = add_mark(client, author, place, status="ok", text="Всё открыто, гуляют люди", approve=False).json()["mark"]
    assert mark["state"] == "published"


def test_moderator_mark_is_published_at_once(client):
    moderator = auth(client, "moderator", "moder123")
    place = place_id(client, "Парк «Зарядье»")
    data = add_mark(client, moderator, place, status="repair", text="Ремонт дорожек до конца месяца",
                    approve=False).json()
    assert data["mark"]["state"] == "published"
    assert data["place_status"] == "repair"


def test_pending_queue_requires_moderator(client):
    user = auth(client, "user", "user123")
    assert client.get("/api/moderation/pending", headers=user).status_code == 403


# ---------- станции метро для точек А и Б ----------

def test_metro_list(client):
    stations = client.get("/api/metro").json()
    assert len(stations) >= 250
    names = [s["name"] for s in stations]
    for name in ("м. Тверская", "м. Авиамоторная", "м. Аминьевская", "м. Окская", "м. Ховрино", "м. Потапово"):
        assert name in names, name
    assert len(set(names)) == len(names)


def test_geocode_finds_metro_station(client):
    for query in ("Тверская", "метро тверская", "м. Тверская"):
        results = client.get(f"/api/geocode?q={query}").json()["results"]
        assert results[0]["name"] == "м. Тверская", query
        assert results[0]["source"] == "metro"


def test_geocode_metro_ignores_yo(client):
    results = client.get("/api/geocode?q=савеловская").json()["results"]
    assert results[0]["name"] == "м. Савёловская"


def test_route_can_start_at_metro(client):
    station = next(s for s in client.get("/api/metro").json() if s["name"] == "м. Тверская")
    data = build(client, start=station, finish="metro").json()
    assert data["status"] == "ok"
    assert data["variants"][0]["geometry"][0] == [round(station["lat"], 6), round(station["lon"], 6)]


def test_new_places_from_file_are_added_to_existing_database(client, tmp_path):
    import json
    from backend.config import settings
    from backend.seed import seed
    before = len(client.get("/api/places").json())
    extra = tmp_path / "data"
    extra.mkdir()
    places = json.loads((settings.data_dir / "places.json").read_text(encoding="utf-8"))
    places.append({"name": "Тестовый сквер", "category": "park", "lat": 55.7601, "lon": 37.6301,
                   "visit_minutes": 10, "popularity": 1, "address": "", "description": ""})
    (extra / "places.json").write_text(json.dumps(places, ensure_ascii=False), encoding="utf-8")
    old_dir = settings.data_dir
    settings.data_dir = extra
    try:
        seed()
        seed()   # повторный запуск ничего не дублирует
    finally:
        settings.data_dir = old_dir
    after = client.get("/api/places").json()
    assert len(after) == before + 1
    assert any(p["name"] == "Тестовый сквер" for p in after)
