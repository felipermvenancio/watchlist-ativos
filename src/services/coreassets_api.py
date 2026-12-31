"""CoreAssets Hybrid Public API Router (`src/services/coreassets_api.py`).

Exposes clean, 100% English REST endpoints for the CoreAssets React frontend:
  - GET /api/search?q={query}  : Ticker/name search across US stocks, US ETFs, and crypto.
  - GET /api/asset/{ticker}    : Live quote, 1M/6M/1Y/ALL series, key metrics,
                                 metric-driven Time-Horizon Analysis, Bull/Bear, and Key Risks.
  - GET /api/news/{ticker}     : 5–10 recent English news items prioritizing US financial
                                 and crypto sources with sentiment and 1-sentence takeaways.

Scope: US Stocks (S&P 500 & US equities), US ETFs, and Cryptocurrencies (USD).
B3 / Brazilian assets and BDRs are rejected cleanly.
All external calls are wrapped in try/except with structured non-None fallbacks.
"""

from __future__ import annotations

import asyncio
import email.utils
import math
import re
import time
from datetime import datetime, timezone
from typing import Any

import feedparser
import numpy as np
import requests
import yfinance as yf
from fastapi import APIRouter, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api", tags=["coreassets-public"])

# ---------------------------------------------------------------------------
# In-memory TTL caches (protects against upstream rate limits)
# ---------------------------------------------------------------------------
_ASSET_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_NEWS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SEARCH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

ASSET_TTL_SECONDS = 300
NEWS_TTL_SECONDS = 600
SEARCH_TTL_SECONDS = 300

# ---------------------------------------------------------------------------
# Known crypto symbols & curated US directory for instant search
# ---------------------------------------------------------------------------
KNOWN_CRYPTO_BASE = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "LINK", "DOGE", "ADA", "AVAX",
    "DOT", "UNI", "AAVE", "LTC", "BCH", "SHIB", "SUI", "TON", "HBAR",
    "NEAR", "ATOM", "APT", "ARB", "OP", "ICP", "FIL", "RENDER", "INJ",
}

US_ALLOWED_EXCHANGES = {
    "NMS", "NYQ", "NGM", "NCM", "PCX", "BTS", "ASE", "CCC", "NAS", "NYSE", "ARCA",
}

BR_TICKER_RE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
US_SYMBOL_RE = re.compile(r"^[A-Z]{1,6}(-[A-Z]{1,4})?$")

