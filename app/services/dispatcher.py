"""
Dispatch Orchestrator — Fail-Safe Flow Controller.

Implements the core dispatch decision tree:
  IF Count == 4        → Dispatch immediately
  IF Timer == 0, C > 1 → Dispatch with sliding scale fare
  IF Timer == 0, C == 1 → Pivot to Solo Ride

This is the central coordinator that ties together:
  - Geospatial Clusterer
  - Timer Manager
  - Pricing Engine
  - Ghost Hour Protocol
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.config import settings
from app.schemas import (
    ClusterStatus,
    DispatchInfo,
    RideCluster,
    RideMode,
    RideRequestIn,
    RideRequestOut,
)
from app.services import ghost_hour
from app.services.clusterer import (
    create_cluster,
    find_matching_cluster,
    get_cluster,
    join_cluster,
    update_cluster_status,
)
from app.services.pricing import calculate_fare
from app.services import timer_manager


# ═══════════════════════════════════════════════════════════════════════
#  Dispatch Event Log (for dashboard)
# ═══════════════════════════════════════════════════════════════════════

_dispatch_log: list[dict] = []


def get_dispatch_log() -> list[dict]:
    """Return recent dispatch events for the dashboard."""
    return _dispatch_log[-50:]  # Last 50 events


# ═══════════════════════════════════════════════════════════════════════
#  Main Orchestration Entry Point
# ═══════════════════════════════════════════════════════════════════════

async def handle_ride_request(request: RideRequestIn) -> RideRequestOut:
    """
    Process a new ride request through the full dispatch pipeline.

    Flow:
      1. Ghost Hour Check → Solo if demand too low
      2. Find matching cluster within 500m
      3. Join existing or create new cluster
      4. If cluster full (4) → immediate dispatch
      5. Otherwise → wait for timer
    """
    # Record demand for Ghost Hour tracking
    # We use a temporary ID here; the real one is generated during clustering
    ghost_hour.record_demand(request.hub_id, f"pre_{request.user_id}")

    # ── Step 1: Ghost Hour Protocol ───────────────────────────────────
    if not ghost_hour.is_pooling_viable(request.hub_id):
        solo_fare = calculate_fare(1)
        _log_event("SOLO_GHOST_HOUR", request.user_id, request.hub_id, 1, solo_fare.per_person)
        return RideRequestOut(
            request_id=f"solo_{request.user_id}",
            mode=RideMode.SOLO,
            cluster=None,
            message=(
                f"🌙 Ghost Hour active — demand too low for pooling. "
                f"Solo ride at ₹{solo_fare.per_person}."
            ),
        )

    # ── Step 2: Find matching cluster ─────────────────────────────────
    existing = find_matching_cluster(request.dropoff)

    if existing:
        # ── Step 3a: Join existing cluster ────────────────────────────
        cluster, request_id = join_cluster(
            existing, request.user_id, request.pickup, request.dropoff
        )
        _log_event("JOINED_CLUSTER", request.user_id, cluster.cluster_id,
                    cluster.headcount, cluster.fare.per_person if cluster.fare else 0)

        # ── Step 4: Check if cluster is now full ──────────────────────
        if cluster.headcount >= settings.MAX_CLUSTER_SIZE:
            await dispatch_immediately(cluster)
            return RideRequestOut(
                request_id=request_id,
                mode=RideMode.POOLED,
                cluster=cluster,
                message=(
                    f"⚡ Cluster full! Dispatching immediately. "
                    f"₹{cluster.fare.per_person}/person × {cluster.headcount} = "
                    f"₹{cluster.fare.driver_total} for driver."
                ),
            )

        return RideRequestOut(
            request_id=request_id,
            mode=RideMode.POOLED,
            cluster=cluster,
            message=(
                f"✅ Joined cluster {cluster.cluster_id} "
                f"({cluster.headcount}/{cluster.max_capacity}). "
                f"Current fare: ₹{cluster.fare.per_person}/person. "
                f"Timer: {cluster.timer.remaining_seconds}s remaining."
            ),
        )

    else:
        # ── Step 3b: Create new cluster ───────────────────────────────
        cluster, request_id = create_cluster(
            request.hub_id, request.dropoff, request.user_id, request.pickup
        )

        # Start the 300s countdown timer
        timer_manager.start_timer(cluster.cluster_id)

        _log_event("NEW_CLUSTER", request.user_id, cluster.cluster_id, 1,
                    cluster.fare.per_person if cluster.fare else 0)

        return RideRequestOut(
            request_id=request_id,
            mode=RideMode.POOLED,
            cluster=cluster,
            message=(
                f"🆕 New cluster {cluster.cluster_id} created. "
                f"Waiting for more passengers (300s window). "
                f"Current fare: ₹{cluster.fare.per_person} solo → "
                f"₹{settings.FARE_4} if 4 join!"
            ),
        )


# ═══════════════════════════════════════════════════════════════════════
#  Dispatch Actions
# ═══════════════════════════════════════════════════════════════════════

async def dispatch_immediately(cluster: RideCluster) -> None:
    """
    Dispatch a full cluster (4 passengers) immediately.
    Cancels the timer and updates status.
    """
    timer_manager.cancel_timer(cluster.cluster_id)
    cluster.status = ClusterStatus.DISPATCHING
    cluster.fare = calculate_fare(cluster.headcount)
    cluster.dispatch = DispatchInfo(
        dispatched_at=datetime.now(timezone.utc),
        trigger="FULL_CLUSTER",
    )
    _log_event("DISPATCH_FULL", "system", cluster.cluster_id,
               cluster.headcount, cluster.fare.driver_total)


async def dispatch_on_timer_expiry(cluster_id: str, headcount: int) -> None:
    """
    Fail-Safe: Timer expired — dispatch based on headcount.

    IF headcount > 1 → Dispatch with sliding scale fare
    IF headcount == 1 → Pivot to Solo Ride
    """
    cluster = get_cluster(cluster_id)
    if not cluster:
        return

    if headcount > 1:
        # Dispatch with current headcount
        cluster.status = ClusterStatus.DISPATCHING
        cluster.fare = calculate_fare(headcount)
        cluster.dispatch = DispatchInfo(
            dispatched_at=datetime.now(timezone.utc),
            trigger="TIMER_EXPIRY",
        )
        _log_event("DISPATCH_TIMER", "system", cluster_id,
                    headcount, cluster.fare.driver_total)
    else:
        # Solo pivot
        cluster.status = ClusterStatus.SOLO_PIVOT
        cluster.fare = calculate_fare(1)
        cluster.dispatch = DispatchInfo(
            dispatched_at=datetime.now(timezone.utc),
            trigger="SOLO_PIVOT",
        )
        _log_event("SOLO_PIVOT", "system", cluster_id, 1, cluster.fare.per_person)


async def handle_driver_ping(cluster_id: str) -> None:
    """
    Called when timer enters DRIVER_PREP phase (T-60s).
    In production, this would notify the nearest available driver.
    """
    cluster = get_cluster(cluster_id)
    if cluster:
        cluster.status = ClusterStatus.DRIVER_PINGED
        _log_event("DRIVER_PINGED", "system", cluster_id,
                    cluster.headcount, cluster.fare.driver_total if cluster.fare else 0)


# ═══════════════════════════════════════════════════════════════════════
#  Event Logging
# ═══════════════════════════════════════════════════════════════════════

def _log_event(
    event_type: str,
    actor: str,
    cluster_id: str,
    headcount: int,
    fare_amount: int,
) -> None:
    """Log a dispatch event for the dashboard."""
    _dispatch_log.append({
        "event": event_type,
        "actor": actor,
        "cluster_id": cluster_id,
        "headcount": headcount,
        "fare_amount": fare_amount,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })
