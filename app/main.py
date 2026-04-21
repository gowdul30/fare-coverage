"""
Hyper-Local Last-Mile Shuttle Orchestrator — FastAPI Application.

Main entry point that wires together all services, routers, and the
real-time monitoring dashboard.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.routers import rides, drivers, websocket as ws_router
from app.services import timer_manager
from app.services.dispatcher import (
    dispatch_on_timer_expiry,
    handle_driver_ping,
    get_dispatch_log,
)
from app.services.clusterer import get_all_clusters
from app.services.ghost_hour import get_all_hub_demand
from app.simulator import start_simulator, stop_simulator, get_sim_log, simulate_burst, simulate_solo


# ═══════════════════════════════════════════════════════════════════════
#  Lifespan: Startup / Shutdown
# ═══════════════════════════════════════════════════════════════════════

_sim_task: Optional[asyncio.Task] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — register timer callbacks and start simulator."""
    global _sim_task

    # Register timer event callbacks
    timer_manager.register_callbacks(
        on_driver_ping=handle_driver_ping,
        on_timer_expiry=dispatch_on_timer_expiry,
    )

    # Start the auto-simulator for demo purposes
    _sim_task = start_simulator()
    print("[*] Shuttle Orchestrator started")
    print(f"[>] Dashboard: http://localhost:{settings.PORT}/dashboard")
    print(f"[>] API Docs:  http://localhost:{settings.PORT}/docs")

    yield

    # Shutdown
    stop_simulator()
    if _sim_task and not _sim_task.done():
        _sim_task.cancel()
    print("[x] Shuttle Orchestrator stopped")


# ═══════════════════════════════════════════════════════════════════════
#  FastAPI App
# ═══════════════════════════════════════════════════════════════════════

app = FastAPI(
    title="Shuttle Orchestrator",
    description=(
        "Hyper-Local Last-Mile Shuttle Orchestrator for high-traffic transport hubs. "
        "Groups up to 4 passengers into a single ride (500m radius) to double "
        "driver earnings while halving user costs."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# CORS for dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API routers
app.include_router(rides.router)
app.include_router(drivers.router)
app.include_router(ws_router.router)


# ═══════════════════════════════════════════════════════════════════════
#  Dashboard & Static Files
# ═══════════════════════════════════════════════════════════════════════

DASHBOARD_DIR = Path(__file__).parent.parent / "dashboard"


@app.get("/dashboard", include_in_schema=False)
async def serve_dashboard():
    """Serve the monitoring dashboard."""
    return FileResponse(DASHBOARD_DIR / "index.html")


# ═══════════════════════════════════════════════════════════════════════
#  System Status & Simulator Controls
# ═══════════════════════════════════════════════════════════════════════

@app.get("/api/v1/system/status", tags=["System"])
async def system_status():
    """Full system health and metrics snapshot."""
    clusters = get_all_clusters()
    dispatch_log = get_dispatch_log()
    hub_demand = get_all_hub_demand()

    return {
        "status": "operational",
        "metrics": {
            "active_clusters": len(
                [c for c in clusters if c.status.value in ("FORMING", "DRIVER_PINGED")]
            ),
            "total_clusters": len(clusters),
            "total_passengers": sum(c.headcount for c in clusters),
            "dispatches": len(
                [e for e in dispatch_log if e["event"].startswith("DISPATCH")]
            ),
            "solo_pivots": len(
                [e for e in dispatch_log if e["event"] == "SOLO_PIVOT"]
            ),
            "ghost_hours": len(
                [e for e in dispatch_log if e["event"] == "SOLO_GHOST_HOUR"]
            ),
        },
        "hub_demand": hub_demand,
        "recent_events": dispatch_log[-10:],
    }


@app.post("/api/v1/simulator/burst", tags=["Simulator"])
async def trigger_burst(hub_id: str = "HUB_CENTRAL", count: int = 4):
    """Manually trigger a burst of simulated ride requests."""
    count = max(1, min(count, 4))
    results = await simulate_burst(hub_id, count)
    return {"triggered": count, "results": results}


@app.post("/api/v1/simulator/solo", tags=["Simulator"])
async def trigger_solo(hub_id: str = "HUB_CENTRAL"):
    """Manually trigger a single isolated ride request."""
    result = await simulate_solo(hub_id)
    return {"result": result}


@app.get("/api/v1/simulator/log", tags=["Simulator"])
async def simulator_log():
    """Get recent simulation events."""
    return {"events": get_sim_log()}


@app.post("/api/v1/simulator/stop", tags=["Simulator"])
async def stop_sim():
    """Stop the auto-simulator."""
    stop_simulator()
    return {"status": "stopped"}


@app.post("/api/v1/simulator/start", tags=["Simulator"])
async def start_sim():
    """Restart the auto-simulator."""
    global _sim_task
    _sim_task = start_simulator()
    return {"status": "started"}
