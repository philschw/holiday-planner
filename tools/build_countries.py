"""Build geo/countries.json from Natural Earth (public domain).

    curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson
    python tools/build_countries.py ne_50m_admin_0_countries.geojson geo/countries.json

Keeps name, label point and outlines; simplifies the lines a little and
rounds to 2 decimals (about 1 km) so the file stays small.
"""

import json
import sys

TOLERANCE = 0.015  # degrees


def simplify(points, tol):
    """Douglas-Peucker, iterative."""
    if len(points) < 4:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        norm = (dx * dx + dy * dy) ** 0.5
        best, idx = 0.0, None
        for i in range(a + 1, b):
            px, py = points[i]
            d = (abs(dy * px - dx * py + bx * ay - by * ax) / norm if norm
                 else ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5)
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(points, keep) if k]


def main(src, dst):
    out = []
    for f in json.load(open(src, encoding="utf-8"))["features"]:
        p, g = f["properties"], f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        rings = []
        for poly in polys:
            ring = simplify(poly[0], TOLERANCE)  # outer ring only; lakes aren't needed
            ring = [[round(x, 2), round(y, 2)] for x, y in ring]
            if len(ring) >= 4:
                rings.append(ring)
        if rings:
            out.append({"name": p.get("NAME_EN") or p["NAME"], "code": p["ADM0_A3"],
                        "label": [round(p["LABEL_X"], 2), round(p["LABEL_Y"], 2)],
                        "rank": p.get("MIN_LABEL") or 5, "rings": rings})
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"{len(out)} countries -> {dst}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
