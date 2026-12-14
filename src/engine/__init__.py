"""Motores de processamento, alertas e comunicações executivas (`src/engine/`)."""

from typing import Any

from src.engine.alert_manager import check_and_fire_alerts, check_and_fire_alerts_for_subscribers
from src.engine.marketing_manager import (
    EXECUTIVE_UPDATE_SYSTEM_PROMPT,
    MARKETING_COOLDOWN_DAYS,
    compose_hybrid_marketing_email,
    execute_executive_broadcast,
    generate_update_email,
    is_within_marketing_cooldown,
    unsubscribe_user_marketing,
)
from src.engine.predictive_model import calculate_future_projection

_PILLAR_SCORING_EXPORTS = {
    "HORIZON_LABELS",
    "adapt_quant_strategist_payload",
    "compute_pillar_scores",
    "detect_asset_class",
    "detect_instrument_subtype",
    "fetch_asset_data",
    "normalize_band_metric",
    "normalize_log_metric",
    "normalize_metric",
    "run_live_validation",
    "run_offline_validation",
}


def __getattr__(name: str) -> Any:
    if name in _PILLAR_SCORING_EXPORTS:
        from src.engine import pillar_scoring

        return getattr(pillar_scoring, name)
    raise AttributeError(f"module 'src.engine' has no attribute {name!r}")

__all__ = [
    "EXECUTIVE_UPDATE_SYSTEM_PROMPT",
    "HORIZON_LABELS",
    "MARKETING_COOLDOWN_DAYS",
    "adapt_quant_strategist_payload",
    "calculate_future_projection",
    "check_and_fire_alerts",
    "check_and_fire_alerts_for_subscribers",
    "compose_hybrid_marketing_email",
    "compute_pillar_scores",
    "detect_asset_class",
    "detect_instrument_subtype",
    "execute_executive_broadcast",
    "fetch_asset_data",
    "generate_update_email",
    "is_within_marketing_cooldown",
    "normalize_band_metric",
    "normalize_log_metric",
    "normalize_metric",
    "run_live_validation",
    "run_offline_validation",
    "unsubscribe_user_marketing",
]
