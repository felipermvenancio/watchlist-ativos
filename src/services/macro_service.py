"""Inteligência Macroeconômica Global: FED Funds, M2 (liquidez), CPI (inflação), Desemprego (10a) + EIA/BLS.

- Fonte principal: FRED (`fredapi` se `FRED_API_KEY`; senão CSV público `fredgraph.csv` via `requests`).
- Extrai obrigatoriamente `M2SL` (Money Supply M2 — variação anual % de expansão/contração e estoque em US$ bi)
  para cruzamento direto contra a Taxa de Juros do FED (`FEDFUNDS`).
- EIA (energia): conexão via `requests` pronta; ativa com `EIA_API_KEY`.
- BLS: série pública v2 (opcional `BLS_API_KEY`) como backup de desemprego/CPI.
"""

from __future__ import annotations

import io
import os
import time
from typing import Any

import pandas as pd
import requests

from src.services import safe_float

SERIES = {
    "fed_funds": {"id": "FEDFUNDS", "label": "Taxa de Juros (FED Funds Rate, %)", "kind": "level"},
    "m2": {"id": "M2SL", "label": "Oferta Monetária M2 (Expansão/Contração YoY, %)", "kind": "yoy"},
    "m2_level": {"id": "M2SL", "label": "Estoque Monetário M2 (US$ bi)", "kind": "level"},
    "cpi": {"id": "CPIAUCSL", "label": "Inflação (CPI, variação anual %)", "kind": "yoy"},
    "unemployment": {"id": "UNRATE", "label": "Desemprego (EUA, %)", "kind": "level"},
}
_CACHE: dict[str, tuple[float, Any]] = {}


def _fetch_fred(series_id: str, years: int = 10) -> pd.Series | None:
    start = (pd.Timestamp.today() - pd.DateOffset(years=years + 1)).strftime("%Y-%m-%d")
    key = os.environ.get("FRED_API_KEY", "").strip()
    if key:
        try:
            from fredapi import Fred

            s = Fred(api_key=key).get_series(series_id, observation_start=start)
            return s.dropna().astype(float)
        except Exception:
            pass
    try:
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": series_id, "cosd": start}, timeout=12)
        if r.status_code != 200:
            return None
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = ["date", "value"]
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
        clean_df = df.dropna()
        s = clean_df.set_index(pd.to_datetime(clean_df["date"]))["value"]
        return s
    except Exception:
        return None


def get_macro_overview(years: int = 10) -> dict[str, Any]:
    years = max(1, min(20, int(years)))
    hit = _CACHE.get(f"macro:{years}")
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]

    raw_by_id: dict[str, pd.Series | None] = {}
    out: dict[str, Any] = {}
    cutoff = pd.Timestamp.today() - pd.DateOffset(years=years)

    for key, cfg in SERIES.items():
        sid = cfg["id"]
        if sid not in raw_by_id:
            raw_by_id[sid] = _fetch_fred(sid, years)
        base_s = raw_by_id[sid]
        if base_s is None or base_s.empty:
            out[key] = {"label": cfg["label"], "series_id": sid, "status": "unavailable", "dates": [], "values": []}
            continue
        s = (base_s.pct_change(12) * 100).dropna() if cfg["kind"] == "yoy" else base_s.copy()
        s = s[s.index >= cutoff]
        if s.empty:
            out[key] = {"label": cfg["label"], "series_id": sid, "status": "unavailable", "dates": [], "values": []}
            continue
        out[key] = {
            "label": cfg["label"],
            "series_id": sid,
            "status": "ok",
            "dates": [d.strftime("%Y-%m-%d") for d in s.index],
            "values": [safe_float(v, 3) for v in s.values],
            "latest": safe_float(s.iloc[-1], 2),
            "latest_date": s.index[-1].strftime("%Y-%m-%d"),
        }

    fed_now = (out.get("fed_funds") or {}).get("latest")
    m2_yoy_now = (out.get("m2") or {}).get("latest")
    if m2_yoy_now is not None and fed_now is not None:
        if m2_yoy_now > 2.0:
            liquidity_regime = f"Expansão de Liquidez (M2 {m2_yoy_now:+.2f}% a/a vs FED {fed_now:.2f}%)"
        elif m2_yoy_now < 0.0:
            liquidity_regime = f"Contração de Liquidez (M2 {m2_yoy_now:+.2f}% a/a vs FED {fed_now:.2f}%)"
        else:
            liquidity_regime = f"Liquidez Neutra/Moderada (M2 {m2_yoy_now:+.2f}% a/a vs FED {fed_now:.2f}%)"
    else:
        liquidity_regime = "Aguardando dados do FRED"

    res = {
        "status": "ok" if any(v["status"] == "ok" for v in out.values()) else "unavailable",
        "years": years,
        "liquidity_regime": liquidity_regime,
        "series": out,
        "source": "FRED (Federal Reserve Bank of St. Louis — FEDFUNDS, M2SL, CPIAUCSL, UNRATE)",
        "energy": get_eia_energy(),
    }
    _CACHE[f"macro:{years}"] = (time.time(), res)
    return res


def get_eia_energy() -> dict[str, Any]:
    """Conexão preparada com a EIA API v2 (petróleo WTI diário). Ativa com EIA_API_KEY."""
    key = os.environ.get("EIA_API_KEY", "").strip()
    if not key:
        return {"status": "not_configured", "message": "Defina EIA_API_KEY para habilitar dados de energia (WTI).", "docs": "https://www.eia.gov/opendata/"}
    try:
        r = requests.get(
            "https://api.eia.gov/v2/petroleum/pri/spt/data/",
            params={
                "api_key": key, "frequency": "daily", "data[0]": "value", "facets[series][]": "RWTC",
                "sort[0][column]": "period", "sort[0][direction]": "desc", "length": 260,
            },
            timeout=12,
        )
        rows = (r.json().get("response") or {}).get("data") or []
        rows = list(reversed(rows))
        return {
            "status": "ok" if rows else "empty",
            "label": "Petróleo WTI (US$/barril)",
            "dates": [x["period"] for x in rows],
            "values": [safe_float(x.get("value"), 2) for x in rows],
            "source": "EIA Open Data",
        }
    except Exception as exc:
        return {"status": "error", "message": f"EIA indisponível ({exc.__class__.__name__})."}


def get_bls_series(series_id: str = "LNS14000000", years: int = 10) -> dict[str, Any]:
    """Backup BLS (v2). LNS14000000 = taxa de desemprego; CUSR0000SA0 = CPI."""
    try:
        now = pd.Timestamp.today().year
        payload: dict[str, Any] = {"seriesid": [series_id], "startyear": str(now - min(years, 19)), "endyear": str(now)}
        if os.environ.get("BLS_API_KEY"):
            payload["registrationkey"] = os.environ["BLS_API_KEY"]
        r = requests.post("https://api.bls.gov/publicAPI/v2/timeseries/data/", json=payload, timeout=12)
        data = r.json()["Results"]["series"][0]["data"]
        data = [d for d in data if d["period"].startswith("M")][::-1]
        return {
            "status": "ok",
            "dates": [f"{d['year']}-{d['period'][1:]}-01" for d in data],
            "values": [safe_float(d["value"], 2) for d in data],
            "source": "BLS",
        }
    except Exception as exc:
        return {"status": "error", "message": f"BLS indisponível ({exc.__class__.__name__})."}
