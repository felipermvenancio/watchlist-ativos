"""Papel 2: Estrategista Quant.

Extrai histórico de preços e fundamentos básicos via yfinance, calcula
indicadores técnicos/estatísticos (volatilidade, médias móveis, RSI, drawdown)
usando pandas e pandas-ta (com fallback nativo em pandas), consulta referência
macro opcional via pandas-datareader e gera links de conferência metodológica
para Yahoo Finance e SEC EDGAR.

One Never:
- Nenhum código de envio de ordens ou conexão com corretoras.
- Projeções estatísticas de custom_calc representam exclusivamente dispersão
  histórica para fins educacionais, nunca garantia de retorno.
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import certifi
import numpy as np
import pandas as pd
import requests


def _ensure_ascii_ca_bundle() -> None:
    """Garante caminho ASCII para cacert.pem (evita erro curl 77 em pastas Windows com acento)."""
    try:
        src = Path(certifi.where())
        src_str = str(src)
        if not src_str.isascii() and src.exists():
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
from src.models import (
    AssetClassCode,
    AssetCollectedData,
    MetricProvenance,
    PillarScoringResult,
    build_transparent_memory,
    log_quant_collection_event,
    normalize_horizon_param,
    sanitize_public_api_payload,
    scrub_prohibited_technical_terms,
)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def create_yahoo_session() -> requests.Session:
    """Cria sessão HTTP customizada com User-Agent de navegador real moderno para mitigar bloqueios em IPs de cloud."""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            "Referer": "https://finance.yahoo.com/",
        }
    )
    return session


def _extract_fast_info_safe(ativo: Any) -> dict[str, Any]:
    """Extrai métricas essenciais de `ativo.fast_info` de forma tolerante a falhas/chaves ausentes."""
    out: dict[str, Any] = {}
    try:
        fi = ativo.fast_info
        if fi is None:
            return out
    except Exception:
        return out

    key_aliases = {
        "marketCap": ("marketCap", "market_cap"),
        "lastPrice": ("lastPrice", "last_price"),
        "previousClose": ("previousClose", "previous_close", "regularMarketPreviousClose"),
        "yearHigh": ("yearHigh", "year_high"),
        "yearLow": ("yearLow", "year_low"),
        "fiftyDayAverage": ("fiftyDayAverage", "fifty_day_average"),
        "twoHundredDayAverage": ("twoHundredDayAverage", "two_hundred_day_average"),
        "shares": ("shares",),
        "currency": ("currency",),
    }

    for canonical, aliases in key_aliases.items():
        val = None
        for k in aliases:
            try:
                val = fi[k]
                if val is not None:
                    break
            except Exception:
                try:
                    val = getattr(fi, k, None)
                    if val is not None:
                        break
                except Exception:
                    continue
        if val is not None:
            out[canonical] = val
    return out


def _fetch_ticker_info_and_fast_info(
    symbol: str,
    session: requests.Session | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    """Busca `info` e `fast_info` via sessão customizada, com fallback automático para transporte padrão do yfinance."""
    sess = session or create_yahoo_session()
    info: dict[str, Any] = {}
    fast_info: dict[str, Any] = {}
    err_name: str | None = None

    try:
        ativo = yf.Ticker(symbol, session=sess)
        try:
            raw_info = ativo.info
            if isinstance(raw_info, dict):
                info = raw_info
        except Exception as exc:
            err_name = exc.__class__.__name__
        fast_info = _extract_fast_info_safe(ativo)
    except Exception as exc:
        err_name = exc.__class__.__name__

    # Se em IP de cloud o `info` vier vazio/incompleto pela sessão requests, tenta fallback via transporte curl_cffi nativo
    missing_core = (
        info.get("marketCap") is None
        and info.get("trailingPE") is None
        and info.get("priceToBook") is None
    )
    if missing_core:
        try:
            ativo_alt = yf.Ticker(symbol)
            try:
                alt_info = ativo_alt.info
                if isinstance(alt_info, dict) and alt_info:
                    for k, v in alt_info.items():
                        if v is not None and info.get(k) is None:
                            info[k] = v
                    err_name = None
            except Exception:
                pass
            alt_fi = _extract_fast_info_safe(ativo_alt)
            for k, v in alt_fi.items():
                if v is not None and fast_info.get(k) is None:
                    fast_info[k] = v
        except Exception:
            pass

    return info, fast_info, err_name

try:
    import pandas_ta as ta  # type: ignore[import-not-found]
    TA_ENGINE = "pandas_ta"
except Exception:
    try:
        import pandas_ta_classic as ta  # type: ignore[import-not-found]
        TA_ENGINE = "pandas_ta_classic"
    except Exception:
        ta = None
        TA_ENGINE = "pandas_native_fallback"

try:
    from pandas_datareader import data as pdr  # type: ignore[import-not-found]
except Exception:
    pdr = None


METHODOLOGY_NOTES = {
    "P/L": (
        "Price / Earnings (P/E): "
        "indicates how many years of current earnings the market prices in; should be compared "
        "against sector peers and the asset's own history."
    ),
    "Div. Yield": (
        "Dividend Yield 12m: "
        "trailing 12-month distributions divided by the current market price."
    ),
    "P/VP": (
        "Price / Book (P/B): "
        "especially relevant for financials and asset-heavy sectors to compare market price against book value."
    ),
    "RSI (14)": (
        "Índice de Força Relativa (14 pregões): leituras > 70 sinalizam esticamento de curto "
        "prazo e < 30 sinalizam forte sobrevenda estatística recente."
    ),
    "Volatilidade": (
        "Desvio-padrão anualizado dos retornos diários (√252): mede amplitude histórica "
        "de oscilação de preço, não direção futura."
    ),
    "Preço Justo Histórico": (
        "Estimativa estatística básica ponderando médias históricas (50% SMA 200, 30% SMA 50 e "
        "20% ponto médio das últimas 52 semanas). Serve como referência de desconto/ágio relativo, "
        "nunca como preço-alvo garantido."
    ),
    "Consenso Institucional (Wall Street)": (
        "Extrai diretamente da base pública de mercado (sem requisições extras) os campos "
        "`targetMeanPrice`, `targetHighPrice` e `recommendationKey`, calculando a Assimetria Institucional (%)."
    ),
    "Score de Exaustão Técnica": (
        "Nota de 0 a 100 de esticamento combinando proximidade/superação do `targetMeanPrice` (40%), "
        "RSI > 70 (30%), esticamento acima da SMA 20 (20%) e consenso/topo de 52s (10%)."
    ),
}


def _safe_float(value: Any, digits: int = 2) -> float | None:
    if value is None:
        return None
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            return None
        return round(num, digits)
    except (TypeError, ValueError):
        return None


def _compute_rsi_fallback(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def build_methodology_links(ticker: str, asset_class: str = "US Stock") -> list[dict[str, str]]:
    """Links diretos para conferência — isolando ferramentas Cripto das plataformas tradicionais."""
    raw = ticker.upper().strip()
    cls_norm = (asset_class or "").lower()
    if "-USD" in raw or "cripto" in cls_norm or "crypto" in cls_norm:
        from src.crypto_engine import build_crypto_research_links

        return [
            {
                "site": item["site"],
                "url": item["url"],
                "reference": "Tokenomics, On-Chain e Dados Cripto (Longo Prazo)",
            }
            for item in build_crypto_research_links(raw)["longo_prazo"]
        ]

    return [
        {
            "site": "Yahoo Finance",
            "url": f"https://finance.yahoo.com/quote/{raw}",
            "reference": "Historical price series and public financial statements",
        },
        {
            "site": "SEC EDGAR",
            "url": f"https://www.sec.gov/edgar/search/#/q={raw}",
            "reference": "Official US SEC filings (10-K, 10-Q, Form 4)",
        },
        {
            "site": "Finviz",
            "url": f"https://finviz.com/quote.ashx?t={raw}",
            "reference": "US equities & ETFs valuation multiples and technicals",
        },
    ]


def _normalize_dividend_yield(
    info: dict[str, Any],
    last_price: float | None,
    history: pd.DataFrame | None = None,
) -> float | None:
    """Normaliza Dividend Yield em percentual (%) evitando distorções do Yahoo Finance."""
    # 1. trailingAnnualDividendYield quando positivo (sempre decimal no yfinance)
    trailing_dy = info.get("trailingAnnualDividendYield")
    if trailing_dy is not None:
        val = _safe_float(trailing_dy, 6)
        if val is not None and 0 < val <= 1.0:
            return round(val * 100.0, 2)

    # 2. dividendRate / último preço
    div_rate = _safe_float(info.get("dividendRate"), 6)
    if div_rate is not None and div_rate > 0 and last_price and last_price > 0:
        calc_dy = (div_rate / last_price) * 100.0
        if 0 < calc_dy <= 60.0:
            return round(calc_dy, 2)

    # 3. Trailing 12-month dividends sum from price history
    if history is not None and "Dividends" in history.columns and last_price and last_price > 0:
        total_div = _safe_float(history["Dividends"].sum(), 6)
        if total_div is not None and total_div > 0:
            hist_dy = (total_div / last_price) * 100.0
            if 0 < hist_dy <= 60.0:
                return round(hist_dy, 2)

    # 4. Fallback em dividendYield (pode vir decimal ou percentual conforme versão)
    raw_dy = _safe_float(info.get("dividendYield"), 6)
    if raw_dy is None:
        return None
    if 0 < raw_dy <= 0.5:
        return round(raw_dy * 100.0, 2)
    if 0 <= raw_dy <= 60.0:
        return round(raw_dy, 2)
    return None


def _compute_fair_price_historical(
    last_price: float | None,
    sma_20: float | None,
    sma_50: float | None,
    sma_200: float | None,
    high_52w: float | None,
    low_52w: float | None,
) -> dict[str, Any]:
    """Calcula um Preço Justo básico e transparente ancorado em médias históricas."""
    if last_price is None or last_price <= 0:
        return {
            "estimated_fair_price": None,
            "discount_pct": None,
            "status": "Indisponível",
            "formula": "Dados de preço insuficientes para estimar Preço Justo histórico.",
            "components": {},
            "disclaimer": (
                "Estimativa baseada em médias históricas de preço; não constitui valuation oficial "
                "nem garantia de valorização."
            ),
        }

    midpoint_52w = (
        round((high_52w + low_52w) / 2.0, 2)
        if high_52w is not None and low_52w is not None
        else None
    )

    weighted_parts: list[tuple[str, float, float]] = []
    if sma_200 is not None and sma_200 > 0:
        weighted_parts.append(("SMA_200", sma_200, 0.50))
    if sma_50 is not None and sma_50 > 0:
        weighted_parts.append(("SMA_50", sma_50, 0.30))
    if midpoint_52w is not None and midpoint_52w > 0:
        weighted_parts.append(("Ponto_Medio_52s", midpoint_52w, 0.20))
    elif sma_20 is not None and sma_20 > 0:
        weighted_parts.append(("SMA_20", sma_20, 0.20))

    if not weighted_parts:
        return {
            "estimated_fair_price": last_price,
            "discount_pct": 0.0,
            "status": "Indisponível",
            "formula": "Médias históricas insuficientes; usando último preço como referência.",
            "components": {},
            "disclaimer": "Estimativa estatística educacional; não representa preço-alvo oficial.",
        }

    total_w = sum(w for _, _, w in weighted_parts)
    fair_value = sum(val * (w / total_w) for _, val, w in weighted_parts)
    fair_value = round(fair_value, 2)

    # Desconto > 0 significa preço atual ABAIXO da média histórica; < 0 significa acima (ágio)
    discount_pct = round(((fair_value - last_price) / fair_value) * 100.0, 2) if fair_value > 0 else 0.0

    if discount_pct >= 3.0:
        status = "Descontado"
    elif discount_pct <= -3.0:
        status = "Acima da Média"
    else:
        status = "Próximo ao Justo"

    formula_terms = [
        f"{round((w / total_w) * 100)}% {label} ({val:.2f})"
        for label, val, w in weighted_parts
    ]

    return {
        "estimated_fair_price": fair_value,
        "discount_pct": discount_pct,
        "status": status,
        "formula": " + ".join(formula_terms),
        "components": {
            "sma_200": sma_200,
            "sma_50": sma_50,
            "midpoint_52w": midpoint_52w,
            "weights": {label: round(w / total_w, 3) for label, _, w in weighted_parts},
        },
        "disclaimer": (
            "Estimativa educacional baseada em médias históricas de preço (não é valuation oficial "
            "nem garantia de retorno)."
        ),
    }


class QuantStrategist:
    """Agente lógico responsável por dados de preço, indicadores técnicos e fundamentos em USD."""

    def __init__(self, history_period: str = "1y") -> None:
        self.history_period = history_period

    def fetch_macro_benchmarks(self) -> dict[str, Any]:
        """Busca referência macro auxiliar via pandas-datareader (FRED) com tratamento de falha."""
        manual_url = "https://fred.stlouisfed.org/series/DGS10"
        if pdr is None:
            return {
                "status": "unavailable",
                "source": "FRED (pandas-datareader)",
                "warning": "pandas-datareader não disponível no ambiente. Consulte FRED manualmente.",
                "manual_url": manual_url,
                "series": {},
            }

        end = datetime.now(timezone.utc).replace(tzinfo=None)
        start = end - timedelta(days=45)
        series_out: dict[str, Any] = {}
        warnings: list[str] = []

        for code, label in [("DGS10", "US Treasury 10Y (%)"), ("FEDFUNDS", "Fed Funds Rate (%)")]:
            try:
                df = pdr.DataReader(code, "fred", start, end)
                clean = df[code].dropna()
                if not clean.empty:
                    series_out[code] = {
                        "label": label,
                        "value": _safe_float(clean.iloc[-1], 2),
                        "date": str(clean.index[-1].date()),
                    }
            except Exception as exc:
                warnings.append(f"{code}: indisponível ({exc.__class__.__name__})")

        return {
            "status": "ok" if series_out else "manual_required",
            "source": "FRED (via pandas-datareader)",
            "warning": "; ".join(warnings) if warnings else None,
            "manual_url": manual_url,
            "series": series_out,
        }

    def analyze_asset(
        self,
        ticker: str,
        asset_class: str = "US Stock",
        name: str | None = None,
        preloaded_history: pd.DataFrame | None = None,
    ) -> dict[str, Any]:
        """Extrai histórico, indicadores técnicos, preço justo histórico e fundamentos básicos em USD."""
        ticker_norm = ticker.upper().strip()
        methodology_links = build_methodology_links(ticker_norm, asset_class=asset_class)
        warnings: list[str] = []

        history = pd.DataFrame()
        info: dict[str, Any] = {}
        fast_info: dict[str, Any] = {}
        yf_session = create_yahoo_session()

        crypto_yf_fallbacks = {
            "MATIC-USD": ["POL28321-USD", "POL-USD"],
            "UNI-USD": ["UNI7083-USD"],
        }
        resolved_yf_symbol = ticker_norm

        if preloaded_history is not None and not preloaded_history.empty:
            history = preloaded_history.copy()
            if isinstance(history.columns, pd.MultiIndex):
                history.columns = history.columns.get_level_values(0)
        else:
            try:
                yf_ticker = yf.Ticker(ticker_norm, session=yf_session)
                history = yf_ticker.history(period=self.history_period, auto_adjust=True)
                if isinstance(history.columns, pd.MultiIndex):
                    history.columns = history.columns.get_level_values(0)
            except Exception:
                warnings.append(
                    f"Falha temporária ao baixar série histórica de {ticker_norm} na fonte pública de mercado. "
                    "Consulte os links manuais de referência."
                )

        if (history is None or history.empty) and ticker_norm in crypto_yf_fallbacks:
            for alt_sym in crypto_yf_fallbacks[ticker_norm]:
                try:
                    alt_hist = yf.Ticker(alt_sym, session=yf_session).history(period=self.history_period, auto_adjust=True)
                    if alt_hist is not None and not alt_hist.empty:
                        if isinstance(alt_hist.columns, pd.MultiIndex):
                            alt_hist.columns = alt_hist.columns.get_level_values(0)
                        history = alt_hist
                        resolved_yf_symbol = alt_sym
                        break
                except Exception:
                    continue

        info, fast_info, info_err = _fetch_ticker_info_and_fast_info(resolved_yf_symbol, session=yf_session)
        if info_err and not info and not fast_info:
            warnings.append(
                f"Partial or unavailable fundamentals for {ticker_norm} in the current fetch. "
                "Verify directly on Yahoo Finance or SEC EDGAR."
            )

        if history is None or history.empty or "Close" not in history.columns:
            return {
                "ticker": ticker_norm,
                "name": name or info.get("shortName") or ticker_norm,
                "asset_class": asset_class,
                "status": "data_unavailable",
                "ta_engine": TA_ENGINE,
                "history_points": 0,
                "last_date": None,
                "price": {},
                "indicators": {},
                "fundamentals": {},
                "methodology_links": methodology_links,
                "warnings": warnings
                or [
                    f"No price history available for {ticker_norm}. "
                    "Verify the ticker (e.g., AAPL, SPY, BTC-USD) or check public market portals."
                ],
            }

        close = history["Close"].dropna().astype(float)
        if close.empty:
            return {
                "ticker": ticker_norm,
                "name": name or ticker_norm,
                "asset_class": asset_class,
                "status": "data_unavailable",
                "ta_engine": TA_ENGINE,
                "history_points": 0,
                "last_date": None,
                "price": {},
                "indicators": {},
                "fundamentals": {},
                "methodology_links": methodology_links,
                "warnings": ["Série de fechamento vazia para este ativo."],
            }

        returns = close.pct_change().dropna()
        last_price = _safe_float(close.iloc[-1], 2)
        prev_price = _safe_float(close.iloc[-2], 2) if len(close) >= 2 else None
        daily_change_pct = (
            _safe_float(((close.iloc[-1] / close.iloc[-2]) - 1.0) * 100.0, 2)
            if len(close) >= 2 and close.iloc[-2] != 0
            else None
        )

        def _period_return(days: int) -> float | None:
            if len(close) <= days:
                return None
            base = close.iloc[-days - 1]
            if base == 0:
                return None
            return _safe_float(((close.iloc[-1] / base) - 1.0) * 100.0, 2)

        # Indicadores técnicos via pandas-ta (com fallback seguro em pandas)
        sma_20_s = ta.sma(close, length=20) if ta is not None else close.rolling(20).mean()
        sma_50_s = ta.sma(close, length=50) if ta is not None else close.rolling(50).mean()
        sma_200_s = ta.sma(close, length=200) if ta is not None else close.rolling(200).mean()
        ema_9_s = ta.ema(close, length=9) if ta is not None else close.ewm(span=9, adjust=False).mean()
        ema_21_s = ta.ema(close, length=21) if ta is not None else close.ewm(span=21, adjust=False).mean()

        rsi_s = None
        if ta is not None:
            try:
                rsi_s = ta.rsi(close, length=14)
            except Exception:
                rsi_s = None
        if rsi_s is None or rsi_s.dropna().empty:
            rsi_s = _compute_rsi_fallback(close, length=14)

        sma_20 = _safe_float(sma_20_s.iloc[-1], 2) if sma_20_s is not None and not sma_20_s.empty else None
        sma_50 = _safe_float(sma_50_s.iloc[-1], 2) if sma_50_s is not None and not sma_50_s.empty else None
        if sma_50 is None:
            sma_50 = _safe_float(fast_info.get("fiftyDayAverage"), 2)
        sma_200 = _safe_float(sma_200_s.iloc[-1], 2) if sma_200_s is not None and not sma_200_s.empty else None
        if sma_200 is None:
            sma_200 = _safe_float(fast_info.get("twoHundredDayAverage"), 2)
        ema_9 = _safe_float(ema_9_s.iloc[-1], 4 if (last_price is not None and last_price < 1) else 2) if ema_9_s is not None and not ema_9_s.empty else None
        ema_21 = _safe_float(ema_21_s.iloc[-1], 4 if (last_price is not None and last_price < 1) else 2) if ema_21_s is not None and not ema_21_s.empty else None
        rsi_14 = _safe_float(rsi_s.iloc[-1], 2) if rsi_s is not None and not rsi_s.empty else None

        recent_high_20d = None
        recent_low_20d = None
        try:
            tail_20 = close.tail(20)
            if len(tail_20) >= 5:
                dec_pa = 4 if (last_price is not None and last_price < 1) else 2
                recent_high_20d = _safe_float(tail_20.max(), dec_pa)
                recent_low_20d = _safe_float(tail_20.min(), dec_pa)
        except Exception:
            recent_high_20d = None
            recent_low_20d = None

        vol_21d = (
            _safe_float(returns.tail(21).std() * math.sqrt(252) * 100.0, 2)
            if len(returns) >= 10
            else None
        )
        vol_63d = (
            _safe_float(returns.tail(63).std() * math.sqrt(252) * 100.0, 2)
            if len(returns) >= 30
            else None
        )
        vol_ann = (
            _safe_float(returns.std() * math.sqrt(252) * 100.0, 2)
            if len(returns) >= 15
            else None
        )

        rolling_max = close.cummax()
        drawdown_series = (close / rolling_max) - 1.0
        max_drawdown_pct = _safe_float(drawdown_series.min() * 100.0, 2)

        high_52w = _safe_float(close.max(), 2)
        low_52w = _safe_float(close.min(), 2)
        dist_high_pct = (
            _safe_float(((close.iloc[-1] / close.max()) - 1.0) * 100.0, 2)
            if close.max() > 0
            else None
        )

        # Fluxo relativo de volume (20d vs 60d e 5d vs 30d) + Liquidez financeira diária (Guilhotina de Risco)
        volume_ratio_20_60 = None
        avg_volume_5d = None
        avg_volume_30d = None
        volume_ratio_5_30 = None
        volume_change_5d_vs_30d_pct = None
        avg_financial_volume_30d = None
        net_order_flow_5d = None

        if "Volume" in history.columns:
            vol_s = pd.to_numeric(history["Volume"], errors="coerce").dropna().astype(float)
            vol_pos = vol_s[vol_s > 0]
            if len(vol_pos) >= 60:
                v20 = vol_pos.tail(20).mean()
                v60 = vol_pos.tail(60).mean()
                if v60 > 0:
                    volume_ratio_20_60 = _safe_float(v20 / v60, 2)
            if len(vol_pos) >= 5:
                v5 = float(vol_pos.tail(5).mean())
                v30 = float(vol_pos.tail(min(30, len(vol_pos))).mean())
                avg_volume_5d = _safe_float(v5, 2)
                avg_volume_30d = _safe_float(v30, 2)
                if v30 > 0:
                    volume_ratio_5_30 = _safe_float(v5 / v30, 4)
                    volume_change_5d_vs_30d_pct = _safe_float(((v5 - v30) / v30) * 100.0, 2)

            try:
                fin_series = (
                    pd.to_numeric(history["Close"], errors="coerce").astype(float)
                    * pd.to_numeric(history["Volume"], errors="coerce").astype(float)
                ).dropna()
                fin_pos = fin_series[fin_series > 0]
                if len(fin_pos) >= 5:
                    avg_financial_volume_30d = _safe_float(fin_pos.tail(min(30, len(fin_pos))).mean(), 2)
            except Exception:
                pass

            if len(history) >= 6:
                try:
                    tail6 = history.tail(6)
                    c6 = pd.to_numeric(tail6["Close"], errors="coerce").astype(float)
                    v5_w = pd.to_numeric(tail6["Volume"], errors="coerce").fillna(0.0).astype(float).iloc[1:]
                    r5 = c6.pct_change().dropna()
                    if "High" in tail6.columns and "Low" in tail6.columns:
                        h5 = pd.to_numeric(tail6["High"], errors="coerce").astype(float).iloc[1:]
                        l5 = pd.to_numeric(tail6["Low"], errors="coerce").astype(float).iloc[1:]
                        c5 = c6.iloc[1:]
                        span = (h5 - l5).replace(0.0, np.nan)
                        clv = (((c5 - l5) - (h5 - c5)) / span).fillna(np.tanh(r5 * 45.0))
                        b_dir = 0.55 * clv + 0.45 * np.tanh(r5 * 45.0)
                    else:
                        b_dir = np.tanh(r5 * 45.0)
                    v_sum = float(v5_w.sum())
                    if v_sum > 0:
                        net_order_flow_5d = _safe_float(float((b_dir * v5_w).sum() / v_sum), 4)
                except Exception:
                    net_order_flow_5d = None

        if avg_financial_volume_30d is None and last_price is not None and last_price > 0:
            info_avg_vol = _safe_float(info.get("averageVolume") or info.get("averageDailyVolume10Day"), 2)
            if info_avg_vol is not None and info_avg_vol > 0:
                avg_financial_volume_30d = _safe_float(info_avg_vol * last_price, 2)
                if avg_volume_30d is None:
                    avg_volume_30d = info_avg_vol

        macd_hist_val = None
        bb_percent_val = None
        try:
            ema_f12 = close.ewm(span=12, adjust=False).mean()
            ema_s26 = close.ewm(span=26, adjust=False).mean()
            m_line = ema_f12 - ema_s26
            s_line = m_line.ewm(span=9, adjust=False).mean()
            macd_hist_val = _safe_float((m_line - s_line).iloc[-1], 4)
            if len(close) >= 20:
                bb_m = close.rolling(20).mean().iloc[-1]
                bb_sd = close.rolling(20).std(ddof=0).iloc[-1]
                if bb_sd and bb_sd > 0:
                    bb_lo = bb_m - 2.0 * bb_sd
                    bb_up = bb_m + 2.0 * bb_sd
                    bb_percent_val = _safe_float((close.iloc[-1] - bb_lo) / (bb_up - bb_lo), 4)
        except Exception:
            pass

        # Regime de tendência simples baseado nas médias
        if last_price is not None and sma_50 is not None and sma_200 is not None:
            if last_price > sma_50 > sma_200:
                trend_regime = "alta_estrutural"
            elif last_price < sma_50 < sma_200:
                trend_regime = "baixa_estrutural"
            elif last_price > sma_200:
                trend_regime = "acima_media_longa"
            else:
                trend_regime = "abaixo_media_longa"
        elif last_price is not None and sma_50 is not None:
            trend_regime = "acima_sma50" if last_price >= sma_50 else "abaixo_sma50"
        else:
            trend_regime = "indefinida"

        is_crypto_ticker = "-USD" in ticker_norm
        if is_crypto_ticker:
            # Para Criptoativos, ignora múltiplos corporativos (P/L, P/VP, ROE, DY) e evita NaN
            trailing_pe = None
            forward_pe = None
            pe_ratio = None
            quote_type = str(info.get("quoteType") or "CRYPTOCURRENCY").strip().upper()
            pb_ratio = None
            div_yield_pct = None
            roe_pct = None
            net_margin_pct = None
        else:
            # Fundamentos básicos com fallbacks defensivos contra bloqueio parcial de `info` em cloud (Render)
            trailing_pe = _safe_float(info.get("trailingPE"), 2)
            forward_pe = _safe_float(info.get("forwardPE"), 2)
            trailing_eps = _safe_float(info.get("trailingEps"), 4)
            book_value = _safe_float(info.get("bookValue"), 4)
            net_income = _safe_float(info.get("netIncomeToCommon"), 2)
            total_rev = _safe_float(info.get("totalRevenue"), 2)

            pe_ratio = trailing_pe if trailing_pe is not None else forward_pe
            if pe_ratio is None and last_price is not None and last_price > 0 and trailing_eps is not None and trailing_eps > 0:
                pe_ratio = _safe_float(last_price / trailing_eps, 2)

            quote_type = str(info.get("quoteType") or "").strip().upper() or None
            pb_ratio = _safe_float(info.get("priceToBook"), 2)
            if pb_ratio is None and last_price is not None and last_price > 0 and book_value is not None and book_value > 0:
                pb_ratio = _safe_float(last_price / book_value, 2)

            div_yield_pct = _normalize_dividend_yield(info, last_price, history=history)

            roe_raw = _safe_float(info.get("returnOnEquity"), 4)
            if roe_raw is not None:
                roe_pct = round(roe_raw * 100.0, 2)
            elif trailing_eps is not None and book_value is not None and book_value > 0:
                roe_pct = _safe_float((trailing_eps / book_value) * 100.0, 2)
            else:
                roe_pct = None

            net_margin_raw = _safe_float(info.get("profitMargins"), 4)
            if net_margin_raw is not None:
                net_margin_pct = round(net_margin_raw * 100.0, 2)
            elif net_income is not None and total_rev is not None and total_rev > 0:
                net_margin_pct = _safe_float((net_income / total_rev) * 100.0, 2)
            else:
                net_margin_pct = None

        # Fallback de Market Cap: info['marketCap'] -> fast_info['marketCap'] -> last_price * fast_info['shares']
        market_cap = _safe_float(info.get("marketCap"), 0)
        if market_cap is None or market_cap <= 0:
            market_cap = _safe_float(fast_info.get("marketCap"), 0)
        if (market_cap is None or market_cap <= 0) and last_price is not None and last_price > 0:
            fi_shares = _safe_float(fast_info.get("shares"), 0)
            if fi_shares is not None and fi_shares > 0:
                market_cap = _safe_float(last_price * fi_shares, 0)
        long_name = str(info.get("longName") or info.get("shortName") or name or ticker_norm).strip()
        raw_summary = info.get("longBusinessSummary") or info.get("description") or ""
        long_business_summary = str(raw_summary).strip() or None
        industry = str(info.get("industry") or "").strip() or None
        country = str(info.get("country") or "").strip() or None
        website = str(info.get("website") or "").strip() or None
        ceo_officer = None
        officers = info.get("companyOfficers")
        if isinstance(officers, list) and officers:
            chosen_off = None
            for off in officers:
                if not isinstance(off, dict):
                    continue
                title = str(off.get("title") or "").lower()
                if "ceo" in title or "chief executive" in title or "diretor presidente" in title or "president" in title:
                    chosen_off = off
                    break
            if chosen_off is None:
                chosen_off = next((o for o in officers if isinstance(o, dict) and o.get("name")), None)
            if chosen_off and chosen_off.get("name"):
                off_name = str(chosen_off.get("name")).strip()
                off_title = str(chosen_off.get("title") or "Liderança Executiva").strip()
                ceo_officer = f"{off_name} ({off_title})"

        # Consenso Institucional extraído do MESMO objeto `info` (ZERO requisições extras!)
        target_mean_price = _safe_float(info.get("targetMeanPrice"), 2)
        target_high_price = _safe_float(info.get("targetHighPrice"), 2)
        target_low_price = _safe_float(info.get("targetLowPrice"), 2)
        rec_key_raw = info.get("recommendationKey")
        rec_key = str(rec_key_raw).strip().lower() if rec_key_raw else None
        rec_labels = {
            "strong_buy": "Forte Consenso Positivo",
            "buy": "Consenso Positivo",
            "hold": "Neutro (Em Observação)",
            "underperform": "Abaixo da Média Setorial",
            "sell": "Consenso Cauteloso",
            "strong_sell": "Forte Consenso Cauteloso",
            "none": "Sem Consenso",
        }
        rec_label = rec_labels.get(rec_key or "", rec_key.title() if rec_key else "Sem Consenso")
        analyst_count_raw = info.get("numberOfAnalystOpinions")
        try:
            analyst_count = int(analyst_count_raw) if analyst_count_raw is not None else None
        except (TypeError, ValueError):
            analyst_count = None

        inst_upside_pct = (
            _safe_float(((target_mean_price / last_price) - 1.0) * 100.0, 2)
            if target_mean_price is not None and last_price and last_price > 0
            else None
        )
        inst_upside_high_pct = (
            _safe_float(((target_high_price / last_price) - 1.0) * 100.0, 2)
            if target_high_price is not None and last_price and last_price > 0
            else None
        )

        fundamentals_present = sum(
            1 for v in (pe_ratio, div_yield_pct, pb_ratio) if v is not None
        )
        if not is_crypto_ticker and fundamentals_present == 0:
            warnings.append(
                "Basic fundamental multiples (P/E, DY, P/B) unavailable from public feed; "
                "verify directly on Yahoo Finance or SEC EDGAR."
            )

        last_date = str(close.index[-1].date())
        currency = info.get("currency") or fast_info.get("currency") or "USD"
        resolved_sector = "Criptomoedas" if is_crypto_ticker else info.get("sector")
        price_metrics = {
            "last": last_price,
            "previous_close": prev_price,
            "daily_change_pct": daily_change_pct,
            "return_1m_pct": _period_return(21),
            "return_3m_pct": _period_return(63),
            "return_6m_pct": _period_return(126),
            "return_12m_pct": _safe_float(((close.iloc[-1] / close.iloc[0]) - 1.0) * 100.0, 2)
            if len(close) >= 2 and close.iloc[0] != 0
            else None,
            "high_52w": high_52w,
            "low_52w": low_52w,
            "distance_from_high_52w_pct": dist_high_pct,
        }
        fair_price = _compute_fair_price_historical(
            last_price=last_price,
            sma_20=sma_20,
            sma_50=sma_50,
            sma_200=sma_200,
            high_52w=high_52w,
            low_52w=low_52w,
        )
        fx_normalization = {
            "is_applied": False,
            "reason": "USD-native asset scope (US Stocks, US ETFs, Crypto).",
        }

        return {
            "ticker": ticker_norm,
            "name": name or long_name or ticker_norm,
            "long_name": long_name,
            "asset_class": asset_class,
            "sector": resolved_sector,
            "currency": currency,
            "status": "ok",
            "ta_engine": TA_ENGINE,
            "history_points": int(len(close)),
            "last_date": last_date,
            "company_profile": {
                "long_name": long_name,
                "sector": info.get("sector") or None,
                "industry": industry,
                "long_business_summary": long_business_summary,
                "market_cap": market_cap,
                "country": country,
                "website": website,
                "ceo_officer": ceo_officer,
            },
            "price": price_metrics,
            "fair_price": fair_price,
            "fx_normalization": fx_normalization,
            "indicators": {
                "sma_20": sma_20,
                "sma_50": sma_50,
                "sma_200": sma_200,
                "ema_9": ema_9,
                "ema_21": ema_21,
                "recent_high_20d": recent_high_20d,
                "recent_low_20d": recent_low_20d,
                "rsi_14": rsi_14,
                "volatility_21d_pct": vol_21d,
                "volatility_63d_pct": vol_63d,
                "volatility_annualized_pct": vol_ann,
                "max_drawdown_12m_pct": max_drawdown_pct,
                "volume_ratio_20_60": volume_ratio_20_60,
                "avg_volume_5d": avg_volume_5d,
                "avg_volume_30d": avg_volume_30d,
                "volume_ratio_5_30": volume_ratio_5_30,
                "volume_change_5d_vs_30d_pct": volume_change_5d_vs_30d_pct,
                "avg_financial_volume_30d": avg_financial_volume_30d,
                "net_order_flow_5d": net_order_flow_5d,
                "macd_hist": macd_hist_val,
                "bb_percent": bb_percent_val,
                "trend_regime": trend_regime,
            },
            "quote_type": quote_type,
            "fundamentals": {
                "p_l": pe_ratio,
                "trailing_pe": trailing_pe,
                "forward_pe": forward_pe,
                "div_yield_pct": div_yield_pct,
                "p_vp": pb_ratio,
                "roe_pct": roe_pct,
                "net_margin_pct": net_margin_pct,
                "market_cap": market_cap,
                "coverage_count": 0 if is_crypto_ticker else fundamentals_present,
                "methodology_reference": (
                    "Glassnode, CryptoQuant, Dune Analytics, Arkham Intelligence, Nansen, CoinGlass, DeFiLlama, Token Terminal, Messari, The Block Research e Delphi Digital"
                    if is_crypto_ticker
                    else "Yahoo Finance, SEC EDGAR & Finviz"
                ),
            },
            "institutional": {
                "target_mean_price": target_mean_price,
                "target_high_price": target_high_price,
                "target_low_price": target_low_price,
                "recommendation_key": rec_key,
                "recommendation_label": rec_label,
                "analyst_count": analyst_count,
                "institutional_upside_pct": inst_upside_pct,
                "institutional_upside_high_pct": inst_upside_high_pct,
            },
            "methodology_links": methodology_links,
            "warnings": warnings,
        }

    def analyze_batch(
        self,
        assets: list[dict[str, Any]],
        history_batch_size: int = 25,
        sleep_between_info: float = 0.35,
        sleep_between_batches: float = 1.2,
    ) -> list[dict[str, Any]]:
        """Processa múltiplos ativos em lotes com controle rigoroso de rate limit (time.sleep)."""
        tickers = [a["ticker"].upper().strip() for a in assets]
        history_map: dict[str, pd.DataFrame] = {}

        # 1. Download de históricos em lotes via yfinance.download com pausa entre lotes
        for start_idx in range(0, len(tickers), history_batch_size):
            batch = tickers[start_idx : start_idx + history_batch_size]
            try:
                df = yf.download(
                    tickers=batch,
                    period=self.history_period,
                    interval="1d",
                    group_by="ticker",
                    auto_adjust=True,
                    progress=False,
                    threads=True,
                )
                if df is not None and not df.empty:
                    if len(batch) == 1:
                        history_map[batch[0]] = df.dropna(how="all")
                    else:
                        top_cols = set(df.columns.get_level_values(0))
                        for t in batch:
                            if t in top_cols:
                                sub = df[t].dropna(how="all")
                                if not sub.empty:
                                    history_map[t] = sub
            except Exception:
                time.sleep(2.0)

            if start_idx + history_batch_size < len(tickers):
                time.sleep(sleep_between_batches)

        # 2. Enriquecimento com indicadores + fundamentos respeitando pausas rigorosas contra rate limit
        results: list[dict[str, Any]] = []
        total = len(assets)
        for idx, item in enumerate(assets, start=1):
            t = item["ticker"].upper().strip()
            name = item.get("name") or t
            asset_class = item.get("asset_class", "US Stock")
            if idx == 1 or idx % 10 == 0 or idx == total:
                print(f"      -> Processando Quant [{idx}/{total}]: {t} ({name})...")

            res = self.analyze_asset(
                ticker=t,
                asset_class=asset_class,
                name=name,
                preloaded_history=history_map.get(t),
            )
            if item.get("market"):
                res["market"] = item["market"]
            if item.get("currency"):
                res["currency"] = item["currency"]
            results.append(res)

            if idx < total:
                # Backoff extra se houve alerta/erro de coleta neste ticker
                if res.get("warnings"):
                    time.sleep(max(sleep_between_info, 0.8))
                else:
                    time.sleep(sleep_between_info)
                if idx % 15 == 0:
                    time.sleep(sleep_between_batches)

        return results

    def simulate_horizon(
        self,
        ticker: str,
        simulated_amount: float,
        horizon_days: int,
        asset_class: str = "US Stock",
    ) -> dict[str, Any]:
        """Executa análise Quant sob demanda com faixas estatísticas históricas (educacional)."""
        quant = self.analyze_asset(ticker=ticker, asset_class=asset_class)
        indicators = quant.get("indicators", {})
        price_info = quant.get("price", {})
        last_price = price_info.get("last")
        vol_ann_pct = indicators.get("volatility_annualized_pct")
        ret_12m_pct = price_info.get("return_12m_pct")
        max_dd_pct = indicators.get("max_drawdown_12m_pct")

        estimated_shares = (
            round(simulated_amount / last_price, 4)
            if last_price and last_price > 0
            else None
        )

        scenarios: dict[str, Any] = {}
        if vol_ann_pct is not None and horizon_days > 0:
            # Escala de volatilidade proporcional à raiz do tempo (dias úteis aproximados)
            trading_days = max(1.0, horizon_days * (252.0 / 365.0))
            horizon_vol = (vol_ann_pct / 100.0) * math.sqrt(trading_days / 252.0)

            # Taxa histórica anualizada limitada de forma conservadora apenas como referência descritiva
            annual_hist_drift = 0.0
            if ret_12m_pct is not None:
                annual_hist_drift = max(-0.35, min(0.35, ret_12m_pct / 100.0))
            horizon_drift = annual_hist_drift * (trading_days / 252.0)

            stress_factor = max(0.15, 1.0 - horizon_vol)
            base_factor = max(0.25, 1.0 + horizon_drift)
            expansion_factor = 1.0 + horizon_vol

            scenarios = {
                "horizon_volatility_pct": round(horizon_vol * 100.0, 2),
                "estimated_trading_days": round(trading_days),
                "cenario_estresse_1dp": {
                    "label": "Faixa de Estresse (-1 desvio histórico)",
                    "projected_value": round(simulated_amount * stress_factor, 2),
                    "variation_pct": round((stress_factor - 1.0) * 100.0, 2),
                },
                "cenario_referencia_neutra": {
                    "label": "Referência Neutra (capital preservado / 0%)",
                    "projected_value": round(simulated_amount, 2),
                    "variation_pct": 0.0,
                },
                "cenario_tendencia_historica": {
                    "label": "Drift Histórico Amortecido (apenas descritivo)",
                    "projected_value": round(simulated_amount * base_factor, 2),
                    "variation_pct": round((base_factor - 1.0) * 100.0, 2),
                },
                "cenario_expansao_1dp": {
                    "label": "Faixa de Expansão (+1 desvio histórico)",
                    "projected_value": round(simulated_amount * expansion_factor, 2),
                    "variation_pct": round((expansion_factor - 1.0) * 100.0, 2),
                },
                "historical_drawdown_impact": (
                    round(simulated_amount * (1.0 + (max_dd_pct / 100.0)), 2)
                    if max_dd_pct is not None
                    else None
                ),
                "disclaimer": (
                    "Simulação estritamente educacional baseada em volatilidade histórica. "
                    "Rentabilidade passada não representa garantia de retorno futuro nem recomendação financeira."
                ),
            }

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "parameters": {
                "ticker": quant["ticker"],
                "simulated_amount": round(float(simulated_amount), 2),
                "horizon_days": int(horizon_days),
                "asset_class": asset_class,
                "estimated_units_at_last_price": estimated_shares,
            },
            "quant": quant,
            "simulation": scenarios,
            "methodology_notes": METHODOLOGY_NOTES,
        }

    def evaluate_five_pillars(
        self,
        ticker: str,
        horizon: str = "curto",
        *,
        asset_class_hint: str | None = None,
        timeout: int = 10,
    ) -> dict[str, Any]:
        """Executa o pipeline oficial de 5 Pilares + Provedores Gratuitos + News Intelligence + Memória Transparente."""
        return run_five_pillars_pipeline(
            ticker=ticker,
            horizon=horizon,
            asset_class_hint=asset_class_hint,
            timeout=timeout,
        )


from src.engine.free_providers import (  # noqa: E402
    enrich_asset_collected_data,
    fetch_binance_crypto_ohlcv,
    fetch_defillama_metrics,
    fetch_etf_composition,
    fetch_fred_macro,
)
from src.engine.news_intelligence import analyze_news_signals, fetch_asset_news  # noqa: E402
from src.engine.pillar_scoring import compute_pillar_scores, fetch_asset_data  # noqa: E402


class QuantDataUnavailableError(RuntimeError):
    """Exceção limpa disparada quando provedores externos falham sem expor detalhes internos."""


_FREE_MACRO_CACHE: dict[str, dict[str, Any]] = {
    "fred": {"ts": 0.0, "data": None},
}
_FREE_MACRO_TTL_SEC = 1800.0


def map_ui_class_to_engine_class(ticker: str, ui_class: str | None = None, market: str | None = None) -> AssetClassCode | None:
    """Mapeia rótulos da API (`US Stock`, `US ETF`, `Crypto`, etc.) para `AssetClassCode`."""
    tk = str(ticker or "").strip().upper()
    cls = str(ui_class or "").strip().lower()
    mkt = str(market or "").strip().upper()

    if tk.endswith("-USD") or "cripto" in cls or "crypto" in cls or mkt == "CRYPTO":
        return "cripto"
    if tk in ("^GSPC", "GSPC"):
        return "sp500_indice"
    if cls in ("etf eua", "etfs_eua", "us etf") or "etf" in cls or mkt == "US_ETFS":
        return "etfs_eua"
    if cls in ("us_acoes", "sp500_indice", "cripto", "etfs_eua"):
        return cls  # type: ignore[return-value]
    if mkt == "US" or cls in ("stock eua", "us stock", "adr eua"):
        return "us_acoes"
    return "us_acoes"


def _get_cached_free_macro() -> dict[str, Any] | None:
    """Busca e mantém cache leve (30 min) para séries macro gratuitas (FRED)."""
    now_ts = time.time()
    fred_entry = _FREE_MACRO_CACHE["fred"]
    if (now_ts - float(fred_entry.get("ts") or 0.0)) >= _FREE_MACRO_TTL_SEC:
        try:
            fred_entry["data"] = fetch_fred_macro()
            fred_entry["ts"] = now_ts
        except Exception:
            log_quant_collection_event("MACRO_FRED", failure_reason="indisponibilidade temporária na fonte macro FRED")

    return fred_entry.get("data")


def run_five_pillars_pipeline(
    ticker: str,
    horizon: str = "curto",
    *,
    asset_class_hint: str | None = None,
    market_hint: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Executa `fetch_asset_data` -> `enrich_asset_collected_data` -> `news_intelligence` -> `compute_pillar_scores`."""
    ticker_norm = str(ticker or "").strip().upper()
    norm_horizon = normalize_horizon_param(horizon, default="curto")
    engine_class = map_ui_class_to_engine_class(ticker_norm, asset_class_hint, market_hint)

    # Bloqueio imediato e estruturado para horizonte médio em criptoativos (sem requisições externas)
    if norm_horizon == "medio" and (engine_class == "cripto" or ticker_norm.endswith("-USD")):
        blocked_res = compute_pillar_scores(
            AssetCollectedData(ticker=ticker_norm, asset_class="cripto"),
            horizon="medio",
        )
        err_dump = blocked_res.error.model_dump() if blocked_res.error else {
            "code": "UNSUPPORTED_CRYPTO_HORIZON",
            "message": "Criptoativos são avaliados exclusivamente nos horizontes Curto e Longo Prazo.",
            "allowed_horizons": ["curto", "longo"],
        }
        return {
            "status": "horizon_error",
            "ticker": ticker_norm,
            "horizon": norm_horizon,
            "error": sanitize_public_api_payload(err_dump),
            "pillar_result": sanitize_public_api_payload(blocked_res.model_dump()),
        }

    # 1. Coleta primária via pillar_scoring.fetch_asset_data
    try:
        collected = fetch_asset_data(
            ticker_norm,
            asset_class=engine_class,
            timeout=timeout,
        )
    except Exception:
        log_quant_collection_event(ticker_norm, failure_reason="falha na coleta primária de mercado")
        raise QuantDataUnavailableError(
            "Dados de mercado temporariamente indisponíveis para este ativo no momento."
        ) from None

    # 2. Enriquecimento com provedores gratuitos (Binance, DefiLlama, FRED, ETF Composition)
    fred_data = _get_cached_free_macro()
    binance_data: dict[str, Any] | None = None
    defillama_data: dict[str, Any] | None = None
    etf_data: dict[str, Any] | None = None

    if collected.asset_class == "cripto":
        try:
            binance_data = fetch_binance_crypto_ohlcv(ticker_norm)
        except Exception:
            log_quant_collection_event(ticker_norm, failure_reason="fonte auxiliar cripto OHLCV indisponível")
        try:
            defillama_data = fetch_defillama_metrics(ticker_norm)
        except Exception:
            log_quant_collection_event(ticker_norm, failure_reason="fonte auxiliar DeFi indisponível")
    elif collected.asset_class == "etfs_eua":
        try:
            etf_data = fetch_etf_composition(ticker_norm)
        except Exception:
            log_quant_collection_event(ticker_norm, failure_reason="fonte auxiliar de composição de ETF indisponível")

    try:
        collected = enrich_asset_collected_data(
            collected,
            fred_data=fred_data,
            binance_data=binance_data,
            defillama_data=defillama_data,
            etf_data=etf_data,
        )
    except Exception:
        log_quant_collection_event(ticker_norm, failure_reason="aviso ao enriquecer métricas auxiliares")

    has_any_metric = any(v is not None for v in (collected.metrics or {}).values())
    if collected.collection_status in ("unavailable", "error") and int(collected.history_points or 0) == 0 and not has_any_metric:
        log_quant_collection_event(ticker_norm, failure_reason="nenhum dado válido retornado pelas fontes externas")
        raise QuantDataUnavailableError(
            "Dados de mercado temporariamente indisponíveis para este ativo no momento."
        )

    # 3. Coleta e análise de notícias via news_intelligence.py
    news_payload = None
    try:
        asset_name = str((collected.metadata or {}).get("name") or ticker_norm)
        raw_news = fetch_asset_news(
            ticker_norm,
            asset_name=asset_name,
            asset_class=collected.asset_class,
            max_items=8,
        )
        news_payload = analyze_news_signals(raw_news, asset_class=collected.asset_class)
    except Exception:
        log_quant_collection_event(ticker_norm, failure_reason="coleta de notícias indisponível no momento")
        news_payload = None

    # 4. Cálculo auditável dos 5 Pilares
    pillar_result: PillarScoringResult = compute_pillar_scores(
        collected,
        horizon=norm_horizon,
        news_signals=news_payload,
    )

    if pillar_result.status == "error":
        err_dump = pillar_result.error.model_dump() if pillar_result.error else {
            "code": "SCORING_HORIZON_ERROR",
            "message": "Horizonte incompatível com a classe de ativo selecionada.",
            "allowed_horizons": ["curto", "longo"],
        }
        return {
            "status": "horizon_error",
            "ticker": ticker_norm,
            "horizon": norm_horizon,
            "error": sanitize_public_api_payload(err_dump),
            "pillar_result": sanitize_public_api_payload(pillar_result.model_dump()),
        }

    if float(pillar_result.data_coverage_pct or 0.0) < 50.0:
        log_quant_collection_event(ticker_norm, data_coverage_pct=pillar_result.data_coverage_pct)

    # 5. Memória Transparente (4-5 a_favor, 3-4 riscos_premissas, 100% SEC)
    memoria = build_transparent_memory(pillar_result)

    active_sources: list[str] = ["mercado_publico"]
    if binance_data:
        active_sources.append("binance")
    if defillama_data:
        active_sources.append("defillama")
    if fred_data:
        active_sources.append("fred")
    if etf_data:
        active_sources.append("etf_composition")
    if news_payload and getattr(news_payload, "headlines_analyzed", 0) > 0:
        active_sources.append("news_intelligence")

    data_source_str = scrub_prohibited_technical_terms("+".join(active_sources))
    pillar_dump = sanitize_public_api_payload(pillar_result.model_dump())
    news_dump = sanitize_public_api_payload(news_payload.model_dump()) if news_payload is not None else None
    quant_snap = sanitize_public_api_payload(collected.quant_snapshot) if isinstance(collected.quant_snapshot, dict) else None

    return {
        "status": "ok",
        "ticker": pillar_result.ticker,
        "asset_class_code": pillar_result.asset_class,
        "horizon": norm_horizon,
        "data_source": data_source_str,
        "data_coverage_pct": float(pillar_result.data_coverage_pct),
        "pillar_result": pillar_dump,
        "memoria_transparente": memoria,
        "a_favor": memoria["a_favor"],
        "riscos_premissas": memoria["riscos_premissas"],
        "news_intelligence": news_dump,
        "collected_metadata": sanitize_public_api_payload(collected.metadata or {}),
        "collected_metrics": sanitize_public_api_payload(collected.metrics or {}),
        "quant_snapshot": quant_snap,
    }


