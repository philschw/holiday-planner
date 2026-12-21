"""Holiday budget planner: a small Flask app for planning a trip budget.

A trip is an ordered list of items (stops and legs). Each item has options,
exactly one of which is chosen, and an option can carry extra sub-lines
(fuel, tolls, an extra hotel night). The trip total is the sum of the chosen
options including their sub-lines.

Configuration (environment variables):
  DB_PATH         SQLite file (default: ./data/planner.db)
  BACKUP_KEEP     number of rolling backups to keep (default 30)
  BACKUP_MINUTES  minimum minutes between backups (default 60)
  APP_USER, APP_PASSWORD   optional shared login (HTTP basic auth)
  SEED_STARTER    set to 0 to start with an empty database
"""

import csv
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import math
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (
    Flask, Response, abort, current_app, flash, g, redirect, render_template,
    request, url_for,
)

import seed
import tripmap
import weather

BASE_DIR = Path(__file__).resolve().parent

CATEGORIES = ["lodging", "food", "activities", "fuel", "tolls", "ferry", "parking", "other"]
CURRENCIES = ["CHF", "EUR"]
AUDIENCES = {"everyone": "Everyone (shared)", "adults": "Adults", "kids": "Kids"}
PACK_CATEGORIES = ["documents", "clothes", "shoes", "toiletries", "health", "beach",
                   "tech", "car", "fun", "other"]
NEW_CATEGORY = "__new__"  # picker value that means "use the text box"


# ---------------------------------------------------------------- database

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DB_PATH"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def trip_columns(db):
    return {r["name"] for r in db.execute("PRAGMA table_info(trip)")}


def item_columns(db):
    return {r["name"] for r in db.execute("PRAGMA table_info(item)")}


def backup_before_migration():
    """Keep a copy of a v1 database before its first schema change."""
    db_path = Path(current_app.config["DB_PATH"])
    if not db_path.exists():
        return
    con = sqlite3.connect(db_path, timeout=10)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(item)")}
        if not cols or "weather_place" in cols:
            return  # brand new database, or already migrated
        target = db_path.parent / f"{db_path.stem}-before-packing-{datetime.now():%Y%m%d-%H%M%S}.db"
        tmp = target.with_suffix(".tmp")
        dst = sqlite3.connect(tmp)
        try:
            con.backup(dst)
        finally:
            dst.close()
        os.replace(tmp, target)
    finally:
        con.close()


