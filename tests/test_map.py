from datetime import date, timedelta

import app as planner
import tripmap
import weather

PLACES = {"Switzerland": (46.8, 8.2), "Bern": (46.95, 7.45), "Genoa": (44.41, 8.93),
          "Sicily": (37.6, 14.0), "Palermo": (38.12, 13.36), "Naples": (40.85, 14.27)}


def geo_get(temps=None, down=False):
    """Fake Open-Meteo: real-ish coordinates per place, warmer further south."""
    calls = []

    def get(url, params):
        calls.append((url, params))
        if down:
            raise OSError("no network")
        if url == weather.GEOCODE_URL:
            if params["name"] not in PLACES:
                return {}
            lat, lon = PLACES[params["name"]]
            return {"results": [{"name": params["name"], "country": "Italy",
                                 "latitude": lat, "longitude": lon}]}
        n = (date.fromisoformat(params["end_date"]) - date.fromisoformat(params["start_date"])).days + 1
        hi = 60 - params["latitude"]  # Genoa ~16, Sicily ~22
        return {"daily": {"temperature_2m_max": [hi] * n, "temperature_2m_min": [hi - 8] * n,
                          "precipitation_sum": [0.0] * n}}

    get.calls = calls
    return get


def make(tmp_path, get):
    return planner.create_app({"DB_PATH": str(tmp_path / "p.db"), "BACKUP_MINUTES": 0,
                               "WEATHER_GET": get})


def edit_trip(client, **extra):
    client.post("/trip/1/edit", data={"name": "Sicily 2027", "currency": "CHF", "budget": "2500",
                                      **extra})


def test_map_draws_itself_on_first_visit(tmp_path):
    client = make(tmp_path, geo_get()).test_client()
    html = client.get("/trip/1/map").get_data(as_text=True)
    assert "<svg" in html and "Refresh weather" in html
    assert "no start date yet" in html
    assert "Starting and ending at Switzerland" in html  # guessed from the first leg
    assert 'href="/trip/1/map"' in client.get("/trip/1").get_data(as_text=True)


def test_draw_map_without_dates_has_no_temperatures(tmp_path):
    get = geo_get()
    client = make(tmp_path, get).test_client()
    resp = client.post("/trip/1/map", follow_redirects=True)
    html = resp.get_data(as_text=True)
    assert "Add a start date" in html
    assert "<svg" in html and "Genoa" in html and "°" not in html.split("<svg")[1].split("</svg>")[0]
    assert all(url == weather.GEOCODE_URL for url, _ in get.calls)


def test_draw_map_with_temperatures(tmp_path):
    get = geo_get()
    app = make(tmp_path, get)
    client = app.test_client()
    start = date.today() + timedelta(days=120)
    edit_trip(client, start_date=start.isoformat(), home_place="Bern")
    client.post("/item/4/edit", data={"kind": "stop", "title": "Sicily", "nights": "7",
                                      "weather_place": "Palermo"})
    html = client.post("/trip/1/map", follow_redirects=True).get_data(as_text=True)
    svg = html.split("<svg")[1].split("</svg>")[0]
    assert "Weather checked again" in html
    assert "8–16°" in svg        # Genoa
    assert "14–22°" in svg       # Palermo
    assert "Stop 6 (TBD) ?" in svg  # guessed position, shown with a question mark
    assert 'class="route ferry' in svg
    assert 'class="land visited"' in svg and "<title>Italy</title>" in svg
    assert svg.count('class="stop home') == 1  # start and end share one dot
    assert "Typically" in html and "Palermo" in html
    # opening the map again uses the saved lookup...
    n = len(get.calls)
    client.get("/trip/1/map")
    assert len(get.calls) == n
    # ...until the trip changes, then it looks things up again by itself
    client.post("/item/4/edit", data={"kind": "stop", "title": "Sicily", "nights": "6",
                                      "weather_place": "Palermo"})
    client.get("/trip/1/map")
    assert len(get.calls) > n


