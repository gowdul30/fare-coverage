"""
WebSocket channels for real-time updates.

Provides live cluster status, timer ticks, and dispatch events
to the monitoring dashboard and connected clients.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.services.clusterer import get_all_clusters
from app.services.dispatcher import get_dispatch_log
from app.services.ghost_hour import get_all_hub_demand

router = APIRouter()

# Connected dashboard clients
_dashboard_clients: list[WebSocket] = []


@router.websocket("/ws/dashboard")
async def dashboard_ws(websocket: WebSocket):
    """
    WebSocket for the monitoring dashboard.
    Streams cluster state, timer ticks, and dispatch events every 2 seconds.
    """
    await websocket.accept()
    _dashboard_clients.append(websocket)

    try:
        while True:
            # Build current system snapshot
            clusters = get_all_clusters()
            dispatch_log = get_dispatch_log()
            hub_demand = get_all_hub_demand()

            snapshot = {
                "event": "SYSTEM_SNAPSHOT",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "data": {
                    "clusters": [c.model_dump(mode="json") for c in clusters],
                    "active_clusters": len(
                        [c for c in clusters if c.status.value in ("FORMING", "DRIVER_PINGED")]
                    ),
                    "total_passengers": sum(c.headcount for c in clusters),
                    "dispatched_today": len(
                        [e for e in dispatch_log if e["event"].startswith("DISPATCH")]
                    ),
                    "solo_pivots": len(
                        [e for e in dispatch_log if e["event"] == "SOLO_PIVOT"]
                    ),
                    "hub_demand": hub_demand,
                    "recent_events": dispatch_log[-10:],
                },
            }

            await websocket.send_text(json.dumps(snapshot, default=str))
            await asyncio.sleep(2)

    except WebSocketDisconnect:
        _dashboard_clients.remove(websocket)
    except Exception:
        if websocket in _dashboard_clients:
            _dashboard_clients.remove(websocket)


async def broadcast_event(event_type: str, data: dict) -> None:
    """Broadcast an event to all connected dashboard clients."""
    message = json.dumps({
        "event": event_type,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }, default=str)

    disconnected = []
    for ws in _dashboard_clients:
        try:
            await ws.send_text(message)
        except Exception:
            disconnected.append(ws)

    for ws in disconnected:
        _dashboard_clients.remove(ws)
