"""
Built-in Ride Simulator.

Auto-generates fake ride requests with realistic geospatial data
around a configurable transport hub. Useful for demonstrating
the system without real users.

Simulates:
  - Bursts of 3-5 requests with nearby dropoffs (cluster formation)
  - Occasional isolated requests (solo pivots)
  - Quiet periods (ghost hour triggers)
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone

from app.schemas import GeoPoint, RideRequestIn
from app.services.dispatcher import handle_ride_request


# ═══════════════════════════════════════════════════════════════════════
#  Pre-Defined Transport Hubs (Chennai, India)
# ═══════════════════════════════════════════════════════════════════════

HUBS = {
    "HUB_CENTRAL": {
        "name": "Chennai Central Station",
        "pickup": GeoPoint(lat=13.0827, lon=80.2707),
        "dropoff_zones": [
            # Zone A — 300m radius cluster
            {"center": GeoPoint(lat=13.0860, lon=80.2740), "radius_deg": 0.002},
            # Zone B — 400m radius cluster
            {"center": GeoPoint(lat=13.0790, lon=80.2680), "radius_deg": 0.003},
            # Zone C — Isolated (will trigger solo)
            {"center": GeoPoint(lat=13.0950, lon=80.2850), "radius_deg": 0.001},
        ],
    },
    "HUB_AIRPORT": {
        "name": "Chennai Airport",
        "pickup": GeoPoint(lat=12.9941, lon=80.1709),
        "dropoff_zones": [
            {"center": GeoPoint(lat=12.9900, lon=80.1750), "radius_deg": 0.002},
            {"center": GeoPoint(lat=12.9980, lon=80.1680), "radius_deg": 0.003},
        ],
    },
}

# Simulated user counter
_user_counter = 0
_sim_running = False
_sim_log: list[dict] = []


def _next_user_id() -> str:
    global _user_counter
    _user_counter += 1
    return f"sim_user_{_user_counter:04d}"


def _random_point_near(center: GeoPoint, radius_deg: float) -> GeoPoint:
    """Generate a random point within ~radius_deg of center."""
    return GeoPoint(
        lat=center.lat + random.uniform(-radius_deg, radius_deg),
        lon=center.lon + random.uniform(-radius_deg, radius_deg),
    )


# ═══════════════════════════════════════════════════════════════════════
#  Simulation Patterns
# ═══════════════════════════════════════════════════════════════════════

async def simulate_burst(hub_id: str = "HUB_CENTRAL", count: int = 4) -> list[dict]:
    """
    Simulate a burst of passengers heading to the same area.
    This should create a cluster and potentially trigger immediate dispatch.
    """
    hub = HUBS.get(hub_id, HUBS["HUB_CENTRAL"])
    zone = random.choice(hub["dropoff_zones"][:2])  # Avoid isolated zone
    results = []

    for i in range(count):
        user_id = _next_user_id()
        request = RideRequestIn(
            user_id=user_id,
            hub_id=hub_id,
            pickup=_random_point_near(hub["pickup"], 0.001),
            dropoff=_random_point_near(zone["center"], zone["radius_deg"]),
        )
        result = await handle_ride_request(request)
        entry = {
            "user_id": user_id,
            "mode": result.mode.value,
            "message": result.message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        results.append(entry)
        _sim_log.append(entry)

        # Small delay between requests to simulate real arrivals
        await asyncio.sleep(random.uniform(0.5, 2.0))

    return results


async def simulate_solo(hub_id: str = "HUB_CENTRAL") -> dict:
    """
    Simulate a single isolated request (far from existing clusters).
    May trigger solo mode if demand is low.
    """
    hub = HUBS.get(hub_id, HUBS["HUB_CENTRAL"])
    zone = hub["dropoff_zones"][-1]  # Use isolated zone

    user_id = _next_user_id()
    request = RideRequestIn(
        user_id=user_id,
        hub_id=hub_id,
        pickup=_random_point_near(hub["pickup"], 0.001),
        dropoff=_random_point_near(zone["center"], zone["radius_deg"]),
    )
    result = await handle_ride_request(request)
    entry = {
        "user_id": user_id,
        "mode": result.mode.value,
        "message": result.message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _sim_log.append(entry)
    return entry


async def _auto_sim_loop() -> None:
    """Background loop generating varied traffic patterns."""
    global _sim_running
    _sim_running = True

    patterns = [
        ("burst_4", 0.35),   # Full cluster burst
        ("burst_3", 0.25),   # Partial cluster
        ("burst_2", 0.20),   # Pair
        ("solo", 0.10),      # Solo request
        ("pause", 0.10),     # Quiet period (ghost hour test)
    ]

    while _sim_running:
        pattern = random.choices(
            [p[0] for p in patterns],
            weights=[p[1] for p in patterns],
        )[0]

        hub_id = random.choice(list(HUBS.keys()))

        if pattern.startswith("burst_"):
            count = int(pattern.split("_")[1])
            await simulate_burst(hub_id, count)
        elif pattern == "solo":
            await simulate_solo(hub_id)
        elif pattern == "pause":
            await asyncio.sleep(15)  # 15s quiet period

        # Wait between patterns
        await asyncio.sleep(random.uniform(3, 8))


def start_simulator() -> asyncio.Task:
    """Start the background auto-simulator."""
    return asyncio.create_task(_auto_sim_loop())


def stop_simulator() -> None:
    """Stop the background auto-simulator."""
    global _sim_running
    _sim_running = False


def get_sim_log() -> list[dict]:
    """Return simulation event log."""
    return _sim_log[-100:]
