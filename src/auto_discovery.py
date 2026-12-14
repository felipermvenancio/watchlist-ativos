"""Descoberta Automática de Ativos do S&P 500 — Top 50 por Liquidez (USD).

Busca automaticamente os componentes do índice S&P 500 sem depender de
listas digitadas manualmente, calcula a liquidez financeira média recente
(Volume x Preço via yfinance em lotes com controle de rate limit) e retorna
o Top N (padrão: 50) ordenado por liquidez em USD.

Estratégia de coleta com fallback seguro (nunca quebra em caso de bloqueio):
1. Slickcharts (S&P 500 ordenado por peso no índice).
2. Wikipedia (composição oficial do S&P 500).
3. Lista de contingência do universo S&P 500 mega-caps caso ambos os portais bloqueiem.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import certifi
import requests
from bs4 import BeautifulSoup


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

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36 watchlist-ativos/0.3"
    ),
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

SP500_WIKI_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
SP500_SLICKCHARTS_URL = "https://www.slickcharts.com/sp500"
SP500_CSV_FALLBACK_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"

# Contingência S&P 500 (75 ações de altíssima liquidez nos EUA) caso Wikipedia/Slickcharts bloqueiem
FALLBACK_SP500_CONSTITUENTS: list[tuple[str, str, str]] = [
    ("NVDA", "NVIDIA Corp.", "Technology"), ("AAPL", "Apple Inc.", "Technology"),
    ("MSFT", "Microsoft Corp.", "Technology"), ("AMZN", "Amazon.com Inc.", "Consumer Cyclical"),
    ("META", "Meta Platforms Inc.", "Communication Services"), ("GOOGL", "Alphabet Inc. Class A", "Communication Services"),
    ("TSLA", "Tesla Inc.", "Consumer Cyclical"), ("AVGO", "Broadcom Inc.", "Technology"),
    ("BRK-B", "Berkshire Hathaway", "Financial Services"), ("JPM", "JPMorgan Chase", "Financial Services"),
    ("LLY", "Eli Lilly and Co.", "Healthcare"), ("V", "Visa Inc.", "Financial Services"),
    ("MA", "Mastercard Inc.", "Financial Services"), ("UNH", "UnitedHealth Group", "Healthcare"),
    ("XOM", "Exxon Mobil Corp.", "Energy"), ("COST", "Costco Wholesale", "Consumer Defensive"),
    ("WMT", "Walmart Inc.", "Consumer Defensive"), ("HD", "Home Depot Inc.", "Consumer Cyclical"),
    ("PG", "Procter & Gamble", "Consumer Defensive"), ("JNJ", "Johnson & Johnson", "Healthcare"),
    ("NFLX", "Netflix Inc.", "Communication Services"), ("AMD", "Advanced Micro Devices", "Technology"),
    ("ORCL", "Oracle Corp.", "Technology"), ("CRM", "Salesforce Inc.", "Technology"),
    ("BAC", "Bank of America", "Financial Services"), ("KO", "Coca-Cola Co.", "Consumer Defensive"),
    ("PEP", "PepsiCo Inc.", "Consumer Defensive"), ("CVX", "Chevron Corp.", "Energy"),
    ("MRK", "Merck & Co.", "Healthcare"), ("ABBV", "AbbVie Inc.", "Healthcare"),
    ("CSCO", "Cisco Systems", "Technology"), ("QCOM", "Qualcomm Inc.", "Technology"),
    ("INTC", "Intel Corp.", "Technology"), ("DIS", "Walt Disney Co.", "Communication Services"),
    ("ADBE", "Adobe Inc.", "Technology"), ("WFC", "Wells Fargo & Co.", "Financial Services"),
    ("GS", "Goldman Sachs Group", "Financial Services"), ("MS", "Morgan Stanley", "Financial Services"),
    ("C", "Citigroup Inc.", "Financial Services"), ("TMO", "Thermo Fisher Scientific", "Healthcare"),
    ("ABT", "Abbott Laboratories", "Healthcare"), ("MCD", "McDonald's Corp.", "Consumer Cyclical"),
    ("CAT", "Caterpillar Inc.", "Industrials"), ("GE", "GE Aerospace", "Industrials"),
    ("RTX", "RTX Corp.", "Industrials"), ("BA", "Boeing Co.", "Industrials"),
    ("UBER", "Uber Technologies", "Technology"), ("PLTR", "Palantir Technologies", "Technology"),
    ("NOW", "ServiceNow Inc.", "Technology"), ("INTU", "Intuit Inc.", "Technology"),
    ("TXN", "Texas Instruments", "Technology"), ("AMAT", "Applied Materials", "Technology"),
    ("LRCX", "Lam Research", "Technology"), ("MU", "Micron Technology", "Technology"),
    ("PANW", "Palo Alto Networks", "Technology"), ("CRWD", "CrowdStrike Holdings", "Technology"),
    ("PFE", "Pfizer Inc.", "Healthcare"), ("AMGN", "Amgen Inc.", "Healthcare"),
    ("GILD", "Gilead Sciences", "Healthcare"), ("LOW", "Lowe's Companies", "Consumer Cyclical"),
    ("NKE", "Nike Inc.", "Consumer Cyclical"), ("SBUX", "Starbucks Corp.", "Consumer Cyclical"),
    ("T", "AT&T Inc.", "Communication Services"), ("VZ", "Verizon Communications", "Communication Services"),
    ("NEE", "NextEra Energy", "Utilities"), ("DUK", "Duke Energy", "Utilities"),
    ("UNP", "Union Pacific", "Industrials"), ("UPS", "United Parcel Service", "Industrials"),
    ("LMT", "Lockheed Martin", "Industrials"), ("HON", "Honeywell International", "Industrials"),
    ("IBM", "IBM Corp.", "Technology"), ("ACN", "Accenture plc", "Technology"),
    ("BLK", "BlackRock Inc.", "Financial Services"), ("SCHW", "Charles Schwab", "Financial Services"),
    ("PYPL", "PayPal Holdings", "Financial Services"),
]


def _fetch_sp500_from_slickcharts(timeout: int = 12) -> tuple[list[dict[str, Any]], str | None]:
    """Busca componentes do S&P 500 já ordenados por peso no índice via Slickcharts."""
    try:
        resp = requests.get(SP500_SLICKCHARTS_URL, headers=DEFAULT_HEADERS, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        return [], f"Falha ao consultar Slickcharts S&P 500 ({exc.__class__.__name__})."

    if resp.status_code >= 400:
        return [], f"Slickcharts retornou HTTP {resp.status_code}."

    try:
        soup = BeautifulSoup(resp.text, "html.parser")
        table = soup.find("table")
        if table is None:
            return [], "Tabela do S&P 500 não encontrada no Slickcharts."

        constituents: list[dict[str, Any]] = []
        seen: set[str] = set()
        tbody = table.find("tbody") or table
        for tr in tbody.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(tds) < 4:
                continue
            raw_sym = tds[2].strip().upper().replace(".", "-")
            if not raw_sym or raw_sym in seen:
                continue
            seen.add(raw_sym)
            name = " ".join(tds[1].split())
            weight = None
            try:
                weight = float(tds[3].replace("%", "").strip())
            except ValueError:
                weight = None
            constituents.append(
                {
                    "code": raw_sym,
                    "ticker": raw_sym,
                    "name": name or raw_sym,
                    "asset_class": "Stock EUA",
                    "market": "US",
                    "currency": "USD",
                    "index_weight_pct": weight,
                    "keywords": [raw_sym.lower(), name.lower()],
                }
            )
        if len(constituents) < 50:
            return [], f"Slickcharts retornou poucos tickers ({len(constituents)})."
        return constituents, None
    except Exception as exc:
        return [], f"Erro ao processar HTML do Slickcharts ({exc.__class__.__name__})."


def _fetch_sp500_from_wikipedia(timeout: int = 12) -> tuple[list[dict[str, Any]], str | None]:
    """Busca componentes oficiais do S&P 500 na Wikipedia."""
    try:
        resp = requests.get(SP500_WIKI_URL, headers=DEFAULT_HEADERS, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        return [], f"Falha ao consultar Wikipedia S&P 500 ({exc.__class__.__name__})."

    if resp.status_code >= 400:
        return [], f"Wikipedia retornou HTTP {resp.status_code}."

    try:
        soup = BeautifulSoup(resp.text, "html.parser")
        table = soup.find("table", id="constituents") or soup.find("table", class_="wikitable")
        if table is None:
            return [], "Tabela #constituents do S&P 500 não encontrada na Wikipedia."

        constituents: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tr in table.find_all("tr")[1:]:
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(tds) < 3:
                continue
            sym = tds[0].strip().upper().replace(".", "-")
            if not sym or sym in seen:
                continue
            seen.add(sym)
            name = " ".join(tds[1].split())
            sector = " ".join(tds[2].split())
            constituents.append(
                {
                    "code": sym,
                    "ticker": sym,
                    "name": name or sym,
                    "sector": sector,
                    "asset_class": "Stock EUA",
                    "market": "US",
                    "currency": "USD",
                    "index_weight_pct": None,
                    "keywords": [sym.lower(), name.lower()],
                }
            )
        if len(constituents) < 50:
            return [], f"Wikipedia retornou poucos tickers ({len(constituents)})."
        return constituents, None
    except Exception as exc:
        return [], f"Erro ao processar Wikipedia S&P 500 ({exc.__class__.__name__})."


def _rank_us_by_yfinance_liquidity(
    constituents: list[dict[str, Any]],
    batch_size: int = 25,
    sleep_seconds: float = 1.0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Mede liquidez média diária em USD (Close * Volume, 21 pregões) via yfinance em lotes."""
    warnings: list[str] = []
    liquidity_map: dict[str, float] = {}
    tickers = [c["ticker"] for c in constituents]

    for start_idx in range(0, len(tickers), batch_size):
        batch = tickers[start_idx : start_idx + batch_size]
        try:
            df = yf.download(
                tickers=batch,
                period="1mo",
                interval="1d",
                group_by="ticker",
                auto_adjust=True,
                progress=False,
                threads=True,
            )
            if df is not None and not df.empty:
                if len(batch) == 1:
                    t = batch[0]
                    if "Close" in df.columns and "Volume" in df.columns:
                        fin_vol = (df["Close"] * df["Volume"]).dropna()
                        if not fin_vol.empty:
                            liquidity_map[t] = float(fin_vol.mean())
                else:
                    top_cols = set(df.columns.get_level_values(0))
                    for t in batch:
                        if t not in top_cols:
                            continue
                        sub = df[t]
                        if "Close" in sub.columns and "Volume" in sub.columns:
                            fin_vol = (sub["Close"] * sub["Volume"]).dropna()
                            if not fin_vol.empty:
                                liquidity_map[t] = float(fin_vol.mean())
        except Exception as exc:
            warnings.append(
                f"Falha parcial ao medir liquidez S&P 500 lote {start_idx // batch_size + 1} "
                f"({exc.__class__.__name__})."
            )

        if start_idx + batch_size < len(tickers):
            time.sleep(sleep_seconds)

    enriched: list[dict[str, Any]] = []
    for item in constituents:
        avg_usd_vol = liquidity_map.get(item["ticker"])
        enriched.append(
            {
                **item,
                "avg_daily_volume_usd": round(avg_usd_vol, 2) if avg_usd_vol is not None else 0.0,
            }
        )

    enriched.sort(
        key=lambda x: (
            x.get("avg_daily_volume_usd", 0.0),
            x.get("index_weight_pct") or 0.0,
        ),
        reverse=True,
    )
    return enriched, warnings


