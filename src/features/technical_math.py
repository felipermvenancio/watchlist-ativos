"""Engenharia de Features Técnicas Vetorizadas (`pandas-ta`).

Calcula de forma 100% vetorizada sobre um `pd.DataFrame` OHLCV:
- `RSI(14)` (`rsi_14`)
- `MACD(12, 26, 9)` (`macd`, `macd_signal`, `macd_hist`)
- `EMA(9)` e `EMA(21)` (`ema_9`, `ema_21`)
- `Bandas de Bollinger (20, 2.0)` (`bb_lower`, `bb_mid`, `bb_upper`, `bb_bandwidth`, `bb_percent`)

Suporta tanto `pandas_ta` quanto `pandas_ta_classic` (fork compatível com Python 3.12+),
com fallback vetorizado nativo em `pandas` caso nenhum pacote externo esteja presente.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

try:
    import pandas_ta as ta  # type: ignore[import-not-found]
    _TA_BACKEND = "pandas_ta"
except ImportError:
    try:
        import pandas_ta_classic as ta  # type: ignore[import-not-found, no-redef]
        _TA_BACKEND = "pandas_ta_classic"
    except ImportError:
        ta = None  # type: ignore[assignment]
        _TA_BACKEND = "pandas_native_fallback"


def _resolve_close_column(df: pd.DataFrame) -> str:
    """Localiza a coluna de fechamento aceitando convenções `Close`, `close`, `adj_close` ou `adjusted_close`."""
    for candidate in ("Close", "close", "Adjusted_Close", "adjusted_close", "Adj Close", "adj_close"):
        if candidate in df.columns:
            return candidate
    lower_map = {str(col).strip().lower(): str(col) for col in df.columns}
    for key in ("close", "adjusted_close", "adj close", "fechamento"):
        if key in lower_map:
            return lower_map[key]
    raise KeyError("DataFrame OHLCV não possui coluna de fechamento ('Close' ou 'close').")


def _find_col_by_prefix(df_ind: pd.DataFrame, prefix: str) -> pd.Series | None:
    """Busca a primeira coluna de um DataFrame retornado pelo `pandas-ta` cujo nome começa com `prefix`."""
    for col in df_ind.columns:
        if str(col).upper().startswith(prefix.upper()):
            return df_ind[col]
    return None


def compute_technical_features(
    df: pd.DataFrame,
    *,
    rsi_length: int = 14,
    ema_fast: int = 9,
    ema_slow: int = 21,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
    bb_length: int = 20,
    bb_std: float = 2.0,
    inplace: bool = False,
) -> pd.DataFrame:
    """Calcula vetorizadamente RSI(14), MACD(12,26,9), EMA(9), EMA(21) e Bandas de Bollinger(20, 2.0).

    Args:
        df: DataFrame contendo ao menos a série de fechamento (`Close` ou `close`) de candles OHLCV.
        rsi_length: Período do Índice de Força Relativa (padrão: 14).
        ema_fast: Período da média móvel exponencial curta (padrão: 9).
        ema_slow: Período da média móvel exponencial intermediária (padrão: 21).
        macd_fast: Período rápido do MACD (padrão: 12).
        macd_slow: Período lento do MACD (padrão: 26).
        macd_signal: Período da linha de sinal do MACD (padrão: 9).
        bb_length: Período da média das Bandas de Bollinger (padrão: 20).
        bb_std: Multiplicador de desvios-padrão das Bandas de Bollinger (padrão: 2.0).
        inplace: Se `True`, escreve as colunas no próprio DataFrame recebido; caso contrário, retorna cópia.

    Returns:
        DataFrame enriquecido com as colunas:
        `rsi_14`, `ema_9`, `ema_21`, `macd`, `macd_signal`, `macd_hist`,
        `bb_lower`, `bb_mid`, `bb_upper`, `bb_bandwidth`, `bb_percent`.
    """
    if not isinstance(df, pd.DataFrame):
        raise TypeError("`df` deve ser uma instância de pandas.DataFrame.")

    out = df if inplace else df.copy()
    if out.empty:
        logger.warning("[technical_math] DataFrame OHLCV vazio recebido; retornando colunas técnicas vazias.")
        for col in (
            "rsi_14", "ema_9", "ema_21", "macd", "macd_signal", "macd_hist",
            "bb_lower", "bb_mid", "bb_upper", "bb_bandwidth", "bb_percent",
        ):
            out[col] = pd.Series(dtype=float)
        return out

    close_col = _resolve_close_column(out)
    close = pd.to_numeric(out[close_col], errors="coerce").astype(float)

    if ta is not None:
        try:
            # 1. RSI(14)
            rsi_s = ta.rsi(close, length=rsi_length)
            out["rsi_14"] = rsi_s if rsi_s is not None else np.nan

            # 2. EMA(9) e EMA(21)
            ema9_s = ta.ema(close, length=ema_fast)
            ema21_s = ta.ema(close, length=ema_slow)
            out["ema_9"] = ema9_s if ema9_s is not None else np.nan
            out["ema_21"] = ema21_s if ema21_s is not None else np.nan

            # 3. MACD(12, 26, 9)
            macd_df = ta.macd(close, fast=macd_fast, slow=macd_slow, signal=macd_signal)
            if isinstance(macd_df, pd.DataFrame) and not macd_df.empty:
                s_macd = _find_col_by_prefix(macd_df, "MACD_")
                s_hist = _find_col_by_prefix(macd_df, "MACDh_")
                s_sig = _find_col_by_prefix(macd_df, "MACDs_")
                out["macd"] = s_macd if s_macd is not None else np.nan
                out["macd_signal"] = s_sig if s_sig is not None else np.nan
                out["macd_hist"] = s_hist if s_hist is not None else np.nan
            else:
                out["macd"] = np.nan
                out["macd_signal"] = np.nan
                out["macd_hist"] = np.nan

            # 4. Bandas de Bollinger (20, 2.0)
            bb_df = ta.bbands(close, length=bb_length, std=bb_std)
            if isinstance(bb_df, pd.DataFrame) and not bb_df.empty:
                s_bbl = _find_col_by_prefix(bb_df, "BBL_")
                s_bbm = _find_col_by_prefix(bb_df, "BBM_")
                s_bbu = _find_col_by_prefix(bb_df, "BBU_")
                s_bbb = _find_col_by_prefix(bb_df, "BBB_")
                s_bbp = _find_col_by_prefix(bb_df, "BBP_")
                out["bb_lower"] = s_bbl if s_bbl is not None else np.nan
                out["bb_mid"] = s_bbm if s_bbm is not None else np.nan
                out["bb_upper"] = s_bbu if s_bbu is not None else np.nan
                out["bb_bandwidth"] = s_bbb if s_bbb is not None else np.nan
                out["bb_percent"] = s_bbp if s_bbp is not None else np.nan
            else:
                out["bb_lower"] = np.nan
                out["bb_mid"] = np.nan
                out["bb_upper"] = np.nan
                out["bb_bandwidth"] = np.nan
                out["bb_percent"] = np.nan

            return out
        except Exception as exc:
            logger.warning("[technical_math] Falha no cálculo via %s (%s); acionando fallback vetorizado.", _TA_BACKEND, exc)

    # Fallback 100% vetorizado em pandas/numpy caso pandas-ta não esteja instalado ou receba série curta demais
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / rsi_length, min_periods=rsi_length, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / rsi_length, min_periods=rsi_length, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out["rsi_14"] = 100.0 - (100.0 / (1.0 + rs))

    out["ema_9"] = close.ewm(span=ema_fast, min_periods=ema_fast, adjust=False).mean()
    out["ema_21"] = close.ewm(span=ema_slow, min_periods=ema_slow, adjust=False).mean()

    ema_f = close.ewm(span=macd_fast, min_periods=macd_fast, adjust=False).mean()
    ema_s = close.ewm(span=macd_slow, min_periods=macd_slow, adjust=False).mean()
    macd_line = ema_f - ema_s
    sig_line = macd_line.ewm(span=macd_signal, min_periods=macd_signal, adjust=False).mean()
    out["macd"] = macd_line
    out["macd_signal"] = sig_line
    out["macd_hist"] = macd_line - sig_line

    bb_mid = close.rolling(window=bb_length, min_periods=bb_length).mean()
    bb_dev = close.rolling(window=bb_length, min_periods=bb_length).std(ddof=0)
    bb_upper = bb_mid + bb_std * bb_dev
    bb_lower = bb_mid - bb_std * bb_dev
    band_range = (bb_upper - bb_lower).replace(0.0, np.nan)
    out["bb_lower"] = bb_lower
    out["bb_mid"] = bb_mid
    out["bb_upper"] = bb_upper
    out["bb_bandwidth"] = (band_range / bb_mid.replace(0.0, np.nan)) * 100.0
    out["bb_percent"] = (close - bb_lower) / band_range

    return out


def extract_latest_technical_snapshot(df: pd.DataFrame) -> dict[str, Any]:
    """Retorna um dicionário limpo com o último valor disponível de cada feature técnica calculada."""
    enriched = compute_technical_features(df, inplace=False) if "rsi_14" not in df.columns else df
    if enriched.empty:
        return {"status": "empty", "backend": _TA_BACKEND, "indicators": {}}

    last_row = enriched.iloc[-1]
    close_col = _resolve_close_column(enriched)

    def _clean(val: Any) -> float | None:
        try:
            f = float(val)
            return None if (np.isnan(f) or np.isinf(f)) else round(f, 4)
        except Exception:
            return None

    return {
        "status": "ok",
        "backend": _TA_BACKEND,
        "indicators": {
            "close": _clean(last_row.get(close_col)),
            "rsi_14": _clean(last_row.get("rsi_14")),
            "ema_9": _clean(last_row.get("ema_9")),
            "ema_21": _clean(last_row.get("ema_21")),
            "macd": _clean(last_row.get("macd")),
            "macd_signal": _clean(last_row.get("macd_signal")),
            "macd_hist": _clean(last_row.get("macd_hist")),
            "bb_lower": _clean(last_row.get("bb_lower")),
            "bb_mid": _clean(last_row.get("bb_mid")),
            "bb_upper": _clean(last_row.get("bb_upper")),
            "bb_bandwidth": _clean(last_row.get("bb_bandwidth")),
            "bb_percent": _clean(last_row.get("bb_percent")),
        },
    }


__all__ = [
    "compute_technical_features",
    "extract_latest_technical_snapshot",
]