def init_db(seed_starter=True):
    """Create missing tables, migrate older databases, add starter data once.

    Migrations only ever add tables or columns, so existing trips stay as they
    are. A v1 database is copied to data/planner-before-packing-*.db first.
    """
    backup_before_migration()
    db = get_db()
    db.execute("BEGIN IMMEDIATE")  # serialise first start across gunicorn workers
    try:
        for statement in (BASE_DIR / "schema.sql").read_text().split(";"):
            if statement.strip():
                db.execute(statement)
        if "weather_place" not in item_columns(db):
            db.execute("ALTER TABLE item ADD COLUMN weather_place TEXT NOT NULL DEFAULT ''")
        for col in ("from_place", "to_place"):
            if col not in item_columns(db):
                db.execute(f"ALTER TABLE item ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        if "home_place" not in trip_columns(db):
            db.execute("ALTER TABLE trip ADD COLUMN home_place TEXT NOT NULL DEFAULT ''")
        already_seeded = db.execute("SELECT 1 FROM meta WHERE key = 'seeded'").fetchone()
        has_trips = db.execute("SELECT 1 FROM trip LIMIT 1").fetchone()
        if seed_starter and not already_seeded and not has_trips:
            seed.insert_trip(db)
        db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('seeded', '1')")
        packing_seeded = db.execute("SELECT 1 FROM meta WHERE key = 'packing_seeded'").fetchone()
        has_master = db.execute("SELECT 1 FROM packing_master LIMIT 1").fetchone()
        if not packing_seeded and not has_master:
            seed.insert_packing_defaults(db)
        db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('packing_seeded', '1')")
        db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', '3')")
        db.commit()
    except Exception:
        db.rollback()
        raise


def maybe_backup():
    """Rolling backup of the database, at most once per BACKUP_MINUTES.

    Uses SQLite's online backup API into a temp file, then an atomic rename,
    so a backup is never half written and never catches a half-done change.
    """
    db_path = Path(current_app.config["DB_PATH"])
    if not db_path.exists():
        return
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    existing = sorted(backup_dir.glob(f"{db_path.stem}-*.db"))
    interval = current_app.config["BACKUP_MINUTES"] * 60
    if existing and time.time() - existing[-1].stat().st_mtime < interval:
        return
    target = backup_dir / f"{db_path.stem}-{datetime.now():%Y%m%d-%H%M%S}.db"
    tmp = target.with_suffix(".tmp")
    src = sqlite3.connect(db_path, timeout=10)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.replace(tmp, target)
    existing = sorted(backup_dir.glob(f"{db_path.stem}-*.db"))
    for old in existing[: -current_app.config["BACKUP_KEEP"]]:
        old.unlink(missing_ok=True)


# ---------------------------------------------------------------- helpers

def parse_amount(text):
    """Parse '1200', "1'200.50", '1 200,50' or '45,5' into integer cents."""
    s = (text or "").strip().replace("'", "").replace("’", "").replace(" ", "")
    s = re.sub(r"^(CHF|EUR|€)", "", s, flags=re.I)
    if not s:
        return 0
    if "," in s and "." not in s and re.search(r",\d{1,2}$", s):
        s = s.replace(",", ".")
    s = s.replace(",", "")
    try:
        value = float(s)
    except ValueError:
        raise ValueError(f"'{text}' is not a valid amount")
    if value < 0:
        raise ValueError("Amounts can't be negative")
    return round(value * 100)


def parse_nights(text):
    s = (text or "").strip().replace(",", ".")
    if not s:
        return None
    try:
        value = float(s)
    except ValueError:
        raise ValueError(f"'{text}' is not a valid number of nights")
    return int(value) if value.is_integer() else value


def money(cents, signed=False):
    """Format cents Swiss style: 2'500 or 1'234.50."""
    cents = cents or 0
    sign = ""
    if signed:
        sign = "+" if cents > 0 else ("−" if cents < 0 else "±")
    elif cents < 0:
        sign = "−"
    value = abs(cents) / 100
    text = f"{value:,.0f}" if abs(cents) % 100 == 0 else f"{value:,.2f}"
    return sign + text.replace(",", "'")


def fmt_nights(n):
    if n is None:
        return ""
    n = int(n) if float(n).is_integer() else n
    return f"{n} night" + ("" if n == 1 else "s")


def form_text(name, default=""):
    return (request.form.get(name) or default).strip()


def pack_category(value):
    """Tidy a packing category name; anything goes, empty means 'other'."""
    value = " ".join((value or "").split()).lower()[:30]
    return value if value and value != NEW_CATEGORY else "other"


def form_pack_category(name):
    """Category from a picker: the select, or the text box next to it for a new one."""
    new = request.form.get(f"{name}_new", "").strip()
    return pack_category(new or request.form.get(name))


def pack_categories():
    """Built-in packing categories first, then any made up on the lists."""
    used = {r[0] for r in get_db().execute(
        "SELECT category FROM packing_master UNION SELECT category FROM packing_item")}
    return PACK_CATEGORIES + sorted(used - set(PACK_CATEGORIES))


def pack_cat_key(category):
    order = {c: n for n, c in enumerate(PACK_CATEGORIES)}
    return (order.get(category, len(order)), category)


def form_category(name="category"):
    value = request.form.get(name, "other")
    return value if value in CATEGORIES else "other"


def row_or_404(sql, args):
    row = get_db().execute(sql, args).fetchone()
    if row is None:
        abort(404)
    return row


def load_trip(trip_id):
    """Load a trip with its items, options and sub-lines, plus all totals."""
    db = get_db()
    trip = dict(row_or_404("SELECT * FROM trip WHERE id = ?", (trip_id,)))
    items = [dict(r) for r in db.execute(
        "SELECT * FROM item WHERE trip_id = ? ORDER BY position, id", (trip_id,))]
    options = [dict(r) for r in db.execute(
        "SELECT o.* FROM option o JOIN item i ON i.id = o.item_id"
        " WHERE i.trip_id = ? ORDER BY o.id", (trip_id,))]
    sublines = [dict(r) for r in db.execute(
        "SELECT s.* FROM subline s JOIN option o ON o.id = s.option_id"
        " JOIN item i ON i.id = o.item_id WHERE i.trip_id = ? ORDER BY s.id", (trip_id,))]

    subs_by_option = {}
    for s in sublines:
        subs_by_option.setdefault(s["option_id"], []).append(s)
    opts_by_item = {}
    for o in options:
        o["sublines"] = subs_by_option.get(o["id"], [])
        o["total_cents"] = o["amount_cents"] + sum(s["amount_cents"] for s in o["sublines"])
        opts_by_item.setdefault(o["item_id"], []).append(o)

    by_category = {c: 0 for c in CATEGORIES}
    total = estimated = nights = 0
    for item in items:
        item["options"] = opts_by_item.get(item["id"], [])
        item["chosen"] = next((o for o in item["options"] if o["chosen"]), None)
        item["total_cents"] = item["chosen"]["total_cents"] if item["chosen"] else 0
        total += item["total_cents"]
        if item["is_placeholder"]:
            estimated += item["total_cents"]
        if item["kind"] == "stop" and item["nights"]:
            nights += item["nights"]
        if item["chosen"]:
            by_category[item["chosen"]["category"]] += item["chosen"]["amount_cents"]
            for s in item["chosen"]["sublines"]:
                by_category[s["category"]] += s["amount_cents"]
        for o in item["options"]:
            o["diff_cents"] = o["total_cents"] - item["total_cents"]

    for item in items:
        for o in item["options"]:
            o["trip_total_if_chosen"] = total + o["diff_cents"]

    trip.update(
        items=items,
        total_cents=total,
        estimated_cents=estimated,
        firm_cents=total - estimated,
        remaining_cents=trip["budget_cents"] - total,
        by_category={c: v for c, v in by_category.items() if v},
        nights=nights,
        used_pct=round(100 * total / trip["budget_cents"]) if trip["budget_cents"] else None,
    )
    return trip


def renumber(trip_id):
    db = get_db()
    ids = [r["id"] for r in db.execute(
        "SELECT id FROM item WHERE trip_id = ? ORDER BY position, id", (trip_id,))]
    for pos, item_id in enumerate(ids, start=1):
        db.execute("UPDATE item SET position = ? WHERE id = ?", (pos, item_id))


def choose_option(item_id, option_id):
    get_db().execute(
        "UPDATE option SET chosen = (id = ?) WHERE item_id = ?", (option_id, item_id))


def item_trip_id(item_id):
    return row_or_404("SELECT trip_id FROM item WHERE id = ?", (item_id,))["trip_id"]


def option_row(option_id):
    return row_or_404(
        "SELECT o.*, i.trip_id FROM option o JOIN item i ON i.id = o.item_id WHERE o.id = ?",
        (option_id,))


def copy_trip(trip_id, new_name):
    data = load_trip(trip_id)
    copy = {
        "name": new_name,
        "currency": data["currency"],
        "budget": data["budget_cents"] / 100,
        "start_date": None,
        "notes": data["notes"],
        "items": [
            (i["kind"], i["title"], i["nights"], bool(i["is_placeholder"]), i["notes"], [
                (o["label"], o["category"], o["amount_cents"] / 100, bool(o["chosen"]), o["notes"],
                 [(s["label"], s["category"], s["amount_cents"] / 100) for s in o["sublines"]])
                for o in i["options"]
            ])
            for i in data["items"]
        ],
    }
    db = get_db()
    new_id = seed.insert_trip(db, copy)
    db.execute("UPDATE trip SET home_place = ? WHERE id = ?", (data.get("home_place") or "", new_id))
    # keep links too, insert_trip doesn't know about them
    old_links = [o["link"] for i in data["items"] for o in i["options"]]
    new_ids = [r["id"] for r in db.execute(
        "SELECT o.id FROM option o JOIN item i ON i.id = o.item_id"
        " WHERE i.trip_id = ? ORDER BY i.position, o.id", (new_id,))]
    for oid, link in zip(new_ids, old_links):
        db.execute("UPDATE option SET link = ? WHERE id = ?", (link, oid))
    new_items = [r["id"] for r in db.execute(
        "SELECT id FROM item WHERE trip_id = ? ORDER BY position, id", (new_id,))]
    for iid, old in zip(new_items, data["items"]):
        db.execute("UPDATE item SET weather_place = ?, from_place = ?, to_place = ? WHERE id = ?",
                   (old["weather_place"], old["from_place"], old["to_place"], iid))
    return new_id


# ---------------------------------------------------------------- map

def is_ferry(item):
    chosen = item.get("chosen")
    if chosen and chosen["category"] == "ferry":
        return True
    return bool(re.search(r"ferry|boat", (chosen or {}).get("label", "") or item["title"], re.I))


def leg_ends(title, from_place="", to_place=""):
    """Where a leg starts and ends, as typed: the From/To fields, else read from
    the title ('Genoa to Palermo'). '-' means none. Returns (from, to)."""
    m = re.match(r"\s*(?:from\s+)?(.+?)\s+to\s+(.+?)\s*$", title or "", re.I)
    ends = [from_place or (m.group(1) if m else ""), to_place or (m.group(2) if m else "")]
    return tuple("" if e.strip() == "-" else e.strip() for e in ends)


def is_home_text(text):
    return bool(re.search(r"\bhome\b", text or "", re.I))


def home_query(trip):
    """Where the trip starts and ends: the trip's home place, else guessed from
    the first or last leg ('Switzerland to Genoa' -> 'Switzerland')."""
    if (trip.get("home_place") or "").strip():
        return weather.place_query(trip["home_place"])
    items = trip["items"]
    for item, end in ((items[0] if items else None, 0), (items[-1] if items else None, 1)):
        if item and item["kind"] == "leg":
            text = leg_ends(item["title"], item.get("from_place", ""), item.get("to_place", ""))[end]
            if text and not is_home_text(text):
                return weather.place_query(text)
    return None


RANK = {"via": 1, "home": 2, "stop": 3}
FAR_VIA_KM = 600  # a place guessed from a leg title further than this from the route is dropped


def map_route(trip):
    """The route as points (home, leg ends, stops, home) and the legs between them.

    A leg's start and end show up as small 'via' points, e.g. the ferry port
    you drive to but don't stay at. Neighbouring points naming the same place
    are merged, keeping the stop (or home) over a via point.
    """
    home = home_query(trip)
    points, legs, ferry = [], [], False

    def names(p):
        return {n.lower() for n in (p["title"], p["query"] or "") if n} - {"home"} | (
            {"home"} if p["kind"] == "home" else set())

    def add(point):
        nonlocal ferry
        if points and names(points[-1]) & names(point):
            if RANK[point["kind"]] > RANK[points[-1]["kind"]]:
                points[-1] = point
            return
        if points:
            legs.append({"ferry": ferry})
        ferry = False
        points.append(point)

    def home_point():
        return {"kind": "home", "title": "Home", "query": home, "item_id": None, "nights": None}

    def via(text, item, at_home=False, typed=False):
        if at_home or is_home_text(text):
            if home:
                add(home_point())
            return
        query = weather.place_query(text)
        if query:
            add({"kind": "via", "title": weather.place_name(query), "query": query, "item_id": item["id"],
                 "nights": None, "typed": typed})

    if home:
        add(home_point())
    items = trip["items"]
    for n, item in enumerate(items):
        if item["kind"] == "leg":
            start, end = leg_ends(item["title"], item.get("from_place", ""), item.get("to_place", ""))
            # the trip leaves from home and comes back there, whatever the leg calls it
            via(start, item, at_home=bool(home) and n == 0, typed=bool(item.get("from_place")))
            ferry = ferry or is_ferry(item)
            via(end, item, at_home=bool(home) and n == len(items) - 1,
                typed=bool(item.get("to_place")))
            continue
        add({"kind": "stop", "title": item["title"], "item_id": item["id"],
             "nights": item["nights"], "placeholder": bool(item["is_placeholder"]),
             "query": weather.place_query(item.get("weather_place") or item["title"])})
    if home and len(points) > 1:
        add(home_point())
    return points, legs


def trip_anchor(trip, get):
    """Roughly where the trip is (home, else its first stop), so that place
    names are matched near it rather than on another continent."""
    queries = [home_query(trip)] + [weather.place_query(i.get("weather_place") or i["title"])
                                    for i in trip["items"] if i["kind"] == "stop"]
    for q in queries:
        if q and not is_home_text(q):
            found = weather.locate(q, get)
            if found:
                return found["lat"], found["lon"]
    return None


def map_signature(trip):
    points, legs = map_route(trip)
    return json.dumps([trip["start_date"], [(p["title"], p["query"], p["nights"]) for p in points],
                       legs])


def map_needs_update(trip, saved, today):
    """True when the saved map is missing or out of date: the trip changed, or
    the trip is now close enough for a forecast and it wasn't checked today."""
    if not saved or saved["signature"] != map_signature(trip):
        return True
    try:
        start = date.fromisoformat(trip["start_date"] or "")
    except ValueError:
        return False
    end = start + timedelta(days=math.ceil(trip["nights"] or 0))
    soon = start <= today + timedelta(days=weather.FORECAST_DAYS) and today <= end
    return soon and saved["made_at"][:10] != today.isoformat()


def get_trip_map(trip_id):
    row = get_db().execute("SELECT * FROM trip_map WHERE trip_id = ?", (trip_id,)).fetchone()
    if not row:
        return None
    try:
        return {**dict(row), "data": json.loads(row["data_json"])}
    except ValueError:
        return None


# ---------------------------------------------------------------- packing

def trip_days(trip):
    """Days to pack for: nights at stops plus the day you leave."""
    return max(1, math.ceil(trip["nights"] or 0) + 1)


def stops_with_dates(trip):
    """Stops with their dates, worked out from the trip start date and nights."""
    try:
        day = date.fromisoformat(trip["start_date"] or "")
    except ValueError:
        return []
    out = []
    for item in trip["items"]:
        if item["kind"] != "stop":
            continue
        nights = math.ceil(item["nights"] or 0)
        out.append({
            "item_id": item["id"],
            "title": item["title"],
            "query": weather.place_query(item.get("weather_place") or item["title"]),
            "start": day,
            "end": day + timedelta(days=max(nights, 1) - 1),
        })
        day += timedelta(days=nights)
    return out


def pack_qty(per_day, days, plist):
    if not per_day:
        return None
    if plist["laundry"]:
        return min(days, max(1, plist["laundry_days"]) + 1)  # one spare
    return days


def get_packing_list(trip_id):
    row = get_db().execute("SELECT * FROM packing_list WHERE trip_id = ?", (trip_id,)).fetchone()
    return dict(row) if row else None


def active_conditions(plist):
    return {"always", *[c for c in plist["conditions"].split(",") if c]}


def sync_packing(trip, plist):
    """Bring a trip's list in line with the master list, conditions and laundry.

    Ticks, removed items and hand-added items are kept. Master items that no
    longer apply disappear unless they were already ticked.
    """
    db = get_db()
    active = active_conditions(plist)
    days = trip_days(trip)
    wanted = {m["id"]: m for m in db.execute("SELECT * FROM packing_master")
              if m["condition"] in active}
    existing = {r["master_id"]: r for r in db.execute(
        "SELECT * FROM packing_item WHERE trip_id = ? AND master_id IS NOT NULL", (trip["id"],))}
    for mid, m in wanted.items():
        values = (m["name"], m["category"], m["audience"], m["condition"],
                  pack_qty(m["per_day"], days, plist))
        if mid in existing:
            db.execute("UPDATE packing_item SET name = ?, category = ?, audience = ?, condition = ?,"
                       " qty = ? WHERE id = ?", (*values, existing[mid]["id"]))
        else:
            db.execute("INSERT INTO packing_item (trip_id, master_id, name, category, audience,"
                       " condition, qty) VALUES (?, ?, ?, ?, ?, ?, ?)", (trip["id"], mid, *values))
    for mid, r in existing.items():
        if mid not in wanted and not r["checked"]:
            db.execute("DELETE FROM packing_item WHERE id = ?", (r["id"],))


def packing_view(trip, plist):
    rows = [dict(r) for r in get_db().execute(
        "SELECT * FROM packing_item WHERE trip_id = ?", (trip["id"],))]
    rows.sort(key=lambda r: (*pack_cat_key(r["category"]), r["name"].lower()))
    shown = [r for r in rows if not r["removed"]]
    groups = [(key, label, [r for r in shown if r["audience"] == key])
              for key, label in AUDIENCES.items()]
    try:
        wx = json.loads(plist["weather_json"]) if plist["weather_json"] else None
    except ValueError:
        wx = None
    return {
        "groups": [g for g in groups if g[2]],
        "removed": [r for r in rows if r["removed"]],
        "done": sum(1 for r in shown if r["checked"]),
        "total": len(shown),
        "weather": wx,
        "active": active_conditions(plist),
        "auto": {c for c in plist["auto_conditions"].split(",") if c},
        "days": trip_days(trip),
    }


def packing_item_row(pid):
    return row_or_404("SELECT * FROM packing_item WHERE id = ?", (pid,))


# ---------------------------------------------------------------- app

def create_app(test_config=None):
    app = Flask(__name__)
    db_path = os.environ.get("DB_PATH", str(BASE_DIR / "data" / "planner.db"))
    app.config.update(
        DB_PATH=db_path,
        BACKUP_KEEP=int(os.environ.get("BACKUP_KEEP", "30")),
        BACKUP_MINUTES=float(os.environ.get("BACKUP_MINUTES", "60")),
        APP_USER=os.environ.get("APP_USER", ""),
        APP_PASSWORD=os.environ.get("APP_PASSWORD", ""),
        SEED_STARTER=os.environ.get("SEED_STARTER", "1") != "0",
        WEATHER_GET=weather.http_get_json,  # tests swap this for a fake
    )
    if test_config:
        app.config.update(test_config)

    Path(app.config["DB_PATH"]).parent.mkdir(parents=True, exist_ok=True)
    if not app.config.get("SECRET_KEY"):
        # Shared by all gunicorn workers so flash messages survive between them.
        key_file = Path(app.config["DB_PATH"]).parent / "secret_key"
        if not key_file.exists():
            tmp = key_file.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(secrets.token_hex(32))
            os.replace(tmp, key_file)
        app.config["SECRET_KEY"] = key_file.read_text().strip()

    app.teardown_appcontext(close_db)
    app.jinja_env.filters["money"] = money
    app.jinja_env.filters["nights"] = fmt_nights

    @app.context_processor
    def globals_():
        return {"CATEGORIES": CATEGORIES, "CURRENCIES": CURRENCIES, "AUDIENCES": AUDIENCES,
                "PACK_CATEGORIES": PACK_CATEGORIES, "CONDITIONS": weather.CONDITIONS,
                "WEATHER_CONDITIONS": weather.WEATHER_CONDITIONS, "leg_ends": leg_ends}

    with app.app_context():
        init_db(seed_starter=app.config["SEED_STARTER"])

    @app.before_request
    def guard():
        if request.endpoint in ("healthz", "static"):
            return None
        user, password = app.config["APP_USER"], app.config["APP_PASSWORD"]
        if user and password:
            auth = request.authorization
            ok = (auth is not None
                  and hmac.compare_digest(auth.username or "", user)
                  and hmac.compare_digest(auth.password or "", password))
            if not ok:
                return Response("Login required", 401,
                                {"WWW-Authenticate": 'Basic realm="Holiday planner"'})
        if request.method == "POST":
            maybe_backup()
        return None

    # ------------------------------------------------------------ trips

    @app.get("/healthz")
    def healthz():
        get_db().execute("SELECT 1")
        return "ok"

    @app.get("/")
    def index():
        trips = [load_trip(r["id"]) for r in get_db().execute(
            "SELECT id FROM trip ORDER BY COALESCE(start_date, created_at) DESC, id DESC")]
        return render_template("index.html", trips=trips)

    @app.route("/trip/new", methods=["GET", "POST"])
    def trip_new():
        if request.method == "POST":
            try:
                values = trip_form_values()
            except ValueError as e:
                flash(str(e), "error")
                return render_template("trip_form.html", trip=request.form, new=True)
            db = get_db()
            trip_id = db.execute(
                "INSERT INTO trip (name, currency, budget_cents, start_date, notes, home_place)"
                " VALUES (?, ?, ?, ?, ?, ?)", values).lastrowid
            db.commit()
            flash("Trip created. Add the first stop or leg.")
            return redirect(url_for("trip_view", trip_id=trip_id))
        return render_template("trip_form.html", trip={"currency": "CHF"}, new=True)

    def trip_form_values():
        name = form_text("name")
        if not name:
            raise ValueError("Please give the trip a name")
        currency = request.form.get("currency", "CHF")
        if currency not in CURRENCIES:
            currency = "CHF"
        return (name, currency, parse_amount(request.form.get("budget")),
                form_text("start_date") or None, form_text("notes"), form_text("home_place"))

    @app.get("/trip/<int:trip_id>")
    def trip_view(trip_id):
        return render_template("trip.html", trip=load_trip(trip_id))

    @app.route("/trip/<int:trip_id>/edit", methods=["GET", "POST"])
    def trip_edit(trip_id):
        trip = dict(row_or_404("SELECT * FROM trip WHERE id = ?", (trip_id,)))
        if request.method == "POST":
            try:
                values = trip_form_values()
            except ValueError as e:
                flash(str(e), "error")
                return render_template("trip_form.html", trip={**trip, **request.form}, new=False)
            db = get_db()
            db.execute(
                "UPDATE trip SET name = ?, currency = ?, budget_cents = ?, start_date = ?, notes = ?,"
                " home_place = ? WHERE id = ?", (*values, trip_id))
            db.commit()
            return redirect(url_for("trip_view", trip_id=trip_id))
        trip["budget"] = money(trip["budget_cents"])
        return render_template("trip_form.html", trip=trip, new=False)

    @app.post("/trip/<int:trip_id>/delete")
    def trip_delete(trip_id):
        row_or_404("SELECT id FROM trip WHERE id = ?", (trip_id,))
        db = get_db()
        db.execute("DELETE FROM trip WHERE id = ?", (trip_id,))
        db.commit()
        flash("Trip deleted.")
        return redirect(url_for("index"))

    @app.post("/trip/<int:trip_id>/copy")
    def trip_copy(trip_id):
        name = row_or_404("SELECT name FROM trip WHERE id = ?", (trip_id,))["name"]
        new_id = copy_trip(trip_id, f"{name} (copy)")
        get_db().commit()
        flash("Trip copied. Rename it under Edit trip.")
        return redirect(url_for("trip_view", trip_id=new_id))

    @app.get("/trip/<int:trip_id>/summary")
    def trip_summary(trip_id):
        return render_template("summary.html", trip=load_trip(trip_id),
                               printed=datetime.now().strftime("%d.%m.%Y %H:%M"))

    @app.get("/trip/<int:trip_id>/export.csv")
    def trip_export(trip_id):
        trip = load_trip(trip_id)
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["#", "type", "item", "nights", "estimated", "option", "line",
                    "category", f"amount ({trip['currency']})"])
        for n, item in enumerate(trip["items"], start=1):
            o = item["chosen"]
            base = [n, item["kind"], item["title"], item["nights"] or "",
                    "yes" if item["is_placeholder"] else ""]
            if not o:
                w.writerow(base + ["(no option)", "", "", "0.00"])
                continue
            w.writerow(base + [o["label"], o["label"], o["category"], f"{o['amount_cents'] / 100:.2f}"])
            for s in o["sublines"]:
                w.writerow(base + [o["label"], s["label"], s["category"], f"{s['amount_cents'] / 100:.2f}"])
        w.writerow([])
        w.writerow(["", "", "Total", "", "", "", "", "", f"{trip['total_cents'] / 100:.2f}"])
        w.writerow(["", "", "Budget", "", "", "", "", "", f"{trip['budget_cents'] / 100:.2f}"])
        filename = re.sub(r"[^A-Za-z0-9_-]+", "-", trip["name"]).strip("-") or "trip"
        return Response(
            "﻿" + out.getvalue(),  # BOM so Excel reads the umlauts right
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
        )

    # ------------------------------------------------------------ items

    def item_form_values():
        kind = request.form.get("kind")
        if kind not in ("stop", "leg"):
            raise ValueError("Choose stop or leg")
        title = form_text("title")
        if not title:
            raise ValueError("Please give it a title")
        nights = parse_nights(request.form.get("nights")) if kind == "stop" else None
        place = form_text("weather_place") if kind == "stop" else ""
        ends = (form_text("from_place"), form_text("to_place")) if kind == "leg" else ("", "")
        return (kind, title, nights, int(bool(request.form.get("is_placeholder"))),
                form_text("notes"), place, *ends)

    @app.route("/trip/<int:trip_id>/item/new", methods=["GET", "POST"])
    def item_new(trip_id):
        trip = load_trip(trip_id)
        if request.method == "POST":
            try:
                kind, title, nights, placeholder, notes, place, from_p, to_p = item_form_values()
                after = int(request.form.get("after", len(trip["items"])))
            except ValueError as e:
                flash(str(e), "error")
                return render_template("item_form.html", trip=trip, item=request.form, new=True)
            db = get_db()
            db.execute("UPDATE item SET position = position + 1 WHERE trip_id = ? AND position > ?",
                       (trip_id, after))
            item_id = db.execute(
                "INSERT INTO item (trip_id, position, kind, title, nights, is_placeholder, notes,"
                " weather_place, from_place, to_place) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (trip_id, after + 1, kind, title, nights, placeholder, notes, place, from_p, to_p)
            ).lastrowid
            renumber(trip_id)
            db.commit()
            flash("Added. Now add one or more options with their cost.")
            return redirect(url_for("option_new", item_id=item_id))
        kind = request.args.get("kind", "stop")
        item = {"kind": kind if kind in ("stop", "leg") else "stop", "after": len(trip["items"])}
        return render_template("item_form.html", trip=trip, item=item, new=True)

    @app.get("/item/<int:item_id>")
    def item_view(item_id):
        trip = load_trip(item_trip_id(item_id))
        item = next(i for i in trip["items"] if i["id"] == item_id)
        return render_template("item.html", trip=trip, item=item)

    @app.route("/item/<int:item_id>/edit", methods=["GET", "POST"])
    def item_edit(item_id):
        trip = load_trip(item_trip_id(item_id))
        item = next(i for i in trip["items"] if i["id"] == item_id)
        if request.method == "POST":
            try:
                kind, title, nights, placeholder, notes, place, from_p, to_p = item_form_values()
            except ValueError as e:
                flash(str(e), "error")
                return render_template("item_form.html", trip=trip, item={**item, **request.form}, new=False)
            db = get_db()
            db.execute("UPDATE item SET kind = ?, title = ?, nights = ?, is_placeholder = ?, notes = ?,"
                       " weather_place = ?, from_place = ?, to_place = ? WHERE id = ?",
                       (kind, title, nights, placeholder, notes, place, from_p, to_p, item_id))
            db.commit()
            return redirect(url_for("item_view", item_id=item_id))
        return render_template("item_form.html", trip=trip, item=item, new=False)

    @app.post("/item/<int:item_id>/delete")
    def item_delete(item_id):
        trip_id = item_trip_id(item_id)
        db = get_db()
        db.execute("DELETE FROM item WHERE id = ?", (item_id,))
        renumber(trip_id)
        db.commit()
        flash("Removed.")
        return redirect(url_for("trip_view", trip_id=trip_id))

    @app.post("/item/<int:item_id>/move/<direction>")
    def item_move(item_id, direction):
        trip_id = item_trip_id(item_id)
        db = get_db()
        renumber(trip_id)
        pos = db.execute("SELECT position FROM item WHERE id = ?", (item_id,)).fetchone()["position"]
        other_pos = pos - 1 if direction == "up" else pos + 1
        other = db.execute("SELECT id FROM item WHERE trip_id = ? AND position = ?",
                           (trip_id, other_pos)).fetchone()
        if other:
            db.execute("UPDATE item SET position = ? WHERE id = ?", (other_pos, item_id))
            db.execute("UPDATE item SET position = ? WHERE id = ?", (pos, other["id"]))
        db.commit()
        return redirect(url_for("trip_view", trip_id=trip_id) + f"#item-{item_id}")

    # ------------------------------------------------------------ options

    def option_form_values():
        label = form_text("label")
        if not label:
            raise ValueError("Please give the option a name")
        return (label, form_category(), parse_amount(request.form.get("amount")),
                form_text("link"), form_text("notes"))

    def sublines_from_form():
        """New sub-lines typed into the blank rows of the option form."""
        rows = []
        labels = request.form.getlist("sub_label")
        cats = request.form.getlist("sub_category")
        amounts = request.form.getlist("sub_amount")
        for label, cat, amount in zip(labels, cats, amounts):
            label = label.strip()
            if not label and not amount.strip():
                continue
            rows.append((label or "Extra", cat if cat in CATEGORIES else "other", parse_amount(amount)))
        return rows

    @app.route("/item/<int:item_id>/option/new", methods=["GET", "POST"])
    def option_new(item_id):
        trip = load_trip(item_trip_id(item_id))
        item = next(i for i in trip["items"] if i["id"] == item_id)
        if request.method == "POST":
            try:
                label, category, amount, link, notes = option_form_values()
                subs = sublines_from_form()
            except ValueError as e:
                flash(str(e), "error")
                return render_template("option_form.html", trip=trip, item=item,
                                       option=request.form, new=True)
            db = get_db()
            option_id = db.execute(
                "INSERT INTO option (item_id, label, category, amount_cents, link, notes)"
                " VALUES (?, ?, ?, ?, ?, ?)", (item_id, label, category, amount, link, notes)).lastrowid
            for s in subs:
                db.execute("INSERT INTO subline (option_id, label, category, amount_cents)"
                           " VALUES (?, ?, ?, ?)", (option_id, *s))
            if request.form.get("choose") or item["chosen"] is None:
                choose_option(item_id, option_id)
            db.commit()
            return redirect(url_for("item_view", item_id=item_id))
        default_cat = "lodging" if item["kind"] == "stop" else "fuel"
        return render_template("option_form.html", trip=trip, item=item,
                               option={"category": default_cat}, new=True)

    @app.route("/option/<int:option_id>/edit", methods=["GET", "POST"])
    def option_edit(option_id):
        row = option_row(option_id)
        trip = load_trip(row["trip_id"])
        item = next(i for i in trip["items"] if i["id"] == row["item_id"])
        option = next(o for o in item["options"] if o["id"] == option_id)
        if request.method == "POST":
            db = get_db()
            try:
                label, category, amount, link, notes = option_form_values()
                existing = []
                for s in option["sublines"]:
                    if request.form.get(f"del_{s['id']}"):
                        existing.append((None, s["id"]))
                        continue
                    cat = request.form.get(f"cat_{s['id']}", s["category"])
                    existing.append(((form_text(f"label_{s['id']}") or "Extra",
                                      cat if cat in CATEGORIES else "other",
                                      parse_amount(request.form.get(f"amount_{s['id']}"))), s["id"]))
                new_subs = sublines_from_form()
            except ValueError as e:
                flash(str(e), "error")
                return render_template("option_form.html", trip=trip, item=item,
                                       option={**option, **request.form}, new=False)
            db.execute("UPDATE option SET label = ?, category = ?, amount_cents = ?, link = ?, notes = ?"
                       " WHERE id = ?", (label, category, amount, link, notes, option_id))
            for values, sub_id in existing:
                if values is None:
                    db.execute("DELETE FROM subline WHERE id = ?", (sub_id,))
                else:
                    db.execute("UPDATE subline SET label = ?, category = ?, amount_cents = ? WHERE id = ?",
                               (*values, sub_id))
            for s in new_subs:
                db.execute("INSERT INTO subline (option_id, label, category, amount_cents)"
                           " VALUES (?, ?, ?, ?)", (option_id, *s))
            if request.form.get("choose"):
                choose_option(row["item_id"], option_id)
            db.commit()
            return redirect(url_for("item_view", item_id=row["item_id"]))
        option = {**option, "amount": money(option["amount_cents"])}
        return render_template("option_form.html", trip=trip, item=item, option=option, new=False)

    @app.post("/option/<int:option_id>/choose")
    def option_choose(option_id):
        row = option_row(option_id)
        choose_option(row["item_id"], option_id)
        get_db().commit()
        target = request.form.get("next")
        if target == "trip":
            return redirect(url_for("trip_view", trip_id=row["trip_id"]) + f"#item-{row['item_id']}")
        return redirect(url_for("item_view", item_id=row["item_id"]))

    @app.post("/option/<int:option_id>/delete")
    def option_delete(option_id):
        row = option_row(option_id)
        db = get_db()
        db.execute("DELETE FROM option WHERE id = ?", (option_id,))
        if row["chosen"]:
            nxt = db.execute("SELECT id FROM option WHERE item_id = ? ORDER BY id LIMIT 1",
                             (row["item_id"],)).fetchone()
            if nxt:
                choose_option(row["item_id"], nxt["id"])
        db.commit()
        flash("Option removed.")
        return redirect(url_for("item_view", item_id=row["item_id"]))

    # ------------------------------------------------------------ map

    def lookup_map(trip):
        """Find every point on the route and, with a start date, its weather."""
        points, legs = map_route(trip)
        get = app.config["WEATHER_GET"]
        near = trip_anchor(trip, get)
        wx_by_item = {}
        dated = [s for s in stops_with_dates(trip) if s["query"]]
        if dated:
            wx = weather.trip_weather(dated, get=get, near=near)
            wx_by_item = {s["item_id"]: s for s in wx["stops"]}
        places = {}
        for p in points:
            w = wx_by_item.get(p["item_id"])
            if w and w["lat"] is not None:
                p.update(lat=w["lat"], lon=w["lon"], place=w["place"], summary=w["summary"],
                         source=w["source"], years=w["years"], start=w["start"], end=w["end"],
                         text=w["text"])
                continue
            if p["query"] not in places:
                places[p["query"]] = weather.locate(p["query"], get, near)
            found = places[p["query"]]
            p.update(lat=found["lat"] if found else None, lon=found["lon"] if found else None,
                     place=found["label"] if found else None, summary=None, source=None)
            if w:
                p.update(start=w["start"], end=w["end"])
            if not p["query"]:
                p["text"] = "Place not decided yet"
            elif not found:
                p["text"] = f"Couldn't find '{p['query']}'"
            elif w:
                p["text"] = w["text"]
            else:
                p["text"] = None
        # a place read from a leg title ('Sicily to mainland') that lands far
        # from everything else was a misreading: leave it off the map
        solid = [p for p in points if p["lat"] is not None and not (p["kind"] == "via"
                                                                    and not p.get("typed"))]
        for p in points:
            if p["kind"] == "via" and not p.get("typed") and p["lat"] is not None and solid:
                closest = min(weather.distance_km(p["lat"], p["lon"], q["lat"], q["lon"])
                              for q in solid)
                if closest > FAR_VIA_KM:
                    p.update(lat=None, lon=None, text=f"'{p['query']}' is too far from the route")
        return {"points": points, "legs": legs}

    def save_map(trip):
        data = lookup_map(trip)
        db = get_db()
        db.execute("INSERT OR REPLACE INTO trip_map (trip_id, data_json, signature, made_at)"
                   " VALUES (?, ?, ?, ?)", (trip["id"], json.dumps(data), map_signature(trip),
                                            datetime.now().strftime("%Y-%m-%d %H:%M")))
        db.commit()
        return data

    @app.get("/trip/<int:trip_id>/map")
    def trip_map(trip_id):
        """Shows the saved map; looks places and weather up again (a few seconds)
        only when the trip changed since, or once a day when a real forecast
        has become available for it."""
        trip = load_trip(trip_id)
        saved = get_trip_map(trip_id)
        if map_needs_update(trip, saved, date.today()):
            save_map(trip)
            saved = get_trip_map(trip_id)
        drawn = tripmap.build_map(saved["data"]["points"], saved["data"]["legs"]) if saved else None
        return render_template("map.html", trip=trip, saved=saved, drawn=drawn,
                               home_guess=home_query(trip))

    @app.post("/trip/<int:trip_id>/map")
    def trip_map_refresh(trip_id):
        trip = load_trip(trip_id)
        data = save_map(trip)
        known = [p for p in data["points"] if p["lat"] is not None]
        if not known:
            flash("Couldn't find any of the places, so there's no map yet. Check the internet"
                  " connection, or set a place on the stops.", "error")
        elif not trip["start_date"]:
            flash("Map updated. Add a start date under Edit trip to see temperatures.")
        elif not any(p.get("summary") for p in data["points"]):
            flash("Map updated, but the temperatures couldn't be looked up right now.", "error")
        else:
            flash("Weather checked again.")
        return redirect(url_for("trip_map", trip_id=trip_id))

    # ------------------------------------------------------------ packing

    def lookup_weather(trip):
        """Returns (weather dict or None, conditions to use, message or None)."""
        stops = stops_with_dates(trip)
        if not trip["start_date"]:
            return None, list(weather.WEATHER_CONDITIONS), (
                "No start date on this trip, so the weather can't be looked up. The list covers"
                " every kind of weather for now; add a start date under Edit trip, or untick"
                " what won't apply.")
        if not stops:
            return None, list(weather.WEATHER_CONDITIONS), "No stops to look up the weather for."
        get = app.config["WEATHER_GET"]
        wx = weather.trip_weather(stops, get=get, near=trip_anchor(trip, get))
        if not wx["ok"]:
            return wx, list(weather.WEATHER_CONDITIONS), (
                "Couldn't get the weather right now, so the list covers every kind of weather."
                " Try again later, or untick what won't apply.")
        msg = None
        if any(s["error"] for s in wx["stops"]):
            msg = "Some stops had no weather; see below. The list is based on the others."
        return wx, wx["conditions"], msg

    @app.get("/trip/<int:trip_id>/packing")
    def packing(trip_id):
        trip = load_trip(trip_id)
        plist = get_packing_list(trip_id)
        if plist is None:
            return render_template("packing_start.html", trip=trip,
                                   stops=stops_with_dates(trip))
        sync_packing(trip, plist)  # picks up settings, nights and laundry changes
        get_db().commit()
        return render_template("packing.html", trip=trip, plist=plist, view=packing_view(trip, plist),
                               describe=weather.describe, pack_cats=pack_categories())

    @app.post("/trip/<int:trip_id>/packing/weather")
    def packing_weather(trip_id):
        trip = load_trip(trip_id)
        wx, conds, msg = lookup_weather(trip)
        db = get_db()
        values = (",".join(conds), ",".join(conds) if wx and wx["ok"] else "",
                  json.dumps(wx) if wx else "", datetime.now().strftime("%Y-%m-%d %H:%M"))
        if get_packing_list(trip_id) is None:
            db.execute("INSERT INTO packing_list (trip_id, conditions, auto_conditions, weather_json,"
                       " weather_at) VALUES (?, ?, ?, ?, ?)", (trip_id, *values))
        else:
            db.execute("UPDATE packing_list SET conditions = ?, auto_conditions = ?, weather_json = ?,"
                       " weather_at = ? WHERE trip_id = ?", (*values, trip_id))
        sync_packing(trip, get_packing_list(trip_id))
        db.commit()
        flash(msg or "Weather checked and list updated.", "error" if msg else "message")
        return redirect(url_for("packing", trip_id=trip_id))

    @app.post("/trip/<int:trip_id>/packing/options")
    def packing_options(trip_id):
        trip = load_trip(trip_id)
        plist = get_packing_list(trip_id) or abort(404)
        conds = [c for c in weather.WEATHER_CONDITIONS if request.form.get(f"cond_{c}")]
        try:
            laundry_days = max(1, min(30, int(request.form.get("laundry_days") or 4)))
        except ValueError:
            laundry_days = plist["laundry_days"]
        db = get_db()
        db.execute("UPDATE packing_list SET conditions = ?, laundry = ?, laundry_days = ?"
                   " WHERE trip_id = ?",
                   (",".join(conds), int(bool(request.form.get("laundry"))), laundry_days, trip_id))
        sync_packing(trip, get_packing_list(trip_id))
        db.commit()
        return redirect(url_for("packing", trip_id=trip_id))

    @app.post("/trip/<int:trip_id>/packing/add")
    def packing_add(trip_id):
        row_or_404("SELECT trip_id FROM packing_list WHERE trip_id = ?", (trip_id,))
        name = form_text("name")
        audience = request.form.get("audience", "everyone")
        if name:
            db = get_db()
            db.execute("INSERT INTO packing_item (trip_id, name, category, audience) VALUES (?, ?, ?, ?)",
                       (trip_id, name, form_pack_category("category"),
                        audience if audience in AUDIENCES else "everyone"))
            db.commit()
        return redirect(url_for("packing", trip_id=trip_id) + f"#aud-{audience}")

    @app.post("/trip/<int:trip_id>/packing/untick")
    def packing_untick(trip_id):
        db = get_db()
        db.execute("UPDATE packing_item SET checked = 0 WHERE trip_id = ?", (trip_id,))
        db.commit()
        return redirect(url_for("packing", trip_id=trip_id))

    @app.post("/packing/item/<int:pid>/<action>")
    def packing_item(pid, action):
        row = packing_item_row(pid)
        db = get_db()
        if action == "toggle":
            db.execute("UPDATE packing_item SET checked = 1 - checked WHERE id = ?", (pid,))
        elif action == "remove":
            if row["master_id"] is None:
                db.execute("DELETE FROM packing_item WHERE id = ?", (pid,))
            else:
                db.execute("UPDATE packing_item SET removed = 1 WHERE id = ?", (pid,))
        elif action == "restore":
            db.execute("UPDATE packing_item SET removed = 0 WHERE id = ?", (pid,))
        else:
            abort(404)
        db.commit()
        if request.headers.get("X-Requested-With") == "fetch":
            counts = db.execute(
                "SELECT COALESCE(SUM(checked), 0) AS done, COUNT(*) AS total FROM packing_item"
                " WHERE trip_id = ? AND removed = 0", (row["trip_id"],)).fetchone()
            checked = db.execute("SELECT checked FROM packing_item WHERE id = ?", (pid,)).fetchone()
            return {"checked": bool(checked and checked["checked"]),
                    "done": counts["done"], "total": counts["total"]}
        return redirect(url_for("packing", trip_id=row["trip_id"]) + f"#p-{pid}")

    # ------------------------------------------------------------ settings

    def master_values(name, category, audience, condition, per_day):
        return (name.strip(),
                pack_category(category),
                audience if audience in AUDIENCES else "everyone",
                condition if condition in weather.CONDITIONS else "always",
                1 if per_day == "1" else 0)

    @app.route("/settings/packing", methods=["GET", "POST"])
    def settings_packing():
        db = get_db()
        if request.method == "POST":
            f = request.form
            for m in db.execute("SELECT id FROM packing_master").fetchall():
                mid = m["id"]
                if f"name_{mid}" not in f:
                    continue
                values = master_values(f.get(f"name_{mid}", ""), form_pack_category(f"cat_{mid}"),
                                       f.get(f"aud_{mid}"), f.get(f"cond_{mid}"), f.get(f"perday_{mid}"))
                if f.get(f"del_{mid}") or not values[0]:
                    db.execute("DELETE FROM packing_master WHERE id = ?", (mid,))
                else:
                    db.execute("UPDATE packing_master SET name = ?, category = ?, audience = ?,"
                               " condition = ?, per_day = ? WHERE id = ?", (*values, mid))
            pos = (db.execute("SELECT COALESCE(MAX(position), 0) FROM packing_master").fetchone()[0])
            new_typed = f.getlist("new_category_new") or [""] * len(f.getlist("new_name"))
            cats = [typed.strip() or picked
                    for picked, typed in zip(f.getlist("new_category"), new_typed)]
            for row in zip(f.getlist("new_name"), cats, f.getlist("new_audience"),
                           f.getlist("new_condition"), f.getlist("new_per_day")):
                values = master_values(*row)
                if values[0]:
                    pos += 1
                    db.execute("INSERT INTO packing_master (name, category, audience, condition, per_day,"
                               " position) VALUES (?, ?, ?, ?, ?, ?)", (*values, pos))
            db.commit()
            flash("Packing list saved. Trip lists pick up the changes when you open them.")
            return redirect(url_for("settings_packing"))
        masters = [dict(r) for r in db.execute("SELECT * FROM packing_master")]
        masters.sort(key=lambda r: (*pack_cat_key(r["category"]), r["position"], r["id"]))
        groups = [(key, label, [m for m in masters if m["audience"] == key])
                  for key, label in AUDIENCES.items()]
        return render_template("settings_packing.html", groups=groups, pack_cats=pack_categories())

    @app.post("/settings/packing/defaults")
    def settings_packing_defaults():
        db = get_db()
        have = {(r["name"].lower(), r["audience"]) for r in db.execute(
            "SELECT name, audience FROM packing_master")}
        pos = db.execute("SELECT COALESCE(MAX(position), 0) FROM packing_master").fetchone()[0]
        added = 0
        for name, category, audience, condition, per_day in seed.DEFAULT_PACKING:
            if (name.lower(), audience) not in have:
                pos += 1
                added += 1
                db.execute("INSERT INTO packing_master (name, category, audience, condition, per_day,"
                           " position) VALUES (?, ?, ?, ?, ?, ?)",
                           (name, category, audience, condition, per_day, pos))
        db.commit()
        flash(f"Added {added} default item{'s' if added != 1 else ''} back." if added
              else "All default items are already there.")
        return redirect(url_for("settings_packing"))

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
