"""
Ride request API endpoints.
"""

from fastapi import APIRouter

from app.schemas import (
    ClusterStatusOut,
    DemandDensityOut,
    RideMode,
    RideRequestIn,
    RideRequestOut,
)
from app.services.clusterer import get_cluster, get_cluster_by_request, remove_member
from app.services.dispatcher import handle_ride_request
from app.services.ghost_hour import get_demand_count, is_pooling_viable

router = APIRouter(prefix="/api/v1/rides", tags=["Rides"])


@router.post("/request", response_model=RideRequestOut)
async def submit_ride_request(request: RideRequestIn):
    """
    Submit a new ride request.

    The system will:
      1. Check Ghost Hour Protocol (demand density)
      2. Find or create a matching cluster
      3. Return cluster status and fare info
    """
    return await handle_ride_request(request)


@router.get("/cluster/{cluster_id}", response_model=ClusterStatusOut)
async def get_cluster_status(cluster_id: str):
    """Get current status of a ride cluster."""
    cluster = get_cluster(cluster_id)
    if not cluster:
        return ClusterStatusOut(
            cluster=None,
            is_dispatched=False,
        )
    return ClusterStatusOut(
        cluster=cluster,
        is_dispatched=cluster.status.value in ("DISPATCHING", "IN_TRANSIT", "COMPLETE"),
    )


@router.delete("/cancel/{request_id}")
async def cancel_ride_request(request_id: str):
    """Cancel a ride request and remove from cluster."""
    removed = remove_member(request_id)
    if removed:
        return {"status": "cancelled", "request_id": request_id}
    return {"status": "not_found", "request_id": request_id}


@router.get("/demand/{hub_id}", response_model=DemandDensityOut)
async def get_demand_density(hub_id: str):
    """Check demand density for Ghost Hour Protocol."""
    count = get_demand_count(hub_id)
    pooling_active = is_pooling_viable(hub_id)
    return DemandDensityOut(
        hub_id=hub_id,
        request_count_10min=count,
        is_pooling_active=pooling_active,
        mode=RideMode.POOLED if pooling_active else RideMode.SOLO,
    )
