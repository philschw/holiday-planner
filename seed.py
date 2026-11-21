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


# Default master packing list: (name, category, audience, condition, per_day)
# audience: everyone (shared), adults, kids
# condition: always, warm, cool, cold, rain (see weather.CONDITIONS)
# per_day: 1 = one per day of the trip (fewer when laundry is available)
DEFAULT_PACKING = [
    # shared
    ("Passports / ID cards", "documents", "everyone", "always", 0),
    ("Health insurance cards", "documents", "everyone", "always", 0),
    ("Driving licence and car papers", "documents", "everyone", "always", 0),
    ("Ferry and hotel bookings", "documents", "everyone", "always", 0),
    ("Cash and bank cards", "documents", "everyone", "always", 0),
    ("Warning triangle and hi-vis vests", "car", "everyone", "always", 0),
    ("Phone chargers and cables", "tech", "everyone", "always", 0),
    ("Power bank", "tech", "everyone", "always", 0),
    ("Plug adapter (Swiss to EU)", "tech", "everyone", "always", 0),
    ("First-aid kit and plasters", "health", "everyone", "always", 0),
    ("Painkillers and fever reducer", "health", "everyone", "always", 0),
    ("Thermometer", "health", "everyone", "always", 0),
    ("Hand sanitiser and wet wipes", "toiletries", "everyone", "always", 0),
    ("Toothpaste", "toiletries", "everyone", "always", 0),
    ("Shampoo and shower gel", "toiletries", "everyone", "always", 0),
    ("Laundry bag", "other", "everyone", "always", 0),
    ("Snacks and water bottles for the drive", "car", "everyone", "always", 0),
    ("Day backpack", "other", "everyone", "always", 0),
    ("Sunscreen", "beach", "everyone", "warm", 0),
    ("After-sun lotion", "beach", "everyone", "warm", 0),
    ("Insect repellent", "health", "everyone", "warm", 0),
    ("Beach towels", "beach", "everyone", "warm", 0),
    ("Umbrella", "other", "everyone", "rain", 0),
    # adults
    ("Underwear", "clothes", "adults", "always", 1),
    ("Socks", "clothes", "adults", "always", 1),
    ("T-shirts / tops", "clothes", "adults", "always", 1),
    ("Trousers or skirts", "clothes", "adults", "always", 0),
    ("Pyjamas", "clothes", "adults", "always", 0),
    ("Comfortable walking shoes", "shoes", "adults", "always", 0),
    ("Toothbrush", "toiletries", "adults", "always", 0),
    ("Deodorant, razor, personal toiletries", "toiletries", "adults", "always", 0),
    ("Glasses / contact lenses", "health", "adults", "always", 0),
    ("Personal medication", "health", "adults", "always", 0),
    ("Book or e-reader", "fun", "adults", "always", 0),
    ("Sunglasses", "beach", "adults", "warm", 0),
    ("Swimwear", "beach", "adults", "warm", 0),
    ("Shorts", "clothes", "adults", "warm", 0),
    ("Sandals", "shoes", "adults", "warm", 0),
    ("Sun hat", "beach", "adults", "warm", 0),
    ("Sweater or light jacket", "clothes", "adults", "cool", 0),
    ("Warm jacket", "clothes", "adults", "cold", 0),
    ("Hat, scarf and gloves", "clothes", "adults", "cold", 0),
    ("Rain jacket", "clothes", "adults", "rain", 0),
    # kids
    ("Underwear", "clothes", "kids", "always", 1),
    ("Socks", "clothes", "kids", "always", 1),
    ("T-shirts / tops", "clothes", "kids", "always", 1),
    ("Spare outfit in the car", "clothes", "kids", "always", 0),
    ("Trousers", "clothes", "kids", "always", 0),
    ("Pyjamas", "clothes", "kids", "always", 0),
    ("Shoes", "shoes", "kids", "always", 0),
    ("Toothbrush", "toiletries", "kids", "always", 0),
    ("Kids' medication", "health", "kids", "always", 0),
    ("Cuddly toy", "fun", "kids", "always", 0),
    ("Books, games and toys for the car", "fun", "kids", "always", 0),
    ("Tablet and headphones", "tech", "kids", "always", 0),
    ("Swimwear", "beach", "kids", "warm", 0),
    ("Sun hat", "beach", "kids", "warm", 0),
    ("UV swim shirt", "beach", "kids", "warm", 0),
    ("Kids' sunscreen (high SPF)", "beach", "kids", "warm", 0),
    ("Water shoes or sandals", "shoes", "kids", "warm", 0),
    ("Shorts", "clothes", "kids", "warm", 0),
    ("Beach toys (bucket, spade)", "beach", "kids", "warm", 0),
    ("Swim aids / armbands", "beach", "kids", "warm", 0),
    ("Hoodie or fleece", "clothes", "kids", "cool", 0),
    ("Warm jacket", "clothes", "kids", "cold", 0),
    ("Hat and gloves", "clothes", "kids", "cold", 0),
    ("Rain jacket", "clothes", "kids", "rain", 0),
    ("Rain boots", "shoes", "kids", "rain", 0),
]


def insert_packing_defaults(db):
    """Add the default master packing list. Caller commits."""
    for pos, (name, category, audience, condition, per_day) in enumerate(DEFAULT_PACKING, start=1):
        db.execute(
            "INSERT INTO packing_master (name, category, audience, condition, per_day, position)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (name, category, audience, condition, per_day, pos),
        )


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
