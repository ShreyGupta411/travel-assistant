"""HTTP API. The OpenAPI spec at /openapi.json is what the Flutter client is generated from."""
from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app import places as place_search
from app.config import settings
from app.core.envelope import Envelope
from app.core.schemas import PlanResponse, TripRequest
from app.planner.planner import plan
from app.registry.registry import RegistryError

app = FastAPI(title="Travel assistant API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/health")
def health() -> dict:
    return {"status": "ok", "data_mode": settings.data_mode, "city": settings.city}


@app.get("/v1/places")
def places() -> list[dict]:
    """Saved places shown before the user types (samples until user accounts exist)."""
    return place_search.SAVED


@app.get("/v1/places/search")
def search_places(q: str = Query(min_length=2, max_length=100)) -> list[dict]:
    """Saved places and OpenStreetMap places in Delhi NCR matching the text, best first."""
    return place_search.search(q)


@app.post("/v1/plan", response_model=PlanResponse)
def plan_trip(req: TripRequest, x_user_id: str = Header("anonymous")) -> PlanResponse:
    env = Envelope(caller="app", users=[x_user_id])
    try:
        return plan(req, env)
    except RegistryError as e:
        raise HTTPException(status_code=403, detail=str(e))