def discover_sp500_top_liquid(
    top_n: int = 50,
    timeout: int = 12,
    candidate_pool: int = 80,
    batch_size: int = 25,
    sleep_seconds: float = 1.0,
) -> dict[str, Any]:
    """Descobre automaticamente os componentes do S&P 500 e seleciona o Top N por liquidez (USD)."""
    warnings: list[str] = []
    source_used = "Slickcharts (S&P 500 por Peso de Índice)"
    manual_url = SP500_SLICKCHARTS_URL

    constituents, err_sc = _fetch_sp500_from_slickcharts(timeout=timeout)
    if err_sc:
        warnings.append(err_sc)

    total_universe = len(constituents)

    if not constituents:
        wiki_list, err_wiki = _fetch_sp500_from_wikipedia(timeout=timeout)
        if wiki_list:
            source_used = "Wikipedia (Composição Oficial S&P 500)"
            manual_url = SP500_WIKI_URL
            total_universe = len(wiki_list)
            # Prioriza mega-caps de altíssima liquidez presentes na tabela oficial para evitar 500 chamadas
            priority_codes = [c[0] for c in FALLBACK_SP500_CONSTITUENTS]
            by_code = {item["ticker"]: item for item in wiki_list}
            ordered = [by_code[c] for c in priority_codes if c in by_code]
            seen = {item["ticker"] for item in ordered}
            for item in wiki_list:
                if item["ticker"] not in seen:
                    ordered.append(item)
                    seen.add(item["ticker"])
            constituents = ordered
        else:
            if err_wiki:
                warnings.append(err_wiki)
            source_used = "Contingência Local (Universo S&P 500 Mega-Caps)"
            manual_url = SP500_WIKI_URL
            warnings.append(
                "Portais públicos do S&P 500 indisponíveis no momento; "
                "usando universo S&P 500 de contingência para ranking de liquidez."
            )
            constituents = [
                {
                    "code": sym,
                    "ticker": sym,
                    "name": name,
                    "sector": sector,
                    "asset_class": "Stock EUA",
                    "market": "US",
                    "currency": "USD",
                    "index_weight_pct": None,
                    "keywords": [sym.lower(), name.lower()],
                }
                for sym, name, sector in FALLBACK_SP500_CONSTITUENTS
            ]
            total_universe = len(constituents)

    # Limita o pool de medição de liquidez aos top N candidatos (ex: 80 maiores pesos) para proteger rate limit
    pool = constituents[: max(top_n, candidate_pool)]
    ranked, liq_warnings = _rank_us_by_yfinance_liquidity(
        constituents=pool,
        batch_size=batch_size,
        sleep_seconds=sleep_seconds,
    )
    warnings.extend(liq_warnings)

    top_assets = ranked[:top_n]
    for rank_idx, asset in enumerate(top_assets, start=1):
        asset["liquidity_rank"] = rank_idx
        asset["market"] = "US"
        asset["currency"] = "USD"

    return {
        "discovered_at": datetime.now(timezone.utc).isoformat(),
        "market": "US",
        "currency": "USD",
        "source": source_used,
        "manual_url": manual_url,
        "total_universe_found": total_universe,
        "liquidity_pool_measured": len(pool),
        "selected_count": len(top_assets),
        "selection_rule": f"Top {top_n} ações do S&P 500 ordenadas por liquidez financeira média (21 pregões, USD).",
        "warnings": warnings,
        "assets": top_assets,
    }
