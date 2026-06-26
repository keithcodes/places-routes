import os
import datetime
import httpx
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

API_KEY = os.environ["GOOGLE_PLACES_API_KEY"]
DEFAULT_LAT = float(os.environ.get("PLACES_DEFAULT_LAT", "0.0"))
DEFAULT_LNG = float(os.environ.get("PLACES_DEFAULT_LNG", "0.0"))

# Bayesian weighting defaults (IMDB-style). m = reviews needed before a
# score is "trusted"; C = baseline mean rating to pull thin samples toward.
BAYES_M = float(os.environ.get("PLACES_BAYES_M", "50"))
BAYES_C = float(os.environ.get("PLACES_BAYES_C", "4.0"))

app = FastAPI(
    title="Places & Routes",
    description="Local business search with live hours, and travel times with traffic (current or future).",
    version="1.4.0",
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
FIELDS = (
    "places.displayName,places.formattedAddress,places.currentOpeningHours,"
    "places.rating,places.userRatingCount,places.primaryType,places.nationalPhoneNumber,places.priceLevel"
)


class ToolResult(BaseModel):
    result: str


class HealthResult(BaseModel):
    ok: bool


def _weighted_rating(p):
    """IMDB-style Bayesian rating: pulls low-sample scores toward the baseline
    so a 5-star/2-review place doesn't outrank a 4.5-star/400-review place.
    Unrated places get the baseline so they sort in the middle, not the top."""
    r = p.get("rating")
    v = p.get("userRatingCount") or 0
    if r is None:
        return BAYES_C
    return (v / (v + BAYES_M)) * r + (BAYES_M / (v + BAYES_M)) * BAYES_C


def _format_places(pl):
    idx = datetime.datetime.now().weekday()
    lines = []
    for p in pl:
        name = p.get("displayName", {}).get("text", "") or ""
        hours = p.get("currentOpeningHours", {}) or {}
        st = hours.get("openNow")
        status = "OPEN now" if st else ("CLOSED now" if st is False else "hours unknown")
        descs = hours.get("weekdayDescriptions", []) or []
        today = ""
        if 0 <= idx < len(descs):
            d = descs[idx] or ""
            today = d.split(": ", 1)[1] if ": " in d else d
        bits = [name]
        if p.get("rating"):
            bits.append(f'{p["rating"]}\u2605 ({p.get("userRatingCount", "?")})')
        bits.append(status)
        if today:
            bits.append(f"today: {today}")
        if p.get("formattedAddress"):
            bits.append(p["formattedAddress"])
        if p.get("nationalPhoneNumber"):
            bits.append(p["nationalPhoneNumber"])
        lines.append(" | ".join(bits))
    return "\n".join(lines)


@app.get(
    "/places",
    operation_id="find_places",
    summary="Find local businesses with live hours",
    response_model=ToolResult,
)
async def places(
    q: str = Query(..., description="What to find, including any named location, e.g. 'tacos open now' or 'sushi in Oakland'"),
    near_me: bool = Query(True, description="true = near home; false = use the location named in the query"),
    radius: int = Query(4000, description="search radius in meters when near_me is true"),
    open_now: bool = Query(False, description="true to only return places currently open"),
    min_rating: float = Query(3.75, description="hide places rated below this; unrated places are always kept, and the filter is skipped if it would remove everything"),
    min_reviews: int = Query(10, description="hide places with fewer than this many reviews (low-confidence); unrated places are kept, and the filter is skipped if it would remove everything"),
):
    """Find restaurants, shops, or services with live open/closed status, today's hours, ratings, and addresses. Ranked by a confidence-weighted rating so well-reviewed places beat low-sample outliers."""
    body = {"textQuery": q, "maxResultCount": 15}
    if near_me:
        body["locationBias"] = {"circle": {"center": {"latitude": DEFAULT_LAT, "longitude": DEFAULT_LNG}, "radius": radius}}
        body["rankPreference"] = "DISTANCE"
    if open_now:
        body["openNow"] = True
    headers = {"Content-Type": "application/json", "X-Goog-Api-Key": API_KEY, "X-Goog-FieldMask": FIELDS}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(PLACES_URL, json=body, headers=headers)
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPStatusError as e:
        return JSONResponse({"result": f"Places lookup failed (API {e.response.status_code})."}, status_code=200)
    except Exception as e:
        return JSONResponse({"result": f"Places lookup failed: {e}"}, status_code=200)
    pl = data.get("places", [])
    if not pl:
        return {"result": "No places found for that query."}

    # Quality gate: drop low ratings AND low-confidence (too few reviews), but
    # ALWAYS keep unrated places, and fall back to the unfiltered set if the
    # gate would empty the list (e.g. the one bait shop in town, 3.2 / 8 reviews).
    def passes(p):
        if p.get("rating") is None:
            return True  # unrated: keep, let weighting sort it mid-pack
        return p.get("rating") >= min_rating and (p.get("userRatingCount") or 0) >= min_reviews

    filtered = [p for p in pl if passes(p)]
    use = filtered if filtered else pl

    # Re-rank the nearby candidates by confidence-weighted rating: best of
    # what's close, with low-sample outliers pulled down toward the baseline.
    use = sorted(use, key=_weighted_rating, reverse=True)

    return {"result": _format_places(use[:8])}


@app.get(
    "/route",
    operation_id="get_travel_time",
    summary="Travel time and distance, current or future, with traffic",
    response_model=ToolResult,
)
async def route(
    to: str = Query(..., description="Destination address or place name, e.g. 'SFO airport'"),
    origin: str = Query("", description="Origin; leave blank for home"),
    mode: str = Query("DRIVE", description="DRIVE, WALK, BICYCLE, or TRANSIT"),
    when: str = Query("", description="Future departure time as ISO 8601 with timezone, e.g. '2026-06-22T09:00:00-07:00'. Leave blank for right now. Use for questions like 'how long on Monday at 9am'."),
):
    """Get driving/walking/transit travel time and distance to a destination, with traffic. Supports current time (blank 'when') or a future departure time for predicted traffic."""
    if when:
        try:
            dt = datetime.datetime.fromisoformat(when)
            now = datetime.datetime.now(dt.tzinfo) if dt.tzinfo else datetime.datetime.now()
            if dt <= now:
                return {"result": "I can only estimate travel times for future departures, not past dates."}
        except ValueError:
            return {"result": "Could not understand that departure time. Use a date like 'next Monday at 9am'."}

    body = {
        "origin": {"address": origin} if origin else {"location": {"latLng": {"latitude": DEFAULT_LAT, "longitude": DEFAULT_LNG}}},
        "destination": {"address": to},
        "travelMode": mode,
    }
    if mode == "DRIVE":
        body["routingPreference"] = "TRAFFIC_AWARE"
        if when:
            body["routingPreference"] = "TRAFFIC_AWARE_OPTIMAL"
            body["departureTime"] = when
    elif when:
        body["departureTime"] = when

    headers = {"Content-Type": "application/json", "X-Goog-Api-Key": API_KEY, "X-Goog-FieldMask": "routes.duration,routes.distanceMeters"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(ROUTES_URL, json=body, headers=headers)
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPStatusError as e:
        return JSONResponse({"result": f"Route lookup failed (API {e.response.status_code})."}, status_code=200)
    except Exception as e:
        return JSONResponse({"result": f"Route lookup failed: {e}"}, status_code=200)
    routes = data.get("routes", [])
    if not routes:
        return {"result": "No route found."}
    rt = routes[0]
    secs = int(str(rt.get("duration", "0s")).rstrip("s"))
    mins = round(secs / 60)
    miles = round(rt.get("distanceMeters", 0) / 1609.34, 1)
    timing = f"departing {when}" if when else "with current traffic"
    return {"result": f"{mins} min ({miles} mi) by {mode.lower()} to {to}, {timing}."}


@app.get(
    "/health",
    operation_id="health",
    summary="Health check",
    description="Returns ok:true when the service is up.",
    response_model=HealthResult,
)
async def health():
    return {"ok": True}
