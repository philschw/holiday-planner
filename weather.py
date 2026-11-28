"""Weather lookup for the packing list, using the free Open-Meteo APIs (no key).

For each stop we find the place (geocoding API), then:
  * a real forecast when the whole stay falls within the next FORECAST_DAYS days,
  * otherwise the "typical" weather: the same calendar dates in the last
    TYPICAL_YEARS years from the historical archive.

Every network call can fail (no internet, place not found, API down). A failed
stop is reported with an error and the rest carry on; nothing here raises.
"""

import json
import math
import time
import re
import urllib.parse
import urllib.request
from datetime import date, timedelta

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_DAYS = 15     # Open-Meteo forecasts 16 days ahead
TYPICAL_YEARS = 3
ARCHIVE_DELAY = 7      # archive data lags a few days behind today
TIMEOUT = 5           # seconds per request
TOTAL_SECONDS = 18    # whole lookup, stays below gunicorn's 30 s worker timeout

DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum"

# Packing conditions a stop's weather can switch on. "always" is always on.
CONDITIONS = {
    "always": "Always",
    "warm": "Warm days (23°C+)",
    "cool": "Cool evenings (under 15°C)",
    "cold": "Cold (5°C or less)",
    "rain": "Rain",
}
WEATHER_CONDITIONS = ["warm", "cool", "cold", "rain"]
RAIN_MM = 1.0


def http_get_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"User-Agent": "holiday-planner/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def place_query(text):
    """'Genoa (2 nights)' -> 'Genoa'; 'Stop 6 (TBD)' -> None."""
    if not text or re.search(r"\bTBD\b|\?", text, re.I):
        return None
    s = re.sub(r"\(.*?\)", "", text).strip(" ,").rstrip(" -")
    return s or None


COORDS = re.compile(r"^(.*?)[\s,;:@]*(-?\d{1,2}(?:\.\d+)?)°?\s*[NS]?\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)°?\s*[EW]?$",
                    re.I)


def parse_coords(text):
    """'45.81, 9.08' or 'Como 45.81, 9.08' (as copied from a map app) ->
    (name or None, lat, lon). None when the text isn't coordinates."""
    m = COORDS.match((text or "").strip())
    if not m:
        return None
    lat, lon = float(m.group(2)), float(m.group(3))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return (m.group(1).strip(" ,;:@") or None), lat, lon


def place_name(text):
    """What to call a place on the map: the name without any coordinates."""
    c = parse_coords(text)
    if c:
        return c[0] or f"{c[1]:.2f}, {c[2]:.2f}"
    return text


NEAR_KM = 500  # a match further than this from the trip makes us look for a closer one


def distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(min(1.0, h)))


def geocode(name, get=http_get_json, near=None):
    """Find a place. Accepts a town ('Como'), a town with a country or region
    to pick the right one ('Como, Italy', 'Sorrento, Campania'), or
    coordinates ('45.81, 9.08', optionally after a name).

    near: (lat, lon) of the trip, e.g. home. The API ranks the biggest place
    first wherever it is; if that is far from the trip, we take the closest
    match instead, so 'Como' is the one in Italy for a trip from Switzerland."""
    c = parse_coords(name)
    if c:
        return {"lat": c[1], "lon": c[2], "label": c[0] or f"{c[1]:.4f}, {c[2]:.4f}"}
    # the API searches place names only, so 'Como, Italy' finds nothing:
    # search 'Como' and use 'Italy' to choose between the results
    town, _, hint = name.partition(",")
    town, hint = town.strip(), hint.strip().lower()
    data = get(GEOCODE_URL, {"name": town, "count": 10, "language": "en", "format": "json"})
    results = (data or {}).get("results") or []
    if hint:
        def matches(r):
            fields = [r.get(k) or "" for k in ("country", "country_code", "admin1", "admin2", "admin3")]
            return any(f.lower() == hint or f.lower().startswith(hint) for f in fields if f)
        results = [r for r in results if matches(r)] or results
    if not results:
        return None
    r = results[0]  # the API puts the biggest place first
    if near and not hint:
        def dist(x):
            return distance_km(near[0], near[1], x["latitude"], x["longitude"])
        if dist(r) > NEAR_KM:
            r = min(results, key=dist)
    region = r.get("admin1") if r.get("admin1") and r.get("admin1") != r.get("name") else None
    label = ", ".join(x for x in (r.get("name"), region, r.get("country")) if x)
    return {"lat": r["latitude"], "lon": r["longitude"], "label": label}


def locate(query, get=http_get_json, near=None):
    """Geocode without raising: returns the place dict, or None."""
    if not query:
        return None
    try:
        return geocode(query, get, near)
    except Exception:  # network, timeout, bad JSON
        return None


def _shift_year(d, years):
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # 29 February
        return d.replace(year=d.year - years, day=28)


