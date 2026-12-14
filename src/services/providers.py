"""Provedores de dados de preço com isolamento estrito.

- Cripto (`*-USD`): CoinGecko (preços/tokenomics) com backup yfinance. NUNCA Alpha Vantage.
- Tradicionais: yfinance (primário) -> Alpha Vantage (oficial de backup; também forex).
Chave Alpha Vantage via env `ALPHAVANTAGE_API_KEY`.
"""

from __future__ import annotations

import os
import time
from typing import Any

import pandas as pd
import requests

from src.services import is_crypto_symbol, safe_float

_CG_IDS = {
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "BNB": "binancecoin", "XRP": "ripple",
    "ADA": "cardano", "AVAX": "avalanche-2", "DOGE": "dogecoin", "LINK": "chainlink", "DOT": "polkadot",
    "MATIC": "polygon-ecosystem-token", "LTC": "litecoin", "BCH": "bitcoin-cash", "UNI": "uniswap", "ATOM": "cosmos",
}
_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_TTL = 900


def _yahoo_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"})
    return s


def _from_yfinance(ticker: str, years: int) -> pd.DataFrame | None:
    try:
        import yfinance as yf

        df = yf.Ticker(ticker, session=_yahoo_session()).history(period=f"{max(1, years)}y", auto_adjust=True)
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df[[c for c in ("Open", "High", "Low", "Close", "Volume") if c in df.columns]].dropna(subset=["Close"])
        df.index = pd.to_datetime(df.index).tz_localize(None)
        return df
    except Exception:
        return None


def _from_coingecko(ticker: str, years: int) -> pd.DataFrame | None:
    """Série de preços cripto — fonte EXCLUSIVA CoinGecko (plano Demo: até 365 dias)."""
    try:
        cg_id = _CG_IDS.get(ticker.replace("-USD", ""))
        if not cg_id:
            return None
        key = os.environ.get("COINGECKO_API_KEY", "").strip()
        headers = {"accept": "application/json"}
        if key:
            headers["x-cg-demo-api-key"] = key
        days = min(365, max(30, years * 365))
        r = requests.get(
            f"https://api.coingecko.com/api/v3/coins/{cg_id}/market_chart",
            params={"vs_currency": "usd", "days": days, "interval": "daily"},
            headers=headers,
            timeout=8,
        )
        if r.status_code != 200:
            return None
        js = r.json()
        prices = js.get("prices") or []
        vols = js.get("total_volumes") or []
        if len(prices) < 20:
            return None
        df = pd.DataFrame(prices, columns=["ts", "Close"])
        df["Volume"] = [v[1] for v in vols[: len(df)]] + [None] * max(0, len(df) - len(vols))
        df.index = pd.to_datetime(df["ts"], unit="ms").dt.normalize()
        df = df[~df.index.duplicated(keep="last")][["Close", "Volume"]]
        df["Open"] = df["High"] = df["Low"] = df["Close"]
        return df
    except Exception:
        return None


def _from_alphavantage(ticker: str) -> pd.DataFrame | None:
    """Backup oficial para ativos tradicionais (série diária)."""
    key = os.environ.get("ALPHAVANTAGE_API_KEY", "").strip()
    if not key:
        return None
    try:
        symbol = ticker
        r = requests.get(
            "https://www.alphavantage.co/query",
            params={"function": "TIME_SERIES_DAILY", "symbol": symbol, "outputsize": "full", "apikey": key},
            timeout=12,
        )
        ts = r.json().get("Time Series (Daily)")
        if not ts:
            return None
        df = pd.DataFrame.from_dict(ts, orient="index").rename(
            columns={"1. open": "Open", "2. high": "High", "3. low": "Low", "4. close": "Close", "5. volume": "Volume"}
        ).astype(float)
        df.index = pd.to_datetime(df.index)
        return df.sort_index()
    except Exception:
        return None


def get_price_history(ticker: str, years: int = 5) -> tuple[pd.DataFrame | None, str]:
    """Retorna (DataFrame OHLCV, nome da fonte). Cripto isolado do Alpha Vantage."""
    t = str(ticker or "").strip().upper()
    ck = f"{t}:{years}"
    hit = _CACHE.get(ck)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1], "cache"

    df, src = None, "indisponível"
    if is_crypto_symbol(t):
        df, src = _from_coingecko(t, years), "CoinGecko"
        if df is None or df.empty:
            df, src = _from_yfinance(t, years), "Yahoo Finance (backup)"
    else:
        df, src = _from_yfinance(t, years), "Yahoo Finance"
        if df is None or df.empty:
            df, src = _from_alphavantage(t), "Alpha Vantage (backup)"

    if df is None or df.empty:
        return None, "indisponível"
    _CACHE[ck] = (time.time(), df)
    return df, src


def get_forex_rate(pair: str = "EURUSD") -> dict[str, Any]:
    """Forex via Alpha Vantage (provedor oficial) com backup yfinance."""
    key = os.environ.get("ALPHAVANTAGE_API_KEY", "").strip()
    frm, to = pair[:3].upper(), pair[3:6].upper()
    if key:
        try:
            r = requests.get(
                "https://www.alphavantage.co/query",
                params={"function": "CURRENCY_EXCHANGE_RATE", "from_currency": frm, "to_currency": to, "apikey": key},
                timeout=8,
            )
            rate = safe_float((r.json().get("Realtime Currency Exchange Rate") or {}).get("5. Exchange Rate"), 4)
            if rate:
                return {"pair": f"{frm}/{to}", "rate": rate, "source": "Alpha Vantage"}
        except Exception:
            pass
    df = _from_yfinance(f"{frm}{to}=X", 1)
    if df is not None and not df.empty:
        return {"pair": f"{frm}/{to}", "rate": safe_float(df["Close"].iloc[-1], 4), "source": "Yahoo Finance (backup)"}
    return {"pair": f"{frm}/{to}", "rate": None, "source": "indisponível"}


def providers_status() -> dict[str, Any]:
    return {
        "crypto_prices": "CoinGecko (isolado; backup yfinance)",
        "traditional_prices": "yfinance (primário) -> Alpha Vantage (backup)",
        "alphavantage_configured": bool(os.environ.get("ALPHAVANTAGE_API_KEY", "").strip()),
        "fred_configured": bool(os.environ.get("FRED_API_KEY", "").strip()),
        "eia_configured": bool(os.environ.get("EIA_API_KEY", "").strip()),
    }
