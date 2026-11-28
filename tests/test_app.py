import sqlite3

import pytest

import app as planner


def item_by_title(t, title):
    return next(i for i in t["items"] if i["title"] == title)


def test_parse_amount():
    assert planner.parse_amount("2500") == 250000
    assert planner.parse_amount("2'500") == 250000
    assert planner.parse_amount("1 234.50") == 123450
    assert planner.parse_amount("45,5") == 4550
    assert planner.parse_amount("1,200") == 120000
    assert planner.parse_amount("CHF 99") == 9900
    assert planner.parse_amount("") == 0
    with pytest.raises(ValueError):
        planner.parse_amount("abc")
    with pytest.raises(ValueError):
        planner.parse_amount("-5")


def test_money_format():
    assert planner.money(250000) == "2'500"
    assert planner.money(123450) == "1'234.50"
    assert planner.money(-5000) == "−50"
    assert planner.money(5000, signed=True) == "+50"
    assert planner.money(0, signed=True) == "±0"


def test_starter_trip(trip):
    t = trip()
    assert t["currency"] == "CHF"
    assert t["budget_cents"] == 250000
    assert len(t["items"]) == 9
    assert [i["position"] for i in t["items"]] == list(range(1, 10))
    for item in t["items"]:
        assert sum(o["chosen"] for o in item["options"]) == 1
    # total is the chosen options including their sub-lines
    expected = sum(i["chosen"]["amount_cents"] + sum(s["amount_cents"] for s in i["chosen"]["sublines"])
                   for i in t["items"])
    assert t["total_cents"] == expected
    assert t["estimated_cents"] == sum(i["total_cents"] for i in t["items"] if i["is_placeholder"])
    assert sum(t["by_category"].values()) == t["total_cents"]
    assert t["nights"] == 1 + 7 + 3


def test_pages_render(client):
    for url in ["/", "/trip/1", "/item/1", "/item/3", "/trip/1/summary", "/trip/1/edit",
                "/trip/1/item/new?kind=stop", "/item/3/option/new", "/option/1/edit", "/item/1/edit",
                "/trip/new", "/healthz"]:
        assert client.get(url).status_code == 200, url
    assert client.get("/trip/99").status_code == 404
    assert client.get("/item/999").status_code == 404


def test_choose_option_changes_total_and_diff(client, trip):
    before = trip()
    leg = item_by_title(before, "Genoa to Sicily")
    drive = next(o for o in leg["options"] if o["label"] == "Drive via mainland")
    # drive carries fuel + tolls + extra night + Messina ferry
    assert drive["total_cents"] == (220 + 110 + 130 + 45) * 100
    assert drive["trip_total_if_chosen"] == before["total_cents"] + drive["diff_cents"]

    r = client.post(f"/option/{drive['id']}/choose")
    assert r.status_code == 302
    after = trip()
    leg = item_by_title(after, "Genoa to Sicily")
    assert leg["chosen"]["id"] == drive["id"]
    assert sum(o["chosen"] for o in leg["options"]) == 1
    assert after["total_cents"] == drive["trip_total_if_chosen"]
    assert after["by_category"]["tolls"] == before["by_category"]["tolls"] + 11000


