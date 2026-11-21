"""Starter data for the current trip.

All amounts are rough starter guesses in CHF, meant to be replaced as real
prices come in. Run `python seed.py` to add the trip to the database at
DB_PATH (the app also adds it automatically when the database is brand new).
"""

# Each item: (kind, title, nights, is_placeholder, notes, options)
# Each option: (label, category, amount, chosen, notes, sublines)
# Each subline: (label, category, amount)
STARTER_TRIP = {
    "name": "Sicily 2027",
    "currency": "CHF",
    "budget": 2500,
    "start_date": None,
    "notes": "Switzerland > Genoa > ferry to Sicily (~7 nights) > drive back north > home.",
    "items": [
        ("leg", "Switzerland to Genoa", None, False, "", [
            ("Drive", "fuel", 90, True, "Starter guess", [
                ("Italian motorway tolls", "tolls", 45),
            ]),
        ]),
        ("stop", "Genoa", 1, True, "Open question: 1 or 2 nights?", [
            ("Hotel A", "lodging", 140, True, "Starter guess", [
                ("Parking", "parking", 20),
            ]),
            ("Hotel B", "lodging", 180, False, "Starter guess", []),
        ]),
        ("leg", "Genoa to Sicily", None, False, "Open question: which ferry operator and crossing?", [
            ("Overnight ferry (operator TBD)", "ferry", 520, True, "Car + cabin for the family, starter guess", [
                ("Food on board", "food", 60),
            ]),
            ("Drive via mainland", "fuel", 220, False, "Starter guess", [
                ("Motorway tolls", "tolls", 110),
                ("Extra hotel night on the way", "lodging", 130),
                ("Strait of Messina ferry", "ferry", 45),
            ]),
        ]),
        ("stop", "Sicily", 7, False, "", [
            ("Apartment A", "lodging", 1050, True, "Starter guess", [
                ("Groceries and eating out", "food", 500),
                ("Activities and entrance fees", "activities", 200),
            ]),
            ("Agriturismo B", "lodging", 1250, False, "Starter guess, half board would cut food costs", [
                ("Groceries and eating out", "food", 400),
                ("Activities and entrance fees", "activities", 200),
            ]),
        ]),
        ("leg", "Sicily back north", None, True, "Ferry or drive, not decided yet.", [
            ("Ferry north (TBD)", "ferry", 450, True, "Starter guess", []),
            ("Drive via mainland", "fuel", 200, False, "Starter guess", [
                ("Motorway tolls", "tolls", 100),
                ("Strait of Messina ferry", "ferry", 45),
            ]),
        ]),
        ("stop", "Stop 6 (TBD)", 1, True, "Stop on the way back, place not decided.", [
            ("Hotel (estimate)", "lodging", 130, True, "", [("Food", "food", 60)]),
        ]),
        ("stop", "Stop 7 (TBD)", 1, True, "Stop on the way back, place not decided.", [
            ("Hotel (estimate)", "lodging", 130, True, "", [("Food", "food", 60)]),
        ]),
        ("stop", "Stop 8 (TBD)", 1, True, "Stop on the way back, place not decided.", [
            ("Hotel (estimate)", "lodging", 130, True, "", [("Food", "food", 60)]),
        ]),
        ("leg", "Final drive home to Switzerland", None, False, "", [
            ("Drive", "fuel", 90, True, "Starter guess", [
                ("Italian motorway tolls", "tolls", 45),
            ]),
        ]),
    ],
}


def insert_trip(db, data=STARTER_TRIP):
    """Insert a trip described as above. Caller commits."""
    cur = db.execute(
        "INSERT INTO trip (name, currency, budget_cents, start_date, notes) VALUES (?, ?, ?, ?, ?)",
        (data["name"], data["currency"], round(data["budget"] * 100), data["start_date"], data["notes"]),
    )
    trip_id = cur.lastrowid
    for pos, (kind, title, nights, placeholder, notes, options) in enumerate(data["items"], start=1):
        item_id = db.execute(
            "INSERT INTO item (trip_id, position, kind, title, nights, is_placeholder, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (trip_id, pos, kind, title, nights, int(placeholder), notes),
        ).lastrowid
        for label, category, amount, chosen, onotes, sublines in options:
            option_id = db.execute(
                "INSERT INTO option (item_id, label, category, amount_cents, chosen, notes)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (item_id, label, category, round(amount * 100), int(chosen), onotes),
            ).lastrowid
            for slabel, scat, samount in sublines:
                db.execute(
                    "INSERT INTO subline (option_id, label, category, amount_cents) VALUES (?, ?, ?, ?)",
                    (option_id, slabel, scat, round(samount * 100)),
                )
    return trip_id


if __name__ == "__main__":
    import os

    os.environ["SEED_STARTER"] = "0"  # don't let the app add a second copy on a fresh database
    import app

    with app.app.app_context():
        db = app.get_db()
        new_id = insert_trip(db)
        db.commit()
        print(f"Added starter trip with id {new_id} to {app.app.config['DB_PATH']}")
