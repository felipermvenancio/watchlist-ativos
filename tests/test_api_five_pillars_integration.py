"""Validação automatizada da integração dos 5 Pilares, Cache Persistente, Top 10 e Timer BRT."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch
from zoneinfo import ZoneInfo

os.environ["SKIP_VIP_SCHEDULER"] = "1"
os.environ["SKIP_STARTUP_RADAR"] = "1"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import BackgroundTasks
from fastapi.responses import JSONResponse
from starlette.requests import Request

import src.api_server as api_server
import src.database as db_mod
import src.models as models_mod
import src.quant_strategist as qs_mod
from src.models import (
    AssetCollectedData,
    INDIVIDUAL_CACHE_TTL_SECONDS,
    MetricProvenance,
    RADAR_CACHE_TTL_SECONDS,
    build_refresh_metadata,
    ensure_asset_analysis_cache_table,
    get_db_connection,
)

PROHIBITED_REGEX = re.compile(r"(?i)(yfinance|yfdataexception|sqlite|\bNaN\b|\bInfinity\b|-Infinity)")
IMPERATIVE_REGEX = re.compile(r"(?i)\b(compre|recomendamos|invista|forte compra|strong_buy|strong buy)\b")


class YFDataException(RuntimeError):
    """Simula falha técnica interna do provedor externo."""


def _make_request(path: str, query_string: str = "") -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query_string.encode("utf-8"),
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    return Request(scope)


def _assert_clean_json_response(resp: JSONResponse, expected_status: int) -> dict:
    assert resp.status_code == expected_status, f"Status esperado {expected_status}, obtido {resp.status_code}: {resp.body!r}"
    raw_text = resp.body.decode("utf-8") if isinstance(resp.body, (bytes, bytearray)) else str(resp.body)
    match = PROHIBITED_REGEX.search(raw_text)
    assert match is None, f"Termo técnico/numérico proibido encontrado no JSON: {match.group(0)}"
    parsed = json.loads(raw_text)
    assert isinstance(parsed, dict)
    return parsed


def _assert_clean_testclient_response(resp, expected_status: int) -> dict:
    assert resp.status_code == expected_status, f"Status esperado {expected_status}, obtido {resp.status_code}: {resp.text}"
    match = PROHIBITED_REGEX.search(resp.text)
    assert match is None, f"Termo técnico/numérico proibido encontrado no JSON: {match.group(0)}"
    parsed = json.loads(resp.text)
    assert isinstance(parsed, dict)
    return parsed


def _assert_valid_refresh_metadata(meta: dict) -> None:
    assert isinstance(meta, dict), "refresh_metadata ausente"
    assert isinstance(meta.get("last_updated_at"), str) and len(meta["last_updated_at"]) >= 19
    assert isinstance(meta.get("next_refresh_at"), str) and len(meta["next_refresh_at"]) >= 19
    datetime.fromisoformat(meta["last_updated_at"])
    datetime.fromisoformat(meta["next_refresh_at"])
    assert isinstance(meta.get("seconds_until_next_refresh"), int)
    assert meta["seconds_until_next_refresh"] >= 0
    assert meta.get("market_status") in ("open", "after_hours")


def _make_mock_collected_petr4() -> AssetCollectedData:
    return AssetCollectedData(
        ticker="PETR4.SA",
        resolved_symbol="PETR4.SA",
        asset_class="b3_acoes",
        metadata={
            "name": "Petrobras PN",
            "long_name": "Petróleo Brasileiro S.A. - Petrobras",
            "sector": "Energia",
            "currency": "BRL",
        },
        metrics={
            "last_price": 38.45,
            "daily_change_pct": 1.25,
            "roic_pct": 22.4,
            "earnings_revenue_growth_pct": 14.2,
            "net_debt_to_ebitda": 0.95,
            "pe_ratio": 5.4,
            "ev_to_ebitda": 3.8,
            "target_upside_pct": 18.5,
            "institutional_accumulation_score": 74.0,
            "momentum_composite_pct": 12.6,
            "vol_drawdown_risk_pct": 24.0,
            "rsi_14": 54.2,
            "volatility_annualized_pct": 26.5,
            "max_drawdown_12m_pct": -15.3,
            "dividend_yield_pct": 13.8,
            "p_vp": 1.15,
            # Inclui propositalmente float('nan') para validar higienização recursiva sem NaN
            "governance_risk_index": float("nan"),
        },
        metric_sources={
            "roic_pct": MetricProvenance(value=22.4, source_used="yfinance", reference_date="2026-12-08"),
            "pe_ratio": MetricProvenance(value=5.4, source_used="yfinance", reference_date="2026-12-08"),
        },
        history_points=252,
        reference_date="2026-12-08",
        as_of_date="2026-12-08",
        evaluated_at=datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(),
        primary_price_source="yfinance",
        primary_fundamentals_source="yfinance",
        collection_status="ok",
    )


def run_all_validations(*, use_testclient: bool = False) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_db = Path(tmp_dir) / "test_cache_validation.db"

        orig_get_eff = db_mod.get_effective_db_path
        db_mod.get_effective_db_path = lambda db_path=None: Path(db_path) if db_path else tmp_db
        try:
            ensure_asset_analysis_cache_table(tmp_db)
            api_server.ANALYSIS_CACHE.clear()
            api_server._RUNTIME_CACHE["analyze_snapshots"] = {}
            api_server._RADAR_BG_IN_FLIGHT.clear()
            qs_mod._FREE_MACRO_CACHE["bcb"] = {"ts": 0.0, "data": None}
            qs_mod._FREE_MACRO_CACHE["fred"] = {"ts": 0.0, "data": None}

            network_counter = {"fetch_calls": 0, "bg_calls": 0}

            def _fake_fetch_asset_data(ticker: str, asset_class=None, **kwargs):
                network_counter["fetch_calls"] += 1
                return _make_mock_collected_petr4()

            def _fake_bg_refresh(*args, **kwargs):
                network_counter["bg_calls"] += 1

            client = None
            if use_testclient:
                from fastapi.testclient import TestClient

                client = TestClient(api_server.app)

            def _call_analyze(ticker: str, horizon: str) -> dict | tuple[int, dict]:
                if client is not None:
                    r = client.get(f"/api/analyze/{ticker}?horizon={horizon}")
                    return r.status_code, _assert_clean_testclient_response(r, r.status_code)
                req = _make_request(f"/api/analyze/{ticker}", f"horizon={horizon}")
                resp = api_server.analyze_ticker_ondemand(
                    raw_ticker=ticker,
                    request=req,
                    market=None,
                    chart_days=90,
                    horizon=horizon,
                    force_refresh=False,
                )
                return resp.status_code, _assert_clean_json_response(resp, resp.status_code)

            def _call_top10(market: str, horizon: str) -> tuple[int, dict, BackgroundTasks]:
                if client is not None:
                    r = client.get(f"/api/top10?market={market}&horizon={horizon}")
                    return r.status_code, _assert_clean_testclient_response(r, r.status_code), BackgroundTasks()
                bg = BackgroundTasks()
                resp = api_server.get_top10_prospective_endpoint(
                    background_tasks=bg,
                    market=market,
                    horizon=horizon,
                    force_refresh=False,
                )
                return resp.status_code, _assert_clean_json_response(resp, resp.status_code), bg

            def _call_fiis(horizon: str) -> tuple[int, dict]:
                if client is not None:
                    r = client.get(f"/api/fiis?horizon={horizon}")
                    return r.status_code, _assert_clean_testclient_response(r, r.status_code)
                bg = BackgroundTasks()
                resp = api_server.get_fiis_radar_endpoint(
                    background_tasks=bg,
                    horizon=horizon,
                    limit=50,
                    force_refresh=False,
                )
                return resp.status_code, _assert_clean_json_response(resp, resp.status_code)

            def _call_data_radar_br() -> tuple[int, dict]:
                if client is not None:
                    r = client.get("/data/radar_br.json")
                    return r.status_code, _assert_clean_testclient_response(r, r.status_code)
                bg = BackgroundTasks()
                resp = api_server.serve_dynamic_radar_json_file(
                    radar_filename="radar_br.json",
                    background_tasks=bg,
                    horizon="curto",
                    force_refresh=False,
                )
                return resp.status_code, _assert_clean_json_response(resp, resp.status_code)

            # Isola totalmente chamadas externas de rede e BackgroundTasks no teste
            with (
                patch.object(api_server, "_revalidate_radar_market_sequential_bg", side_effect=_fake_bg_refresh),
                patch.object(api_server, "fetch_smart_money", return_value=None),
                patch.object(api_server, "_get_cached_context", return_value=({}, None, None)),
            ):
                # =====================================================================
                # 1. Primeira chamada calcula e salva no cache; segunda usa cache sem rede
                # =====================================================================
                with (
                    patch.object(qs_mod, "fetch_asset_data", side_effect=_fake_fetch_asset_data),
                    patch.object(qs_mod, "fetch_bcb_macro", return_value={"selic_pct": 11.25}),
                    patch.object(qs_mod, "fetch_fred_macro", return_value={"us_10y_pct": 4.2}),
                    patch.object(qs_mod, "fetch_asset_news", return_value=[{"title": "Petrobras divulga produção trimestral"}]),
                ):
                    st1, d1 = _call_analyze("PETR4", "curto")
                    assert st1 == 200
                    assert network_counter["fetch_calls"] == 1
                    assert d1["cached"] is False
                    assert d1["ticker"] == "PETR4.SA"
                    assert d1["horizon"] == "curto"

                # Valida persistência real na tabela `asset_analysis_cache`
                with get_db_connection(tmp_db) as conn:
                    row = conn.execute(
                        "SELECT ticker, horizon, data_source, data_coverage_pct, updated_at FROM asset_analysis_cache WHERE ticker = ? AND horizon = ?",
                        ("PETR4.SA", "curto"),
                    ).fetchone()
                    assert row is not None, "Registro não foi salvo em asset_analysis_cache"
                    assert row["ticker"] == "PETR4.SA"
                    assert row["horizon"] == "curto"
                    assert float(row["data_coverage_pct"]) > 0.0

                # Segunda chamada: se bater na rede, explode AssertionError!
                with (
                    patch.object(qs_mod, "fetch_asset_data", side_effect=AssertionError("Não deveria acessar a rede no cache hit!")),
                    patch.object(qs_mod, "fetch_bcb_macro", side_effect=AssertionError("Não deveria acessar BCB no cache hit!")),
                    patch.object(qs_mod, "fetch_fred_macro", side_effect=AssertionError("Não deveria acessar FRED no cache hit!")),
                    patch.object(qs_mod, "fetch_asset_news", side_effect=AssertionError("Não deveria acessar notícias no cache hit!")),
                ):
                    st2, d2 = _call_analyze("PETR4", "curto")
                    assert st2 == 200
                    assert d2["cached"] is True
                    assert network_counter["fetch_calls"] == 1

                # =====================================================================
                # 2. Campos dos 5 Pilares, Memória Transparente, CVM/SEC e Timer BRT
                # =====================================================================
                assert set(d1["pillars"].keys()) == {"F", "V", "S", "C", "R"}
                assert isinstance(d1["opportunity_score"], (int, float))
                assert isinstance(d1["boom_potential_score"], (int, float))
                assert isinstance(d1["security_score"], (int, float))
                assert d1["confidence_level"] in ("alta", "media", "baixa")
                assert isinstance(d1["data_coverage_pct"], (int, float))

                assert 4 <= len(d1["a_favor"]) <= 5, f"a_favor fora de 4..5 itens: {d1['a_favor']}"
                assert 3 <= len(d1["riscos_premissas"]) <= 4, f"riscos_premissas fora de 3..4 itens: {d1['riscos_premissas']}"
                assert d1["memoria_transparente"]["a_favor"] == d1["a_favor"]
                assert d1["memoria_transparente"]["riscos_premissas"] == d1["riscos_premissas"]

                for item_txt in d1["a_favor"] + d1["riscos_premissas"]:
                    assert IMPERATIVE_REGEX.search(item_txt) is None, f"Violação CVM/SEC detectada: {item_txt}"

                _assert_valid_refresh_metadata(d1["refresh_metadata"])

                # =====================================================================
                # 3. Fallback Resiliente (YFDataException com cache vencido e sem cache)
                # =====================================================================
                expired_ts = (datetime.now(ZoneInfo("America/Sao_Paulo")) - timedelta(hours=2)).isoformat()
                with get_db_connection(tmp_db) as conn:
                    conn.execute(
                        "UPDATE asset_analysis_cache SET updated_at = ? WHERE ticker = ? AND horizon = ?",
                        (expired_ts, "PETR4.SA", "curto"),
                    )

                with patch.object(
                    qs_mod,
                    "fetch_asset_data",
                    side_effect=YFDataException("yfinance YFDataException SQLite timeout internal error"),
                ):
                    st_stale, d_stale = _call_analyze("PETR4", "curto")
                    assert st_stale == 200
                    assert d_stale["cached"] is True
                    assert d_stale["stale_fallback"] is True
                    assert "última atualização" in d_stale.get("stale_cache_warning", "").lower()
                    _assert_valid_refresh_metadata(d_stale["refresh_metadata"])

                    # Ativo inédito sem cache salvo -> erro JSON limpo e genérico sem termos técnicos
                    st_nocache, d_nocache = _call_analyze("MGLU3", "curto")
                    assert st_nocache == 503
                    assert d_nocache["status"] == "error"
                    _assert_valid_refresh_metadata(d_nocache["refresh_metadata"])

                # =====================================================================
                # 4. Bloqueio do horizonte `medio` para `BTC-USD`
                # =====================================================================
                st_btc, d_btc = _call_analyze("BTC-USD", "medio")
                assert st_btc == 400
                assert d_btc["status"] == "error"
                assert d_btc["allowed_horizons"] == ["curto", "longo"]
                assert "criptoativos" in d_btc["message"].lower()
                _assert_valid_refresh_metadata(d_btc["refresh_metadata"])

                # =====================================================================
                # 5. Top 10 Prospectivo, Daily Radar, Ordenação e BackgroundTasks isolado
                # =====================================================================
                st_top10, d_top10, _ = _call_top10("BR", "curto")
                assert st_top10 == 200
                assert d_top10["status"] == "ok"
                assert d_top10["horizon"] == "curto"
                assert isinstance(d_top10.get("top10"), list) and len(d_top10["top10"]) > 0
                assert len(d_top10["top10"]) <= 10
                _assert_valid_refresh_metadata(d_top10["refresh_metadata"])

                opp_scores = [float(a["opportunity_score"]) for a in d_top10["top10"] if a.get("opportunity_score") is not None]
                assert opp_scores == sorted(opp_scores, reverse=True), "Top 10 não está ordenado por opportunity_score!"

                sample_rank_item = d_top10["top10"][0]
                for required_field in (
                    "opportunity_score",
                    "boom_potential_score",
                    "security_score",
                    "confidence_level",
                    "data_coverage_pct",
                ):
                    assert required_field in sample_rank_item, f"Campo {required_field} ausente no Top 10"

                # Valida que em pregão aberto a revalidação é agendada via BackgroundTasks sem travar a resposta
                with (
                    patch.object(api_server, "is_exchange_trading_hours", return_value=True),
                    patch.object(models_mod, "is_exchange_trading_hours", return_value=True),
                ):
                    st_top10_open, d_top10_open, bg_open = _call_top10("BR", "curto")
                    assert st_top10_open == 200
                    assert d_top10_open["refresh_metadata"]["market_status"] == "open"
                    if client is None:
                        assert len(bg_open.tasks) == 1

                # Valida compatibilidade de endpoints existentes (/api/health, /api/fiis, /data/radar_br.json)
                health_dict = api_server.health_check()
                assert health_dict["status"] == "ok"

                st_fiis, d_fiis = _call_fiis("longo")
                assert st_fiis == 200
                _assert_valid_refresh_metadata(d_fiis["refresh_metadata"])

                st_data_br, d_data_br = _call_data_radar_br()
                assert st_data_br == 200
                _assert_valid_refresh_metadata(d_data_br["refresh_metadata"])

            # =====================================================================
            # 6. Validação Determinística das Regras de Horário de Pregão (BRT)
            # =====================================================================
            brt = ZoneInfo("America/Sao_Paulo")
            wed_open = datetime(2026, 12, 9, 14, 0, 0, tzinfo=brt)
            meta_open = build_refresh_metadata(
                last_updated_at=wed_open - timedelta(minutes=10),
                ttl_seconds=INDIVIDUAL_CACHE_TTL_SECONDS,
                is_crypto_asset=False,
                now_dt=wed_open,
            )
            assert meta_open["market_status"] == "open"
            assert meta_open["seconds_until_next_refresh"] == 1200

            tue_night = datetime(2026, 12, 8, 22, 15, 0, tzinfo=brt)
            meta_after = build_refresh_metadata(
                last_updated_at=tue_night - timedelta(hours=4),
                ttl_seconds=RADAR_CACHE_TTL_SECONDS,
                is_crypto_asset=False,
                now_dt=tue_night,
            )
            assert meta_after["market_status"] == "after_hours"
            next_open_dt = datetime.fromisoformat(meta_after["next_refresh_at"])
            assert (next_open_dt.year, next_open_dt.month, next_open_dt.day, next_open_dt.hour, next_open_dt.minute) == (
                2026,
                12,
                9,
                9,
                30,
            )
            assert meta_after["seconds_until_next_refresh"] > 0

            fri_night = datetime(2026, 12, 11, 19, 0, 0, tzinfo=brt)
            meta_wknd = build_refresh_metadata(
                last_updated_at=fri_night - timedelta(hours=1),
                ttl_seconds=RADAR_CACHE_TTL_SECONDS,
                is_crypto_asset=False,
                now_dt=fri_night,
            )
            assert meta_wknd["market_status"] == "after_hours"
            mon_open_dt = datetime.fromisoformat(meta_wknd["next_refresh_at"])
            assert mon_open_dt.weekday() == 0 and mon_open_dt.hour == 9 and mon_open_dt.minute == 30

            sat_night = datetime(2026, 12, 12, 23, 0, 0, tzinfo=brt)
            meta_crypto = build_refresh_metadata(
                last_updated_at=sat_night - timedelta(minutes=5),
                ttl_seconds=INDIVIDUAL_CACHE_TTL_SECONDS,
                is_crypto_asset=True,
                now_dt=sat_night,
            )
            assert meta_crypto["market_status"] == "open"
            assert meta_crypto["seconds_until_next_refresh"] == 1500

            print("ALL_FIVE_PILLARS_API_VALIDATIONS_PASSED")
        finally:
            db_mod.get_effective_db_path = orig_get_eff


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--testclient", action="store_true", help="Executa via FastAPI TestClient")
    args = parser.parse_args()
    run_all_validations(use_testclient=args.testclient)