def test_add_item_in_position_then_options(client, trip):
    r = client.post("/trip/1/item/new", data={
        "kind": "stop", "title": "Naples", "nights": "2", "is_placeholder": "1", "after": "3"})
    assert r.status_code == 302
    t = trip()
    titles = [i["title"] for i in t["items"]]
    assert titles[3] == "Naples"
    naples = t["items"][3]
    assert naples["nights"] == 2 and naples["is_placeholder"] == 1 and naples["chosen"] is None
    assert [i["position"] for i in t["items"]] == list(range(1, 11))

    # first option becomes chosen automatically, sub-lines are stored
    client.post(f"/item/{naples['id']}/option/new", data={
        "label": "B&B", "category": "lodging", "amount": "1'80,50",
        "sub_label": ["Parking", ""], "sub_category": ["parking", "other"], "sub_amount": ["30", ""]})
    t2 = trip()
    naples = item_by_title(t2, "Naples")
    assert naples["chosen"]["label"] == "B&B"
    assert naples["total_cents"] == 18050 + 3000
    assert t2["total_cents"] == t["total_cents"] + 21050
    assert t2["estimated_cents"] == t["estimated_cents"] + 21050

    # second option is not chosen unless asked
    client.post(f"/item/{naples['id']}/option/new", data={"label": "Hotel", "category": "lodging", "amount": "250"})
    naples = item_by_title(trip(), "Naples")
    assert naples["chosen"]["label"] == "B&B"
    client.post(f"/item/{naples['id']}/option/new", data={"label": "Villa", "amount": "400", "choose": "1"})
    naples = item_by_title(trip(), "Naples")
    assert naples["chosen"]["label"] == "Villa"
    assert sum(o["chosen"] for o in naples["options"]) == 1


def test_bad_input_shows_error(client, trip):
    r = client.post("/trip/1/item/new", data={"kind": "stop", "title": "", "after": "9"})
    assert r.status_code == 200 and b"Please give it a title" in r.data
    r = client.post("/item/1/option/new", data={"label": "X", "amount": "lots"})
    assert r.status_code == 200 and b"not a valid amount" in r.data
    assert len(trip()["items"]) == 9


def test_edit_option_and_sublines(client, trip):
    leg = item_by_title(trip(), "Genoa to Sicily")
    drive = next(o for o in leg["options"] if o["label"] == "Drive via mainland")
    tolls, night, messina = drive["sublines"]
    client.post(f"/option/{drive['id']}/edit", data={
        "label": "Drive via Naples", "category": "fuel", "amount": "200",
        f"label_{tolls['id']}": "Tolls", f"cat_{tolls['id']}": "tolls", f"amount_{tolls['id']}": "100",
        f"label_{night['id']}": "Night", f"cat_{night['id']}": "lodging", f"amount_{night['id']}": "130",
        f"del_{night['id']}": "1",
        f"label_{messina['id']}": "Messina", f"cat_{messina['id']}": "ferry", f"amount_{messina['id']}": "45",
        "sub_label": ["Food on the road"], "sub_category": ["food"], "sub_amount": ["40"],
    })
    leg = item_by_title(trip(), "Genoa to Sicily")
    drive = next(o for o in leg["options"] if o["id"] == drive["id"])
    assert drive["label"] == "Drive via Naples"
    assert [s["label"] for s in drive["sublines"]] == ["Tolls", "Messina", "Food on the road"]
    assert drive["total_cents"] == (200 + 100 + 45 + 40) * 100
    assert leg["chosen"]["label"].startswith("Overnight ferry")  # editing doesn't change the choice


def test_delete_chosen_option_picks_another(client, trip):
    genoa = item_by_title(trip(), "Genoa")
    chosen = genoa["chosen"]
    client.post(f"/option/{chosen['id']}/delete")
    genoa = item_by_title(trip(), "Genoa")
    assert len(genoa["options"]) == 1
    assert genoa["chosen"]["label"] == "Hotel B"


def test_move_and_delete_items(client, trip):
    t = trip()
    second = t["items"][1]
    client.post(f"/item/{second['id']}/move/up")
    assert trip()["items"][0]["id"] == second["id"]
    client.post(f"/item/{second['id']}/move/up")  # already first: no change
    assert trip()["items"][0]["id"] == second["id"]
    last = t["items"][-1]
    client.post(f"/item/{last['id']}/move/down")
    assert trip()["items"][-1]["id"] == last["id"]

    client.post(f"/item/{second['id']}/delete")
    t2 = trip()
    assert len(t2["items"]) == 8
    assert [i["position"] for i in t2["items"]] == list(range(1, 9))
    assert t2["total_cents"] == t["total_cents"] - second["total_cents"]


