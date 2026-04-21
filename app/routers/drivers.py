"""
Driver-facing API endpoints.
"""

from fastapi import APIRouter

from app.schemas import DriverAcceptIn, DriverAcceptOut, GeoPoint, ClusterStatus
from app.services.clusterer import get_cluster, update_cluster_status

router = APIRouter(prefix="/api/v1/drivers", tags=["Drivers"])


@router.post("/accept/{cluster_id}", response_model=DriverAcceptOut)
async def accept_dispatch(cluster_id: str, body: DriverAcceptIn):
    """
    Driver accepts a dispatch assignment.
    Updates cluster status and returns trip details.
    """
    cluster = get_cluster(cluster_id)
    if not cluster:
        return DriverAcceptOut(
            cluster_id=cluster_id,
            headcount=0,
            total_fare=0,
            pickup_point=GeoPoint(lat=0, lon=0),
            dropoffs=[],
            message="Cluster not found.",
        )

    cluster.dispatch.driver_id = body.driver_id
    update_cluster_status(cluster_id, ClusterStatus.IN_TRANSIT)

    dropoffs = [m.dropoff for m in cluster.members]
    # Use the first member's pickup as the primary pickup point
    pickup = cluster.members[0].pickup if cluster.members else cluster.anchor_point

    return DriverAcceptOut(
        cluster_id=cluster_id,
        headcount=cluster.headcount,
        total_fare=cluster.fare.driver_total if cluster.fare else 0,
        pickup_point=pickup,
        dropoffs=dropoffs,
        message=(
            f"🚗 Dispatch accepted! {cluster.headcount} passengers, "
            f"₹{cluster.fare.driver_total if cluster.fare else 0} total fare."
        ),
    )


@router.post("/complete/{cluster_id}")
async def complete_ride(cluster_id: str):
    """Mark a ride as complete."""
    cluster = get_cluster(cluster_id)
    if not cluster:
        return {"status": "not_found", "cluster_id": cluster_id}

    update_cluster_status(cluster_id, ClusterStatus.COMPLETE)
    return {
        "status": "completed",
        "cluster_id": cluster_id,
        "headcount": cluster.headcount,
        "total_fare": cluster.fare.driver_total if cluster.fare else 0,
    }
