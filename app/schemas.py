"""
Pydantic schemas for the Shuttle Orchestrator.

Defines request/response models and the canonical RideCluster JSON structure
that tracks headcount, timer state, and calculated fare.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


# ═══════════════════════════════════════════════════════════════════════
#  Enumerations
# ═══════════════════════════════════════════════════════════════════════

class ClusterStatus(str, enum.Enum):
    FORMING = "FORMING"
    DRIVER_PINGED = "DRIVER_PINGED"
    DISPATCHING = "DISPATCHING"
    IN_TRANSIT = "IN_TRANSIT"
    COMPLETE = "COMPLETE"
    EXPIRED = "EXPIRED"
    SOLO_PIVOT = "SOLO_PIVOT"


class TimerPhase(str, enum.Enum):
    ACCUMULATION = "ACCUMULATION"
    DRIVER_PREP = "DRIVER_PREP"
    EXPIRED = "EXPIRED"


class RideMode(str, enum.Enum):
    POOLED = "POOLED"
    SOLO = "SOLO"


# ═══════════════════════════════════════════════════════════════════════
#  Nested Components
# ═══════════════════════════════════════════════════════════════════════

class GeoPoint(BaseModel):
    """WGS-84 coordinate pair."""
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)


class ClusterMember(BaseModel):
    """A passenger bound to a cluster."""
    request_id: str
    user_id: str
    pickup: GeoPoint
    dropoff: GeoPoint
    joined_at: datetime


class TimerState(BaseModel):
    """300-second dispatch window tracker."""
    started_at: datetime
    expires_at: datetime
    remaining_seconds: int = Field(..., ge=0, le=300)
    phase: TimerPhase
    driver_ping_at: datetime


class FareBreakdown(BaseModel):
    """Sliding scale fare for the cluster."""
    per_person: int
    driver_total: int
    savings_vs_solo: str
    currency: str = "INR"


class DispatchInfo(BaseModel):
    """Driver assignment details — null until dispatched."""
    driver_id: Optional[str] = None
    dispatched_at: Optional[datetime] = None
    trigger: Optional[str] = None  # "FULL_CLUSTER" | "TIMER_EXPIRY" | "SOLO_PIVOT"


# ═══════════════════════════════════════════════════════════════════════
#  Core: Ride Cluster Object
# ═══════════════════════════════════════════════════════════════════════

class RideCluster(BaseModel):
    """
    Canonical cluster object that tracks headcount, timer state,
    and calculated fare. This is the single source of truth for
    every active pooling group.
    """
    cluster_id: str = Field(..., pattern=r"^clstr_[a-z0-9]{8}$")
    hub_id: str
    anchor_point: GeoPoint
    radius_m: int = 500
    status: ClusterStatus = ClusterStatus.FORMING
    headcount: int = Field(0, ge=0, le=4)
    max_capacity: int = 4
    members: list[ClusterMember] = []
    timer: Optional[TimerState] = None
    fare: Optional[FareBreakdown] = None
    dispatch: DispatchInfo = DispatchInfo()


# ═══════════════════════════════════════════════════════════════════════
#  API Request / Response Models
# ═══════════════════════════════════════════════════════════════════════

class RideRequestIn(BaseModel):
    """Incoming ride request from a passenger."""
    user_id: str
    hub_id: str = "HUB_CENTRAL"
    pickup: GeoPoint
    dropoff: GeoPoint


class RideRequestOut(BaseModel):
    """Response after submitting a ride request."""
    request_id: str
    mode: RideMode
    cluster: Optional[RideCluster] = None
    message: str


class ClusterStatusOut(BaseModel):
    """Cluster status polling response."""
    cluster: RideCluster
    is_dispatched: bool


class DemandDensityOut(BaseModel):
    """Demand density check for a hub."""
    hub_id: str
    request_count_10min: int
    is_pooling_active: bool
    mode: RideMode


class DriverAcceptIn(BaseModel):
    """Driver accepting a dispatch."""
    driver_id: str


class DriverAcceptOut(BaseModel):
    """Response after driver accepts."""
    cluster_id: str
    headcount: int
    total_fare: int
    pickup_point: GeoPoint
    dropoffs: list[GeoPoint]
    message: str


# ═══════════════════════════════════════════════════════════════════════
#  WebSocket Event Models
# ═══════════════════════════════════════════════════════════════════════

class WSEvent(BaseModel):
    """Generic WebSocket event wrapper."""
    event: str
    data: dict
    timestamp: datetime = Field(default_factory=datetime.now)
