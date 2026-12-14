"""Módulo Matemático: Zonas Táticas de Preço (Trading Range — Suporte e Resistência).

Processamento instantâneo com `pandas` e `numpy` sobre os últimos 6 meses de dados
diários do `yfinance`:
- Bollinger Bands: Média Móvel Simples (SMA) de 20 dias com +2σ e -2σ.
- Retrações de Fibonacci: máxima absoluta e mínima absoluta do período de 6 meses.
- Lógica de Decisão:
  * Zona de Compra Ideal (Suporte): proximidade da Banda Inferior de Bollinger (-2σ)
    e do suporte de 61,8% de Fibonacci.
  * Zona de Venda (Alvo/Resistência): Banda Superior de Bollinger (+2σ) e máxima recente (6m).

Regras e One Never:
- Tratamento completo de erros (`try/except`) caso o ticker seja muito recente
  e não possua 6 meses completos de histórico.
- Disclaimer obrigatório: "Alvos matemáticos baseados em volatilidade recente. Não é recomendação oficial."
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import certifi
import numpy as np
import pandas as pd

ONE_NEVER_DISCLAIMER = "Alvos matemáticos baseados em volatilidade recente. Não é recomendação oficial."


def _ensure_ascii_ca_bundle() -> None:
    """Garante caminho ASCII para cacert.pem no Windows (evita erro curl 77)."""
    try:
        src = Path(certifi.where())
        if not str(src).isascii() and src.exists():
            dst = Path(tempfile.gettempdir()) / "watchlist_ativos_cacert.pem"
            if str(dst).isascii():
                if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                    shutil.copy2(src, dst)
                os.environ.setdefault("CURL_CA_BUNDLE", str(dst))
                os.environ.setdefault("SSL_CERT_FILE", str(dst))
                os.environ.setdefault("REQUESTS_CA_BUNDLE", str(dst))
    except Exception:
        pass


_ensure_ascii_ca_bundle()

import yfinance as yf


def _safe_float(val: Any, digits: int = 2) -> float | None:
    if val is None:
        return None
    try:
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return None
        return round(num, digits)
    except (TypeError, ValueError):
        return None


def _fmt_currency(val: float | None, currency: str = "USD") -> str:
    if val is None:
        return "—"
    formatted = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"US$ {formatted}"


def _slice_last_6_months(df: pd.DataFrame) -> pd.DataFrame:
    """Recorta os últimos 6 meses corridos (~126 pregões) de um DataFrame de preços."""
    if df is None or df.empty:
        return pd.DataFrame()
    try:
        idx = pd.to_datetime(df.index)
        cutoff = idx.max() - pd.DateOffset(months=6)
        sliced = df.loc[idx >= cutoff]
        if not sliced.empty:
            return sliced
    except Exception:
        pass
    return df.tail(126)


def compute_tactical_zones(
    ticker: str,
    currency: str | None = None,
    history: pd.DataFrame | None = None,
    period: str = "6mo",
    bb_window: int = 20,
) -> dict[str, Any]:
    """Calcula Zonas Táticas de Compra (Suporte) e Venda (Alvo/Resistência) nos últimos 6 meses."""
    ticker_norm = ticker.upper().strip()
    curr = (currency or "USD").upper()

    # 1. Coleta ou recorte dos últimos 6 meses com tratamento de erro
    try:
        if history is not None and not history.empty:
            df = history.copy()
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = _slice_last_6_months(df)
        else:
            from src.quant_strategist import create_yahoo_session

            yf_session = create_yahoo_session()
            df = yf.Ticker(ticker_norm, session=yf_session).history(period=period, auto_adjust=True)
            if (df is None or df.empty) and ticker_norm in {"MATIC-USD", "UNI-USD"}:
                fallback_map = {
                    "MATIC-USD": ["POL28321-USD", "POL-USD"],
                    "UNI-USD": ["UNI7083-USD"],
                }
                for alt_sym in fallback_map.get(ticker_norm, []):
                    alt_df = yf.Ticker(alt_sym, session=yf_session).history(period=period, auto_adjust=True)
                    if alt_df is not None and not alt_df.empty:
                        df = alt_df
                        break
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
    except Exception as exc:
        return {
            "status": "error",
            "ticker": ticker_norm,
            "currency": curr,
            "recommendation": (
                f"Não foi possível obter os últimos 6 meses de histórico para {ticker_norm} "
                f"({exc.__class__.__name__})."
            ),
            "alert_text": "Zonas táticas indisponíveis no momento.",
            "warning": f"Erro ao baixar dados via yfinance: {exc.__class__.__name__}.",
            "disclaimer": ONE_NEVER_DISCLAIMER,
        }

    if df is None or df.empty or "Close" not in df.columns:
        return {
            "status": "unavailable",
            "ticker": ticker_norm,
            "currency": curr,
            "recommendation": f"Sem histórico de negociações disponível nos últimos 6 meses para {ticker_norm}.",
            "alert_text": "Histórico indisponível para cálculo de Trading Range.",
            "warning": "DataFrame vazio retornado pelo yfinance.",
            "disclaimer": ONE_NEVER_DISCLAIMER,
        }

    try:
        close_s = pd.to_numeric(df["Close"], errors="coerce").dropna()
        high_s = pd.to_numeric(df["High"], errors="coerce").dropna() if "High" in df.columns else close_s
        low_s = pd.to_numeric(df["Low"], errors="coerce").dropna() if "Low" in df.columns else close_s

        n_days = int(len(close_s))
        if n_days < bb_window:
            # Ativo recém-listado / IPO sem 20 pregões para Bollinger 20d
            last_p = _safe_float(close_s.iloc[-1], 2) if n_days > 0 else None
            abs_low = _safe_float(np.nanmin(low_s.to_numpy(dtype=float)), 2) if len(low_s) > 0 else None
            abs_high = _safe_float(np.nanmax(high_s.to_numpy(dtype=float)), 2) if len(high_s) > 0 else None
            return {
                "status": "insufficient_history",
                "ticker": ticker_norm,
                "currency": curr,
                "history_days": n_days,
                "last_price": last_p,
                "recommendation": (
                    f"Ativo recente ({n_days} pregões disponíveis; mínimo de {bb_window} para Bandas de Bollinger "
                    f"e 6 meses para Fibonacci completo). Faixa observada até o momento: "
                    f"{_fmt_currency(abs_low, curr)} a {_fmt_currency(abs_high, curr)}."
                ),
                "alert_text": f"Histórico insuficiente ({n_days} pregões) para Trading Range de 6 meses.",
                "warning": f"Ticker possui apenas {n_days} pregões; necessário >= {bb_window} pregões.",
                "disclaimer": ONE_NEVER_DISCLAIMER,
            }

        history_warning: str | None = None
        if n_days < 110:
            history_warning = (
                f"Ativo com histórico inferior a 6 meses completos ({n_days} pregões); "
                "Fibonacci e Bollinger ajustados ao período disponível."
            )

        close_arr = close_s.to_numpy(dtype=float)
        high_arr = high_s.to_numpy(dtype=float)
        low_arr = low_s.to_numpy(dtype=float)
        last_price = float(close_arr[-1])

        # 2. Bollinger Bands (SMA 20 dias, +2σ e -2σ) usando pandas + numpy
        sma20_series = close_s.rolling(window=bb_window).mean()
        std20_series = close_s.rolling(window=bb_window).std(ddof=0)
        bb_mid = float(sma20_series.iloc[-1])
        bb_std = float(std20_series.iloc[-1])
        bb_upper = float(bb_mid + 2.0 * bb_std)
        bb_lower = float(max(0.01, bb_mid - 2.0 * bb_std))
        bb_pos_pct = (
            round(float(((last_price - bb_lower) / (bb_upper - bb_lower)) * 100.0), 1)
            if bb_upper > bb_lower
            else 50.0
        )

        # 3. Retrações de Fibonacci usando máxima e mínima absolutas dos últimos 6 meses (numpy)
        abs_high_6m = float(np.nanmax(high_arr))
        abs_low_6m = float(np.nanmin(low_arr))
        fib_range = float(max(0.01, abs_high_6m - abs_low_6m))

        fib_236 = float(abs_high_6m - 0.236 * fib_range)
        fib_382 = float(abs_high_6m - 0.382 * fib_range)
        fib_500 = float(abs_high_6m - 0.500 * fib_range)
        fib_618 = float(abs_high_6m - 0.618 * fib_range)
        fib_ext_1272 = float(abs_high_6m + 0.272 * fib_range)

        # Tendência recente (inclinação da SMA 20 + posição do preço via numpy)
        sma_prev_idx = max(0, len(sma20_series.dropna()) - 6)
        sma_prev = float(sma20_series.dropna().iloc[sma_prev_idx])
        slope_pct = ((bb_mid / sma_prev) - 1.0) * 100.0 if sma_prev > 0 else 0.0
        if last_price > bb_mid and slope_pct > 0.5:
            trend_label = "Alta"
        elif last_price < bb_mid and slope_pct < -0.5:
            trend_label = "Baixa"
        else:
            trend_label = "Lateral"

        # 4. Lógica de Decisão — Zona de Compra Ideal (Suporte): Banda Inferior de Bollinger ou Fib 61,8%
        buy_low_raw = float(min(bb_lower, fib_618))
        buy_high_raw = float(max(bb_lower, fib_618))
        # Se as duas referências forem praticamente idênticas, cria uma margem tática mínima de 2%
        if buy_high_raw - buy_low_raw < max(0.02, last_price * 0.015):
            buy_low_raw = max(0.01, buy_low_raw * 0.99)
            buy_high_raw = buy_high_raw * 1.01
        # Evita faixa excessivamente larga se o ativo teve oscilação extrema em 6m
        if buy_high_raw > bb_mid * 1.02 and fib_618 < bb_mid:
            buy_high_raw = float(max(fib_618, min(bb_lower, bb_mid)))
            buy_low_raw = float(min(buy_low_raw, buy_high_raw * 0.96))

        # 5. Lógica de Decisão — Zona de Venda (Alvo/Resistência): Banda Superior ou Máxima Recente (6m)
        res_low_raw = float(min(bb_upper, abs_high_6m))
        res_target_raw = float(max(bb_upper, abs_high_6m))
        if last_price >= res_target_raw * 0.99:
            res_low_raw = res_target_raw
            res_target_raw = float(max(fib_ext_1272, last_price * 1.05))
        elif res_target_raw <= buy_high_raw:
            res_target_raw = float(max(bb_upper, abs_high_6m, buy_high_raw * 1.04))

        buy_low = round(buy_low_raw, 2)
        buy_high = round(buy_high_raw, 2)
        res_low = round(res_low_raw, 2)
        sell_target = round(res_target_raw, 2)

        # Classificação da posição do preço atual frente ao Trading Range
        if last_price < buy_low:
            position_status = "Abaixo do Suporte (Sobrevendido)"
            position_code = "below_support"
        elif buy_low <= last_price <= buy_high:
            position_status = "Na Zona de Compra Ideal (Suporte)"
            position_code = "in_buy_zone"
        elif last_price >= res_low:
            position_status = "Na Zona de Venda / Resistência"
            position_code = "near_resistance"
        else:
            position_status = "Zona Intermediária do Trading Range"
            position_code = "neutral_zone"

        upside_to_target_pct = _safe_float(((sell_target / last_price) - 1.0) * 100.0, 2) if last_price > 0 else None
        downside_to_support_pct = _safe_float(((buy_low / last_price) - 1.0) * 100.0, 2) if last_price > 0 else None
        risk_reward = (
            _safe_float((sell_target - last_price) / max(0.01, last_price - buy_low), 2)
            if last_price > buy_low
            else None
        )

        buy_range_label = f"{_fmt_currency(buy_low, curr)} a {_fmt_currency(buy_high, curr)}"
        sell_target_label = _fmt_currency(sell_target, curr)

        recommendation = (
            f"Tendência de {trend_label} avaliada. "
            f"Ponto ideal de compra: entre {_fmt_currency(buy_low, curr)} e {_fmt_currency(buy_high, curr)}. "
            f"Alvo de venda (Resistência): {sell_target_label}."
        )
        alert_text = f"Zona de Compra: {buy_range_label} | Alvo: {sell_target_label}"

        return {
            "status": "ok",
            "ticker": ticker_norm,
            "currency": curr,
            "history_days": n_days,
            "history_warning": history_warning,
            "trend": trend_label,
            "last_price": _safe_float(last_price, 2),
            "buy_zone": {
                "low": buy_low,
                "high": buy_high,
                "label": buy_range_label,
                "basis": "Confluência Banda Inferior de Bollinger (-2σ) e Suporte Fibonacci 61,8% (6m)",
            },
            "sell_zone": {
                "low": res_low,
                "target": sell_target,
                "label": sell_target_label,
                "basis": "Banda Superior de Bollinger (+2σ) e Máxima Absoluta de 6 meses",
            },
            "resistance_zone": {
                "low": res_low,
                "target": sell_target,
                "label": sell_target_label,
            },
            "recommendation": recommendation,
            "alert_text": alert_text,
            "position_status": position_status,
            "position_code": position_code,
            "upside_to_target_pct": upside_to_target_pct,
            "downside_to_support_pct": downside_to_support_pct,
            "risk_reward_ratio": risk_reward,
            "bollinger": {
                "window": bb_window,
                "std_dev": 2,
                "lower": _safe_float(bb_lower, 2),
                "middle": _safe_float(bb_mid, 2),
                "upper": _safe_float(bb_upper, 2),
                "position_pct": bb_pos_pct,
            },
            "fibonacci": {
                "period_months": 6,
                "period_days": n_days,
                "abs_low_6m": _safe_float(abs_low_6m, 2),
                "abs_high_6m": _safe_float(abs_high_6m, 2),
                "retracement_236": _safe_float(fib_236, 2),
                "retracement_382": _safe_float(fib_382, 2),
                "retracement_500": _safe_float(fib_500, 2),
                "retracement_618": _safe_float(fib_618, 2),
                "extension_1272": _safe_float(fib_ext_1272, 2),
            },
            "methodology": (
                f"Bollinger Bands (SMA {bb_window}d ±2σ) + Retrações de Fibonacci sobre máxima/mínima "
                f"absoluta de 6 meses ({n_days} pregões)."
            ),
            "disclaimer": ONE_NEVER_DISCLAIMER,
        }
    except Exception as exc:
        return {
            "status": "error",
            "ticker": ticker_norm,
            "currency": curr,
            "recommendation": f"Falha matemática ao calcular zonas táticas de {ticker_norm} ({exc.__class__.__name__}).",
            "alert_text": "Erro ao calcular Trading Range.",
            "warning": str(exc),
            "disclaimer": ONE_NEVER_DISCLAIMER,
        }
