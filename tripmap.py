"""A stylized route map for a trip, drawn as inline SVG on the server.

Nothing here talks to the network. app.py looks up where each stop is (and
its weather) and hands this module a list of points; we project them onto a
small canvas, draw the countries of that area behind them, and work out where the
labels and temperature badges go so they don't sit on top of each other.

Country outlines are real (Natural Earth, bundled in geo/, no map service
needed); the route lines are gentle curves rather than actual roads or
ferry tracks, and stops without a place yet (TBD) are spaced out along the
route between their neighbours.
"""

import json
import math
from functools import lru_cache
from pathlib import Path

# Country outlines from Natural Earth 1:50m (public domain), simplified by
# tools/build_countries.py. Loaded once, on the first map drawn.
COUNTRIES_FILE = Path(__file__).resolve().parent / "geo" / "countries.json"


@lru_cache(maxsize=1)
def countries():
    try:
        data = json.loads(COUNTRIES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    for c in data:
        c["boxes"] = [(min(x for x, _ in r), min(y for _, y in r),
                       max(x for x, _ in r), max(y for _, y in r)) for r in c["rings"]]
    return data


def _inside(lon, lat, ring):
    """Ray casting point-in-polygon."""
    hit = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def country_at(lon, lat):
    for c in countries():
        for ring, (x0, y0, x1, y1) in zip(c["rings"], c["boxes"]):
            if x0 <= lon <= x1 and y0 <= lat <= y1 and _inside(lon, lat, ring):
                return c["code"]
    return None


RANK = {"via": 1, "home": 2, "stop": 3}

WIDTH = 440
PAD = 64           # px around the route, room for labels
MIN_SPAN = 2.5     # degrees: don't zoom in further than this
MIN_H, MAX_H = 320, 640

# Badge colour by the average daytime high, coolest first.
TEMP_BANDS = [(10, "#2563eb", "cold"), (17, "#0f8a7e", "cool"), (23, "#4d8a0f", "mild"),
              (28, "#d9620b", "warm"), (99, "#dc2626", "hot")]


def temp_band(max_avg):
    for limit, colour, name in TEMP_BANDS:
        if max_avg < limit:
            return colour, name
    return TEMP_BANDS[-1][1], TEMP_BANDS[-1][2]


def fill_positions(points):
    """Give points without coordinates a made-up spot along the route.

    Unknown points between two known ones are spread evenly between them;
    unknown points at the start or end step away from their only neighbour.
    """
    known = [i for i, p in enumerate(points) if p.get("lat") is not None]
    if not known:
        return False
    for i, p in enumerate(points):
        if p.get("lat") is not None:
            continue
        p["guessed"] = True
        before = max((k for k in known if k < i), default=None)
        after = min((k for k in known if k > i), default=None)
        if before is not None and after is not None:
            a, b = points[before], points[after]
            t = (i - before) / (after - before)
            p["lat"] = a["lat"] + (b["lat"] - a["lat"]) * t
            p["lon"] = a["lon"] + (b["lon"] - a["lon"]) * t
            # nudge sideways so a guessed stop doesn't sit on a straight ferry line
            if a["lat"] == b["lat"] and a["lon"] == b["lon"]:
                p["lon"] += 0.9 * math.sin(math.pi * t)
            else:
                p["lon"] += 0.6 * math.sin(math.pi * t)
        else:
            ref = points[before if before is not None else after]
            steps = abs(i - (before if before is not None else after))
            p["lat"] = ref["lat"] + 0.8 * steps
            p["lon"] = ref["lon"]
    return True


def _overlaps(a, b, gap=4):
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def build_map(points, legs):
    """Lay out the map.

    points: route order, each {title, lat, lon, kind ('home'|'stop'), summary,
            source, nights, item_id}; lat/lon may be None for TBD stops.
    legs:   one per gap between points: {"ferry": bool}.
    Returns a dict for templates/map.html, or None if nothing could be placed.
    """
    # pass-through places that couldn't be found are left out; their legs join up
    pts, kept_legs, carry = [], [], False
    for i, p in enumerate(points):
        carry = carry or (bool(legs[i - 1]["ferry"]) if 0 < i <= len(legs) else False)
        if p["kind"] == "via" and p.get("lat") is None:
            continue
        if pts:
            kept_legs.append({"ferry": carry})
        carry = False
        pts.append(dict(p))
    legs = kept_legs
    if not pts or not fill_positions(pts):
        return None

    lats = [p["lat"] for p in pts]
    lons = [p["lon"] for p in pts]
    lat_mid = (min(lats) + max(lats)) / 2
    k = math.cos(math.radians(lat_mid))
    lat_lo, lat_hi = min(lats), max(lats)
    lon_lo, lon_hi = min(lons), max(lons)
    # enforce a minimum span so a short trip isn't absurdly zoomed in
    if lat_hi - lat_lo < MIN_SPAN:
        c = (lat_hi + lat_lo) / 2
        lat_lo, lat_hi = c - MIN_SPAN / 2, c + MIN_SPAN / 2
    if (lon_hi - lon_lo) * k < MIN_SPAN:
        c = (lon_hi + lon_lo) / 2
        lon_lo, lon_hi = c - MIN_SPAN / k / 2, c + MIN_SPAN / k / 2

    span_x = (lon_hi - lon_lo) * k
    span_y = lat_hi - lat_lo
    scale = (WIDTH - 2 * PAD) / span_x
    height = span_y * scale + 2 * PAD
    if height > MAX_H:
        scale = (MAX_H - 2 * PAD) / span_y
        height = MAX_H
    height = max(MIN_H, height)
    off_x = (WIDTH - span_x * scale) / 2
    off_y = (height - span_y * scale) / 2

    def proj(lon, lat):
        return (off_x + (lon - lon_lo) * k * scale, off_y + (lat_hi - lat) * scale)

    for p in pts:
        p["x"], p["y"] = proj(p["lon"], p["lat"])

    # countries in view; the ones the route passes through are highlighted
    win = (lon_lo - (off_x + 4) / (k * scale), lat_hi + (off_y + 4) / scale,
           lon_lo + (WIDTH - off_x + 4) / (k * scale), lat_hi - (height - off_y + 4) / scale)
    visited = {country_at(p["lon"], p["lat"]) for p in pts if not p.get("guessed")}
    land, country_labels = [], []
    for c in countries():
        parts = []
        for ring, (x0, y0, x1, y1) in zip(c["rings"], c["boxes"]):
            if x1 < win[0] or x0 > win[2] or y1 < win[3] or y0 > win[1]:
                continue
            xy, last = [], None
            for lon, lat in ring:
                q = proj(lon, lat)
                if last is None or abs(q[0] - last[0]) + abs(q[1] - last[1]) >= 1.5:
                    xy.append(q)
                    last = q
            if len(xy) >= 3:
                parts.append("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in xy) + " Z")
        if parts:
            land.append({"d": " ".join(parts), "name": c["name"],
                         "visited": c["code"] in visited})
            lx, ly = proj(*c["label"])
            wide = max(b[2] - b[0] for b in c["boxes"]) * k * scale
            if wide >= len(c["name"]) * 5:  # no names on Monaco or San Marino
                country_labels.append({"name": c["name"].upper(), "x": lx, "y": ly,
                                       "rank": c["rank"], "country": c})
    with_outline = bool(land)

    # route segments
    segments = []
    for i in range(len(pts) - 1):
        p, q = pts[i], pts[i + 1]
        ferry = bool(legs[i]["ferry"]) if i < len(legs) else False
        # bow the line a little so out-and-back routes don't draw on top of each other
        mx, my = (p["x"] + q["x"]) / 2, (p["y"] + q["y"]) / 2
        dx, dy = q["x"] - p["x"], q["y"] - p["y"]
        bend = 0.12 if ferry else 0.08
        cx, cy = mx - dy * bend, my + dx * bend
        segments.append({"d": f"M{p['x']:.1f},{p['y']:.1f} Q{cx:.1f},{cy:.1f} {q['x']:.1f},{q['y']:.1f}",
                         "ferry": ferry, "guessed": p.get("guessed") or q.get("guessed")})

    # one dot per place: home at the start and end, or a port used both ways,
    # is the same dot (a stop wins over a pass-through place there)
    dots, seen = [], {}
    for p in pts:
        key = (round(p["x"] / 3), round(p["y"] / 3))
        if key in seen:
            other = seen[key]
            if RANK.get(p["kind"], 0) > RANK.get(other["kind"], 0):
                dots[dots.index(other)] = p
                seen[key] = p
            continue
        seen[key] = p
        dots.append(p)

    # labels: try right, left, above, below; take the first free spot
    boxes = [(d["x"] - 7, d["y"] - 7, d["x"] + 7, d["y"] + 7) for d in dots]
    for d in dots:
        s = d.get("summary")
        if s:
            d["badge"] = f"{round(s['min_avg'])}–{round(s['max_avg'])}°"
            d["colour"], d["band"] = temp_band(s["max_avg"])
        else:
            d["badge"] = None
        name = d["title"] if len(d["title"]) <= 22 else d["title"][:21] + "…"
        d["label"] = name
        w = max(len(name) * 8.6, (len(d["badge"]) * 10 + 18) if d["badge"] else 0) + 4
        h = 50 if d["badge"] else 22
        candidates = [
            ("start", d["x"] + 12, d["y"] - h / 2),
            ("end", d["x"] - 12 - w, d["y"] - h / 2),
            ("start", d["x"] - w / 2, d["y"] - 14 - h),
            ("start", d["x"] - w / 2, d["y"] + 14),
            ("start", d["x"] + 12, d["y"] - h - 6),
            ("end", d["x"] - 12 - w, d["y"] + 6),
        ]
        chosen = None
        for anchor, bx, by in candidates:
            box = (bx, by, bx + w, by + h)
            inside = bx >= 4 and by >= 4 and bx + w <= WIDTH - 4 and by + h <= height - 4
            if inside and not any(_overlaps(box, o) for o in boxes):
                chosen = (anchor, bx, by, box)
                break
        if not chosen:  # crowded: fall back to the right, clamped onto the canvas
            bx = min(max(4, d["x"] + 12), WIDTH - 4 - w)
            by = min(max(4, d["y"] - h / 2), height - 4 - h)
            chosen = ("start", bx, by, (bx, by, bx + w, by + h))
        anchor, bx, by, box = chosen
        boxes.append(box)
        d["lx"] = bx + w if anchor == "end" else bx
        d["anchor"] = anchor
        d["ly"] = by + 16
        d["bw"] = len(d["badge"]) * 10 + 18 if d["badge"] else 0
        d["bx"] = bx + w - d["bw"] if anchor == "end" else bx
        d["by"] = by + 23

    # country names where they fit without covering stops or badges
    shown_countries = []
    def unproj(x, y):
        return lon_lo + (x - off_x) / (k * scale), lat_hi - (y - off_y) / scale

    for cl in sorted(country_labels, key=lambda c: c["rank"]):
        w = len(cl["name"]) * 8.2
        # the label point, else nearby spots that are still inside the country
        for dx, dy in [(0, 0), (0, 40), (0, -40), (45, 0), (-45, 0), (0, 80), (0, -80),
                       (40, 40), (-40, -40), (40, -40), (-40, 40)]:
            x, y = cl["x"] + dx, cl["y"] + dy
            box = (x - w / 2, y - 9, x + w / 2, y + 5)
            inside = box[0] >= 6 and box[1] >= 6 and box[2] <= WIDTH - 6 and box[3] <= height - 6
            if not inside or any(_overlaps(box, o) for o in boxes):
                continue
            lon, lat = unproj(x, y)
            if dx or dy:
                if not any(_inside(lon, lat, r) for r in cl["country"]["rings"]):
                    continue
            boxes.append(box)
            shown_countries.append({"name": cl["name"], "x": x, "y": y})
            break

    sources = {p.get("source") for p in pts if p.get("summary")}
    return {"width": WIDTH, "height": round(height), "land": land, "outline": with_outline,
            "countries": shown_countries,
            "segments": segments, "dots": dots, "sources": sources,
            "bands": [(c, n) for _, c, n in TEMP_BANDS]}
