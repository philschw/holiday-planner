# Holiday budget planner

A small, mobile-friendly Flask app for planning a family holiday budget.
A trip is an ordered list of **stops** and **legs**; each has **options**
(one is chosen) and an option can carry **extra cost lines** (fuel, tolls,
an extra hotel night). The total is the sum of the chosen options, shown
against the budget, with placeholder items counted as "estimated".

On first start the database is filled with the current trip
(Sicily 2027, CHF, budget 2'500). All its amounts are rough starter
guesses to be replaced with real prices.

## Pages

- **Trips** (`/`): all trips; start a new one or copy an old one.
- **Trip overview**: timeline of stops and legs with the chosen option and
  cost, total versus budget at the top, reorder with the arrows.
- **Stop/leg detail**: options side by side, "Choose this", and how much
  each option would change the total.
- **Forms**: add or edit stops, legs, options and their extra lines.
- **Summary**: totals by category and by item, print or save as PDF, CSV download.
- **Packing list** (per trip): checks the weather for each stop, then builds a
  tick-box list for adults, kids and shared things. Tick items off, add your
  own, remove what you don't need (removed items can be put back). "Laundry
  available" caps per-day items such as underwear and socks. "Untick all"
  resets the ticks for packing on the way home.
- **Map** (per trip): the route drawn over real country borders (Natural
  Earth, bundled in `geo/`, no map service needed) with a
  dot per stop, drive and ferry legs, and a temperature badge (typical or
  forecast low–high for your dates) on each stop. Where a leg starts and ends
  is shown too, as a small "passing through" dot (e.g. the ferry port), taken
  from the leg's From/To fields or its title ("Genoa to Palermo"). Stops still marked TBD get
  a guessed spot along the route. Home (start and end) comes from "Home" under
  Edit trip, or is guessed from the first leg ("Switzerland to Genoa").
  Places and weather are looked up online the first time the map is opened
  and again only when the trip changes, or once a day when the trip is close
  enough for a real forecast; "Refresh weather" checks again on demand.
- **Settings** (`/settings/packing`): the master packing list. Each item has a
  category, who it's for (everyone, adults, kids), when it's needed (always,
  warm, cool, cold, rain) and whether it's one per day. Changes flow into every
  trip's list the next time it's opened; ticks are kept.

## Weather

Uses the free Open-Meteo APIs (no key, no account). Each stop's dates come
from the trip start date plus the nights of earlier stops, and its place from
the stop title, or from "Place for the weather" on the stop (e.g. `Palermo`
for a stop called "Sicily"). A place can be a town (`Como`), a town with its
country or region when the name is ambiguous (`Como, Italy`), or coordinates
copied from a map app (`45.81, 9.08`, optionally after a name:
`Bellagio 45.98, 9.26`). Stops marked TBD are skipped. If the whole stay is
within the next 15 days you get the real forecast; further out you get the
typical weather from the same dates in the last three years. If the lookup
fails (no internet, place not found), the list falls back to covering every
kind of weather and you can untick what won't apply. The container needs
outbound internet to `*.open-meteo.com`.

## Run on a laptop

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py          # http://localhost:5000
```

Tests: `.venv/bin/pip install pytest && .venv/bin/python -m pytest`

## Run on carbon (Docker)

1. Copy this `holiday-planner/` folder next to the `docker-compose.yml` on carbon.
2. Add the service from `docker-compose.example.yml` to that compose file.
3. `docker compose up -d --build holiday-planner`
4. Open `http://carbon:8095` at home or over the VPN.
5. Add `holiday-planner/data/` to the NAS backup sync.

Rebuild after code changes with the same command; `data/` is untouched.

## Updating carbon from an older version

The database is migrated automatically on start: new tables are added and the
`item` table gets one new column. Nothing existing is changed or removed. Before
the first migration a copy is saved as `data/planner-before-packing-<time>.db`.

1. Replace the code in `~/media/holiday-planner` with the new version, but keep
   the `data/` folder as it is.
2. `docker compose up -d --build holiday-planner`
3. Open the trip and tap **Packing list**.

To roll back: stop the container, put the old code back, copy
`data/planner-before-packing-*.db` over `data/planner.db`, rebuild.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DB_PATH` | `./data/planner.db` (`/data/planner.db` in Docker) | SQLite file |
| `BACKUP_MINUTES` | `60` | At most one backup per this many minutes, taken before a change |
| `BACKUP_KEEP` | `30` | Rolling backups kept in `data/backups/` |
| `APP_USER`, `APP_PASSWORD` | unset | Optional shared login; off unless both are set |
| `SEED_STARTER` | `1` | Set to `0` to start with an empty database |

`python seed.py` adds another copy of the starter trip to an existing database.

## Data

Everything lives in `data/`: `planner.db`, `backups/` (consistent
snapshots via SQLite's backup API, written atomically) and `secret_key`.
Restore by stopping the container and copying a backup over `planner.db`.

## Still open

- Genoa: 1 or 2 nights (seeded as 1, marked estimate).
- Ferry operator and crossing (seeded as "operator TBD").
- Login for a second person: set `APP_USER`/`APP_PASSWORD` if wanted.

Country outlines: `geo/countries.json` is built from Natural Earth 1:50m
(public domain) with `tools/build_countries.py`; see that script to rebuild.
