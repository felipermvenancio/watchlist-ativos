"""Router FastAPI dos serviços avançados (`/api/svc/*`). Isolado do motor cripto e dos motores originais."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from src.services import normalize_ticker
from src.services.chart_service import build_fed_vs_m2_chart, build_macro_chart, build_price_chart, build_revenue_chart
from src.services.dca_simulator import parse_broker_csv, simulate_dca
from src.services.macro_service import get_bls_series, get_eia_energy, get_macro_overview
from src.services.ml_predictor import predict_trend
from src.services.peers_news_service import get_curated_news, get_rivals
from src.services.providers import get_forex_rate, providers_status
from src.services.sec_service import get_institutional_fundamentals

router = APIRouter(prefix="/api/svc", tags=["services"])


def _ok(payload: Any, code: int = 200) -> JSONResponse:
    import json, math

    def clean(o: Any) -> Any:
        if isinstance(o, float):
            return None if (math.isnan(o) or math.isinf(o)) else o
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        return o

    return JSONResponse(status_code=code, content=json.loads(json.dumps(clean(payload), default=str)))


async def _safe(fn, *args, timeout_sec: float = 18.0, **kwargs) -> JSONResponse:
    try:
        res = await asyncio.wait_for(run_in_threadpool(fn, *args, **kwargs), timeout=timeout_sec)
        return _ok(res)
    except asyncio.TimeoutError:
        return _ok({"status": "error", "message": "Dados indisponíveis (tempo limite excedido).", "data": []}, 200)
    except Exception as exc:  # serviços nunca derrubam a API
        return _ok({"status": "error", "message": f"Dados indisponíveis ({exc.__class__.__name__}).", "data": []}, 200)


@router.get("/status")
def svc_status() -> JSONResponse:
    return _ok({"status": "ok", "providers": providers_status()})


@router.get("/predict/{ticker}")
async def svc_predict(ticker: str, horizon: int = Query(5, ge=1, le=15)) -> JSONResponse:
    return await _safe(predict_trend, normalize_ticker(ticker), horizon)


@router.get("/dca/{ticker}")
async def svc_dca(
    ticker: str,
    amount: float = Query(500.0, gt=0),
    frequency: str = Query("mensal"),
    years: float = Query(3.0, ge=0.25, le=10),
) -> JSONResponse:
    return await _safe(simulate_dca, normalize_ticker(ticker), amount, frequency, years)


@router.post("/portfolio/import-csv")
async def svc_import_csv(payload: dict[str, Any] = Body(...)) -> JSONResponse:
    """Importa CSV de corretora e calcula Retorno Real (com dividendos) comparado ao S&P 500."""
    evaluate = bool(payload.get("evaluate_market", True))
    return await _safe(parse_broker_csv, str(payload.get("content") or ""), evaluate_market=evaluate)


@router.get("/fundamentals/{ticker}")
async def svc_fundamentals(ticker: str) -> JSONResponse:
    return await _safe(get_institutional_fundamentals, normalize_ticker(ticker))


@router.get("/rivals/{ticker}")
async def svc_rivals(ticker: str, limit: int = Query(5, ge=1, le=10)) -> JSONResponse:
    return await _safe(get_rivals, normalize_ticker(ticker), limit)


@router.get("/news/{ticker}")
async def svc_news(ticker: str, limit: int = Query(5, ge=1, le=10)) -> JSONResponse:
    return await _safe(get_curated_news, normalize_ticker(ticker), limit)


@router.get("/macro")
async def svc_macro(years: int = Query(10, ge=1, le=20)) -> JSONResponse:
    return await _safe(get_macro_overview, years)


@router.get("/macro/charts")
async def svc_macro_charts(years: int = Query(10, ge=1, le=20)) -> JSONResponse:
    def _build() -> dict[str, Any]:
        ov = get_macro_overview(years)
        ser = ov.get("series", {})
        return {
            "status": ov.get("status"),
            "liquidity_regime": ov.get("liquidity_regime"),
            "charts": {
                "fed_vs_m2": build_fed_vs_m2_chart(ser),
                **{k: build_macro_chart(ser, k) for k in ("fed_funds", "m2", "cpi", "unemployment")},
            },
            "latest": {k: v.get("latest") for k, v in ser.items()},
            "energy": ov.get("energy"),
            "source": ov.get("source"),
        }

    return await _safe(_build)


@router.get("/macro/energy")
async def svc_energy() -> JSONResponse:
    return await _safe(get_eia_energy)


@router.get("/macro/bls")
async def svc_bls(series: str = Query("LNS14000000")) -> JSONResponse:
    return await _safe(get_bls_series, series)


@router.get("/forex/{pair}")
async def svc_forex(pair: str) -> JSONResponse:
    return await _safe(get_forex_rate, pair.upper())


@router.get("/chart/price/{ticker}")
async def svc_chart_price(ticker: str, years: int = Query(5, ge=1, le=10)) -> JSONResponse:
    return await _safe(build_price_chart, normalize_ticker(ticker), years)


@router.get("/chart/revenue/{ticker}")
async def svc_chart_revenue(ticker: str) -> JSONResponse:
    return await _safe(build_revenue_chart, normalize_ticker(ticker))
