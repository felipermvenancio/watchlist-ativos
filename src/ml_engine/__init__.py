"""Camada de Inteligência Preditiva e Simulação DCA (Fase 3)."""

from src.ml_engine.conviction_scorer import calculate_institutional_conviction_score
from src.ml_engine.dca_simulator import DCA_DISCLAIMER, simulate_dca_monthly
from src.ml_engine.forecaster import (
    FORECAST_DISCLAIMER,
    compute_logistic_bounds,
    extract_close_series,
    forecast_asset_trend_probabilistic,
    forecast_price_horizon,
    synthesize_multivariate_forecast,
)

__all__ = [
    "DCA_DISCLAIMER",
    "FORECAST_DISCLAIMER",
    "calculate_institutional_conviction_score",
    "compute_logistic_bounds",
    "extract_close_series",
    "forecast_asset_trend_probabilistic",
    "forecast_price_horizon",
    "simulate_dca_monthly",
    "synthesize_multivariate_forecast",
]
