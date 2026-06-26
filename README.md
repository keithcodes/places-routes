# Places & Routes

![CI](https://github.com/keithcodes/places-routes/actions/workflows/ci.yml/badge.svg)

A small FastAPI tool server that gives a local LLM real Google **Places (New)** and **Routes** data through two clean, LLM-friendly endpoints. Built as an OpenAPI tool server so any OpenAI-tool-calling client (Open WebUI, a Home Assistant voice agent, or your own app) can auto-discover and call it.

## Why this exists

It started with a voice assistant. Ask it "how long to the airport?" and you want a one-second spoken answer. Instead the model would fall back on web search, grind through about a dozen queries, and *still* make up the traffic — giving a different confident ETA every time you asked the same question. Slow enough to make voice useless, and wrong on top of it.

The first fix was the cheap one: feed the model live travel-time sensors for a handful of recurring routes and tell it to check those before searching. That worked for the routes you pre-wire, but it doesn't scale to "how long to wherever I just thought of."

So the real fix was to stop making the model reason and search its way to an answer, and hand it a tool instead. Two endpoints over Google Places and Routes. One call, traffic-aware travel time, back in about a second — for any destination, grounded in real data instead of a guess.

## Two design decisions worth calling out

**Typed responses.** Every endpoint declares a Pydantic `response_model`. An untyped empty response schema (`{}`) crashes some tool-calling clients with a `NoneType.strip` error — the client chokes trying to format a response whose shape it was never told. Declaring the schema explicitly fixes it. (The bug looked like it was in this service; a direct `curl` returned perfect JSON. The actual fault was downstream in the client's response handler. Verify the endpoint in isolation before blaming your own code.)

**Confidence-weighted ranking.** Place results are re-ranked with an IMDB-style Bayesian score, so a 5-star / 2-review spot doesn't outrank a 4.5-star / 400-review one. Low-sample outliers get pulled toward a baseline; unrated places sort mid-pack instead of at the top. A quality gate (`min_rating`, `min_reviews`) drops weak results but falls back to the unfiltered set rather than ever returning nothing — so the one bait shop in a small town still shows up. Nearby search also uses distance ranking and a tight default radius, so local spots beat distant chains.

## Endpoints

| Method | Path | Operation | Returns |
|--------|------|-----------|---------|
| GET | /places | find_places | Nearby businesses with live open/closed status, today's hours, rating, address, phone; ranked by confidence-weighted rating |
| GET | /route | get_travel_time | Travel time + distance (drive/walk/bike/transit), current traffic or a future departure time |
| GET | /health | health | ok:true liveness check |

### /places parameters

- `q` — what to find, including any named location (e.g. "tacos open now", "sushi in Oakland")
- `near_me` — true biases to the configured home location; false uses the location named in the query
- `radius` — search radius in meters when `near_me` is true (default 4000)
- `open_now` — only return places currently open
- `min_rating` — hide places rated below this (default 3.75); unrated places are kept, and the filter is skipped if it would empty the list
- `min_reviews` — hide low-confidence places below this review count (default 10); same keep/skip behavior

### /route parameters

- `to` — destination address or place name
- `origin` — leave blank to use the configured home location
- `mode` — DRIVE, WALK, BICYCLE, or TRANSIT
- `when` — future departure time as ISO 8601 with timezone (e.g. 2026-06-22T09:00:00-07:00) for predicted-traffic estimates; blank means now. Past times are rejected; malformed times return a friendly message instead of a 500.

## Requirements

- Python 3.9+ (3.11 recommended)
- A Google Cloud key with **Places API (New)** and **Routes API** enabled (note: "Places API New" is a different API from the legacy "Places API" — enable the New one)

Install dependencies:

    pip install -r requirements.txt

## Configure

    cp .env.example .env
    # then fill in GOOGLE_PLACES_API_KEY, and optionally PLACES_DEFAULT_LAT / PLACES_DEFAULT_LNG

Environment variables:

- `GOOGLE_PLACES_API_KEY` — required
- `PLACES_DEFAULT_LAT` / `PLACES_DEFAULT_LNG` — home location bias for "near me" searches (default 0.0 / 0.0)
- `PLACES_BAYES_M` / `PLACES_BAYES_C` — confidence-weighted rating tuning (defaults 50 and 4.0)

## Run

    set -a && source .env && set +a
    uvicorn app:app --host 0.0.0.0 --port 8890

Or with Docker:

    docker compose up --build

OpenAPI schema is served at /openapi.json; interactive docs at /docs.

## Notes

- Built for low latency: one API call returns a grounded answer fast enough to use over voice, instead of multiple web searches plus model reasoning.
- No API forecasts date-specific traffic events. The Routes API returns typical/predicted traffic for a future departure time, not "there's a game that day" specifics — the service guards past and malformed times rather than letting the model invent details.
- Billing: Places (Text Search) and Routes (traffic-aware) are billable Google APIs. Check your free-tier headroom before pointing a chatty assistant at them.

## License

MIT
