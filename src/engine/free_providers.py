"""Conectores públicos gratuitos e sanitizados (`src/engine/free_providers.py`).

Fontes gratuitas suportadas (timeout estrito de 5s, fallback `None` em falha e zero `NaN`/`Inf`):
1. Binance Public Market Data API (`fetch_binance_crypto_ohlcv`) — klines diários para cripto.
2. DefiLlama Public API (`fetch_defillama_metrics`) — TVL e variação recente de ecossistema.
3. FRED St. Louis Fed (`fetch_fred_macro`) — `DGS10`, `FEDFUNDS`, `CPIAUCSL` e `BAMLH0A0HYM2`
   lendo exclusivamente `os.getenv("FRED_API_KEY")` (sem chaves hardcoded).
4. Composição de ETFs via `yfinance.Ticker(ticker).funds_data` (`fetch_etf_composition`).
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
import yfinance as yf

from src.models import AssetCollectedData, MetricProvenance, sanitize_json_numbers

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None  # type: ignore[assignment]

HTTP_TIMEOUT_SECONDS = 5
USER_AGENT = "CoreAssetsQuantEngine/1.0"

BINANCE_ENDPOINTS: tuple[str, ...] = (
    "https://api.binance.com/api/v3/klines",
    "https://data-api.binance.vision/api/v3/klines",
)

DEFILLAMA_CHAIN_ALIASES: dict[str, tuple[str, ...]] = {
    "BTC": ("Bitcoin",),
    "ETH": ("Ethereum",),
    "SOL": ("Solana",),
    "BNB": ("BSC", "BNB Chain"),
    "ADA": ("Cardano",),
    "AVAX": ("Avalanche",),
    "MATIC": ("Polygon",),
    "POL": ("Polygon",),
    "TRX": ("Tron",),
    "DOT": ("Polkadot",),
    "ATOM": ("CosmosHub", "Cosmos"),
    "NEAR": ("Near",),
    "ARB": ("Arbitrum",),
    "OP": ("Optimism",),
    "SUI": ("Sui",),
    "APT": ("Aptos",),
}


def _clean_finite_float(val: Any) -> float | None:
    """Converte número em `float` finito ou retorna `None` (elimina `NaN`, `Inf` e tipos inválidos)."""
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _load_env_safely() -> None:
    if load_dotenv is not None:
        try:
            load_dotenv(override=False)
        except Exception:
            pass


def normalize_binance_symbol(ticker: str) -> str | None:
    """Converte tickers de mercado (`BTC-USD`, `ETH-USD`) para par Binance (`BTCUSDT`)."""
    raw = str(ticker or "").strip().upper().replace("/", "-")
    if not raw or raw.startswith("^"):
        return None
    if "-" in raw:
        base, quote = raw.split("-", 1)
        base = base.strip()
        quote = quote.strip()
        if not base or not base.isalnum():
            return None
        if quote in {"USD", "USDT", "USDC", "FDUSD"}:
            return f"{base}USDT"
        return f"{base}{quote}"
    if raw.endswith(("USDT", "BUSD", "BTC")) and len(raw) >= 5 and raw.isalnum():
        return raw
    if raw.isalnum() and 2 <= len(raw) <= 8:
        return f"{raw}USDT"
    return None


def _compute_klines_quant_metrics(closes: list[float], quote_volumes: list[float]) -> dict[str, float | None]:
    """Calcula retornos, momentum, volatilidade anualizada (365d) e drawdown de forma pura/offline."""
    n = len(closes)
    if n < 2 or closes[-1] <= 0:
        return {
            "return_3m_pct": None,
            "return_6m_pct": None,
            "return_12m_pct": None,
            "momentum_composite_pct": None,
            "volatility_annualized_pct": None,
            "max_drawdown_pct": None,
            "vol_drawdown_risk_pct": None,
        }

    def _pct_ret(lag: int) -> float | None:
        if n > lag and closes[-1 - lag] > 0:
            return _clean_finite_float(((closes[-1] / closes[-1 - lag]) - 1.0) * 100.0)
        return None

    r3 = _pct_ret(min(90, n - 1)) if n >= 30 else None
    r6 = _pct_ret(min(180, n - 1)) if n >= 90 else None
    r12 = _pct_ret(min(364, n - 1)) if n >= 180 else None

    mom_parts = [x for x in (r3, r6, r12) if x is not None]
    mom_comp = _clean_finite_float(sum(mom_parts) / len(mom_parts)) if mom_parts else None

    daily_rets: list[float] = []
    for idx in range(1, n):
        prev_c = closes[idx - 1]
        curr_c = closes[idx]
        if prev_c > 0 and curr_c > 0:
            daily_rets.append((curr_c / prev_c) - 1.0)

    vol_ann: float | None = None
    if len(daily_rets) >= 20:
        mean_r = sum(daily_rets) / len(daily_rets)
        variance = sum((r - mean_r) ** 2 for r in daily_rets) / (len(daily_rets) - 1)
        vol_ann = _clean_finite_float(math.sqrt(max(0.0, variance)) * math.sqrt(365.0) * 100.0)

    peak = closes[0]
    max_dd = 0.0
    for c in closes:
        if c > peak:
            peak = c
        if peak > 0:
            dd = ((peak - c) / peak) * 100.0
            if dd > max_dd:
                max_dd = dd
    max_dd_clean = _clean_finite_float(max_dd)

    vol_dd_risk: float | None = None
    if vol_ann is not None and max_dd_clean is not None:
        vol_dd_risk = _clean_finite_float(0.60 * vol_ann + 0.40 * max_dd_clean)
    elif vol_ann is not None:
        vol_dd_risk = vol_ann

    # Acumulação por volume relativo (últimos 30 dias vs média de 120 dias)
    accum_score: float | None = None
    if len(quote_volumes) >= 35 and len(closes) == len(quote_volumes):
        window_vols = quote_volumes[-min(120, len(quote_volumes)) :]
        avg_vol = sum(window_vols) / len(window_vols) if window_vols else 0.0
        if avg_vol > 0:
            up_vol = 0.0
            down_vol = 0.0
            for idx in range(max(1, n - 30), n):
                if closes[idx] >= closes[idx - 1]:
                    up_vol += quote_volumes[idx]
                else:
                    down_vol += quote_volumes[idx]
            tot_30 = up_vol + down_vol
            if tot_30 > 0:
                accum_score = _clean_finite_float(max(0.0, min(100.0, (up_vol / tot_30) * 100.0)))

    return {
        "return_3m_pct": r3,
        "return_6m_pct": r6,
        "return_12m_pct": r12,
        "momentum_composite_pct": mom_comp,
        "volatility_annualized_pct": vol_ann,
        "max_drawdown_pct": max_dd_clean,
        "vol_drawdown_risk_pct": vol_dd_risk,
        "institutional_accumulation_score": accum_score,
    }


def fetch_binance_crypto_ohlcv(ticker: str, limit: int = 365) -> dict[str, Any] | None:
    """Busca klines diários da Binance Public API (`BTC-USD` -> `BTCUSDT`) com timeout de 5s."""
    try:
        symbol = normalize_binance_symbol(ticker)
        if not symbol:
            return None
        safe_limit = max(30, min(1000, int(limit)))

        raw_rows: list[Any] | None = None
        for endpoint in BINANCE_ENDPOINTS:
            try:
                resp = requests.get(
                    endpoint,
                    params={"symbol": symbol, "interval": "1d", "limit": safe_limit},
                    headers={"User-Agent": USER_AGENT},
                    timeout=HTTP_TIMEOUT_SECONDS,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list) and len(data) > 0:
                        raw_rows = data
                        break
            except Exception:
                continue

        if not raw_rows:
            return None

        klines: list[dict[str, Any]] = []
        closes: list[float] = []
        quote_vols: list[float] = []
        last_date: str | None = None

        for row in raw_rows:
            if not isinstance(row, (list, tuple)) or len(row) < 8:
                continue
            open_ms = _clean_finite_float(row[0])
            o_val = _clean_finite_float(row[1])
            h_val = _clean_finite_float(row[2])
            l_val = _clean_finite_float(row[3])
            c_val = _clean_finite_float(row[4])
            v_val = _clean_finite_float(row[5])
            qv_val = _clean_finite_float(row[7]) or 0.0
            if open_ms is None or c_val is None or c_val <= 0:
                continue
            dt_iso = datetime.fromtimestamp(open_ms / 1000.0, tz=timezone.utc).date().isoformat()
            last_date = dt_iso
            closes.append(c_val)
            quote_vols.append(qv_val)
            klines.append(
                {
                    "date": dt_iso,
                    "open": o_val,
                    "high": h_val,
                    "low": l_val,
                    "close": c_val,
                    "volume": v_val,
                    "quote_volume": qv_val,
                }
            )

        if not closes:
            return None

        quant = _compute_klines_quant_metrics(closes, quote_vols)
        result = {
            "symbol": symbol,
            "source": "binance_public_api",
            "rows_count": len(closes),
            "last_close": closes[-1],
            "last_quote_volume_24h": quote_vols[-1] if quote_vols else None,
            "reference_date": last_date,
            **quant,
            "klines": klines[-30:],
        }
        return sanitize_json_numbers(result)
    except Exception:
        return None


def fetch_defillama_metrics(ticker: str) -> dict[str, Any] | None:
    """Coleta TVL, dominância de chain e variação recente via `https://api.llama.fi/v2/chains`."""
    try:
        raw = str(ticker or "").strip().upper()
        if not raw or raw.startswith("^"):
            return None
        base_sym = raw.split("-")[0].replace("USDT", "")
        if not base_sym:
            return None

        resp = requests.get(
            "https://api.llama.fi/v2/chains",
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return None
        chains = resp.json()
        if not isinstance(chains, list) or not chains:
            return None

        candidate_names = {n.lower() for n in DEFILLAMA_CHAIN_ALIASES.get(base_sym, ())}
        matched_chain: dict[str, Any] | None = None
        total_tvl = 0.0

        for entry in chains:
            if not isinstance(entry, dict):
                continue
            c_tvl = _clean_finite_float(entry.get("tvl")) or 0.0
            if c_tvl > 0:
                total_tvl += c_tvl

            tok = str(entry.get("tokenSymbol") or "").strip().upper()
            cname = str(entry.get("name") or "").strip()
            if matched_chain is None:
                if cname.lower() in candidate_names or tok == base_sym or cname.upper() == base_sym:
                    matched_chain = entry

        if matched_chain is None:
            return None

        chain_name = str(matched_chain.get("name") or base_sym).strip()
        tvl_now = _clean_finite_float(matched_chain.get("tvl"))
        if tvl_now is None:
            return None

        dominance_pct = _clean_finite_float((tvl_now / total_tvl) * 100.0) if total_tvl > 0 else None
        tvl_change_7d_pct: float | None = None
        tvl_change_30d_pct: float | None = None
        ref_date = datetime.now(timezone.utc).date().isoformat()

        # Histórico leve da chain para extrair variação real de 7d e 30d do TVL
        try:
            hist_resp = requests.get(
                f"https://api.llama.fi/v2/historicalChainTvl/{chain_name}",
                headers={"User-Agent": USER_AGENT},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if hist_resp.status_code == 200:
                hist = hist_resp.json()
                if isinstance(hist, list) and len(hist) >= 2:
                    valid_pts = [
                        (_clean_finite_float(p.get("date")), _clean_finite_float(p.get("tvl")))
                        for p in hist
                        if isinstance(p, dict)
                    ]
                    valid_pts = [(d, v) for d, v in valid_pts if d is not None and v is not None and v > 0]
                    if valid_pts:
                        last_ts, last_tvl = valid_pts[-1]
                        ref_date = datetime.fromtimestamp(last_ts, tz=timezone.utc).date().isoformat()
                        if len(valid_pts) > 7 and valid_pts[-8][1] > 0:
                            tvl_change_7d_pct = _clean_finite_float(((last_tvl / valid_pts[-8][1]) - 1.0) * 100.0)
                        if len(valid_pts) > 30 and valid_pts[-31][1] > 0:
                            tvl_change_30d_pct = _clean_finite_float(((last_tvl / valid_pts[-31][1]) - 1.0) * 100.0)
        except Exception:
            pass

        payload = {
            "ticker": raw,
            "chain_name": chain_name,
            "token_symbol": str(matched_chain.get("tokenSymbol") or base_sym).upper(),
            "tvl_usd": round(tvl_now, 2),
            "tvl_dominance_pct": round(dominance_pct, 4) if dominance_pct is not None else None,
            "tvl_change_7d_pct": round(tvl_change_7d_pct, 2) if tvl_change_7d_pct is not None else None,
            "tvl_change_30d_pct": round(tvl_change_30d_pct, 2) if tvl_change_30d_pct is not None else None,
            "reference_date": ref_date,
            "source": "defillama",
        }
        return sanitize_json_numbers(payload)
    except Exception:
        return None


def _fetch_fred_series_observations(series_id: str, api_key: str, limit: int = 15) -> list[tuple[str, float]]:
    resp = requests.get(
        "https://api.stlouisfed.org/fred/series/observations",
        params={
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "sort_order": "desc",
            "limit": limit,
        },
        headers={"User-Agent": USER_AGENT},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if resp.status_code != 200:
        return []
    body = resp.json()
    obs = body.get("observations") if isinstance(body, dict) else None
    if not isinstance(obs, list):
        return []
    parsed: list[tuple[str, float]] = []
    for item in obs:
        if not isinstance(item, dict):
            continue
        raw_v = str(item.get("value") or "").strip()
        if not raw_v or raw_v == ".":
            continue
        val = _clean_finite_float(raw_v)
        dt = str(item.get("date") or "").strip()
        if val is not None and dt:
            parsed.append((dt, val))
    return parsed


def fetch_fred_macro() -> dict[str, Any] | None:
    """Coleta `DGS10`, `FEDFUNDS`, `CPIAUCSL` e `BAMLH0A0HYM2` do FRED via `os.getenv('FRED_API_KEY')`."""
    try:
        _load_env_safely()
        api_key = (os.getenv("FRED_API_KEY") or "").strip()
        if not api_key:
            return None

        dgs10_obs = _fetch_fred_series_observations("DGS10", api_key, limit=10)
        fedfunds_obs = _fetch_fred_series_observations("FEDFUNDS", api_key, limit=6)
        cpi_obs = _fetch_fred_series_observations("CPIAUCSL", api_key, limit=15)
        hy_obs = _fetch_fred_series_observations("BAMLH0A0HYM2", api_key, limit=10)

        if not (dgs10_obs or fedfunds_obs or cpi_obs or hy_obs):
            return None

        dgs10_val = dgs10_obs[0][1] if dgs10_obs else None
        fedfunds_val = fedfunds_obs[0][1] if fedfunds_obs else None
        cpi_level = cpi_obs[0][1] if cpi_obs else None
        cpi_yoy_pct: float | None = None
        if len(cpi_obs) >= 13 and cpi_obs[12][1] > 0:
            cpi_yoy_pct = _clean_finite_float(((cpi_obs[0][1] / cpi_obs[12][1]) - 1.0) * 100.0)
        hy_spread_val = hy_obs[0][1] if hy_obs else None

        dates = [
            obs[0][0]
            for obs in (dgs10_obs, fedfunds_obs, cpi_obs, hy_obs)
            if obs
        ]
        latest_ref_date = max(dates) if dates else None

        # Índice composto de estresse de juros, inflação e crédito (escala % calibrada 1.5–6.5 para Pilar R do ^GSPC)
        stress_components: list[tuple[float, float]] = []
        if dgs10_val is not None:
            stress_components.append((dgs10_val, 0.40))
        if fedfunds_val is not None:
            stress_components.append((fedfunds_val, 0.20))
        if cpi_yoy_pct is not None:
            stress_components.append((cpi_yoy_pct, 0.20))
        if hy_spread_val is not None:
            stress_components.append((hy_spread_val, 0.20))

        macro_rates_stress_pct: float | None = None
        if stress_components:
            w_sum = sum(w for _, w in stress_components)
            if w_sum > 0:
                macro_rates_stress_pct = _clean_finite_float(
                    sum(val * w for val, w in stress_components) / w_sum
                )

        payload = {
            "dgs10_pct": dgs10_val,
            "fedfunds_pct": fedfunds_val,
            "cpiaucsl_index": cpi_level,
            "cpi_yoy_pct": round(cpi_yoy_pct, 2) if cpi_yoy_pct is not None else None,
            "hy_credit_spread_pct": hy_spread_val,
            "macro_rates_stress_pct": round(macro_rates_stress_pct, 3) if macro_rates_stress_pct is not None else None,
            "series_dates": {
                "DGS10": dgs10_obs[0][0] if dgs10_obs else None,
                "FEDFUNDS": fedfunds_obs[0][0] if fedfunds_obs else None,
                "CPIAUCSL": cpi_obs[0][0] if cpi_obs else None,
                "BAMLH0A0HYM2": hy_obs[0][0] if hy_obs else None,
            },
            "reference_date": latest_ref_date,
            "source": "fred",
        }
        return sanitize_json_numbers(payload)
    except Exception:
        return None


def _normalize_ratio_or_pct(raw_val: Any) -> float | None:
    """Converte pesos decimais (ex: `0.072`) em percentual (`7.2`), preservando valores já em `%`."""
    f = _clean_finite_float(raw_val)
    if f is None:
        return None
    if 0.0 <= abs(f) <= 1.0:
        return round(f * 100.0, 4)
    return round(f, 4)


def _extract_equity_multiples(eq_raw: Any, ticker_clean: str) -> dict[str, float | None]:
    """Extrai múltiplos da carteira de `funds_data.equity_holdings` (DataFrame ou dict) sem inventar dados."""
    out: dict[str, float | None] = {}
    if eq_raw is None:
        return out

    key_map = {
        "price/earnings": "price_to_earnings",
        "price/book": "price_to_book",
        "price/sales": "price_to_sales",
        "price/cashflow": "price_to_cashflow",
        "median market cap": "median_market_cap",
        "3 year earnings growth": "three_year_earnings_growth_pct",
    }

    if hasattr(eq_raw, "to_dict") and hasattr(eq_raw, "index"):
        try:
            cols = list(getattr(eq_raw, "columns", []))
            target_col = cols[0] if cols else None
            for c in cols:
                if str(c).strip().upper() == ticker_clean.upper():
                    target_col = c
                    break
            if target_col is not None:
                series_dict = eq_raw[target_col].to_dict()
                for raw_k, raw_v in series_dict.items():
                    norm_k = str(raw_k).strip().lower()
                    mapped = key_map.get(norm_k)
                    if mapped:
                        val = _clean_finite_float(raw_v)
                        if val is not None and val > 0:
                            # yfinance reporta P/E de funds_data às vezes como fração inversa E/P (ex: 0.036) ou múltiplo (ex: 27.5)
                            if mapped.startswith("price_to_") and val < 1.0:
                                val = _clean_finite_float(1.0 / val)
                            elif mapped == "three_year_earnings_growth_pct":
                                val = _normalize_ratio_or_pct(val)
                            out[mapped] = round(val, 4) if val is not None else None
        except Exception:
            pass
    elif isinstance(eq_raw, dict):
        for raw_k, raw_v in eq_raw.items():
            norm_k = str(raw_k).strip().lower()
            mapped = key_map.get(norm_k, norm_k)
            val = _clean_finite_float(raw_v)
            if val is not None:
                out[mapped] = round(val, 4)

    return out


def _ensure_ascii_ca_bundle() -> None:
    """Evita falha `curl: (77)` do `curl_cffi`/`yfinance` no Windows quando o caminho contém acentos."""
    try:
        import certifi

        ca_src = certifi.where()
        if ca_src and not ca_src.isascii():
            target = Path(tempfile.gettempdir()) / "coreassets_cacert.pem"
            if not target.exists() or target.stat().st_size == 0:
                shutil.copyfile(ca_src, target)
            if str(target).isascii():
                os.environ.setdefault("CURL_CA_BUNDLE", str(target))
                os.environ.setdefault("SSL_CERT_FILE", str(target))
    except Exception:
        pass


def fetch_etf_composition(ticker: str) -> dict[str, Any] | None:
    """Extrai `top_holdings`, `sector_weightings`, `equity_holdings` e concentração via `yfinance.funds_data`."""
    try:
        clean_ticker = str(ticker or "").strip().upper()
        if not clean_ticker:
            return None

        _ensure_ascii_ca_bundle()
        tk = yf.Ticker(clean_ticker)
        try:
            fd = tk.funds_data
        except Exception:
            fd = None

        top_holdings_list: list[dict[str, Any]] = []
        sector_weights_clean: dict[str, float] = {}
        equity_multiples: dict[str, float | None] = {}

        if fd is not None:
            # 1. Top Holdings
            try:
                th = fd.top_holdings
                if th is not None and hasattr(th, "iterrows"):
                    for sym_idx, row in th.iterrows():
                        row_dict = row.to_dict() if hasattr(row, "to_dict") else {}
                        name_val = str(row_dict.get("Name") or row_dict.get("name") or sym_idx).strip()
                        raw_pct = (
                            row_dict.get("Holding Percent")
                            if "Holding Percent" in row_dict
                            else row_dict.get("holdingPercent", row_dict.get("weight"))
                        )
                        pct_val = _normalize_ratio_or_pct(raw_pct)
                        if pct_val is not None and pct_val >= 0.0:
                            top_holdings_list.append(
                                {
                                    "symbol": str(sym_idx).strip().upper(),
                                    "name": name_val,
                                    "weight_pct": pct_val,
                                }
                            )
                elif isinstance(th, list):
                    for item in th:
                        if isinstance(item, dict):
                            pct_val = _normalize_ratio_or_pct(
                                item.get("holdingPercent") or item.get("weight_pct") or item.get("weight")
                            )
                            if pct_val is not None:
                                top_holdings_list.append(
                                    {
                                        "symbol": str(item.get("symbol") or "").strip().upper(),
                                        "name": str(item.get("holdingName") or item.get("name") or "").strip(),
                                        "weight_pct": pct_val,
                                    }
                                )
            except Exception:
                pass

            # 2. Sector Weightings
            try:
                sw = fd.sector_weightings
                if isinstance(sw, dict):
                    for sec_k, sec_v in sw.items():
                        pct_s = _normalize_ratio_or_pct(sec_v)
                        if pct_s is not None and pct_s >= 0.0:
                            sector_weights_clean[str(sec_k).strip()] = pct_s
                elif isinstance(sw, list):
                    for entry in sw:
                        if isinstance(entry, dict):
                            for sec_k, sec_v in entry.items():
                                pct_s = _normalize_ratio_or_pct(sec_v)
                                if pct_s is not None and pct_s >= 0.0:
                                    sector_weights_clean[str(sec_k).strip()] = pct_s
            except Exception:
                pass

            # 3. Equity Holdings (Múltiplos agregados da carteira)
            try:
                eq_h = fd.equity_holdings
                equity_multiples = _extract_equity_multiples(eq_h, clean_ticker)
            except Exception:
                pass

        top10_conc: float | None = None
        top5_conc: float | None = None
        if top_holdings_list:
            weights = [h["weight_pct"] for h in top_holdings_list[:10] if isinstance(h.get("weight_pct"), (int, float))]
            if weights:
                top10_conc = _clean_finite_float(round(min(100.0, sum(weights)), 2))
                top5_conc = _clean_finite_float(round(min(100.0, sum(weights[:5])), 2))

        diversification_score: float | None = None
        if top10_conc is not None or sector_weights_clean:
            scores_parts: list[float] = []
            if top10_conc is not None:
                # 15% top-10 -> ~90 pts; 65% top-10 -> ~25 pts
                conc_score = max(0.0, min(100.0, 100.0 - (max(0.0, top10_conc - 10.0) * 1.35)))
                scores_parts.append(conc_score)
            if sector_weights_clean:
                hhi = sum((w / 100.0) ** 2 for w in sector_weights_clean.values())
                sec_score = max(0.0, min(100.0, (1.0 - hhi) * 110.0))
                scores_parts.append(sec_score)
            if scores_parts:
                diversification_score = _clean_finite_float(round(sum(scores_parts) / len(scores_parts), 2))

        has_any = bool(top_holdings_list or sector_weights_clean or equity_multiples)
        payload = {
            "ticker": clean_ticker,
            "has_composition_data": has_any,
            "top_holdings": top_holdings_list,
            "holdings_count": len(top_holdings_list),
            "top5_weight_concentration_pct": top5_conc,
            "top10_weight_concentration_pct": top10_conc,
            "sector_weightings": sector_weights_clean,
            "sector_count": len(sector_weights_clean),
            "equity_holdings": equity_multiples,
            "etf_diversification_score": diversification_score,
            "reference_date": datetime.now(timezone.utc).date().isoformat(),
            "source": "yfinance_funds_data",
        }
        return sanitize_json_numbers(payload)
    except Exception:
        return None


def enrich_asset_collected_data(
    collected: AssetCollectedData,
    *,
    fred_data: dict[str, Any] | None = None,
    binance_data: dict[str, Any] | None = None,
    defillama_data: dict[str, Any] | None = None,
    etf_data: dict[str, Any] | None = None,
) -> AssetCollectedData:
    """Injeta métricas reais dos provedores gratuitos em `AssetCollectedData` sem sobrescrever fontes primárias válidas."""
    enriched = collected.model_copy(deep=True)
    today_iso = datetime.now(timezone.utc).date().isoformat()

    def _inject(key: str, val: Any, source: str, ref_dt: str | None = None, is_proxy: bool = False) -> None:
        clean_v = _clean_finite_float(val)
        if clean_v is None:
            return
        if _clean_finite_float(enriched.metrics.get(key)) is None:
            enriched.metrics[key] = clean_v
            enriched.metric_sources[key] = MetricProvenance(
                value=clean_v,
                source_used=source,
                reference_date=ref_dt or enriched.reference_date or today_iso,
                period="latest",
                is_proxy=is_proxy,
            )

    # 1. FRED Macro -> S&P 500 (^GSPC) e contexto macro EUA
    if isinstance(fred_data, dict):
        ref_dt = fred_data.get("reference_date")
        enriched.metadata["fred_macro"] = sanitize_json_numbers(fred_data)
        _inject("us_10y_yield_pct", fred_data.get("dgs10_pct"), "fred", ref_dt)
        _inject("macro_rates_stress_pct", fred_data.get("macro_rates_stress_pct"), "fred", ref_dt)
        # Equity Risk Premium (E/P - DGS10) quando múltiplo P/E real estiver disponível
        dgs10 = _clean_finite_float(fred_data.get("dgs10_pct"))
        idx_pe = (
            _clean_finite_float(enriched.metrics.get("index_forward_pe"))
            or _clean_finite_float(enriched.metrics.get("forward_pe"))
            or _clean_finite_float(enriched.metrics.get("pe_ratio"))
            or (
                _clean_finite_float((etf_data or {}).get("equity_holdings", {}).get("price_to_earnings"))
                if isinstance(etf_data, dict)
                else None
            )
        )
        if dgs10 is not None and idx_pe is not None and idx_pe > 0:
            erp = ((1.0 / idx_pe) * 100.0) - dgs10
            _inject("equity_risk_premium_pct", round(erp, 3), "fred", ref_dt)

    # 2. Binance OHLCV + DefiLlama -> Criptoativos (BTC-USD)
    if isinstance(binance_data, dict):
        ref_dt = binance_data.get("reference_date")
        enriched.metadata["binance_ohlcv_summary"] = {
            k: v for k, v in binance_data.items() if k != "klines"
        }
        for m_key in (
            "return_3m_pct",
            "return_6m_pct",
            "return_12m_pct",
            "momentum_composite_pct",
            "volatility_annualized_pct",
            "vol_drawdown_risk_pct",
            "institutional_accumulation_score",
        ):
            _inject(m_key, binance_data.get(m_key), "binance", ref_dt)
        rows_cnt = binance_data.get("rows_count")
        if isinstance(rows_cnt, int) and rows_cnt > enriched.history_points:
            enriched.history_points = rows_cnt

    if isinstance(defillama_data, dict):
        ref_dt = defillama_data.get("reference_date")
        enriched.metadata["defillama"] = sanitize_json_numbers(defillama_data)
        _inject("ecosystem_activity_growth_pct", defillama_data.get("tvl_change_30d_pct"), "defillama", ref_dt)
        tvl_usd = _clean_finite_float(defillama_data.get("tvl_usd"))
        if tvl_usd is not None and tvl_usd > 0:
            # Escala logarítmica determinística baseada em TVL auditável on-chain ($10M -> ~40, $1B -> ~75, $10B+ -> ~92)
            sec_score = max(20.0, min(96.0, 20.0 + (math.log10(max(1.0, tvl_usd)) - 6.0) * 16.0))
            _inject("protocol_security_decentralization_score", round(sec_score, 2), "defillama", ref_dt, is_proxy=True)

    # 3. Composição de ETFs (`funds_data`) -> ETFs EUA (e concentração Top-10 do S&P 500 via SPY quando fornecido)
    if isinstance(etf_data, dict) and etf_data.get("has_composition_data"):
        ref_dt = etf_data.get("reference_date")
        enriched.metadata["etf_composition"] = sanitize_json_numbers(etf_data)
        _inject("top10_weight_concentration_pct", etf_data.get("top10_weight_concentration_pct"), "yfinance_funds_data", ref_dt)
        _inject("etf_diversification_score", etf_data.get("etf_diversification_score"), "yfinance_funds_data", ref_dt)

        eq = etf_data.get("equity_holdings") if isinstance(etf_data.get("equity_holdings"), dict) else {}
        pe_val = _clean_finite_float(eq.get("price_to_earnings"))
        growth_3y = _clean_finite_float(eq.get("three_year_earnings_growth_pct"))
        if pe_val is not None:
            if enriched.asset_class == "sp500_indice":
                _inject("index_forward_pe", pe_val, "yfinance_funds_data", ref_dt)
            else:
                _inject("pe_ratio", pe_val, "yfinance_funds_data", ref_dt)
        if growth_3y is not None:
            if enriched.asset_class == "sp500_indice":
                _inject("index_agg_eps_growth_pct", growth_3y, "yfinance_funds_data", ref_dt)
            else:
                _inject("etf_underlying_growth_pct", growth_3y, "yfinance_funds_data", ref_dt)
        if enriched.asset_class == "etfs_eua" and etf_data.get("etf_diversification_score") is not None:
            _inject(
                "etf_underlying_quality_score",
                etf_data.get("etf_diversification_score"),
                "yfinance_funds_data",
                ref_dt,
            )

    return enriched


def _assert_no_nan_or_inf(obj: Any) -> None:
    if isinstance(obj, float):
        assert not math.isnan(obj) and not math.isinf(obj), f"Valor não finito detectado: {obj}"
    elif isinstance(obj, dict):
        for v in obj.values():
            _assert_no_nan_or_inf(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _assert_no_nan_or_inf(v)


def run_offline_tests() -> None:
    """Testes determinísticos offline de conversão de tickers, métricas OHLCV e sanitização NaN/Inf."""
    # 1. Conversão de tickers Binance
    assert normalize_binance_symbol("BTC-USD") == "BTCUSDT"
    assert normalize_binance_symbol("eth-usd") == "ETHUSDT"
    assert normalize_binance_symbol("BTCUSDT") == "BTCUSDT"
    assert normalize_binance_symbol("^GSPC") is None
    assert normalize_binance_symbol("") is None

    # 2. Sanitização estrita de NaN e Inf
    dirty = {
        "a": float("nan"),
        "b": float("inf"),
        "c": float("-inf"),
        "nested": [1.25, float("nan"), {"x": float("inf"), "ok": 42.0}],
    }
    cleaned = sanitize_json_numbers(dirty)
    _assert_no_nan_or_inf(cleaned)
    assert cleaned["a"] is None and cleaned["b"] is None and cleaned["c"] is None
    assert cleaned["nested"][1] is None and cleaned["nested"][2]["x"] is None
    assert cleaned["nested"][2]["ok"] == 42.0

    # 3. Cálculo offline determinístico de klines e enriquecimento seguro de AssetCollectedData
    closes_fixture = [100.0 + i * 0.5 for i in range(200)]
    vols_fixture = [1_000_000.0 + (i % 7) * 50_000.0 for i in range(200)]
    q_metrics = _compute_klines_quant_metrics(closes_fixture, vols_fixture)
    _assert_no_nan_or_inf(q_metrics)
    assert q_metrics["return_3m_pct"] is not None and q_metrics["return_3m_pct"] > 0.0
    assert q_metrics["volatility_annualized_pct"] is not None and q_metrics["volatility_annualized_pct"] >= 0.0
    assert 0.0 <= (q_metrics["institutional_accumulation_score"] or 0.0) <= 100.0

    # 4. Fallback silencioso de FRED sem chave no ambiente
    saved_key = os.environ.pop("FRED_API_KEY", None)
    try:
        # Desabilita load_dotenv temporariamente para validar retorno silencioso None sem chave
        global load_dotenv
        orig_loader = load_dotenv
        load_dotenv = None  # type: ignore[assignment]
        try:
            assert fetch_fred_macro() is None
        finally:
            load_dotenv = orig_loader
    finally:
        if saved_key is not None:
            os.environ["FRED_API_KEY"] = saved_key


if __name__ == "__main__":
    run_offline_tests()
    print("[OK] free_providers.py: todos os testes offline determinísticos aprovados.")