def test_trip_edit_new_copy_delete(client, trip, app):
    client.post("/trip/1/edit", data={"name": "Sicily", "currency": "CHF", "budget": "3'000", "notes": "x"})
    assert trip()["budget_cents"] == 300000
    assert trip()["name"] == "Sicily"

    r = client.post("/trip/1/copy")
    copy_id = int(r.headers["Location"].rsplit("/", 1)[1])
    orig, copy = trip(), trip(copy_id)
    assert copy["name"] == "Sicily (copy)"
    assert copy["total_cents"] == orig["total_cents"]
    assert [i["title"] for i in copy["items"]] == [i["title"] for i in orig["items"]]

    r = client.post("/trip/new", data={"name": "Ski week", "currency": "EUR", "budget": "1500"})
    new_id = int(r.headers["Location"].rsplit("/", 1)[1])
    new = trip(new_id)
    assert new["currency"] == "EUR" and new["items"] == [] and new["total_cents"] == 0

    for tid in (1, copy_id, new_id):
        client.post(f"/trip/{tid}/delete")
    assert client.get("/trip/1").status_code == 404
    # restarting the app must not bring the starter trip back
    again = planner.create_app({"DB_PATH": app.config["DB_PATH"]})
    with again.app_context():
        assert planner.get_db().execute("SELECT COUNT(*) FROM trip").fetchone()[0] == 0


def test_csv_export(client):
    r = client.get("/trip/1/export.csv")
    assert r.status_code == 200
    assert r.mimetype == "text/csv"
    text = r.data.decode("utf-8-sig")
    assert "Genoa to Sicily" in text and "Food on board" in text
    assert "Budget" in text and "2500.00" in text


def test_summary_shows_estimates(client):
    html = client.get("/trip/1/summary").data.decode()
    assert "By category" in html and "of which estimated" in html and "Over budget" in html


def test_rolling_backup(tmp_path):
    app = planner.create_app({"DB_PATH": str(tmp_path / "p.db"), "BACKUP_MINUTES": 0, "BACKUP_KEEP": 3})
    client = app.test_client()
    for _ in range(5):
        client.post("/option/2/choose")
    backups = sorted((tmp_path / "backups").glob("p-*.db"))
    assert 1 <= len(backups) <= 3
    con = sqlite3.connect(backups[-1])
    assert con.execute("SELECT COUNT(*) FROM item").fetchone()[0] == 9
    con.close()
    assert not list((tmp_path / "backups").glob("*.tmp"))


def test_optional_login(tmp_path):
    app = planner.create_app({"DB_PATH": str(tmp_path / "p.db"), "APP_USER": "fam", "APP_PASSWORD": "pw"})
    client = app.test_client()
    assert client.get("/").status_code == 401
    assert client.get("/healthz").status_code == 200
    assert client.get("/", auth=("fam", "nope")).status_code == 401
    assert client.get("/", auth=("fam", "pw")).status_code == 200


def test_trip_menu_on_every_trip_page(client):
    for url, active in [("/trip/1", "Sicily 2027"), ("/trip/1/summary", "Summary"),
                        ("/trip/1/map", "Map"), ("/trip/1/packing", "Packing"),
                        ("/trip/1/edit", "Edit"), ("/item/1", "Sicily 2027"),
                        ("/item/1/edit", "Sicily 2027")]:
        html = client.get(url).get_data(as_text=True)
        nav = html.split('class="tripnav')[1].split("</nav>")[0]
        for target in ("/trip/1/summary", "/trip/1/map", "/trip/1/packing", "/trip/1/edit"):
            assert f'href="{target}"' in nav, (url, target)
        current = nav.split('aria-current="page">')[1].split("<")[0]
        assert current == active, url
    assert 'class="tripnav' not in client.get("/").get_data(as_text=True)
