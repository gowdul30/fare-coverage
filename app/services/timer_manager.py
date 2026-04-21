"""
Async Timer Manager.

Handles the 5-minute (300s) dispatch window with two phases:
  - Phase 1 — ACCUMULATION (240s): Accept new passengers, no driver assigned
  - Phase 2 — DRIVER_PREP (60s): Ping nearest driver to minimize curb-side idle

Uses an in-memory approach with asyncio tasks. In production, this would be
backed by Redis TTL keys + keyspace notifications for distributed operation.

REDIS PRODUCTION PATTERN (for reference):
  # Start timer
  SET cluster:{id}:timer EX 300 "ACTIVE"

  # Check remaining
  TTL cluster:{id}:timer

  # Listen for expiry
  SUBSCRIBE __keyevent@0__:expired

  # Phase transition at T-60s
  Background worker checks TTL every 5s:
    if TTL <= 60: trigger driver_ping()
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Callable, Awaitable, Optional

from app.config import settings
from app.schemas import ClusterStatus, TimerPhase


# ═══════════════════════════════════════════════════════════════════════
#  Timer Registry
# ═══════════════════════════════════════════════════════════════════════

# Active timer tasks keyed by cluster_id
_timer_tasks: dict[str, asyncio.Task] = {}

# Callbacks registered for timer events
_on_driver_ping: Optional[Callable[[str], Awaitable[None]]] = None
_on_timer_expiry: Optional[Callable[[str, int], Awaitable[None]]] = None
_on_tick: Optional[Callable[[str, int, str], Awaitable[None]]] = None


def register_callbacks(
    on_driver_ping: Optional[Callable[[str], Awaitable[None]]] = None,
    on_timer_expiry: Optional[Callable[[str, int], Awaitable[None]]] = None,
    on_tick: Optional[Callable[[str, int, str], Awaitable[None]]] = None,
) -> None:
    """
    Register event callbacks for timer lifecycle.

    Args:
        on_driver_ping: Called when timer enters DRIVER_PREP phase (T-60s).
                        Receives cluster_id.
        on_timer_expiry: Called when timer hits 0.
                         Receives (cluster_id, final_headcount).
        on_tick: Called every 5s with (cluster_id, remaining_secs, phase).
    """
    global _on_driver_ping, _on_timer_expiry, _on_tick
    _on_driver_ping = on_driver_ping
    _on_timer_expiry = on_timer_expiry
    _on_tick = on_tick


# ═══════════════════════════════════════════════════════════════════════
#  Timer Core
# ═══════════════════════════════════════════════════════════════════════

async def _run_timer(cluster_id: str) -> None:
    """
    Background coroutine managing the 300s countdown.

    Tick interval: 5 seconds.
    Phase transition: ACCUMULATION → DRIVER_PREP at T-60s.
    """
    from app.services.clusterer import get_cluster

    total = settings.DISPATCH_WINDOW_SECS
    ping_threshold = settings.DRIVER_PING_SECS
    driver_pinged = False

    for elapsed in range(0, total, 5):
        await asyncio.sleep(5)
        remaining = total - elapsed - 5

        cluster = get_cluster(cluster_id)
        if not cluster:
            return  # Cluster was removed

        # Determine phase
        if remaining <= ping_threshold and not driver_pinged:
            phase = TimerPhase.DRIVER_PREP
            driver_pinged = True
            if cluster.timer:
                cluster.timer.phase = phase
                cluster.timer.remaining_seconds = remaining
            cluster.status = ClusterStatus.DRIVER_PINGED
            if _on_driver_ping:
                await _on_driver_ping(cluster_id)
        else:
            phase = TimerPhase.DRIVER_PREP if driver_pinged else TimerPhase.ACCUMULATION
            if cluster.timer:
                cluster.timer.remaining_seconds = remaining
                cluster.timer.phase = phase

        # Check if cluster was dispatched early (headcount == 4)
        if cluster.status in (
            ClusterStatus.DISPATCHING,
            ClusterStatus.COMPLETE,
            ClusterStatus.EXPIRED,
        ):
            return

        if _on_tick:
            await _on_tick(cluster_id, remaining, phase.value)

        if remaining <= 0:
            break

    # Timer expired
    cluster = get_cluster(cluster_id)
    if cluster and cluster.status not in (
        ClusterStatus.DISPATCHING,
        ClusterStatus.COMPLETE,
    ):
        if cluster.timer:
            cluster.timer.remaining_seconds = 0
            cluster.timer.phase = TimerPhase.EXPIRED
        if _on_timer_expiry:
            await _on_timer_expiry(cluster_id, cluster.headcount)


def start_timer(cluster_id: str) -> None:
    """Start the 300-second countdown for a cluster."""
    if cluster_id in _timer_tasks:
        return  # Already running
    task = asyncio.create_task(_run_timer(cluster_id))
    _timer_tasks[cluster_id] = task


def cancel_timer(cluster_id: str) -> None:
    """Cancel a running timer (e.g., on immediate dispatch)."""
    task = _timer_tasks.pop(cluster_id, None)
    if task and not task.done():
        task.cancel()


def get_remaining(cluster_id: str) -> Optional[int]:
    """Get remaining seconds for a cluster's timer."""
    from app.services.clusterer import get_cluster

    cluster = get_cluster(cluster_id)
    if cluster and cluster.timer:
        return cluster.timer.remaining_seconds
    return None


def is_timer_active(cluster_id: str) -> bool:
    """Check if a timer is currently running."""
    task = _timer_tasks.get(cluster_id)
    return task is not None and not task.done()
