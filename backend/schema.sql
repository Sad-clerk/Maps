-- Схема базы данных сервиса городских прогулок (SQLite).

CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT    NOT NULL,
    role           TEXT    NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'moderator', 'admin')),
    is_blocked     INTEGER NOT NULL DEFAULT 0,
    blocked_reason TEXT,
    created_at     TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL,
    expires_at TEXT    NOT NULL
);

-- Каталог мест.
CREATE TABLE IF NOT EXISTS places (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT    NOT NULL,
    category          TEXT    NOT NULL CHECK (category IN ('park', 'architecture', 'embankment', 'museum', 'food')),
    lat               REAL    NOT NULL,
    lon               REAL    NOT NULL,
    visit_minutes     INTEGER NOT NULL DEFAULT 10,
    description       TEXT    NOT NULL DEFAULT '',
    address           TEXT    NOT NULL DEFAULT '',
    popularity        INTEGER NOT NULL DEFAULT 2 CHECK (popularity BETWEEN 1 AND 3),
    status            TEXT    NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'repair', 'closed')),
    status_updated_at TEXT,
    source            TEXT    NOT NULL DEFAULT 'seed',
    partner_note      TEXT    NOT NULL DEFAULT '',
    is_active         INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL
);

-- Отметки пользователей о местах.
CREATE TABLE IF NOT EXISTS marks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id      INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status        TEXT    NOT NULL CHECK (status IN ('ok', 'repair', 'closed')),
    text          TEXT    NOT NULL,
    photo_file    TEXT,
    state         TEXT    NOT NULL CHECK (state IN ('pending', 'published', 'rejected', 'removed')),
    reject_reason TEXT,
    created_at    TEXT    NOT NULL,
    moderated_by  INTEGER REFERENCES users(id),
    moderated_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_marks_place ON marks(place_id, created_at);

-- Подтверждения «всё ещё так».
CREATE TABLE IF NOT EXISTS confirmations (
    mark_id    INTEGER NOT NULL REFERENCES marks(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL,
    PRIMARY KEY (mark_id, user_id)
);

-- Жалобы на отметки.
CREATE TABLE IF NOT EXISTS complaints (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    mark_id     INTEGER NOT NULL REFERENCES marks(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reason      TEXT    NOT NULL,
    state       TEXT    NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'accepted', 'declined')),
    created_at  TEXT    NOT NULL,
    resolved_by INTEGER REFERENCES users(id),
    resolved_at TEXT,
    UNIQUE (mark_id, user_id)
);

-- История статусов места. Текущий статус = последнее активное событие.
CREATE TABLE IF NOT EXISTS status_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id   INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    status     TEXT    NOT NULL CHECK (status IN ('ok', 'repair', 'closed')),
    source     TEXT    NOT NULL CHECK (source IN ('mark', 'moderator')),
    mark_id    INTEGER REFERENCES marks(id) ON DELETE CASCADE,
    actor_id   INTEGER REFERENCES users(id),
    comment    TEXT    NOT NULL DEFAULT '',
    is_active  INTEGER NOT NULL DEFAULT 1,
    created_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_place ON status_events(place_id, id);

-- Журнал запросов на маршрут (для статистики).
CREATE TABLE IF NOT EXISTS route_requests (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at     TEXT    NOT NULL,
    params_json    TEXT    NOT NULL,
    status         TEXT    NOT NULL,
    build_ms       INTEGER NOT NULL,
    routing_source TEXT    NOT NULL DEFAULT '',
    variants_json  TEXT    NOT NULL DEFAULT '[]',
    chosen_kind    TEXT,
    chosen_at      TEXT
);

-- Прогулки: пользователь нажал «Иду по этому маршруту».
CREATE TABLE IF NOT EXISTS walks (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id         TEXT    NOT NULL UNIQUE,
    request_id        INTEGER NOT NULL REFERENCES route_requests(id) ON DELETE CASCADE,
    user_id           INTEGER REFERENCES users(id) ON DELETE SET NULL,
    kind              TEXT    NOT NULL,
    est_distance_km   REAL    NOT NULL,
    est_total_minutes INTEGER NOT NULL,
    started_at        TEXT    NOT NULL,
    finished_at       TEXT,
    actual_minutes    INTEGER,
    rating            TEXT CHECK (rating IN ('fit', 'unfit'))
);