def test_map_rechecks_daily_once_a_forecast_is_possible(tmp_path):
    app = make(tmp_path, geo_get())
    client = app.test_client()
    with app.app_context():
        trip = planner.load_trip(1)
        today = date(2027, 6, 20)
        trip["start_date"] = "2027-07-01"
        saved = {"signature": planner.map_signature(trip), "made_at": "2027-06-20 08:00"}
        assert not planner.map_needs_update(trip, saved, today)   # checked today
        saved["made_at"] = "2027-06-19 08:00"
        assert planner.map_needs_update(trip, saved, today)       # forecast window, new day
        assert not planner.map_needs_update(trip, saved, date(2027, 5, 1))  # too early
        assert not planner.map_needs_update(trip, saved, date(2027, 9, 1))  # trip is over
        trip["start_date"] = None
        saved["signature"] = planner.map_signature(trip)
        assert not planner.map_needs_update(trip, saved, today)
        assert planner.map_needs_update(trip, None, today)


def test_map_survives_network_failure(tmp_path):
    client = make(tmp_path, geo_get(down=True)).test_client()
    edit_trip(client, start_date="2027-07-01")
    html = client.post("/trip/1/map", follow_redirects=True).get_data(as_text=True)
    assert "find any of the places" in html
    assert "<svg" not in html


def test_home_guess_and_ferry_detection(tmp_path):
    app = make(tmp_path, geo_get())
    with app.app_context():
        trip = planner.load_trip(1)
        assert planner.home_query(trip) == "Switzerland"
        points, legs = planner.map_route(trip)
        assert [p["title"] for p in points][:3] == ["Home", "Genoa", "Sicily"]
        assert points[-1]["kind"] == "home"
        assert [leg["ferry"] for leg in legs] == [False, True, True, False, False, False]
        trip["home_place"] = "Bern"
        assert planner.home_query(trip) == "Bern"


def test_build_map_layout():
    pts = [{"kind": "home", "title": "Home", "lat": 46.9, "lon": 7.4},
           {"kind": "stop", "title": "Genoa", "lat": 44.4, "lon": 8.9,
            "summary": {"min_avg": 20, "max_avg": 29}},
           {"kind": "stop", "title": "Somewhere", "lat": None, "lon": None},
           {"kind": "home", "title": "Home", "lat": 46.9, "lon": 7.4}]
    d = tripmap.build_map(pts, [{"ferry": False}, {"ferry": True}, {"ferry": False}])
    assert len(d["dots"]) == 3 and len(d["segments"]) == 3
    genoa = d["dots"][1]
    assert genoa["badge"] == "20–29°" and genoa["band"] == "hot"
    assert d["dots"][2]["guessed"]
    for dot in d["dots"]:
        assert 0 <= dot["x"] <= d["width"] and 0 <= dot["y"] <= d["height"]
    assert tripmap.build_map([{"kind": "stop", "title": "X", "lat": None, "lon": None}], []) is None


def test_real_country_outlines():
    assert tripmap.country_at(8.93, 44.41) == "ITA"   # Genoa
    assert tripmap.country_at(7.45, 46.95) == "CHE"   # Bern
    assert tripmap.country_at(13.36, 38.12) == "ITA"  # Palermo, on the island
    assert tripmap.country_at(10.0, 40.0) is None     # Tyrrhenian Sea
    pts = [{"kind": "home", "title": "Home", "lat": 46.95, "lon": 7.45},
           {"kind": "stop", "title": "Genoa", "lat": 44.41, "lon": 8.93},
           {"kind": "stop", "title": "Palermo", "lat": 38.12, "lon": 13.36}]
    d = tripmap.build_map(pts, [{"ferry": False}, {"ferry": True}])
    names = {c["name"]: c for c in d["land"]}
    assert names["Italy"]["visited"] and names["Switzerland"]["visited"]
    assert not names["France"]["visited"]
    assert "Germany" not in names or not names["Germany"]["visited"]
    assert "Brazil" not in names  # only the area around the route
    assert any(c["name"] == "ITALY" for c in d["countries"])


def test_map_works_anywhere():
    pts = [{"kind": "stop", "title": "Oslo", "lat": 59.9, "lon": 10.7},
           {"kind": "stop", "title": "Bergen", "lat": 60.4, "lon": 5.3}]
    d = tripmap.build_map(pts, [{"ferry": False}])
    assert d["outline"] and any(c["name"] == "Norway" and c["visited"] for c in d["land"])


