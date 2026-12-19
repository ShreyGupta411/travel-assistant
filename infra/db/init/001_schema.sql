-- Initial schema. Runs once, when the database volume is first created.
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    city          TEXT NOT NULL DEFAULT 'delhi',
    session_count INT NOT NULL DEFAULT 0          -- drives the comfort-personalisation prompt in session 2 or 3
);

CREATE TABLE saved_places (
    id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id  UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label    TEXT NOT NULL,                        -- Home, Office, ...
    location GEOGRAPHY(POINT, 4326) NOT NULL
);

-- Base comfort per mode (0..1). Missing rows fall back to the city default.
CREATE TABLE comfort_preferences (
    user_id      UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mode         TEXT NOT NULL,
    base_comfort REAL NOT NULL CHECK (base_comfort BETWEEN 0 AND 1),
    source       TEXT NOT NULL DEFAULT 'default',  -- default | user | learned
    PRIMARY KEY (user_id, mode)
);

-- Trip records extracted from receipts. Only extracted fields are kept, never raw email.
CREATE TABLE trips (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider      TEXT NOT NULL,                   -- rapido | uber | ola | ...
    mode          TEXT NOT NULL,
    vehicle_class TEXT,
    pickup        GEOGRAPHY(POINT, 4326),
    dropoff       GEOGRAPHY(POINT, 4326),
    started_at    TIMESTAMPTZ NOT NULL,
    duration_min  REAL,
    distance_km   REAL,
    fare_inr      NUMERIC(10,2),
    surge_inr     NUMERIC(10,2),
    confidence    REAL NOT NULL DEFAULT 1.0,
    content_hash  TEXT UNIQUE                      -- dedupe of booking + invoice mails
);

-- Observed travel times for static speed profiles (Timescale hypertable).
CREATE TABLE travel_observations (
    observed_at  TIMESTAMPTZ NOT NULL,
    corridor_id  TEXT NOT NULL,
    mode         TEXT NOT NULL,
    distance_km  REAL NOT NULL,
    duration_min REAL NOT NULL
);
SELECT create_hypertable('travel_observations', 'observed_at');

-- Backend-configurable settings, per city with optional per-user override.
CREATE TABLE settings (
    city    TEXT NOT NULL,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    key     TEXT NOT NULL,
    value   JSONB NOT NULL,
    UNIQUE (city, user_id, key)
);
INSERT INTO settings (city, user_id, key, value)
VALUES ('delhi', NULL, 'proactive_margin', '0.30'),
       ('delhi', NULL, 'data_mode', '"static"');

-- Row-level security keeps one user's data out of another user's context.
ALTER TABLE trips ENABLE ROW LEVEL SECURITY;
ALTER TABLE saved_places ENABLE ROW LEVEL SECURITY;
ALTER TABLE comfort_preferences ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_trips  ON trips               USING (user_id::text = current_setting('app.user_id', true));
CREATE POLICY own_places ON saved_places        USING (user_id::text = current_setting('app.user_id', true));
CREATE POLICY own_prefs  ON comfort_preferences USING (user_id::text = current_setting('app.user_id', true));
