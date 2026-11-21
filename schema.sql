-- Holiday budget planner schema. Amounts are stored as integer cents.

CREATE TABLE IF NOT EXISTS trip (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL,
    currency     TEXT    NOT NULL DEFAULT 'CHF',
    budget_cents INTEGER NOT NULL DEFAULT 0,
    start_date   TEXT,
    notes        TEXT    NOT NULL DEFAULT '',
    created_at   TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS item (
    id             INTEGER PRIMARY KEY,
    trip_id        INTEGER NOT NULL REFERENCES trip(id) ON DELETE CASCADE,
    position       INTEGER NOT NULL,
    kind           TEXT    NOT NULL CHECK (kind IN ('stop', 'leg')),
    title          TEXT    NOT NULL,
    nights         REAL,
    is_placeholder INTEGER NOT NULL DEFAULT 0,
    notes          TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS item_trip ON item(trip_id, position);

CREATE TABLE IF NOT EXISTS option (
    id           INTEGER PRIMARY KEY,
    item_id      INTEGER NOT NULL REFERENCES item(id) ON DELETE CASCADE,
    label        TEXT    NOT NULL,
    category     TEXT    NOT NULL DEFAULT 'other',
    amount_cents INTEGER NOT NULL DEFAULT 0,
    chosen       INTEGER NOT NULL DEFAULT 0,
    link         TEXT    NOT NULL DEFAULT '',
    notes        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS option_item ON option(item_id);

-- Extra cost lines carried by an option (fuel, tolls, extra hotel night, ...).
CREATE TABLE IF NOT EXISTS subline (
    id           INTEGER PRIMARY KEY,
    option_id    INTEGER NOT NULL REFERENCES option(id) ON DELETE CASCADE,
    label        TEXT    NOT NULL,
    category     TEXT    NOT NULL DEFAULT 'other',
    amount_cents INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS subline_option ON subline(option_id);

-- Small key/value table, e.g. to remember that the starter trip was added.
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
