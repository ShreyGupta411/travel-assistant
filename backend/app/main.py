"""HTTP API. The OpenAPI spec at /openapi.json is what the Flutter client is generated from."""
from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.core.envelope import Envelope
from app.core.schemas import PlanResponse, TripRequest
from app.planner.planner import plan
from app.registry.registry import RegistryError

app = FastAPI(title="Travel assistant API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# Sample Delhi places for testing (approximate coordinates).
PLACES = [
    {"name": "Connaught Place", "lat": 28.6315, "lng": 77.2167},
    {"name": "IGI Airport T3", "lat": 28.5562, "lng": 77.1000},
    {"name": "Dwarka Sector 21", "lat": 28.5523, "lng": 77.0583},
    {"name": "Noida Sector 18", "lat": 28.5708, "lng": 77.3261},
    {"name": "Cyber City, Gurugram", "lat": 28.4950, "lng": 77.0890},
    {"name": "Hauz Khas", "lat": 28.5494, "lng": 77.2001},
    {"name": "Karol Bagh", "lat": 28.6519, "lng": 77.1909},
    {"name": "Nehru Place", "lat": 28.5491, "lng": 77.2533},
]


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "data_mode": settings.data_mode, "city": settings.city}


@app.get("/v1/places")
def places() -> list[dict]:
    return PLACES


@app.post("/v1/plan", response_model=PlanResponse)
def plan_trip(req: TripRequest, x_user_id: str = Header("anonymous")) -> PlanResponse:
    env = Envelope(caller="app", users=[x_user_id])
    try:
        return plan(req, env)
    except RegistryError as e:
        raise HTTPException(status_code=403, detail=str(e))