def test_home_place_migrates_and_copies(tmp_path):
    client = make(tmp_path, geo_get()).test_client()
    edit_trip(client, home_place="Bern")
    client.post("/trip/1/copy")
    app2 = make(tmp_path, geo_get())  # restart on the same database
    with app2.app_context():
        homes = [r["home_place"] for r in planner.get_db().execute("SELECT home_place FROM trip")]
    assert homes == ["Bern", "Bern"]


def ferry_trip(client):
    """Philip's real plan: drive to Genoa, overnight ferry, a week in Sicily, back the same way."""
    client.post("/trip/new", data={"name": "Ferry trip", "currency": "CHF", "budget": "2500",
                                   "start_date": (date.today() + timedelta(days=200)).isoformat(),
                                   "home_place": "Bern"})
    trip_id = 2
    for kind, title, extra in [
        ("leg", "Switzerland to Genoa", {}),
        ("leg", "Overnight ferry", {"from_place": "Genoa", "to_place": "Palermo"}),
        ("stop", "Sicily", {"nights": "7", "weather_place": "Palermo"}),
        ("leg", "Palermo to Genoa", {}),
        ("leg", "Genoa to Switzerland", {}),
    ]:
        client.post(f"/trip/{trip_id}/item/new", data={"kind": kind, "title": title, **extra})
    with client.application.app_context():
        db = planner.get_db()
        for leg in ("Overnight ferry", "Palermo to Genoa"):
            item_id = db.execute("SELECT id FROM item WHERE title = ?", (leg,)).fetchone()["id"]
            db.execute("INSERT INTO option (item_id, label, category, amount_cents, chosen)"
                       " VALUES (?, 'Ferry', 'ferry', 50000, 1)", (item_id,))
        db.commit()
    return trip_id


def test_leg_ends_show_as_pass_through_places(tmp_path):
    app = make(tmp_path, geo_get())
    client = app.test_client()
    trip_id = ferry_trip(client)
    with app.app_context():
        points, legs = planner.map_route(planner.load_trip(trip_id))
    assert [(p["kind"], p["title"]) for p in points] == [
        ("home", "Home"), ("via", "Genoa"), ("stop", "Sicily"), ("via", "Genoa"), ("home", "Home")]
    assert [leg["ferry"] for leg in legs] == [False, True, True, False]

    html = client.post(f"/trip/{trip_id}/map", follow_redirects=True).get_data(as_text=True)
    svg = html.split("<svg")[1].split("</svg>")[0]
    assert svg.count('class="stop via') == 1   # Genoa once, used both ways
    assert svg.count('class="stop home') == 1
    assert "14–22°" in svg                     # Palermo weather on the Sicily stop
    assert "passing through" in html


def test_leg_ends_parsing():
    assert planner.leg_ends("Switzerland to Genoa") == ("Switzerland", "Genoa")
    assert planner.leg_ends("From Genoa to Palermo (ferry)") == ("Genoa", "Palermo (ferry)")
    assert planner.leg_ends("Overnight ferry") == ("", "")
    assert planner.leg_ends("Genoa to Sicily", to_place="Palermo") == ("Genoa", "Palermo")
    assert planner.leg_ends("Genoa to Sicily", from_place="-") == ("", "Sicily")


def test_unknown_pass_through_place_is_left_out(tmp_path):
    client = make(tmp_path, geo_get()).test_client()
    client.post("/trip/1/item/new", data={"kind": "leg", "title": "Somewhere odd to Genoa",
                                          "after": "0"})
    html = client.post("/trip/1/map", follow_redirects=True).get_data(as_text=True)
    svg = html.split("<svg")[1].split("</svg>")[0]
    assert "Somewhere odd" not in svg and "Genoa" in svg


def test_leg_form_has_from_and_to(tmp_path):
    client = make(tmp_path, geo_get()).test_client()
    html = client.get("/item/3/edit").get_data(as_text=True)   # 'Genoa to Sicily'
    assert 'name="from_place"' in html and 'placeholder="Genoa"' in html
    client.post("/item/3/edit", data={"kind": "leg", "title": "Genoa to Sicily",
                                      "to_place": "Palermo"})
    assert 'value="Palermo"' in client.get("/item/3/edit").get_data(as_text=True)


