"""Camada de Engenharia de Features Técnicas e NLP Financeiro (Fase 2)."""

from src.features.nlp_sentiment import (
    FinBERTSentimentAnalyzer,
    analyze_headline_sentiment,
    fetch_and_score_asset_news,
    fetch_latest_rss_headlines,
)
from src.features.technical_math import (
    compute_technical_features,
    extract_latest_technical_snapshot,
)

__all__ = [
    "FinBERTSentimentAnalyzer",
    "analyze_headline_sentiment",
    "compute_technical_features",
    "extract_latest_technical_snapshot",
    "fetch_and_score_asset_news",
    "fetch_latest_rss_headlines",
]
