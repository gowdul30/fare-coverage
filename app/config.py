"""
Centralized configuration loaded from environment variables.
All tunable system parameters are defined here.
"""

import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    """System-wide configuration for the Shuttle Orchestrator."""

    # ── Geospatial Clustering ─────────────────────────────────────────
    CLUSTER_RADIUS_M: float = float(os.getenv("CLUSTER_RADIUS_M", "500"))
    MAX_CLUSTER_SIZE: int = int(os.getenv("MAX_CLUSTER_SIZE", "4"))

    # ── Dispatch Timer ────────────────────────────────────────────────
    DISPATCH_WINDOW_SECS: int = int(os.getenv("DISPATCH_WINDOW_SECS", "300"))
    DRIVER_PING_SECS: int = int(os.getenv("DRIVER_PING_SECS", "60"))

    # ── Ghost Hour Protocol ───────────────────────────────────────────
    GHOST_HOUR_WINDOW_SECS: int = int(os.getenv("GHOST_HOUR_WINDOW_SECS", "600"))
    GHOST_HOUR_MIN_REQUESTS: int = int(os.getenv("GHOST_HOUR_MIN_REQUESTS", "2"))

    # ── Pricing Table (INR) ───────────────────────────────────────────
    FARE_SOLO: int = int(os.getenv("FARE_SOLO", "50"))
    FARE_2: int = int(os.getenv("FARE_2", "35"))
    FARE_3: int = int(os.getenv("FARE_3", "25"))
    FARE_4: int = int(os.getenv("FARE_4", "20"))

    # ── Server ────────────────────────────────────────────────────────
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))


settings = Settings()
