"""Serviços isolados (ML, DCA, SEC, rivais, notícias, macro, gráficos Plotly e provedores de dados).

REGRA DE ISOLAMENTO: este pacote é 100% desacoplado dos motores originais de pontuação.
Ativos digitais só entram como série de preços (via CoinGecko) e jamais recebem múltiplos de bolsa.
"""

from __future__ import annotations

import math
from typing import Any


def is_crypto_symbol(ticker: str | None) -> bool:
    return "-USD" in str(ticker or "").strip().upper()


def safe_float(val: Any, digits: int | None = None) -> float | None:
    try:
        if val is None or isinstance(val, bool):
            return None
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return None
        return round(num, digits) if digits is not None else num
    except (TypeError, ValueError):
        return None


def normalize_ticker(raw: str) -> str:
    """Normaliza ticker digitado (BTC -> BTC-USD; AAPL -> AAPL; BRK.B -> BRK-B)."""
    t = str(raw or "").strip().upper().replace(" ", "")
    if not t:
        return t
    if t.endswith("-USD"):
        return t
    if t in {"BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "AVAX", "DOGE", "LINK", "DOT", "MATIC", "LTC", "BCH", "UNI", "ATOM"}:
        return f"{t}-USD"
    return t.replace(".", "-")
