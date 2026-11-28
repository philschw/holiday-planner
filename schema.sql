-- Holiday budget planner schema. Amounts are stored as integer cents.

CREATE TABLE IF NOT EXISTS trip (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL,
    currency     TEXT    NOT NULL DEFAULT 'CHF',
    budget_cents INTEGER NOT NULL DEFAULT 0,
    start_date   TEXT,
    notes        TEXT    NOT NULL DEFAULT '',
    home_place   TEXT    NOT NULL DEFAULT '',  -- where the trip starts and ends, for the map (v3)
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
    notes          TEXT    NOT NULL DEFAULT '',
    weather_place  TEXT    NOT NULL DEFAULT '', -- place name for the weather lookup (added in v2)
    from_place     TEXT    NOT NULL DEFAULT '', -- legs: where it starts, for the map (v3)
    to_place       TEXT    NOT NULL DEFAULT ''  -- legs: where it ends, for the map (v3)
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

-- ------------------------------------------------------------ packing (v2)

-- Master packing list, edited under Settings.
CREATE TABLE IF NOT EXISTS packing_master (
    id        INTEGER PRIMARY KEY,
    name      TEXT    NOT NULL,
    category  TEXT    NOT NULL DEFAULT 'other',
    audience  TEXT    NOT NULL DEFAULT 'everyone',  -- everyone, adults, kids
    condition TEXT    NOT NULL DEFAULT 'always',    -- always, warm, cool, cold, rain
    per_day   INTEGER NOT NULL DEFAULT 0,           -- 1 = one per day of the trip
    position  INTEGER NOT NULL DEFAULT 0
);

-- One packing list per trip: which conditions apply, laundry, cached weather.
CREATE TABLE IF NOT EXISTS packing_list (
    trip_id         INTEGER PRIMARY KEY REFERENCES trip(id) ON DELETE CASCADE,
    conditions      TEXT    NOT NULL DEFAULT '',   -- comma separated, in use
    auto_conditions TEXT    NOT NULL DEFAULT '',   -- what the weather suggested
    weather_json    TEXT    NOT NULL DEFAULT '',
    weather_at      TEXT,
    laundry         INTEGER NOT NULL DEFAULT 0,
    laundry_days    INTEGER NOT NULL DEFAULT 4     -- wash every this many days
);

-- The trip's tick-box list. master_id is NULL for items added by hand.
CREATE TABLE IF NOT EXISTS packing_item (
    id        INTEGER PRIMARY KEY,
    trip_id   INTEGER NOT NULL REFERENCES trip(id) ON DELETE CASCADE,
    master_id INTEGER,
    name      TEXT    NOT NULL,
    category  TEXT    NOT NULL DEFAULT 'other',
    audience  TEXT    NOT NULL DEFAULT 'everyone',
    condition TEXT    NOT NULL DEFAULT 'always',
    qty       INTEGER,
    checked   INTEGER NOT NULL DEFAULT 0,
    removed   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS packing_item_trip ON packing_item(trip_id);

-- ------------------------------------------------------------ map (v3)

-- Last drawn route map per trip: places, temperatures, and what the trip
-- looked like then (signature) so the page can say when it's out of date.
CREATE TABLE IF NOT EXISTS trip_map (
    trip_id   INTEGER PRIMARY KEY REFERENCES trip(id) ON DELETE CASCADE,
    data_json TEXT    NOT NULL,
    signature TEXT    NOT NULL,
    made_at   TEXT    NOT NULL
);
