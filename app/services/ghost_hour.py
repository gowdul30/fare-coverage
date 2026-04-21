"""
Ghost Hour Protocol — Demand Density Monitor.

Implements the "Demand Density" check to determine if pooling is viable.
If fewer than 2 requests occur within a 10-minute window at a hub,
pooling is bypassed and the system triggers "Standard Solo Mode"
at the premium rate (₹50).

PRODUCTION PATTERN (Redis Sorted Set):
  # Record each request with timestamp as score
  ZADD demand:{hub_id} {unix_timestamp} {request_id}

  # Count requests in last 10 minutes
  ZRANGEBYSCORE demand:{hub_id} (now-600) +inf

  # Clean up old entries periodically
  ZREMRANGEBYSCORE demand:{hub_id} -inf (now-600)
"""

from __future__ import annotations

import time

from app.config import settings


# ═══════════════════════════════════════════════════════════════════════
#  In-Memory Demand Tracker (replaces Redis sorted set)
# ═══════════════════════════════════════════════════════════════════════

# Demand log: hub_id → list of (timestamp, request_id)
_demand_log: dict[str, list[tuple[float, str]]] = {}


def record_demand(hub_id: str, request_id: str) -> None:
    """
    Record a ride request for demand density tracking.

    Args:
        hub_id: Transport hub identifier.
        request_id: Unique ride request ID.
    """
    now = time.time()

    if hub_id not in _demand_log:
        _demand_log[hub_id] = []

    _demand_log[hub_id].append((now, request_id))

    # Prune entries older than the window to prevent memory growth
    _prune_old_entries(hub_id)


def _prune_old_entries(hub_id: str) -> None:
    """Remove demand entries older than the ghost hour window."""
    cutoff = time.time() - settings.GHOST_HOUR_WINDOW_SECS
    _demand_log[hub_id] = [
        (ts, rid) for ts, rid in _demand_log.get(hub_id, []) if ts >= cutoff
    ]


def get_demand_count(hub_id: str) -> int:
    """
    Count ride requests at a hub within the last 10 minutes.

    Returns:
        Number of requests in the active window.
    """
    _prune_old_entries(hub_id)
    return len(_demand_log.get(hub_id, []))


def is_pooling_viable(hub_id: str) -> bool:
    """
    Ghost Hour Check: Is there enough demand to justify pooling?

    Returns:
        True if demand ≥ threshold (pooling active).
        False if demand < threshold (solo mode).
    """
    count = get_demand_count(hub_id)
    return count >= settings.GHOST_HOUR_MIN_REQUESTS


def get_all_hub_demand() -> dict[str, int]:
    """Return demand counts for all active hubs (for dashboard)."""
    result = {}
    for hub_id in list(_demand_log.keys()):
        _prune_old_entries(hub_id)
        result[hub_id] = len(_demand_log.get(hub_id, []))
    return result
