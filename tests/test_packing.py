import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

import app as planner
import seed
import weather

V1_SCHEMA = (Path(__file__).parent / "v1_schema.sql").read_text()


def fake_get(hot=True, rain_every=0, fail_places=()):
    """Stands in for weather.http_get_json; records the calls made."""
    calls = []

    def get(url, params):
        calls.append((url, params))
        if url == weather.GEOCODE_URL:
            if params["name"] in fail_places:
                return {}
            return {"results": [{"name": params["name"], "country": "Italy",
                                 "latitude": 44.4, "longitude": 8.9}]}
        start = date.fromisoformat(params["start_date"])
        end = date.fromisoformat(params["end_date"])
        n = (end - start).days + 1
        hi, lo = (30.0, 21.0) if hot else (8.0, 1.0)
        rain = [5.0 if rain_every and i % rain_every == 0 else 0.0 for i in range(n)]
        return {"daily": {"temperature_2m_max": [hi] * n, "temperature_2m_min": [lo] * n,
                          "precipitation_sum": rain}}

    get.calls = calls
    return get


def make_app(tmp_path, get=None, **cfg):
    return planner.create_app({"DB_PATH": str(tmp_path / "planner.db"), "BACKUP_MINUTES": 0,
                               "WEATHER_GET": get or fake_get(), **cfg})


def set_start(client, when):
    client.post("/trip/1/edit", data={"name": "Sicily 2027", "currency": "CHF", "budget": "2500",
                                      "start_date": when.isoformat()})


def items(app, trip_id=1, removed=None):
    with app.app_context():
        sql = "SELECT * FROM packing_item WHERE trip_id = ?"
        if removed is not None:
            sql += f" AND removed = {int(removed)}"
        return [dict(r) for r in planner.get_db().execute(sql, (trip_id,))]


def by_name(rows, name, audience):
    return next(r for r in rows if r["name"] == name and r["audience"] == audience)


# ------------------------------------------------------------ weather module

def test_place_query():
    assert weather.place_query("Genoa") == "Genoa"
    assert weather.place_query("Genoa (old town)") == "Genoa"
    assert weather.place_query("Stop 6 (TBD)") is None
    assert weather.place_query("") is None


def test_conditions_from_weather():
    hot = weather.summarize([(31, 22, 0)] * 7)
    assert weather.conditions_for(hot, "typical") == ["warm"]
    cold = weather.summarize([(6, -2, 3)] * 4)
    assert weather.conditions_for(cold, "typical") == ["cool", "cold", "rain"]
    one_rainy = weather.summarize([(20, 12, 0)] * 6 + [(18, 11, 4)])
    assert "rain" in weather.conditions_for(one_rainy, "forecast")
    assert "rain" not in weather.conditions_for(one_rainy, "typical")


def test_forecast_when_close_typical_when_far():
    today = date(2026, 11, 21)
    get = fake_get()
    source, days, _ = weather.fetch_days(1, 2, today + timedelta(3), today + timedelta(5), today, get)
    assert source == "forecast" and len(days) == 3
    assert get.calls[-1][0] == weather.FORECAST_URL

    get = fake_get()
    source, days, years = weather.fetch_days(1, 2, date(2027, 7, 10), date(2027, 7, 16), today, get)
    assert source == "typical" and years == [2024, 2025, 2026]  # July 2026 is already past
    assert len(days) == 21 and all(c[0] == weather.ARCHIVE_URL for c in get.calls)
    # the same dates in earlier years, even across a leap day
    assert weather._shift_year(date(2028, 2, 29), 1) == date(2027, 2, 28)


def test_lookup_never_raises():
    def broken(url, params):
        raise OSError("no network")

    stops = [{"title": "Genoa", "query": "Genoa", "start": date(2027, 7, 1), "end": date(2027, 7, 1)},
             {"title": "Stop 6 (TBD)", "query": None, "start": date(2027, 7, 2), "end": date(2027, 7, 2)}]
    wx = weather.trip_weather(stops, today=date(2026, 11, 21), get=broken)
    assert not wx["ok"] and wx["conditions"] == []
    assert "failed" in wx["stops"][0]["error"] and "No place" in wx["stops"][1]["error"]


# ------------------------------------------------------------ migration

