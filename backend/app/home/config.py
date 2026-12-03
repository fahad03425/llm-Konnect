"""Configuration and feature flag for Home redesign."""
import os
from app.core.config import settings

def is_home_redesign_enabled() -> bool:
    env_override = os.environ.get("KONNECT_HOME_REDESIGN_ENABLED")
    if env_override is not None:
        return env_override.strip().lower() in ("1", "true", "yes", "on")
    return getattr(settings, "home_redesign_enabled", True)

def get_home_worker_timeout() -> float:
    try:
        return float(os.environ.get("KONNECT_HOME_WORKER_TIMEOUT_SEC", getattr(settings, "home_worker_timeout_sec", 120.0)))
    except Exception:
        return 120.0

def get_home_worker_max_queue() -> int:
    try:
        return int(os.environ.get("KONNECT_HOME_WORKER_MAX_QUEUE", settings.home_worker_max_queue))
    except Exception:
        return 10

