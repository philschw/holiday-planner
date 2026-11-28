"""Weather lookup for the packing list, using the free Open-Meteo APIs (no key).

For each stop we find the place (geocoding API), then:
  * a real forecast when the whole stay falls within the next FORECAST_DAYS days,
  * otherwise the "typical" weather: the same calendar dates in the last
    TYPICAL_YEARS years from the historical archive.

Every network call can fail (no internet, place not found, API down). A failed
stop is reported with an error and the rest carry on; nothing here raises.
"""

import json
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
    s = re.sub(r"\(.*?\)", "", text).strip(" ,-")
    return s or None


def geocode(name, get=http_get_json):
    data = get(GEOCODE_URL, {"name": name, "count": 1, "language": "en", "format": "json"})
    results = (data or {}).get("results") or []
    if not results:
        return None
    r = results[0]
    label = ", ".join(x for x in (r.get("name"), r.get("country")) if x)
    return {"lat": r["latitude"], "lon": r["longitude"], "label": label}


def locate(query, get=http_get_json):
    """Geocode without raising: returns the place dict, or None."""
    if not query:
        return None
    try:
        return geocode(query, get)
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
    else:
        rain = f"rain on about 1 in {max(1, round(1 / share))} days"
    years = stop.get("years") or []
    span = f" (same dates {years[0]}–{years[-1]})" if len(years) > 1 else ""
    return f"Typically {temps}, {rain}{span}"


def trip_weather(stops, today=None, get=http_get_json):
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
            place = geocode(stop["query"], get)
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
