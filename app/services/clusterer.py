"""
Geospatial Clusterer.

Groups passengers whose drop-off points fall within a 500-meter radius
of an existing cluster's anchor point. Uses the Haversine formula for
in-memory distance calculations (production: PostGIS ST_DWithin).

ALGORITHM:
  1. On new ride request → scan all FORMING clusters
  2. Compute haversine distance from new dropoff to each cluster anchor
  3. If distance ≤ 500 m AND headcount < 4 → JOIN that cluster
  4. If no match → CREATE a new cluster with this dropoff as anchor
  5. If cluster hits 4 → trigger IMMEDIATE dispatch

PRODUCTION PostGIS QUERY (for reference):
  SELECT * FROM ride_clusters
  WHERE status = 'FORMING'
    AND ST_DWithin(
      anchor_point::geography,
      ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography,
      500  -- meters
    )
  ORDER BY ST_Distance(
      anchor_point::geography,
      ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography
  )
  LIMIT 1;
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone

from app.config import settings
from typing import Optional, Tuple

from app.schemas import (
    ClusterMember,
    ClusterStatus,
    DispatchInfo,
    FareBreakdown,
    GeoPoint,
    RideCluster,
    TimerPhase,
    TimerState,
)
from app.services.pricing import calculate_fare


# ═══════════════════════════════════════════════════════════════════════
#  In-Memory Cluster Store
# ═══════════════════════════════════════════════════════════════════════

# Active clusters keyed by cluster_id
_clusters: dict[str, RideCluster] = {}

# Mapping: request_id → cluster_id
_request_to_cluster: dict[str, str] = {}


def _generate_cluster_id() -> str:
    """Generate a unique cluster ID matching the schema pattern."""
    short = uuid.uuid4().hex[:8]
    return f"clstr_{short}"


def _generate_request_id() -> str:
    """Generate a unique request ID."""
    short = uuid.uuid4().hex[:8]
    return f"req_{short}"


# ═══════════════════════════════════════════════════════════════════════
#  Haversine Distance (in-memory replacement for ST_DWithin)
# ═══════════════════════════════════════════════════════════════════════

_EARTH_RADIUS_M = 6_371_000  # mean Earth radius in meters


def haversine_distance(p1: GeoPoint, p2: GeoPoint) -> float:
    """
    Compute the great-circle distance between two WGS-84 points.

    Args:
        p1, p2: GeoPoint with lat/lon in decimal degrees.

    Returns:
        Distance in meters.
    """
    lat1, lon1 = math.radians(p1.lat), math.radians(p1.lon)
    lat2, lon2 = math.radians(p2.lat), math.radians(p2.lon)

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(a))


# ═══════════════════════════════════════════════════════════════════════
#  Core Clustering Logic
# ═══════════════════════════════════════════════════════════════════════

def find_matching_cluster(dropoff: GeoPoint) -> Optional[RideCluster]:
    """
    Find the nearest FORMING cluster whose anchor is within 500m
    of the given drop-off and has room for another passenger.
    """
    best: Optional[RideCluster] = None
    best_dist = float("inf")

    for cluster in _clusters.values():
        if cluster.status != ClusterStatus.FORMING:
            continue
        if cluster.headcount >= settings.MAX_CLUSTER_SIZE:
            continue

        dist = haversine_distance(cluster.anchor_point, dropoff)
        if dist <= settings.CLUSTER_RADIUS_M and dist < best_dist:
            best = cluster
            best_dist = dist

    return best


def create_cluster(
    hub_id: str,
    dropoff: GeoPoint,
    user_id: str,
    pickup: GeoPoint,
) -> Tuple[RideCluster, str]:
    """
    Create a new cluster anchored at the given drop-off point.

    Returns:
        (cluster, request_id) tuple.
    """
    now = datetime.now(timezone.utc)
    cluster_id = _generate_cluster_id()
    request_id = _generate_request_id()

    timer = TimerState(
        started_at=now,
        expires_at=now + timedelta(seconds=settings.DISPATCH_WINDOW_SECS),
        remaining_seconds=settings.DISPATCH_WINDOW_SECS,
        phase=TimerPhase.ACCUMULATION,
        driver_ping_at=now + timedelta(
            seconds=settings.DISPATCH_WINDOW_SECS - settings.DRIVER_PING_SECS
        ),
    )

    member = ClusterMember(
        request_id=request_id,
        user_id=user_id,
        pickup=pickup,
        dropoff=dropoff,
        joined_at=now,
    )

    fare = calculate_fare(1)

    cluster = RideCluster(
        cluster_id=cluster_id,
        hub_id=hub_id,
        anchor_point=dropoff,
        status=ClusterStatus.FORMING,
        headcount=1,
        members=[member],
        timer=timer,
        fare=fare,
        dispatch=DispatchInfo(),
    )

    _clusters[cluster_id] = cluster
    _request_to_cluster[request_id] = cluster_id

    return cluster, request_id


def join_cluster(
    cluster: RideCluster,
    user_id: str,
    pickup: GeoPoint,
    dropoff: GeoPoint,
) -> Tuple[RideCluster, str]:
    """
    Add a passenger to an existing cluster.

    Returns:
        (updated_cluster, request_id) tuple.
    """
    now = datetime.now(timezone.utc)
    request_id = _generate_request_id()

    member = ClusterMember(
        request_id=request_id,
        user_id=user_id,
        pickup=pickup,
        dropoff=dropoff,
        joined_at=now,
    )

    cluster.members.append(member)
    cluster.headcount = len(cluster.members)
    cluster.fare = calculate_fare(cluster.headcount)

    _request_to_cluster[request_id] = cluster.cluster_id

    return cluster, request_id


def get_cluster(cluster_id: str) -> Optional[RideCluster]:
    """Retrieve a cluster by ID."""
    return _clusters.get(cluster_id)


def get_cluster_by_request(request_id: str) -> Optional[RideCluster]:
    """Retrieve the cluster that a request belongs to."""
    cluster_id = _request_to_cluster.get(request_id)
    if cluster_id:
        return _clusters.get(cluster_id)
    return None


def get_all_clusters() -> list[RideCluster]:
    """Return all clusters (for dashboard)."""
    return list(_clusters.values())


def remove_member(request_id: str) -> bool:
    """Remove a passenger from their cluster. Returns True if removed."""
    cluster_id = _request_to_cluster.pop(request_id, None)
    if not cluster_id:
        return False

    cluster = _clusters.get(cluster_id)
    if not cluster:
        return False

    cluster.members = [m for m in cluster.members if m.request_id != request_id]
    cluster.headcount = len(cluster.members)

    if cluster.headcount == 0:
        cluster.status = ClusterStatus.EXPIRED
        del _clusters[cluster_id]
    else:
        cluster.fare = calculate_fare(cluster.headcount)

    return True


def update_cluster_status(cluster_id: str, status: ClusterStatus) -> None:
    """Update a cluster's status field."""
    cluster = _clusters.get(cluster_id)
    if cluster:
        cluster.status = status