def score_radar_snapshot_five_pillars(
    asset_entry: dict[str, Any],
    horizon: str = "curto",
) -> dict[str, Any]:
    """Calcula offline os 5 pilares a partir do snapshot local de um ativo do radar (resposta imediata < 5ms)."""
    tk = str(asset_entry.get("ticker") or "").strip().upper()
    norm_horizon = normalize_horizon_param(horizon, default="curto")
    engine_class = (
        map_ui_class_to_engine_class(tk, asset_entry.get("asset_class"), asset_entry.get("market"))
        or "us_acoes"
    )

    quant = asset_entry.get("quant") or {}
    price = quant.get("price") or {}
    ind = quant.get("indicators") or {}
    fund = quant.get("fundamentals") or {}
    inst = quant.get("institutional") or asset_entry.get("institutional") or {}

    ret_3m = _safe_float(price.get("return_3m_pct"))
    ret_6m = _safe_float(price.get("return_6m_pct"))
    ret_12m = _safe_float(price.get("return_12m_pct"))
    mom_parts = [v for v in (ret_3m, ret_6m, ret_12m) if v is not None]
    mom_comp = round(sum(mom_parts) / len(mom_parts), 2) if mom_parts else None

    vol_ann = _safe_float(ind.get("volatility_annualized_pct"))
    dd_12m = _safe_float(ind.get("max_drawdown_12m_pct"))
    vol_dd_risk = None
    if vol_ann is not None and dd_12m is not None:
        vol_dd_risk = round(0.55 * abs(vol_ann) + 0.45 * abs(dd_12m), 2)
    elif vol_ann is not None:
        vol_dd_risk = round(abs(vol_ann), 2)

    vol_ratio = _safe_float(ind.get("volume_ratio_20_60"))
    nof_5d = _safe_float(ind.get("net_order_flow_5d"))
    acc_score = None
    if vol_ratio is not None:
        flow_boost = (nof_5d * 20.0) if nof_5d is not None else 0.0
        acc_score = round(max(0.0, min(100.0, 50.0 + (vol_ratio - 1.0) * 35.0 + flow_boost)), 2)

    roe_val = _safe_float(fund.get("roe_pct"))
    margin_val = _safe_float(fund.get("net_margin_pct"))
    pe_val = _safe_float(fund.get("p_l") or fund.get("trailing_pe"))
    fpe_val = _safe_float(fund.get("forward_pe") or pe_val)
    pvp_val = _safe_float(fund.get("p_vp"))
    dy_val = _safe_float(fund.get("div_yield_pct"))
    upside_val = _safe_float(inst.get("institutional_upside_pct"))

    metrics: dict[str, float | None] = {
        "roic_pct": roe_val,
        "roe_pct": roe_val,
        "margins_roic_composite_pct": round((roe_val + margin_val) / 2.0, 2)
        if (roe_val is not None and margin_val is not None)
        else (roe_val if roe_val is not None else margin_val),
        "pe_ratio": pe_val,
        "forward_pe": fpe_val,
        "p_vp": pvp_val,
        "dividend_yield_pct": dy_val,
        "target_upside_pct": upside_val,
        "nav_discount_upside_pct": round((1.0 - pvp_val) * 100.0, 2) if (pvp_val is not None and pvp_val > 0) else None,
        "institutional_accumulation_score": acc_score,
        "momentum_composite_pct": mom_comp,
        "relative_momentum_benchmark_pct": mom_comp,
        "vol_drawdown_risk_pct": vol_dd_risk,
        "rsi_14": _safe_float(ind.get("rsi_14")),
        "volatility_annualized_pct": vol_ann,
        "max_drawdown_12m_pct": dd_12m,
    }
    clean_metrics = {k: v for k, v in metrics.items() if v is not None}
    ref_date = str(quant.get("last_date") or datetime.now(timezone.utc).date().isoformat())
    provenance = {
        k: MetricProvenance(
            value=v,
            source_used="snapshot_mercado_publico",
            reference_date=ref_date,
            is_proxy=(k in ("roic_pct", "institutional_accumulation_score")),
        )
        for k, v in clean_metrics.items()
    }

    collected = AssetCollectedData(
        ticker=tk,
        asset_class=engine_class,
        metadata={
            "name": asset_entry.get("name") or tk,
            "sector": asset_entry.get("sector"),
            "currency": asset_entry.get("currency"),
        },
        metrics=clean_metrics,
        metric_sources=provenance,
        history_points=int(quant.get("history_points") or 252),
        reference_date=ref_date,
        as_of_date=ref_date,
        evaluated_at=datetime.now(timezone.utc).isoformat(),
        primary_price_source="snapshot_mercado_publico",
        primary_fundamentals_source="snapshot_mercado_publico",
        collection_status="ok" if clean_metrics else "partial",
    )

    pillar_res = compute_pillar_scores(collected, horizon=norm_horizon)
    if pillar_res.status == "error":
        return {
            "status": "horizon_error",
            "ticker": tk,
            "horizon": norm_horizon,
            "error": sanitize_public_api_payload(pillar_res.error.model_dump() if pillar_res.error else {}),
        }

    memoria = build_transparent_memory(pillar_res)
    return {
        "status": "ok",
        "ticker": tk,
        "horizon": norm_horizon,
        "opportunity_score": pillar_res.opportunity_score,
        "boom_potential_score": pillar_res.boom_potential_score,
        "security_score": pillar_res.security_score,
        "confidence_level": pillar_res.confidence_level,
        "confidence_score": pillar_res.confidence_score,
        "data_coverage_pct": pillar_res.data_coverage_pct,
        "pillars": sanitize_public_api_payload(
            {k: v.model_dump() for k, v in pillar_res.pillars.items()}
        ),
        "pillar_scoring": sanitize_public_api_payload(pillar_res.model_dump()),
        "memoria_transparente": memoria,
        "a_favor": memoria["a_favor"],
        "riscos_premissas": memoria["riscos_premissas"],
    }


