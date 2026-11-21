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
