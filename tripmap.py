"""A stylized route map for a trip, drawn as inline SVG on the server.

Nothing here talks to the network. app.py looks up where each stop is (and
its weather) and hands this module a list of points; we project them onto a
small canvas, draw a rough coastline behind them, and work out where the
labels and temperature badges go so they don't sit on top of each other.

The map is deliberately not accurate: the coastline is a hand-made sketch of
the western Mediterranean, smoothed into soft curves, and stops without a
place yet (TBD) are spaced out along the route between their neighbours.
"""

import math

# Rough outlines as (lon, lat). Land north of the Mediterranean is one shape
# that runs off the top of the map; the islands are separate.
MAINLAND = [
    (-6, 60), (-6, 37.0), (-2.2, 36.8), (-0.8, 37.6), (-0.4, 38.3), (0.2, 38.8), (-0.3, 39.5),
    (0.9, 41.0), (2.2, 41.4), (3.2, 41.9), (3.1, 42.9), (4.0, 43.5), (5.4, 43.25), (6.6, 43.1),
    (7.3, 43.7), (8.2, 43.9), (8.9, 44.4), (9.8, 44.1), (10.3, 43.5), (10.5, 42.9),
    (11.2, 42.4), (12.2, 41.7), (13.0, 41.2), (14.0, 40.8), (14.8, 40.6), (15.6, 40.0),
    (15.8, 39.3), (15.6, 38.2), (16.1, 37.95), (16.6, 38.5), (17.2, 39.0), (16.6, 39.6),
    (17.2, 40.4), (18.0, 40.1), (18.4, 39.8), (18.5, 40.2), (17.9, 40.6), (16.9, 41.1),
    (16.0, 41.5), (16.2, 41.9), (15.0, 42.0), (14.2, 42.5), (13.6, 43.6), (12.4, 44.2),
    (12.3, 45.0), (12.4, 45.5), (13.6, 45.8), (13.6, 45.1), (14.3, 45.2), (15.0, 44.5),
    (16.0, 43.5), (17.5, 43.0), (18.6, 42.4), (19.4, 41.8), (19.5, 41.0), (19.4, 40.3),
    (20.0, 39.6), (20.7, 38.9), (21.1, 38.3), (21.5, 37.2), (22.2, 36.6), (23.0, 36.5),
    (26, 37), (26, 60),
]
ISLANDS = [
    [(12.4, 37.8), (12.7, 38.1), (13.4, 38.2), (14.0, 38.0), (15.55, 38.25), (15.3, 37.85),
     (15.1, 37.5), (15.3, 37.05), (15.1, 36.7), (14.5, 36.75), (14.2, 37.05), (13.5, 37.25),
     (13.0, 37.5)],                                                      # Sicily
    [(8.4, 39.1), (8.4, 40.0), (8.2, 40.6), (8.3, 40.95), (9.2, 41.25), (9.6, 40.9),
     (9.7, 40.3), (9.6, 39.3), (9.0, 39.1), (8.6, 38.9)],                # Sardinia
    [(8.6, 41.4), (9.25, 41.4), (9.55, 42.1), (9.45, 42.7), (9.35, 43.0), (8.7, 42.6),
     (8.6, 41.9)],                                                       # Corsica
]
# Only draw sea and land when the route sits inside the area sketched above.
OUTLINE_AREA = (-5.0, 36.0, 25.0, 52.0)  # lon_min, lat_min, lon_max, lat_max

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


def _smooth_path(xy, closed=True):
    """Catmull-Rom through the points as cubic Béziers: soft, hand-drawn look."""
    n = len(xy)
    if n < 3:
        return ""
    out = [f"M{xy[0][0]:.1f},{xy[0][1]:.1f}"]
    rng = range(n) if closed else range(n - 1)
    for i in rng:
        p0 = xy[(i - 1) % n] if closed or i > 0 else xy[i]
        p1, p2 = xy[i], xy[(i + 1) % n]
        p3 = xy[(i + 2) % n] if closed or i + 2 < n else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        out.append(f"C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return " ".join(out) + (" Z" if closed else "")


def _overlaps(a, b, gap=4):
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def build_map(points, legs):
    """Lay out the map.

    points: route order, each {title, lat, lon, kind ('home'|'stop'), summary,
            source, nights, item_id}; lat/lon may be None for TBD stops.
    legs:   one per gap between points: {"ferry": bool}.
    Returns a dict for templates/map.html, or None if nothing could be placed.
    """
    pts = [dict(p) for p in points]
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

    # coastline, only where we actually sketched one
    a = OUTLINE_AREA
    with_outline = all(a[0] <= p["lon"] <= a[2] and a[1] <= p["lat"] <= a[3] for p in pts)
    land = []
    if with_outline:
        land = [_smooth_path([proj(*c) for c in shape]) for shape in [MAINLAND, *ISLANDS]]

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

    # one dot per place: home at the start and end of the trip is the same dot
    dots, seen = [], {}
    for p in pts:
        key = (round(p["x"]), round(p["y"]), p["kind"])
        if p["kind"] == "home" and key in seen:
            continue
        seen[key] = True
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

    sources = {p.get("source") for p in pts if p.get("summary")}
    return {"width": WIDTH, "height": round(height), "land": land, "outline": with_outline,
            "segments": segments, "dots": dots, "sources": sources,
            "bands": [(c, n) for _, c, n in TEMP_BANDS]}