def test_coordinates_and_country_hints():
    assert weather.parse_coords("45.81, 9.08") == (None, 45.81, 9.08)
    assert weather.parse_coords("Como 45.8081, 9.0852") == ("Como", 45.8081, 9.0852)
    assert weather.parse_coords("-33.92 18.42") == (None, -33.92, 18.42)
    assert weather.parse_coords("Como") is None
    assert weather.parse_coords("Route 66") is None
    assert weather.place_query("-33.92, 18.42") == "-33.92, 18.42"
    assert weather.place_name("Como 45.81, 9.08") == "Como"

    calls = []

    def get(url, params):
        calls.append(params["name"])
        return {"results": [
            {"name": "Como", "country": "United States", "country_code": "US", "admin1": "Texas",
             "latitude": 33.06, "longitude": -95.47},
            {"name": "Como", "country": "Italy", "country_code": "IT", "admin1": "Lombardy",
             "latitude": 45.81, "longitude": 9.08}]}

    it = weather.geocode("Como, Italy", get)
    assert calls == ["Como"] and (it["lat"], it["label"]) == (45.81, "Como, Lombardy, Italy")
    assert weather.geocode("Como, IT", get)["lat"] == 45.81
    assert weather.geocode("Como, Lombardy", get)["lat"] == 45.81
    assert weather.geocode("Como, Narnia", get)["lat"] == 33.06   # unknown hint: biggest place
    assert weather.geocode("Como 45.81, 9.08", get) == {"lat": 45.81, "lon": 9.08, "label": "Como"}
    assert len(calls) == 4  # coordinates need no lookup


def test_stop_with_coordinates_on_map(tmp_path):
    get = geo_get()
    client = make(tmp_path, get).test_client()
    client.post("/item/2/edit", data={"kind": "stop", "title": "Lake Como", "nights": "1",
                                      "weather_place": "45.98, 9.26"})
    client.post("/item/1/edit", data={"kind": "leg", "title": "Drive south",
                                      "to_place": "Bellagio 45.98, 9.26"})
    html = client.post("/trip/1/map", follow_redirects=True).get_data(as_text=True)
    svg = html.split("<svg")[1].split("</svg>")[0]
    assert "Lake Como" in svg
    assert "45.98" not in svg   # the via point is called Bellagio, merged or labelled by name
    assert all(p["name"] != "45.98, 9.26" for _, p in get.calls if "name" in p)


def test_prefers_places_near_the_trip():
    def get(url, params):
        return {"results": [
            {"name": "Como", "country": "Madagascar", "latitude": -19.0, "longitude": 47.0},
            {"name": "Como", "country": "Italy", "admin1": "Lombardy",
             "latitude": 45.81, "longitude": 9.08}]}

    assert weather.geocode("Como", get)["label"].endswith("Madagascar")  # no trip: biggest first
    bern = (46.95, 7.45)
    assert weather.geocode("Como", get, near=bern)["label"] == "Como, Lombardy, Italy"
    assert weather.geocode("Como, Madagascar", get, near=bern)["lat"] == -19.0  # hint wins
    assert round(weather.distance_km(46.95, 7.45, 45.81, 9.08)) in range(170, 180)


def test_far_off_guess_from_leg_title_is_dropped(tmp_path):
    def get(url, params):
        if url == weather.GEOCODE_URL:
            if params["name"] == "mainland":
                return {"results": [{"name": "Mainland", "country": "United States",
                                     "latitude": 40.5, "longitude": -74.3}]}
            return geo_get()(url, params)
        return geo_get()(url, params)

    app = make(tmp_path, get)
    client = app.test_client()
    client.post("/item/5/edit", data={"kind": "leg", "title": "Sicily to mainland"})
    html = client.post("/trip/1/map", follow_redirects=True).get_data(as_text=True)
    svg = html.split("<svg")[1].split("</svg>")[0]
    assert ">mainland<" not in svg and "Sicily" in svg
    # typed into the To field it's taken at its word
    client.post("/item/5/edit", data={"kind": "leg", "title": "Sicily to mainland",
                                      "to_place": "mainland"})
    svg = client.post("/trip/1/map", follow_redirects=True).get_data(as_text=True).split("<svg")[1]
    assert ">mainland<" in svg.split("</svg>")[0]


def test_rain_wording():
    stop = {"source": "typical", "years": [2024, 2026], "summary": {
        "days": 4, "max_avg": 10, "min_avg": 5, "max_top": 11, "min_low": 3, "rain_days": 4}}
    assert "rain on most days" in weather.describe(stop)