def _days(data):
    d = (data or {}).get("daily") or {}
    rows = zip(d.get("temperature_2m_max") or [], d.get("temperature_2m_min") or [],
               d.get("precipitation_sum") or [])
    return [(hi, lo, rain or 0.0) for hi, lo, rain in rows if hi is not None and lo is not None]


def fetch_days(lat, lon, start, end, today, get=http_get_json):
    """Daily (max, min, rain mm) for the stay. Returns (source, days, years)."""
    base = {"latitude": lat, "longitude": lon, "daily": DAILY, "timezone": "auto"}
    if today <= start and end <= today + timedelta(days=FORECAST_DAYS):
        data = get(FORECAST_URL, {**base, "start_date": start.isoformat(), "end_date": end.isoformat()})
        return "forecast", _days(data), []
    days, years, back = [], [], 1
    while len(years) < TYPICAL_YEARS and back < TYPICAL_YEARS + 3:
        s, e = _shift_year(start, back), _shift_year(end, back)
        back += 1
        if e > today - timedelta(days=ARCHIVE_DELAY):
            continue
        data = get(ARCHIVE_URL, {**base, "start_date": s.isoformat(), "end_date": e.isoformat()})
        days += _days(data)
        years.append(s.year)
    return "typical", days, sorted(years)


def summarize(days):
    n = len(days)
    if not n:
        return None
    return {
        "days": n,
        "max_avg": round(sum(d[0] for d in days) / n, 1),
        "min_avg": round(sum(d[1] for d in days) / n, 1),
        "max_top": round(max(d[0] for d in days), 1),
        "min_low": round(min(d[1] for d in days), 1),
        "rain_days": sum(1 for d in days if d[2] >= RAIN_MM),
    }


def conditions_for(summary, source):
    if not summary:
        return []
    out = []
    if summary["max_avg"] >= 23 or summary["max_top"] >= 27:
        out.append("warm")
    if summary["min_avg"] < 15:
        out.append("cool")
    if summary["min_avg"] <= 5 or summary["max_avg"] <= 10:
        out.append("cold")
    rain_share = summary["rain_days"] / summary["days"]
    if (source == "forecast" and summary["rain_days"] >= 1) or rain_share >= 0.2:
        out.append("rain")
    return out


def describe(stop):
    """One line for the page, e.g. 'Typically 22–30°C, rain on about 1 in 10 days'."""
    s = stop.get("summary")
    if not s:
        return stop.get("error") or "No weather found"
    temps = f"{round(s['min_avg'])}–{round(s['max_avg'])}°C"
    if stop["source"] == "forecast":
        rain = (f"rain on {s['rain_days']} of {s['days']} days" if s["rain_days"]
                else "no rain forecast")
        return f"Forecast {temps}, {rain}"
    share = s["rain_days"] / s["days"]
    if share < 0.05:
        rain = "rarely rains"
    elif share >= 0.6:
        rain = "rain on most days"
    else:
        rain = f"rain on about 1 in {max(1, round(1 / share))} days"
    years = stop.get("years") or []
    span = f" (same dates {years[0]}–{years[-1]})" if len(years) > 1 else ""
    return f"Typically {temps}, {rain}{span}"


def trip_weather(stops, today=None, get=http_get_json, near=None):
    """Look up every stop. stops: dicts with title, query, start, end (dates).

    Returns {"stops": [...], "conditions": [...], "ok": bool}; ok is False when
    no stop could be looked up at all, so the caller can fall back.
    """
    today = today or date.today()
    deadline = time.monotonic() + TOTAL_SECONDS
    raw_get = get

    def get(url, params):
        if time.monotonic() > deadline:
            raise TimeoutError("weather lookup took too long")
        return raw_get(url, params)

    out, conds = [], set()
    for stop in stops:
        rec = {"item_id": stop.get("item_id"), "title": stop["title"], "query": stop["query"],
               "start": stop["start"].isoformat(), "end": stop["end"].isoformat(),
               "source": None, "summary": None, "conditions": [], "place": None, "error": None,
               "years": [], "lat": None, "lon": None}
        try:
            if not stop["query"]:
                raise LookupError("No place set for this stop")
            place = geocode(stop["query"], get, near)
            if not place:
                raise LookupError(f"Couldn't find '{stop['query']}'")
            rec.update(place=place["label"], lat=place["lat"], lon=place["lon"])
            source, days, years = fetch_days(place["lat"], place["lon"], stop["start"], stop["end"],
                                             today, get)
            rec.update(source=source, years=years, summary=summarize(days))
            if not rec["summary"]:
                raise LookupError("No weather data for these dates")
            rec["conditions"] = conditions_for(rec["summary"], source)
            conds.update(rec["conditions"])
        except LookupError as e:
            rec["error"] = str(e)
        except Exception as e:  # network, timeout, bad JSON: never break the page
            rec["error"] = f"Weather lookup failed ({type(e).__name__})"
        rec["text"] = describe(rec)
        out.append(rec)
    ok = any(r["summary"] for r in out)
    return {"stops": out, "conditions": [c for c in WEATHER_CONDITIONS if c in conds], "ok": ok}