CURATED_DIRECTORY: list[dict[str, str]] = [
    # US Stocks (S&P 500 leaders)
    {"ticker": "NVDA", "name": "NVIDIA Corporation", "category": "US Stock", "sector": "Semiconductors", "exchange": "NASDAQ"},
    {"ticker": "AAPL", "name": "Apple Inc.", "category": "US Stock", "sector": "Technology", "exchange": "NASDAQ"},
    {"ticker": "MSFT", "name": "Microsoft Corporation", "category": "US Stock", "sector": "Software & Cloud", "exchange": "NASDAQ"},
    {"ticker": "AMZN", "name": "Amazon.com, Inc.", "category": "US Stock", "sector": "Consumer & Cloud", "exchange": "NASDAQ"},
    {"ticker": "GOOGL", "name": "Alphabet Inc.", "category": "US Stock", "sector": "Communication Services", "exchange": "NASDAQ"},
    {"ticker": "META", "name": "Meta Platforms, Inc.", "category": "US Stock", "sector": "Communication Services", "exchange": "NASDAQ"},
    {"ticker": "TSLA", "name": "Tesla, Inc.", "category": "US Stock", "sector": "Automotive & Energy", "exchange": "NASDAQ"},
    {"ticker": "BRK-B", "name": "Berkshire Hathaway Inc.", "category": "US Stock", "sector": "Financials", "exchange": "NYSE"},
    {"ticker": "JPM", "name": "JPMorgan Chase & Co.", "category": "US Stock", "sector": "Financials", "exchange": "NYSE"},
    {"ticker": "V", "name": "Visa Inc.", "category": "US Stock", "sector": "Payments", "exchange": "NYSE"},
    {"ticker": "LLY", "name": "Eli Lilly and Company", "category": "US Stock", "sector": "Health Care", "exchange": "NYSE"},
    {"ticker": "AVGO", "name": "Broadcom Inc.", "category": "US Stock", "sector": "Semiconductors", "exchange": "NASDAQ"},
    {"ticker": "AMD", "name": "Advanced Micro Devices, Inc.", "category": "US Stock", "sector": "Semiconductors", "exchange": "NASDAQ"},
    {"ticker": "NFLX", "name": "Netflix, Inc.", "category": "US Stock", "sector": "Streaming Media", "exchange": "NASDAQ"},
    {"ticker": "COST", "name": "Costco Wholesale Corporation", "category": "US Stock", "sector": "Consumer Staples", "exchange": "NASDAQ"},
    {"ticker": "XOM", "name": "Exxon Mobil Corporation", "category": "US Stock", "sector": "Energy", "exchange": "NYSE"},
    {"ticker": "UNH", "name": "UnitedHealth Group Incorporated", "category": "US Stock", "sector": "Health Care", "exchange": "NYSE"},
    {"ticker": "HD", "name": "The Home Depot, Inc.", "category": "US Stock", "sector": "Consumer Discretionary", "exchange": "NYSE"},
    {"ticker": "MA", "name": "Mastercard Incorporated", "category": "US Stock", "sector": "Payments", "exchange": "NYSE"},
    {"ticker": "WMT", "name": "Walmart Inc.", "category": "US Stock", "sector": "Consumer Staples", "exchange": "NYSE"},
    {"ticker": "PG", "name": "The Procter & Gamble Company", "category": "US Stock", "sector": "Consumer Staples", "exchange": "NYSE"},
    {"ticker": "ORCL", "name": "Oracle Corporation", "category": "US Stock", "sector": "Enterprise Software", "exchange": "NYSE"},
    {"ticker": "CRM", "name": "Salesforce, Inc.", "category": "US Stock", "sector": "Enterprise Software", "exchange": "NYSE"},
    {"ticker": "PLTR", "name": "Palantir Technologies Inc.", "category": "US Stock", "sector": "AI & Data Software", "exchange": "NASDAQ"},
    {"ticker": "DIS", "name": "The Walt Disney Company", "category": "US Stock", "sector": "Entertainment", "exchange": "NYSE"},
    {"ticker": "KO", "name": "The Coca-Cola Company", "category": "US Stock", "sector": "Consumer Staples", "exchange": "NYSE"},
    {"ticker": "PEP", "name": "PepsiCo, Inc.", "category": "US Stock", "sector": "Consumer Staples", "exchange": "NASDAQ"},
    {"ticker": "BAC", "name": "Bank of America Corporation", "category": "US Stock", "sector": "Financials", "exchange": "NYSE"},
    {"ticker": "GS", "name": "The Goldman Sachs Group, Inc.", "category": "US Stock", "sector": "Financials", "exchange": "NYSE"},
    {"ticker": "CVX", "name": "Chevron Corporation", "category": "US Stock", "sector": "Energy", "exchange": "NYSE"},
    # US ETFs
    {"ticker": "SPY", "name": "SPDR S&P 500 ETF Trust", "category": "US ETF", "sector": "Broad Market · S&P 500", "exchange": "NYSE ARCA"},
    {"ticker": "QQQ", "name": "Invesco QQQ Trust", "category": "US ETF", "sector": "Nasdaq-100 Growth", "exchange": "NASDAQ"},
    {"ticker": "VOO", "name": "Vanguard S&P 500 ETF", "category": "US ETF", "sector": "Broad Market · S&P 500", "exchange": "NYSE ARCA"},
    {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "category": "US ETF", "sector": "Total US Equity", "exchange": "NYSE ARCA"},
    {"ticker": "SCHD", "name": "Schwab US Dividend Equity ETF", "category": "US ETF", "sector": "Dividend Value", "exchange": "NYSE ARCA"},
    {"ticker": "IWM", "name": "iShares Russell 2000 ETF", "category": "US ETF", "sector": "US Small-Cap", "exchange": "NYSE ARCA"},
    {"ticker": "XLK", "name": "Technology Select Sector SPDR Fund", "category": "US ETF", "sector": "US Technology Sector", "exchange": "NYSE ARCA"},
    {"ticker": "TLT", "name": "iShares 20+ Year Treasury Bond ETF", "category": "US ETF", "sector": "Long-Term US Treasuries", "exchange": "NASDAQ"},
    {"ticker": "SOXX", "name": "iShares Semiconductor ETF", "category": "US ETF", "sector": "Semiconductors", "exchange": "NASDAQ"},
    {"ticker": "DIA", "name": "SPDR Dow Jones Industrial Average ETF", "category": "US ETF", "sector": "US Large-Cap Value", "exchange": "NYSE ARCA"},
    # Cryptocurrencies
    {"ticker": "BTC", "name": "Bitcoin", "category": "Crypto", "sector": "Digital Store of Value · L1", "exchange": "USD Spot"},
    {"ticker": "ETH", "name": "Ethereum", "category": "Crypto", "sector": "Smart Contract Settlement · L1", "exchange": "USD Spot"},
    {"ticker": "SOL", "name": "Solana", "category": "Crypto", "sector": "High-Throughput L1", "exchange": "USD Spot"},
    {"ticker": "BNB", "name": "BNB", "category": "Crypto", "sector": "Exchange & Smart Chain Ecosystem", "exchange": "USD Spot"},
    {"ticker": "XRP", "name": "XRP", "category": "Crypto", "sector": "Cross-Border Settlement", "exchange": "USD Spot"},
    {"ticker": "LINK", "name": "Chainlink", "category": "Crypto", "sector": "Decentralized Oracles & CCIP", "exchange": "USD Spot"},
    {"ticker": "DOGE", "name": "Dogecoin", "category": "Crypto", "sector": "Digital Currency", "exchange": "USD Spot"},
    {"ticker": "ADA", "name": "Cardano", "category": "Crypto", "sector": "Proof-of-Stake L1", "exchange": "USD Spot"},
    {"ticker": "AVAX", "name": "Avalanche", "category": "Crypto", "sector": "Subnet Smart Contract L1", "exchange": "USD Spot"},
]

PREFERRED_US_SOURCES = [
    "reuters",
    "bloomberg",
    "cnbc",
    "marketwatch",
    "wall street journal",
    "wsj",
    "barron",
    "financial times",
    "yahoo finance",
    "coindesk",
    "the block",
    "decrypt",
    "associated press",
    "investopedia",
    "investor's business daily",
]

