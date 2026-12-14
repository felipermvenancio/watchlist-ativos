"""Screener de Rivais (FinanceDatabase) e Notícias Curadas (feedparser).

Rivais: consulta o FinanceDatabase, agrupa por setor/indústria e devolve os 5 maiores por market cap.
Notícias: RSS oficial (Yahoo Finance por ticker) filtrando artigos de opinião.
"""

from __future__ import annotations

import re
import time
from typing import Any

from src.services import is_crypto_symbol, safe_float

_PEER_CACHE: dict[str, Any] = {}
_NEWS_CACHE: dict[str, tuple[float, Any]] = {}
_EQ_DB: Any = None

OPINION_PATTERNS = re.compile(
    r"\b(opinion|opini[aã]o|op-ed|editorial|commentary|column|coluna|analysis:|perspective|viewpoint|my take)\b", re.I
)
OPINION_URL = re.compile(r"/(opinion|opiniao|op-ed|editorial|commentary|columnists?)/", re.I)


def _equities() -> Any:
    global _EQ_DB
    if _EQ_DB is None:
        import financedatabase as fd

        _EQ_DB = fd.Equities()
    return _EQ_DB


def get_rivals(ticker: str, limit: int = 5) -> dict[str, Any]:
    t = str(ticker or "").strip().upper()
    if is_crypto_symbol(t):
        return {"status": "not_applicable", "message": "Screener de rivais não se aplica a criptoativos."}
    if t in _PEER_CACHE:
        return _PEER_CACHE[t]
    try:
        eq = _equities()
        db = eq.data
        if t not in db.index:
            return {"status": "not_found", "message": f"{t} não encontrado na FinanceDatabase.", "peers": []}
        me = db.loc[t]
        industry, sector, country = me.get("industry"), me.get("sector"), me.get("country")
        pool = db[(db["industry"] == industry) & (db["country"] == country)] if industry else db.iloc[0:0]
        if len(pool) < limit + 1 and sector:
            pool = db[(db["sector"] == sector) & (db["country"] == country)]
        cap_order = {"Mega Cap": 0, "Large Cap": 1, "Mid Cap": 2, "Small Cap": 3, "Micro Cap": 4, "Nano Cap": 5}
        pool = pool[(pool.index != t)].copy()
        pool["_cap"] = pool["market_cap"].map(cap_order).fillna(9)
        pool = pool[~pool.index.str.contains(r"\.", regex=True)] if country == "United States" else pool
        pool = pool.sort_values(["_cap"]).head(60)

        import yfinance as yf

        rows: list[dict[str, Any]] = []
        for sym, r in pool.iterrows():
            mc = None
            try:
                mc = safe_float(yf.Ticker(sym).fast_info.get("marketCap"))
            except Exception:
                pass
            rows.append({"ticker": sym, "name": r.get("name"), "market_cap_tier": r.get("market_cap"), "market_cap": mc})
            if len(rows) >= 14:
                break
        rows.sort(key=lambda x: -(x["market_cap"] or 0))
        peers = rows[:limit]
        res = {
            "status": "ok",
            "ticker": t,
            "name": me.get("name"),
            "sector": sector,
            "industry": industry,
            "market_cap_tier": me.get("market_cap"),
            "peers": peers,
            "source": "FinanceDatabase (JerBouma)",
        }
        _PEER_CACHE[t] = res
        return res
    except Exception as exc:
        return {"status": "error", "message": f"Screener indisponível ({exc.__class__.__name__}).", "peers": []}


def get_curated_news(ticker: str, limit: int = 5) -> dict[str, Any]:
    t = str(ticker or "").strip().upper()
    hit = _NEWS_CACHE.get(t)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        import feedparser
        import requests

        url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={t}&region=US&lang=en-US"
        resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0 WatchlistTerminal"})
        feed = feedparser.parse(resp.content)
        items: list[dict[str, Any]] = []
        skipped = 0
        for e in feed.entries:
            title, link = str(e.get("title", "")).strip(), str(e.get("link", "")).strip()
            tags = " ".join(str(x.get("term", "")) for x in e.get("tags", []) if isinstance(x, dict))
            if OPINION_PATTERNS.search(f"{title} {tags}") or OPINION_URL.search(link):
                skipped += 1
                continue
            items.append(
                {
                    "title": title,
                    "url": link,
                    "published": str(e.get("published", "")),
                    "source": (e.get("source") or {}).get("title") if isinstance(e.get("source"), dict) else "Yahoo Finance",
                }
            )
            if len(items) >= limit:
                break
        res = {"status": "ok" if items else "empty", "ticker": t, "news": items, "opinion_filtered": skipped, "source": "RSS (feedparser)"}
    except Exception as exc:
        res = {"status": "error", "ticker": t, "news": [], "message": f"RSS indisponível ({exc.__class__.__name__})."}
    _NEWS_CACHE[t] = (time.time(), res)
    return res