def compute_sector_trends(quant_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Agrega Tendência Setorial (Smart Money) a partir do universo analisado."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for q in quant_results:
        if q.get("status") != "ok":
            continue
        sec = q.get("sector") or "Outros"
        buckets.setdefault(sec, []).append(q)

    trends: dict[str, Any] = {}
    for sec, items in buckets.items():
        above_50 = 0
        valid_50 = 0
        above_200 = 0
        valid_200 = 0
        ret_3m_vals: list[float] = []
        vol_ratios: list[float] = []

        for q in items:
            p = q.get("price", {})
            ind = q.get("indicators", {})
            lp = p.get("last")
            s50 = ind.get("sma_50")
            s200 = ind.get("sma_200")
            if lp is not None and s50 is not None:
                valid_50 += 1
                if lp > s50:
                    above_50 += 1
            if lp is not None and s200 is not None:
                valid_200 += 1
                if lp > s200:
                    above_200 += 1
            if p.get("return_3m_pct") is not None:
                ret_3m_vals.append(float(p["return_3m_pct"]))
            if ind.get("volume_ratio_20_60") is not None:
                vol_ratios.append(float(ind["volume_ratio_20_60"]))

        pct_50 = round((above_50 / valid_50) * 100.0, 1) if valid_50 else 50.0
        pct_200 = round((above_200 / valid_200) * 100.0, 1) if valid_200 else 50.0
        avg_ret_3m = round(sum(ret_3m_vals) / len(ret_3m_vals), 2) if ret_3m_vals else None
        avg_vol_ratio = round(sum(vol_ratios) / len(vol_ratios), 2) if vol_ratios else 1.0

        if pct_50 >= 65 and (avg_ret_3m or 0) >= 2.0:
            trend_label = "Forte Fluxo Institucional"
        elif pct_50 >= 50:
            trend_label = "Construtiva"
        elif pct_50 >= 35:
            trend_label = "Neutra / Rotação"
        else:
            trend_label = "Fluxo de Distribuição Setorial"

        trends[sec] = {
            "sector": sec,
            "peer_count": len(items),
            "pct_above_sma50": pct_50,
            "pct_above_sma200": pct_200,
            "avg_return_3m_pct": avg_ret_3m,
            "avg_volume_ratio_20_60": avg_vol_ratio,
            "trend_label": trend_label,
        }

    return trends
