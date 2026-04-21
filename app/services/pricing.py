"""
Sliding Scale Pricing Engine.

Calculates dynamic fares based on final headcount in a cluster.
The fare structure is designed so that:
  - Passengers ALWAYS save vs. solo rides
  - Drivers ALWAYS earn MORE than a solo fare
  - Both benefits increase with cluster size

Fare Table:
  4 People → ₹20 each  (Driver: ₹80, +60% vs solo)
  3 People → ₹25 each  (Driver: ₹75, +50% vs solo)
  2 People → ₹35 each  (Driver: ₹70, +40% vs solo)
  1 Person → ₹50        (Driver: ₹50, solo baseline)
"""

from app.config import settings
from app.schemas import FareBreakdown


# Fare lookup — keyed by headcount
_FARE_TABLE: dict[int, dict[str, int]] = {
    4: {"per_person": settings.FARE_4, "driver_total": settings.FARE_4 * 4},
    3: {"per_person": settings.FARE_3, "driver_total": settings.FARE_3 * 3},
    2: {"per_person": settings.FARE_2, "driver_total": settings.FARE_2 * 2},
    1: {"per_person": settings.FARE_SOLO, "driver_total": settings.FARE_SOLO},
}


def calculate_fare(headcount: int) -> FareBreakdown:
    """
    Compute fare breakdown for a given headcount.

    Args:
        headcount: Number of passengers in the cluster (1-4).

    Returns:
        FareBreakdown with per-person cost, driver total, and savings %.
    """
    headcount = max(1, min(headcount, 4))
    entry = _FARE_TABLE[headcount]

    solo_cost = settings.FARE_SOLO
    savings_pct = round((1 - entry["per_person"] / solo_cost) * 100)

    return FareBreakdown(
        per_person=entry["per_person"],
        driver_total=entry["driver_total"],
        savings_vs_solo=f"{savings_pct}%",
        currency="INR",
    )


def get_driver_premium(headcount: int) -> str:
    """Return how much MORE a driver earns vs. a solo ride."""
    fare = calculate_fare(headcount)
    solo_total = settings.FARE_SOLO
    premium_pct = round((fare.driver_total / solo_total - 1) * 100)
    return f"+{premium_pct}%" if premium_pct > 0 else "0%"