BULLISH_WORDS = re.compile(
    r"\b(surge|surges|soar|soars|rally|rallies|beat|beats|record|upgrade|upgrades|outperform|"
    r"growth|inflow|inflows|breakout|boom|bullish|raises guidance|accelerates|expands|"
    r"buyback|dividend hike|approval|approved|partnership|milestone|tops estimates)\b",
    re.I,
)
BEARISH_WORDS = re.compile(
    r"\b(drop|drops|plunge|plunges|slump|slumps|miss|misses|downgrade|downgrades|lawsuit|"
    r"probe|investigation|antitrust|tariff|tariffs|cut|cuts|outflow|outflows|bearish|"
    r"warning|warns|recall|delay|delays|decline|declines|pressure|layoffs|secures less|"
    r"risk|headwind|headwinds|selloff|sell-off|falls|tumbles|weak)\b",
    re.I,
)
OPINION_FILTER = re.compile(
    r"\b(sponsored|press release|paid post|promoted)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            return default
        return num
    except (TypeError, ValueError):
        return default


def _is_brazilian_ticker(raw: str) -> bool:
    t = raw.strip().upper()
    if t.endswith(".SA"):
        return True
    if BR_TICKER_RE.match(t) and t not in KNOWN_CRYPTO_BASE:
        return True
    return False


def _normalize_symbol(raw_ticker: str) -> tuple[str, str, bool]:
    """Return (display_ticker, yfinance_symbol, is_crypto)."""
    cleaned = str(raw_ticker or "").strip().upper().replace(".", "-")
    if cleaned.endswith("-USD"):
        base = cleaned[:-4]
        return base, cleaned, True
    if cleaned in KNOWN_CRYPTO_BASE:
        return cleaned, f"{cleaned}-USD", True
    return cleaned, cleaned, False


def _format_compact_usd(value: float) -> str:
    if value <= 0:
        return "N/A"
    if value >= 1_000_000_000_000:
        return f"${value / 1_000_000_000_000:.2f}T"
    if value >= 1_000_000_000:
        return f"${value / 1_000_000_000:.1f}B"
    if value >= 1_000_000:
        return f"${value / 1_000_000:.1f}M"
    return f"${value:,.0f}"


def _format_price_short(value: float) -> str:
    if value >= 1000:
        return f"${value / 1000:.1f}k"
    if value >= 10:
        return f"${value:.1f}"
    return f"${value:.2f}"


def _classify_sentiment(text: str) -> str:
    bull_hits = len(BULLISH_WORDS.findall(text))
    bear_hits = len(BEARISH_WORDS.findall(text))
    if bull_hits > bear_hits:
        return "bullish"
    if bear_hits > bull_hits:
        return "bearish"
    return "neutral"


def _source_priority(source_name: str) -> int:
    lower = source_name.lower()
    for idx, preferred in enumerate(PREFERRED_US_SOURCES):
        if preferred in lower:
            return idx
    return 99


def _format_relative_date(raw_date: Any) -> str:
    if not raw_date:
        return "Recent"
    dt: datetime | None = None
    if isinstance(raw_date, (int, float)) and raw_date > 0:
        try:
            dt = datetime.fromtimestamp(float(raw_date), tz=timezone.utc)
        except Exception:
            dt = None
    elif isinstance(raw_date, str):
        text = raw_date.strip()
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except Exception:
            try:
                parsed = email.utils.parsedate_to_datetime(text)
                dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except Exception:
                dt = None
    if dt is None:
        return "Recent"
    now = datetime.now(timezone.utc)
    delta_sec = max(0, int((now - dt.astimezone(timezone.utc)).total_seconds()))
    if delta_sec < 3600:
        mins = max(1, delta_sec // 60)
        return f"{mins}m ago"
    if delta_sec < 86400:
        return f"{delta_sec // 3600}h ago"
    days = delta_sec // 86400
    if days <= 14:
        return f"{days}d ago"
    return dt.strftime("%b %d, %Y")


def _clean_one_sentence(raw_summary: str, headline: str, source: str, sentiment: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", str(raw_summary or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) >= 30 and cleaned.lower() != headline.lower():
        first_sentence = re.split(r"(?<=[.!?])\s+", cleaned)[0]
        if len(first_sentence) > 190:
            first_sentence = first_sentence[:187].rstrip() + "..."
        return first_sentence
    if sentiment == "bullish":
        return f"{source} highlights constructive momentum or fundamental catalysts supporting investor sentiment."
    if sentiment == "bearish":
        return f"{source} flags near-term headwinds or valuation pressure worth monitoring."
    return f"{source} reports a market update that keeps the near-term outlook balanced."


def _downsample_series(df: Any, max_points: int, label_fmt: str) -> list[dict[str, Any]]:
    if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
        return []
    closes = df["Close"].dropna()
    if len(closes) == 0:
        return []
    total = len(closes)
    if total > max_points:
        indices = np.linspace(0, total - 1, max_points, dtype=int)
        closes = closes.iloc[indices]
    points: list[dict[str, Any]] = []
    n = len(closes)
    for idx, (ts, val) in enumerate(closes.items()):
        price = round(_safe_float(val), 2)
        if price <= 0:
            continue
        if idx == n - 1:
            label = "Today"
        else:
            try:
                label = ts.strftime(label_fmt)
            except Exception:
                label = str(ts)[:10]
        points.append({"date": label, "price": price})
    return points


# ---------------------------------------------------------------------------
# Search Implementation
# ---------------------------------------------------------------------------
def _search_assets_sync(query: str) -> dict[str, Any]:
    q = str(query or "").strip()
    q_upper = q.upper()
    cache_key = q_upper
    hit = _SEARCH_CACHE.get(cache_key)
    if hit and time.time() - hit[0] < SEARCH_TTL_SECONDS:
        return hit[1]

    # 1. Instant matches from curated US directory
    results: list[dict[str, str]] = []
    seen: set[str] = set()

    if not q:
        for item in CURATED_DIRECTORY[:12]:
            results.append(dict(item))
            seen.add(item["ticker"])
        payload = {"status": "ok", "source": "live", "query": q, "results": results}
        _SEARCH_CACHE[cache_key] = (time.time(), payload)
        return payload

    for item in CURATED_DIRECTORY:
        if q_upper in item["ticker"].upper() or q_upper in item["name"].upper() or q_upper in item["sector"].upper():
            results.append(dict(item))
            seen.add(item["ticker"])

    # Prioritize exact ticker or prefix matches first
    results.sort(
        key=lambda r: (
            0 if r["ticker"].upper() == q_upper else 1 if r["ticker"].upper().startswith(q_upper) else 2,
            r["ticker"],
        )
    )

    # 2. Live Yahoo Finance global search filtered strictly to US Stocks, US ETFs, and USD Crypto
    try:
        resp = requests.get(
            "https://query2.finance.yahoo.com/v1/finance/search",
            params={"q": q, "quotesCount": 14, "newsCount": 0, "enableFuzzyQuery": "true"},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CoreAssets/1.0"},
            timeout=3.5,
        )
        if resp.status_code == 200:
            quotes = resp.json().get("quotes", [])
            for qt in quotes:
                raw_sym = str(qt.get("symbol") or "").strip().upper()
                qtype = str(qt.get("quoteType") or "").upper()
                exch = str(qt.get("exchange") or "").upper()
                if not raw_sym or _is_brazilian_ticker(raw_sym):
                    continue
                if qtype not in {"EQUITY", "ETF", "CRYPTOCURRENCY"}:
                    continue

                if qtype == "CRYPTOCURRENCY":
                    if not raw_sym.endswith("-USD"):
                        continue
                    display_sym = raw_sym[:-4]
                    category = "Crypto"
                    exchange = "USD Spot"
                else:
                    if "." in raw_sym:
                        continue
                    if exch and exch not in US_ALLOWED_EXCHANGES:
                        continue
                    if not US_SYMBOL_RE.match(raw_sym):
                        continue
                    display_sym = raw_sym
                    category = "US ETF" if qtype == "ETF" else "US Stock"
                    exchange = str(qt.get("exchDisp") or exch or "US Market")

                if display_sym in seen:
                    continue
                name = str(qt.get("longname") or qt.get("shortname") or display_sym).strip()
                sector = str(qt.get("sectorDisp") or qt.get("sector") or ("Digital Asset" if category == "Crypto" else "US Market")).strip()
                results.append(
                    {
                        "ticker": display_sym,
                        "name": name,
                        "category": category,
                        "sector": sector,
                        "exchange": exchange,
                    }
                )
                seen.add(display_sym)
                if len(results) >= 12:
                    break
    except Exception:
        pass

    payload = {
        "status": "ok",
        "source": "live",
        "query": q,
        "results": results[:12],
    }
    _SEARCH_CACHE[cache_key] = (time.time(), payload)
    return payload


# ---------------------------------------------------------------------------
# Live Asset Profile + Computed Metric-Driven Time-Horizon Analysis
# ---------------------------------------------------------------------------
def _build_live_asset_sync(raw_ticker: str) -> tuple[int, dict[str, Any]]:
    if _is_brazilian_ticker(raw_ticker):
        return (
            400,
            {
                "status": "error",
                "error": "CoreAssets covers US Stocks (S&P 500), US ETFs, and USD Cryptocurrencies only. Brazilian B3/BDR tickers are out of scope.",
            },
        )

    display_ticker, yf_symbol, is_crypto = _normalize_symbol(raw_ticker)
    if not display_ticker:
        return (400, {"status": "error", "error": "Please provide a valid US ticker symbol."})

    hit = _ASSET_CACHE.get(display_ticker)
    if hit and time.time() - hit[0] < ASSET_TTL_SECONDS:
        return (200, hit[1])

    try:
        tk = yf.Ticker(yf_symbol)
        hist_1y = tk.history(period="1y", interval="1d", auto_adjust=True)
        if hist_1y is None or hist_1y.empty:
            return (
                404,
                {
                    "status": "error",
                    "error": f"No live US market data found for ticker '{display_ticker}'.",
                },
            )

        try:
            hist_5y = tk.history(period="5y", interval="1wk", auto_adjust=True)
        except Exception:
            hist_5y = hist_1y

        info: dict[str, Any] = {}
        try:
            raw_info = tk.info
            if isinstance(raw_info, dict):
                info = raw_info
        except Exception:
            info = {}

        closes_1y = hist_1y["Close"].dropna()
        current_price = round(_safe_float(closes_1y.iloc[-1]), 2)
        prev_close = round(_safe_float(closes_1y.iloc[-2] if len(closes_1y) >= 2 else current_price), 2)
        daily_change_dollars = round(current_price - prev_close, 2)
        daily_change_pct = round((daily_change_dollars / prev_close) * 100, 2) if prev_close > 0 else 0.0

        # Quote type & category
        quote_type = str(info.get("quoteType") or "").upper()
        if is_crypto or quote_type == "CRYPTOCURRENCY":
            category = "Crypto"
        elif quote_type == "ETF":
            category = "US ETF"
        else:
            category = "US Stock"

        name = str(info.get("longName") or info.get("shortName") or display_ticker).strip()
        # Clean "- USD" suffix on crypto names if present
        if category == "Crypto" and name.upper().endswith(" USD"):
            name = name[:-4].strip()
        sector = str(
            info.get("sector")
            or info.get("category")
            or ("Digital Asset · USD" if category == "Crypto" else "US Equity Market")
        ).strip()

        raw_desc = str(info.get("longBusinessSummary") or "").strip()
        if raw_desc:
            sentences = re.split(r"(?<=[.!?])\s+", raw_desc)
            description = " ".join(sentences[:2])
            if len(description) > 260:
                description = description[:257].rstrip() + "..."
        else:
            description = f"Live market profile for {name} ({display_ticker}) in USD."

        # Historical series across 1M, 6M, 1Y, ALL
        hist_1m = hist_1y.tail(22)
        hist_6m = hist_1y.tail(126)
        series_1m = _downsample_series(hist_1m, 22, "%b %d")
        series_6m = _downsample_series(hist_6m, 28, "%b %d")
        series_1y = _downsample_series(hist_1y, 38, "%b '%y")
        series_all = _downsample_series(hist_5y if hist_5y is not None and not hist_5y.empty else hist_1y, 48, "%b '%y")

        def _series_return(series: list[dict[str, Any]]) -> float:
            if len(series) < 2 or series[0]["price"] <= 0:
                return 0.0
            return round((series[-1]["price"] / series[0]["price"]) - 1.0, 4)

        timeframe_returns = {
            "1M": _series_return(series_1m),
            "6M": _series_return(series_6m),
            "1Y": _series_return(series_1y),
            "ALL": _series_return(series_all),
        }

        # YTD return
        current_year = datetime.now(timezone.utc).year
        ytd_return_pct = 0.0
        try:
            ytd_slice = closes_1y[closes_1y.index.year == current_year]
            if len(ytd_slice) >= 2 and float(ytd_slice.iloc[0]) > 0:
                ytd_return_pct = round(((float(ytd_slice.iloc[-1]) / float(ytd_slice.iloc[0])) - 1.0) * 100, 2)
            else:
                ytd_return_pct = round(timeframe_returns["1Y"] * 100, 2)
        except Exception:
            ytd_return_pct = round(timeframe_returns["1Y"] * 100, 2)

        # Realized annualized volatility & technicals
        daily_returns = closes_1y.pct_change().dropna()
        trading_days = 365 if category == "Crypto" else 252
        realized_vol = _safe_float(daily_returns.std() * math.sqrt(trading_days), 0.24)
        annual_volatility = round(max(0.10, min(0.95, realized_vol)), 4)

        sma50 = _safe_float(closes_1y.tail(50).mean(), current_price)
        sma200 = _safe_float(closes_1y.tail(200).mean(), current_price)
        high_52w = round(_safe_float(info.get("fiftyTwoWeekHigh") or closes_1y.max(), current_price), 2)
        low_52w = round(_safe_float(info.get("fiftyTwoWeekLow") or closes_1y.min(), current_price), 2)
        dist_from_high_pct = ((current_price - high_52w) / high_52w) * 100 if high_52w > 0 else 0.0
        above_sma50 = current_price >= sma50
        above_sma200 = current_price >= sma200

        # Expected annualized return estimate for DCA simulator (clamped sensibly)
        all_ret = timeframe_returns["ALL"]
        if len(series_all) >= 12 and all_ret > -0.7:
            approx_years = max(1.0, len(hist_5y) / 52.0) if hist_5y is not None and not hist_5y.empty else 1.0
            raw_cagr = math.pow(1.0 + all_ret, 1.0 / approx_years) - 1.0
        else:
            raw_cagr = 0.16 if category == "Crypto" else 0.095 if category == "US ETF" else 0.11

        default_min = 0.12 if category == "Crypto" else 0.06
        default_max = 0.22 if category == "Crypto" else 0.165
        expected_annual_return = round(max(default_min, min(default_max, raw_cagr * 0.7 + 0.03)), 4)

        # Fundamentals
        market_cap_num = _safe_float(info.get("marketCap") or info.get("totalAssets"), 0.0)
        market_cap_str = _format_compact_usd(market_cap_num)
        if category == "US ETF" and market_cap_str != "N/A":
            market_cap_str = f"{market_cap_str} AUM"

        forward_pe = _safe_float(info.get("forwardPE"), 0.0)
        trailing_pe = _safe_float(info.get("trailingPE"), 0.0)
        pe_value = forward_pe if forward_pe > 0 else trailing_pe
        beta = round(_safe_float(info.get("beta") or info.get("beta3Year"), 2.0 if category == "Crypto" else 1.0), 2)
        if beta <= 0:
            beta = 2.0 if category == "Crypto" else 1.0

        raw_div = _safe_float(info.get("dividendYield") or info.get("yield"), 0.0)
        # yfinance sometimes returns dividendYield as percentage (e.g. 1.24) or decimal (0.0124)
        div_decimal = raw_div / 100.0 if raw_div > 0.25 else raw_div
        div_decimal = max(0.0, min(0.18, div_decimal))

        expense_ratio = _safe_float(info.get("annualReportExpenseRatio") or info.get("netExpenseRatio"), 0.0)
        if expense_ratio > 5:
            expense_ratio = expense_ratio / 100.0

        gross_margin = _safe_float(info.get("grossMargins"), 0.0)
        profit_margin = _safe_float(info.get("profitMargins"), 0.0)
        rev_growth = _safe_float(info.get("revenueGrowth"), 0.0)

        # Build 6 Educational Metrics
        metrics: list[dict[str, str]] = [
            {
                "label": "Assets (AUM)" if category == "US ETF" else "Market Cap",
                "value": market_cap_str,
                "sublabel": category,
                "tooltip": (
                    "Total assets under management inside this ETF. Larger funds typically offer tighter spreads and lower tracking error."
                    if category == "US ETF"
                    else "Total market value of all outstanding shares or circulating coins. Larger caps generally provide deeper liquidity."
                ),
            },
            {
                "label": "Expense Ratio" if category == "US ETF" else ("Annual Volatility" if category == "Crypto" else "P/E Ratio"),
                "value": (
                    f"{expense_ratio * 100:.2f}%" if category == "US ETF" and expense_ratio > 0 else
                    f"{annual_volatility * 100:.1f}%" if category == "Crypto" else
                    (f"{pe_value:.1f}x" if pe_value > 0 else "N/A")
                ),
                "sublabel": (
                    "Annual Fund Fee" if category == "US ETF" else
                    "Realized 1Y Vol" if category == "Crypto" else
                    ("Forward P/E" if forward_pe > 0 else "Trailing P/E")
                ),
                "tooltip": (
                    "Annual fee deducted from fund assets. Lower expense ratios preserve more compounding over 10–30 year horizons."
                    if category == "US ETF"
                    else "Annualized standard deviation of daily returns. Higher volatility implies wider Bear-to-Bull dispersion."
                    if category == "Crypto"
                    else "Price-to-Earnings ratio: how much investors pay for $1 of annual profit. Higher values imply stronger growth expectations."
                ),
            },
            {
                "label": "Beta",
                "value": f"{beta:.2f}",
                "sublabel": "High Swing" if beta >= 1.35 else ("Defensive" if beta <= 0.85 else "Market-Like"),
                "tooltip": "Measures price sensitivity versus the S&P 500 (1.00). Above 1.0 means larger swings than the broader market; below 1.0 is steadier.",
            },
            {
                "label": "Dividend Yield" if category != "Crypto" else "1Y Return",
                "value": (
                    f"{div_decimal * 100:.2f}%" if category != "Crypto"
                    else f"{timeframe_returns['1Y'] * 100:+.1f}%"
                ),
                "sublabel": "Annual Cash Yield" if category != "Crypto" else "Trailing 12M",
                "tooltip": (
                    "Annual cash dividend divided by share price. Reinvesting dividends accelerates long-term DCA compounding."
                    if category != "Crypto"
                    else "Total USD percentage change over the trailing 12 months."
                ),
            },
            {
                "label": "YTD Return",
                "value": f"{ytd_return_pct:+.1f}%",
                "sublabel": "Year-to-Date",
                "tooltip": "Cumulative USD percentage performance since the first trading session of the current calendar year.",
            },
            {
                "label": "52W Range",
                "value": f"{_format_price_short(low_52w)} – {_format_price_short(high_52w)}",
                "sublabel": f"{dist_from_high_pct:.1f}% vs High",
                "tooltip": "Lowest and highest trading prices over the past 52 weeks, framing where current price sits relative to recent extremes.",
            },
        ]

        # Computed Time-Horizon Analysis (NO repeated numeric scores — qualitative stances + metric-driven drivers)
        if above_sma50 and above_sma200 and annual_volatility < 0.35:
            st_stance, st_tone = "Constructive · Uptrend", "bullish"
        elif not above_sma50 and dist_from_high_pct <= -15:
            st_stance, st_tone = "Cautious · Pullback", "bearish"
        elif annual_volatility >= 0.45:
            st_stance, st_tone = "Volatile · Momentum-Driven", "neutral"
        else:
            st_stance, st_tone = "Neutral · Consolidating", "neutral"

        st_drivers = [
            f"Trading {'above' if above_sma50 else 'below'} its 50-day moving average ({_format_price_short(sma50)}) and {abs(dist_from_high_pct):.1f}% below its 52-week high ({_format_price_short(high_52w)}).",
            f"Realized 1-year annualized volatility sits at {annual_volatility * 100:.1f}% with a beta of {beta:.2f}, framing expected short-term swing amplitude.",
            f"Year-to-date performance is {ytd_return_pct:+.1f}% with 1-month momentum at {timeframe_returns['1M'] * 100:+.1f}%.",
        ]

        if category == "US ETF":
            mt_stance, mt_tone = "Constructive · Diversified", "bullish"
            mt_drivers = [
                f"Broad {sector} exposure reduces single-company earnings shock risk across 1–5 year business cycles.",
                f"Trailing 1-year return of {timeframe_returns['1Y'] * 100:+.1f}% and {div_decimal * 100:.2f}% yield support steady reinvestment.",
                f"Fund cost efficiency ({f'{expense_ratio * 100:.2f}% expense ratio' if expense_ratio > 0 else 'passive index structure'}) limits long-term fee drag.",
            ]
        elif category == "Crypto":
            mt_stance, mt_tone = "Asymmetric · High Dispersion", "neutral"
            mt_drivers = [
                f"52-week range ({_format_price_short(low_52w)} to {_format_price_short(high_52w)}) highlights wide liquidity cycles that favor staged DCA over lump-sum timing.",
                f"Market capitalization of {market_cap_str} reflects current institutional and exchange liquidity depth.",
                f"Realized volatility ({annual_volatility * 100:.1f}%) requires disciplined position sizing alongside core equity holdings.",
            ]
        else:
            if rev_growth >= 0.10 or profit_margin >= 0.18:
                mt_stance, mt_tone = "Constructive", "bullish"
            elif pe_value > 45:
                mt_stance, mt_tone = "Selective · Valuation-Sensitive", "neutral"
            else:
                mt_stance, mt_tone = "Balanced · Execution-Dependent", "neutral"
            mt_drivers = [
                (
                    f"Valuation trades around {pe_value:.1f}x P/E, requiring sustained earnings execution to defend multiples."
                    if pe_value > 0
                    else f"Valuation rests primarily on top-line expansion and cash-flow durability within {sector}."
                ),
                (
                    f"Operating profitability ({profit_margin * 100:.1f}% net margin; {gross_margin * 100:.1f}% gross margin) anchors internal compounding."
                    if profit_margin > 0
                    else f"Market cap of {market_cap_str} positions {display_ticker} within the {sector} competitive landscape."
                ),
                (
                    f"Reported year-over-year revenue growth of {rev_growth * 100:+.1f}% sets the fundamental pace over a 1–5 year horizon."
                    if rev_growth != 0
                    else f"Position relative to the 200-day trend ({_format_price_short(sma200)}) reflects institutional accumulation sentiment."
                ),
            ]

        if category == "US ETF" and beta <= 1.25:
            lt_stance, lt_tone = "Core Foundation", "bullish"
        elif category == "Crypto":
            lt_stance, lt_tone = "High-Risk Satellite", "neutral"
        elif market_cap_num >= 100_000_000_000 and profit_margin >= 0.12:
            lt_stance, lt_tone = "Core Compounder", "bullish"
        else:
            lt_stance, lt_tone = "Long-Term Growth · Cyclical", "bullish" if timeframe_returns["ALL"] > 0 else "neutral"

        lt_drivers = [
            f"Multi-year trajectory ({timeframe_returns['ALL'] * 100:+.1f}% over the displayed long-term window) demonstrates how compounding rewards multi-year holding discipline.",
            f"Systematic monthly Dollar-Cost Averaging helps smooth {annual_volatility * 100:.1f}% annualized volatility across market cycles.",
            (
                f"Reinvesting the {div_decimal * 100:.2f}% annual cash yield adds a secondary compounding layer over 10–30 year horizons."
                if div_decimal >= 0.005
                else f"Long-term upside depends on durable competitive moat expansion and disciplined capital allocation within {sector}."
            ),
        ]

        # Bull / Bear / Key Risks derived from live metrics
        bull_case = [
            f"Multi-year return track record ({timeframe_returns['ALL'] * 100:+.1f}% over the long-term window) reflects resilient investor demand.",
            (
                f"Healthy profitability ({profit_margin * 100:.1f}% net margin) provides internal cash flow to fund growth or capital returns."
                if profit_margin >= 0.10
                else f"Established market presence ({market_cap_str}) ensures deep USD liquidity for systematic accumulation."
            ),
            (
                f"Trading above its 200-day moving average ({_format_price_short(sma200)}) confirms constructive primary trend structure."
                if above_sma200
                else f"Pullback of {abs(dist_from_high_pct):.1f}% below 52-week highs improves long-term entry asymmetry for patient DCA buyers."
            ),
        ]

        bear_case = [
            (
                f"Elevated valuation ({pe_value:.1f}x P/E) creates multiple-compression risk if growth decelerates."
                if pe_value >= 28
                else f"Macro slowdowns or sector rotation in {sector} could weigh on near-term price multiples."
            ),
            f"Annualized volatility of {annual_volatility * 100:.1f}% (Beta {beta:.2f}) exposes holders to sharp peak-to-trough drawdowns.",
            (
                f"Trading below its 50-day average ({_format_price_short(sma50)}) signals near-term technical overhead resistance."
                if not above_sma50
                else f"Strong recent momentum ({timeframe_returns['1Y'] * 100:+.1f}% over 1Y) raises the likelihood of periodic 10–20% consolidations."
            ),
        ]

        key_risks = [
            {
                "title": "Volatility & Drawdown Exposure",
                "severity": "High" if annual_volatility >= 0.40 else ("Elevated" if annual_volatility >= 0.22 else "Moderate"),
                "detail": f"Realized annualized volatility of {annual_volatility * 100:.1f}% means interim pullbacks can be steep without disciplined position sizing.",
            },
            {
                "title": "Valuation & Macro Rate Sensitivity",
                "severity": "Elevated" if (pe_value >= 30 or beta >= 1.25) else "Moderate",
                "detail": f"With a beta of {beta:.2f}, shifts in US Treasury yields and Federal Reserve policy directly impact near-term returns.",
            },
            {
                "title": f"{sector} Cycle Risk",
                "severity": "Elevated" if category == "Crypto" else "Moderate",
                "detail": f"Performance remains closely tied to sentiment, capital flows, and competitive dynamics within {sector}.",
            },
        ]

        payload: dict[str, Any] = {
            "status": "ok",
            "source": "live",
            "asset": {
                "ticker": display_ticker,
                "name": name,
                "category": category,
                "sector": sector,
                "price": current_price,
                "dailyChangeDollars": daily_change_dollars,
                "dailyChangePercent": daily_change_pct,
                "expectedAnnualReturn": expected_annual_return,
                "annualVolatility": annual_volatility,
                "dividendYield": round(div_decimal, 4),
                "beta": beta,
                "marketCap": market_cap_str,
                "fiftyTwoWeekLow": low_52w,
                "fiftyTwoWeekHigh": high_52w,
                "ytdReturnPercent": ytd_return_pct,
                "description": description,
                "metrics": metrics,
                "horizons": {
                    "shortTerm": {
                        "horizonLabel": "Short-Term",
                        "windowLabel": "0–1Y",
                        "stance": st_stance,
                        "tone": st_tone,
                        "drivers": st_drivers,
                    },
                    "mediumTerm": {
                        "horizonLabel": "Medium-Term",
                        "windowLabel": "1–5Y",
                        "stance": mt_stance,
                        "tone": mt_tone,
                        "drivers": mt_drivers,
                    },
                    "longTerm": {
                        "horizonLabel": "Long-Term",
                        "windowLabel": "5Y+",
                        "stance": lt_stance,
                        "tone": lt_tone,
                        "drivers": lt_drivers,
                    },
                },
                "bullCase": bull_case,
                "bearCase": bear_case,
                "keyRisks": key_risks,
                "priceHistory": {
                    "1M": series_1m,
                    "6M": series_6m,
                    "1Y": series_1y,
                    "ALL": series_all,
                },
                "timeframeReturns": timeframe_returns,
            },
        }

        _ASSET_CACHE[display_ticker] = (time.time(), payload)
        return (200, payload)

    except Exception as exc:
        return (
            503,
            {
                "status": "error",
                "error": f"Live market provider temporarily unavailable ({exc.__class__.__name__}).",
            },
        )


# ---------------------------------------------------------------------------
# Live US-Sourced News Implementation
# ---------------------------------------------------------------------------
def _fetch_live_news_sync(raw_ticker: str, limit: int = 8) -> dict[str, Any]:
    if _is_brazilian_ticker(raw_ticker):
        return {
            "status": "error",
            "source": "live",
            "ticker": raw_ticker.upper(),
            "news": [],
            "error": "Brazilian tickers are outside the US Stocks, US ETFs, and Crypto scope.",
        }

    display_ticker, yf_symbol, is_crypto = _normalize_symbol(raw_ticker)
    hit = _NEWS_CACHE.get(display_ticker)
    if hit and time.time() - hit[0] < NEWS_TTL_SECONDS:
        return hit[1]

    collected: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    def _add_item(headline: str, source: str, raw_date: Any, url: str, summary_raw: str = "") -> None:
        title = str(headline or "").strip()
        if not title or len(title) < 12:
            return
        if OPINION_FILTER.search(title):
            return
        key = re.sub(r"[^a-z0-9]", "", title.lower())[:64]
        if key in seen_titles:
            return
        seen_titles.add(key)

        pub = str(source or "Yahoo Finance").strip()
        sentiment_lower = _classify_sentiment(f"{title} {summary_raw}")
        sentiment_title = sentiment_lower.capitalize()  # Bullish / Neutral / Bearish
        takeaway = _clean_one_sentence(summary_raw, title, pub, sentiment_lower)
        collected.append(
            {
                "id": f"live-{display_ticker.lower()}-{len(collected) + 1}",
                "headline": title,
                "title": title,
                "source": pub,
                "date": _format_relative_date(raw_date),
                "publishedAt": _format_relative_date(raw_date),
                "sentiment": sentiment_title,
                "sentimentKey": sentiment_lower,
                "takeaway": takeaway,
                "summary": takeaway,
                "url": str(url or "").strip(),
                "_priority": _source_priority(pub),
            }
        )

    # 1. yfinance Ticker.news (rich publisher metadata + summaries)
    try:
        tk = yf.Ticker(yf_symbol)
        yf_news = tk.news or []
        for item in yf_news:
            if not isinstance(item, dict):
                continue
            content = item.get("content") if isinstance(item.get("content"), dict) else item
            title = content.get("title") or item.get("title") or ""
            provider = content.get("provider") if isinstance(content.get("provider"), dict) else {}
            pub = provider.get("displayName") or item.get("publisher") or "Yahoo Finance"
            pub_date = content.get("pubDate") or item.get("providerPublishTime") or ""
            canon = content.get("canonicalUrl") if isinstance(content.get("canonicalUrl"), dict) else {}
            link = canon.get("url") or item.get("link") or ""
            summary = content.get("summary") or content.get("description") or ""
            _add_item(title, pub, pub_date, link, summary)
    except Exception:
        pass

    # 2. Yahoo Finance US English RSS feed
    try:
        rss_url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={yf_symbol}&region=US&lang=en-US"
        resp = requests.get(
            rss_url,
            timeout=5,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CoreAssets/1.0"},
        )
        if resp.status_code == 200:
            feed = feedparser.parse(resp.content)
            for entry in feed.entries[:16]:
                src_obj = entry.get("source")
                pub = src_obj.get("title") if isinstance(src_obj, dict) and src_obj.get("title") else "Yahoo Finance"
                _add_item(
                    str(entry.get("title") or ""),
                    pub,
                    entry.get("published") or entry.get("updated") or "",
                    str(entry.get("link") or ""),
                    str(entry.get("summary") or ""),
                )
    except Exception:
        pass

    # 3. For Crypto: supplement with CoinDesk / Decrypt RSS filtered by ticker/name if fewer than 6 items
    if is_crypto and len(collected) < 6:
        crypto_feeds = [
            ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
            ("Decrypt", "https://decrypt.co/feed"),
        ]
        name_map = {
            "BTC": ("bitcoin", "btc"),
            "ETH": ("ethereum", "eth", "ether"),
            "SOL": ("solana", "sol"),
            "BNB": ("bnb", "binance"),
            "XRP": ("xrp", "ripple"),
            "LINK": ("chainlink", "link"),
        }
        keywords = name_map.get(display_ticker, (display_ticker.lower(),))
        for pub_name, feed_url in crypto_feeds:
            try:
                resp = requests.get(feed_url, timeout=4, headers={"User-Agent": "Mozilla/5.0 CoreAssets/1.0"})
                if resp.status_code != 200:
                    continue
                feed = feedparser.parse(resp.content)
                for entry in feed.entries[:25]:
                    title = str(entry.get("title") or "")
                    summary = str(entry.get("summary") or "")
                    blob = f"{title} {summary}".lower()
                    if any(kw in blob for kw in keywords):
                        _add_item(
                            title,
                            pub_name,
                            entry.get("published") or "",
                            str(entry.get("link") or ""),
                            summary,
                        )
            except Exception:
                continue

    # Prioritize tier-1 US financial & crypto sources
    collected.sort(key=lambda x: x["_priority"])
    trimmed = []
    for row in collected[: max(5, min(10, limit))]:
        row.pop("_priority", None)
        trimmed.append(row)

    payload = {
        "status": "ok",
        "source": "live",
        "ticker": display_ticker,
        "news": trimmed,
    }
    _NEWS_CACHE[display_ticker] = (time.time(), payload)
    return payload


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------
@router.get("/search")
async def search_assets(q: str = Query("", max_length=60)) -> JSONResponse:
    """Search US stocks, US ETFs, and USD cryptocurrencies by ticker or name."""
    try:
        data = await asyncio.wait_for(run_in_threadpool(_search_assets_sync, q), timeout=6.0)
        return JSONResponse(status_code=200, content=data)
    except Exception:
        return JSONResponse(
            status_code=200,
            content={"status": "ok", "source": "live", "query": q, "results": []},
        )


@router.get("/asset/{ticker}")
async def get_asset_detail(ticker: str) -> JSONResponse:
    """Return live quote, 1M/6M/1Y/ALL series, metrics, and computed Time-Horizon Analysis."""
    try:
        status_code, data = await asyncio.wait_for(
            run_in_threadpool(_build_live_asset_sync, ticker), timeout=14.0
        )
        return JSONResponse(status_code=status_code, content=data)
    except asyncio.TimeoutError:
        return JSONResponse(
            status_code=504,
            content={"status": "error", "error": "Market data request timed out. Please retry."},
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={"status": "error", "error": f"Unable to fetch asset data ({exc.__class__.__name__})."},
        )


@router.get("/news/{ticker}")
async def get_asset_news(
    ticker: str, limit: int = Query(8, ge=5, le=10)
) -> JSONResponse:
    """Return 5–10 recent English news items prioritizing US financial and crypto sources."""
    try:
        data = await asyncio.wait_for(
            run_in_threadpool(_fetch_live_news_sync, ticker, limit), timeout=10.0
        )
        return JSONResponse(status_code=200, content=data)
    except Exception:
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "source": "live",
                "ticker": ticker.upper(),
                "news": [],
            },
        )