def test_v1_database_is_migrated_and_kept(tmp_path):
    db_path = tmp_path / "planner.db"
    con = sqlite3.connect(db_path)
    con.executescript(V1_SCHEMA)
    con.execute("INSERT INTO trip (name, budget_cents) VALUES ('Old trip', 100000)")
    con.execute("INSERT INTO item (trip_id, position, kind, title, nights) VALUES (1, 1, 'stop', 'Rome', 3)")
    con.execute("INSERT INTO option (item_id, label, amount_cents, chosen) VALUES (1, 'Hotel', 45000, 1)")
    con.execute("INSERT INTO meta VALUES ('seeded', '1')")
    con.commit()
    con.close()

    app = make_app(tmp_path)
    with app.app_context():
        t = planner.load_trip(1)
        assert t["name"] == "Old trip" and t["total_cents"] == 45000
        assert t["items"][0]["weather_place"] == ""
        n = planner.get_db().execute("SELECT COUNT(*) FROM packing_master").fetchone()[0]
        assert n == len(seed.DEFAULT_PACKING)
        assert planner.get_db().execute("SELECT COUNT(*) FROM trip").fetchone()[0] == 1
    backups = list(tmp_path.glob("planner-before-packing-*.db"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert "weather_place" not in {r[1] for r in old.execute("PRAGMA table_info(item)")}
    old.close()

    # a second start (or the second gunicorn worker) changes nothing
    make_app(tmp_path)
    assert len(list(tmp_path.glob("planner-before-packing-*.db"))) == 1
    with app.app_context():
        n2 = planner.get_db().execute("SELECT COUNT(*) FROM packing_master").fetchone()[0]
    assert n2 == n


# ------------------------------------------------------------ trip packing list

def test_packing_list_from_weather(tmp_path):
    get = fake_get(hot=True)
    app = make_app(tmp_path, get)
    client = app.test_client()
    assert b"Make the list" in client.get("/trip/1/packing").data
    set_start(client, date(2027, 7, 1))
    client.post("/trip/1/packing/weather")
    html = client.get("/trip/1/packing").data.decode()
    assert "Typically 21–30°C" in html and "Kids" in html and "Adults" in html

    rows = items(app)
    names = {(r["name"], r["audience"]) for r in rows}
    assert ("Swimwear", "kids") in names and ("Sunscreen", "everyone") in names
    assert ("Warm jacket", "adults") not in names and ("Umbrella", "everyone") not in names
    # TBD stops are skipped without a lookup
    geocoded = [p["name"] for u, p in get.calls if u == weather.GEOCODE_URL]
    assert geocoded == ["Switzerland", "Genoa", "Sicily"]  # home first, to match places near it
    # 11 nights -> 12 days of underwear
    assert by_name(rows, "Underwear", "kids")["qty"] == 12


def test_no_start_date_or_no_weather_falls_back_to_everything(tmp_path):
    def broken(url, params):
        raise TimeoutError()

    app = make_app(tmp_path, broken)
    client = app.test_client()
    r = client.post("/trip/1/packing/weather", follow_redirects=True)
    assert r.status_code == 200 and b"No start date" in r.data
    names = {(r["name"], r["audience"]) for r in items(app)}
    assert ("Swimwear", "adults") in names and ("Warm jacket", "adults") in names

    set_start(client, date(2027, 7, 1))
    r = client.post("/trip/1/packing/weather", follow_redirects=True)
    assert r.status_code == 200 and b"Couldn" in r.data
    assert ("Rain jacket", "kids") in {(r["name"], r["audience"]) for r in items(app)}


def test_tick_add_remove_restore(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    set_start(client, date(2027, 7, 1))
    client.post("/trip/1/packing/weather")
    pid = by_name(items(app), "Passports / ID cards", "everyone")["id"]

    r = client.post(f"/packing/item/{pid}/toggle", headers={"X-Requested-With": "fetch"})
    assert r.json["checked"] is True and r.json["done"] == 1
    assert client.post(f"/packing/item/{pid}/toggle").status_code == 302  # works without JS too
    assert by_name(items(app), "Passports / ID cards", "everyone")["checked"] == 0
    client.post(f"/packing/item/{pid}/toggle")

    client.post("/trip/1/packing/add", data={"name": "Kite", "audience": "kids"})
    kite = by_name(items(app), "Kite", "kids")
    sun = by_name(items(app), "Sunscreen", "everyone")
    client.post(f"/packing/item/{sun['id']}/remove")
    client.post(f"/packing/item/{kite['id']}/remove")
    rows = items(app)
    assert not any(r["name"] == "Kite" for r in rows)       # own items are deleted
    assert by_name(rows, "Sunscreen", "everyone")["removed"] == 1

    # re-checking the weather keeps ticks and removals
    client.post("/trip/1/packing/weather")
    rows = items(app)
    assert by_name(rows, "Passports / ID cards", "everyone")["checked"] == 1
    assert by_name(rows, "Sunscreen", "everyone")["removed"] == 1
    html = client.get("/trip/1/packing").data.decode()
    assert "Removed from this trip (1)" in html
    client.post(f"/packing/item/{sun['id']}/restore")
    assert by_name(items(app), "Sunscreen", "everyone")["removed"] == 0

    client.post("/trip/1/packing/untick")
    assert not any(r["checked"] for r in items(app))


def test_laundry_and_conditions(tmp_path):
    app = make_app(tmp_path, fake_get(hot=True))
    client = app.test_client()
    set_start(client, date(2027, 7, 1))
    client.post("/trip/1/packing/weather")
    assert by_name(items(app), "Socks", "adults")["qty"] == 12
    assert by_name(items(app), "Pyjamas", "adults")["qty"] is None

    swim = by_name(items(app), "Swimwear", "adults")
    client.post(f"/packing/item/{swim['id']}/toggle")
    # laundry every 4 days -> 5 pairs; untick warm, add cold by hand
    client.post("/trip/1/packing/options", data={"laundry": "1", "laundry_days": "4", "cond_cold": "1"})
    rows = items(app)
    assert by_name(rows, "Socks", "adults")["qty"] == 5
    names = {(r["name"], r["audience"]) for r in rows}
    assert ("Warm jacket", "kids") in names
    assert ("Sunscreen", "everyone") not in names
    assert ("Swimwear", "adults") in names  # already packed, so it stays
    client.post("/trip/1/packing/options", data={"laundry_days": "4", "cond_cold": "1"})
    assert by_name(items(app), "Socks", "adults")["qty"] == 12


def test_settings_edit_flows_into_trip_lists(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    assert client.get("/settings/packing").status_code == 200
    set_start(client, date(2027, 7, 1))
    client.post("/trip/1/packing/weather")
    with app.app_context():
        db = planner.get_db()
        socks = db.execute("SELECT id FROM packing_master WHERE name = 'Socks' AND audience = 'kids'").fetchone()[0]
        book = db.execute("SELECT id FROM packing_master WHERE name = 'Book or e-reader'").fetchone()[0]
    client.post("/settings/packing", data={
        f"name_{socks}": "Kids' socks", f"cat_{socks}": "clothes", f"aud_{socks}": "kids",
        f"cond_{socks}": "always", f"perday_{socks}": "1",
        f"name_{book}": "Book", f"cat_{book}": "fun", f"aud_{book}": "adults",
        f"cond_{book}": "always", f"perday_{book}": "0", f"del_{book}": "1",
        "new_name": ["Snorkel", ""], "new_category": ["beach", "other"], "new_audience": ["kids", "adults"],
        "new_condition": ["warm", "always"], "new_per_day": ["0", "0"],
    })
    client.get("/trip/1/packing")  # opening the list syncs it
    names = {(r["name"], r["audience"]) for r in items(app)}
    assert ("Kids' socks", "kids") in names and ("Socks", "kids") not in names
    assert ("Snorkel", "kids") in names
    assert not any(n == "Book or e-reader" for n, _ in names)

    r = client.post("/settings/packing/defaults", follow_redirects=True)
    assert b"Added 2 default items back" in r.data


def test_deleting_trip_removes_its_list(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    client.post("/trip/1/packing/weather")
    assert items(app)
    client.post("/trip/1/delete")
    assert items(app) == []


def test_weather_place_on_stop(tmp_path):
    get = fake_get()
    app = make_app(tmp_path, get)
    client = app.test_client()
    with app.app_context():
        sicily = planner.get_db().execute("SELECT id FROM item WHERE title = 'Sicily'").fetchone()[0]
    client.post(f"/item/{sicily}/edit", data={"kind": "stop", "title": "Sicily", "nights": "7",
                                              "weather_place": "Palermo"})
    set_start(client, date(2027, 7, 1))
    client.post("/trip/1/packing/weather")
    assert "Palermo" in [p["name"] for u, p in get.calls if u == weather.GEOCODE_URL]
    assert b"Palermo" in client.get(f"/item/{sicily}/edit").data


def test_master_list_custom_category(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    with app.app_context():
        socks = planner.get_db().execute(
            "SELECT id FROM packing_master WHERE name = 'Socks' AND audience = 'kids'").fetchone()[0]
    client.post("/settings/packing", data={
        f"name_{socks}": "Socks", f"cat_{socks}": "__new__", f"cat_{socks}_new": "  Kids  Bag ",
        f"aud_{socks}": "kids", f"cond_{socks}": "always", f"perday_{socks}": "1",
        "new_name": ["Snorkel", "Goggles"], "new_category": ["__new__", "beach"],
        "new_category_new": ["Water fun", ""], "new_audience": ["kids", "kids"],
        "new_condition": ["always", "always"], "new_per_day": ["0", "0"],
    })
    with app.app_context():
        cats = dict(planner.get_db().execute("SELECT name, category FROM packing_master"
                                             " WHERE audience = 'kids'").fetchall())
    assert cats["Socks"] == "kids bag" and cats["Snorkel"] == "water fun" and cats["Goggles"] == "beach"
    html = client.get("/settings/packing").data.decode()
    assert "<option selected>kids bag</option>" in html  # new categories join the picker
    assert html.index(">water fun<") > html.index(">other<")


def test_trip_add_with_category(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    set_start(client, date(2027, 7, 1))
    client.post("/trip/1/packing/weather")
    client.post("/trip/1/packing/add", data={"name": "Kite", "audience": "kids", "category": "beach"})
    client.post("/trip/1/packing/add", data={"name": "Pasta maker", "audience": "everyone",
                                             "category": "__new__", "category_new": "Kitchen"})
    client.post("/trip/1/packing/add", data={"name": "Mystery", "audience": "everyone"})
    rows = items(app)
    assert by_name(rows, "Kite", "kids")["category"] == "beach"
    assert by_name(rows, "Pasta maker", "everyone")["category"] == "kitchen"
    assert by_name(rows, "Mystery", "everyone")["category"] == "other"
    html = client.get("/trip/1/packing").data.decode()
    assert '<li class="subhead">kitchen</li>' in html and ">kitchen</option>" in html
    assert "New category…" in html
