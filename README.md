# Places & Routes

![CI](https://github.com/keithcodes/places-routes/actions/workflows/ci.yml/badge.svg)

A small FastAPI tool server that wraps Google's **Places API (New)** and **Routes API** behind two clean, LLM-friendly endpoints. Built as an OpenAPI tool server so any OpenAI-tool-calling client (Open WebUI, a Home Assistant voice agent, or your own app) can auto-discover and call it.

## Why

Ask a local model "how long to the airport?" and it tends to fall back on web search and hallucinate traffic, construction, and events that don't exist. Giving the model a real travel-time and local-search tool returns ground-truth data instead of fabrications.

Two design details worth calling out:

- **Typed responses.** Every endpoint declares a Pydantic response_model. An untyped empty response schema crashes some tool-calling clients (NoneType.strip), so the schema is explicit.
- **Confidence-weighted ranking.** Place results are re-ranked with an IMDB-style Bayesian score, so a 5-star / 2-review spot does not outrank a 4.5-star / 400-review one. Unrated places sort mid-pack rather than at the top, and the quality filter falls back to the unfiltered set rather than ever returning nothing.

## Endpoints

| Method | Path | Operation | Returns |
|--------|------|-----------|---------|
| GET | /places | find_places | Nearby businesses with live open/closed status, today's hours, rating, address, phone |
| GET | /route | get_travel_time | Travel time + distance (drive/walk/bike/transit), current traffic or a future departure time |
| GET | /health | health | ok:true liveness check |

## Requirements

- Python 3.9+ (3.11 recommended)
- A Google Cloud key with Places API (New) and Routes API enabled

Install dependencies:

    pip install -r requirements.txt

## Configure

    cp .env.example .env
    # then fill in GOOGLE_PLACES_API_KEY, and optionally PLACES_DEFAULT_LAT / PLACES_DEFAULT_LNG

## Run

    set -a && source .env && set +a
    uvicorn app:app --host 0.0.0.0 --port 8890

Or with Docker:

    docker compose up --build

OpenAPI schema is served at /openapi.json; interactive docs at /docs.

## Notes

- find_places biases to PLACES_DEFAULT_LAT/LNG when near_me=true; otherwise it uses the location named in the query.
- get_travel_time accepts a future departure time (ISO 8601 with timezone offset) for predicted-traffic estimates; past times are rejected.
- Billing: Places (Text Search) and Routes (traffic-aware) are billable Google APIs. Check your free-tier headroom.

## License

MIT
