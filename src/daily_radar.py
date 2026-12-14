"""Motor de Execução 1: Radar Diário US & Crypto (S&P 500 + US ETFs + Crypto em USD).

Orquestra ativos diários em bases isoladas em USD:
- Mercado Global (EUA / S&P 500 Top 50 em USD) -> salvo em `data/radar_us.json`
- ETFs & ADRs EUA (USD) -> salvo em `data/radar_us_etfs.json`
- Mercado Cripto (USD) -> salvo em `data/radar_crypto.json`
- Índice consolidado de metadados -> salvo em `data/latest_radar.json`

Regras Claras e One Never:
- Controle rigoroso de Rate Limit (`time.sleep`) entre lotes e requisições para evitar bloqueio de IP.
- Todos os ativos são avaliados estritamente em USD.
- Nunca emite ordens reais nem afirma que nota 100 garante lucro.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.auto_discovery import discover_sp500_top_liquid
from src.crypto_engine import (
    CRYPTO_ENGINE_FORMULAS,
    CRYPTO_METHODOLOGY_BANNER,
    avaliar_cripto,
    build_crypto_research_links,
)
from src.macro_analyst import MacroAnalyst, build_asset_research_links
from src.quant_strategist import METHODOLOGY_NOTES, QuantStrategist, compute_sector_trends
from src.risk_manager import (
    CONVICTION_DISCLAIMER,
    HORIZON_FORMULAS,
    RiskManager,
    evaluate_asset_unified,
)
from src.scoring import (
    CRYPTO_HORIZON_FORMULAS,
    TAKE_PROFIT_FORMULA,
    TAKE_PROFIT_WARNING,
    TECHNICAL_LONG_TERM_FORMULA,
)
from src.tactical_zones import compute_tactical_zones

DISCLAIMER_TEXT = (
    "AVISO IMPORTANTE: Painel multi-mercado e multi-horizonte exclusivamente educacional. "
    "Nunca emite ordens reais, nunca mistura mercados diferentes no mesmo ranking, nunca mistura "
    "notas entre horizontes e nenhuma nota (mesmo 100) garante lucro."
)

# Lista oficial — Mercado Cripto Top 15 (principais pares em USD)
CRYPTO_OFFICIAL_ASSETS: list[dict[str, Any]] = [
    {"ticker": "BTC-USD", "name": "Bitcoin (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Layer 1", "liquidity_rank": 1},
    {"ticker": "ETH-USD", "name": "Ethereum (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Smart Contracts", "liquidity_rank": 2},
    {"ticker": "SOL-USD", "name": "Solana (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Smart Contracts", "liquidity_rank": 3},
    {"ticker": "BNB-USD", "name": "BNB (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Exchange / L1", "liquidity_rank": 4},
    {"ticker": "XRP-USD", "name": "XRP (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Pagamentos", "liquidity_rank": 5},
    {"ticker": "ADA-USD", "name": "Cardano (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Smart Contracts", "liquidity_rank": 6},
    {"ticker": "AVAX-USD", "name": "Avalanche (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Smart Contracts", "liquidity_rank": 7},
    {"ticker": "DOGE-USD", "name": "Dogecoin (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Comunidade", "liquidity_rank": 8},
    {"ticker": "LINK-USD", "name": "Chainlink (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Oráculos", "liquidity_rank": 9},
    {"ticker": "DOT-USD", "name": "Polkadot (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Interoperabilidade", "liquidity_rank": 10},
    {"ticker": "MATIC-USD", "name": "Polygon / MATIC (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Layer 2", "liquidity_rank": 11},
    {"ticker": "LTC-USD", "name": "Litecoin (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Pagamentos", "liquidity_rank": 12},
    {"ticker": "BCH-USD", "name": "Bitcoin Cash (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Pagamentos", "liquidity_rank": 13},
    {"ticker": "UNI-USD", "name": "Uniswap (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · DeFi", "liquidity_rank": 14},
    {"ticker": "ATOM-USD", "name": "Cosmos (USD)", "asset_class": "Cripto", "sector": "Criptomoedas · Interoperabilidade", "liquidity_rank": 15},
]

# Listas oficiais — Mercado Global (USD): ETFs & ADRs negociados em Nova York
US_ETFS_OFFICIAL_ASSETS: list[dict[str, Any]] = [
    {
        "ticker": "SPY",
        "name": "SPDR S&P 500 ETF Trust (S&P 500)",
        "asset_class": "ETF EUA",
        "sector": "ETF EUA · S&P 500",
        "liquidity_rank": 1,
    },
    {
        "ticker": "VOO",
        "name": "Vanguard S&P 500 ETF (S&P 500)",
        "asset_class": "ETF EUA",
        "sector": "ETF EUA · S&P 500",
        "liquidity_rank": 2,
    },
    {
        "ticker": "QQQ",
        "name": "Invesco QQQ Trust (Nasdaq 100)",
        "asset_class": "ETF EUA",
        "sector": "ETF EUA · Nasdaq 100",
        "liquidity_rank": 3,
    },
]

US_ADRS_OFFICIAL_ASSETS: list[dict[str, Any]] = [
    {
        "ticker": "PBR",
        "name": "Petrobras ADR (USD)",
        "asset_class": "ADR EUA",
        "sector": "ADR · Energia (Brasil)",
        "liquidity_rank": 4,
    },
    {
        "ticker": "BABA",
        "name": "Alibaba Group ADR (USD)",
        "asset_class": "ADR EUA",
        "sector": "ADR · Big Tech China",
        "liquidity_rank": 5,
    },
    {
        "ticker": "TSM",
        "name": "Taiwan Semiconductor ADR (USD)",
        "asset_class": "ADR EUA",
        "sector": "ADR · Semicondutores",
        "liquidity_rank": 6,
    },
]

US_ETFS_ADRS_OFFICIAL_ASSETS: list[dict[str, Any]] = US_ETFS_OFFICIAL_ASSETS + US_ADRS_OFFICIAL_ASSETS


def _print_top10_summary(region_label: str, horizon_key: str, label: str, assets: list[dict[str, Any]]) -> None:
    vol_key = "avg_daily_volume_usd"
    ranked = sorted(
        assets,
        key=lambda a: (
            -a["scores"][horizon_key],
            -(a.get(vol_key) or 0.0),
            a["ticker"],
        ),
    )[:10]
    print(f"\n  [{region_label}] TOP 10 — {label.upper()}:")
    for idx, asset in enumerate(ranked, start=1):
        h_data = asset["risk"]["horizons"][horizon_key]
        score = h_data["score"]
        st = h_data["status_label"]
        price = asset["quant"].get("price", {}).get("last")
        curr = asset["quant"].get("currency") or "USD"
        print(
            f"    #{idx:02d} {asset['ticker']:10s} | Score: {score:3d}/100 [{st:16s}] | "
            f"Preço ({curr}): {str(price):>8s} | Setor: {asset.get('sector') or 'Outros'}"
        )


def _process_market_region(
    market_code: str,
    market_title: str,
    currency: str,
    discovery_full: dict[str, Any],
    macro_report: dict[str, Any],
    macro_benchmarks: dict[str, Any],
    quant_strategist: QuantStrategist,
    risk_manager: RiskManager,
    sleep_between_calls: float,
    output_path: Path,
    include_tactical_zones: bool = False,
) -> dict[str, Any]:
    """Processa uma região/classe (US, US_ETFS ou CRYPTO) de forma 100% isolada e salva seu JSON dedicado."""
    assets_input = discovery_full["assets"]
    discovery_report = {k: v for k, v in discovery_full.items() if k != "assets"}
    vol_key = "avg_daily_volume_usd"

    print(
        f"\n--- Processando Região [{market_code} | {currency}] — {len(assets_input)} ativos "
        f"(sleep={sleep_between_calls}s, tactical={include_tactical_zones}) ---"
    )
    quant_results = quant_strategist.analyze_batch(
        assets=assets_input,
        history_batch_size=25,
        sleep_between_info=sleep_between_calls,
        sleep_between_batches=1.2,
    )
    # Hard Fork Cripto: ignora Smart Money setorial e comparações com S&P 500
    if market_code == "CRYPTO":
        sector_trends = {}
        print("    [CRYPTO] Motor Cripto Isolado ativo — Smart Money setorial tradicional desativado.")
    else:
        sector_trends = compute_sector_trends(quant_results)
        print(f"    [{market_code}] Tendências setoriais (Smart Money) calculadas para {len(sector_trends)} setor(es).")

    consolidated_assets: list[dict[str, Any]] = []
    horizon_counts: dict[str, dict[str, int]] = {
        "curto_prazo": {"janela_aporte": 0, "foco_estudo": 0, "monitorar": 0, "cautela": 0},
        "medio_prazo": {"janela_aporte": 0, "foco_estudo": 0, "monitorar": 0, "cautela": 0},
        "longo_prazo": {"janela_aporte": 0, "foco_estudo": 0, "monitorar": 0, "cautela": 0},
    }

    for item, quant_data in zip(assets_input, quant_results):
        try:
            ticker = str(quant_data.get("ticker") or item.get("ticker") or "").strip().upper()
            name = item.get("name") or quant_data.get("name", ticker)
            is_crypto_item = market_code == "CRYPTO" or "-USD" in ticker
            asset_class = "Cripto" if is_crypto_item else (item.get("asset_class") or "US Stock")
            sector = item.get("sector") or quant_data.get("sector") or ("Criptomoedas" if is_crypto_item else "Outros")
            sec_trend = None if is_crypto_item else sector_trends.get(sector)

            tactical_advice = None
            if include_tactical_zones:
                try:
                    tactical_advice = compute_tactical_zones(ticker=ticker, currency=currency)
                except Exception:
                    tactical_advice = None

            if is_crypto_item:
                # Pipeline 100% isolado (`avaliar_cripto`) com blindagem contra falhas de API
                cg_data = None
                try:
                    from src.api_server import fetch_crypto_coingecko

                    cg_data = fetch_crypto_coingecko(ticker)
                except Exception:
                    cg_data = None

                risk_data = avaliar_cripto(
                    asset_meta={**item, "ticker": ticker, "name": name, "market": "CRYPTO", "currency": "USD", "sector": sector, "asset_class": "Cripto"},
                    quant_data={**quant_data, "market": "CRYPTO", "currency": "USD"},
                    coingecko_data=cg_data,
                    tactical_advice=tactical_advice,
                    debug=True,
                )
            else:
                risk_data = evaluate_asset_unified(
                    asset_meta={**item, "market": market_code, "currency": currency, "sector": sector, "asset_class": asset_class},
                    quant_data={**quant_data, "market": market_code, "currency": currency},
                    macro_report=macro_report,
                    sector_trend=sec_trend,
                    tactical_advice=tactical_advice,
                    coingecko_data=None,
                    risk_manager=risk_manager,
                    debug=True,
                )

            scores = risk_data["scores_summary"]
            for hk in ("curto_prazo", "medio_prazo", "longo_prazo"):
                h_obj = risk_data["horizons"].get(hk)
                if isinstance(h_obj, dict) and h_obj.get("status_atencao"):
                    st_code = h_obj["status_atencao"]
                    horizon_counts[hk][st_code] = horizon_counts[hk].get(st_code, 0) + 1

            asset_entry: dict[str, Any] = {
                "ticker": ticker,
                "name": name,
                "market": market_code,
                "currency": currency,
                "asset_class": asset_class,
                "sector": sector,
                "liquidity_rank": item.get("liquidity_rank"),
                "avg_daily_volume_usd": item.get("avg_daily_volume_usd"),
                "index_weight_pct": item.get("index_weight_pct"),
                "scores": scores,
                "score_venda": risk_data.get("sell_signal", {}).get("sell_score", 0),
                "contextual_verdicts": risk_data.get("contextual_verdicts"),
                "institutional": {} if is_crypto_item else quant_data.get("institutional", {}),
                "sell_signal": risk_data.get("sell_signal", {}),
                "macro_research_links": build_asset_research_links(ticker, name),
                "quant": {**quant_data, "market": market_code, "currency": currency},
                "sector_trend": sec_trend,
                "risk": risk_data,
            }
            if is_crypto_item:
                asset_entry["is_crypto"] = True
                asset_entry["crypto_methodology_warning"] = CRYPTO_METHODOLOGY_BANNER
                asset_entry["crypto_research_links"] = build_crypto_research_links(ticker)
            if tactical_advice is not None:
                asset_entry["tactical_advice"] = tactical_advice
                asset_entry["tactical_zones"] = tactical_advice

            consolidated_assets.append(asset_entry)
        except Exception as exc:
            print(f"    [{market_code}] Aviso: falha isolada em {item.get('ticker')}: {exc}. Prosseguindo sem travar.")
            continue

    top10_by_horizon: dict[str, list[str]] = {}
    for hk in ("curto_prazo", "medio_prazo", "longo_prazo"):
        if market_code == "CRYPTO" and hk == "medio_prazo":
            top10_by_horizon[hk] = []
            continue
        ranked = sorted(
            consolidated_assets,
            key=lambda a: (
                -(a["scores"][hk] if a["scores"].get(hk) is not None else -1),
                -(a.get(vol_key) or 0.0),
                a["ticker"],
            ),
        )
        top10_by_horizon[hk] = [a["ticker"] for a in ranked[:10]]

    _print_top10_summary(market_code, "curto_prazo", "Curto Prazo (Top 10 Compra)", consolidated_assets)
    if market_code != "CRYPTO":
        _print_top10_summary(market_code, "medio_prazo", "Médio Prazo", consolidated_assets)
    _print_top10_summary(market_code, "longo_prazo", "Longo Prazo", consolidated_assets)

    # Listas distintas: Top 10 Compra (descontados/oversold) e Top 10 Venda/Realização (overbought/esticados)
    top10_compra = list(top10_by_horizon["curto_prazo"])
    ranked_venda = sorted(
        consolidated_assets,
        key=lambda a: (
            -(a["scores"].get("take_profit") or 0),
            -(a.get(vol_key) or 0.0),
            a["ticker"],
        ),
    )
    top10_venda = [a["ticker"] for a in ranked_venda[:10]]

    print(f"\n  [{market_code}] TOP 10 VENDA / REALIZAÇÃO (TAKE PROFIT — ESGOTAMENTO):")
    for idx, asset in enumerate(ranked_venda[:10], start=1):
        ss = asset["risk"].get("sell_signal", {})
        inst = asset["quant"].get("institutional", {})
        price = asset["quant"].get("price", {}).get("last")
        curr = asset["quant"].get("currency") or currency
        tgt = inst.get("target_mean_price")
        up = inst.get("institutional_upside_pct")
        print(
            f"    #{idx:02d} {asset['ticker']:10s} | TakeProfit: {ss.get('sell_score', 0):3d}/100 "
            f"[{ss.get('status_label', '—'):25s}] | Preço ({curr}): {str(price):>8s} | "
            f"Alvo Inst.: {str(tgt):>8s} ({f'{up:+.1f}%' if up is not None else 'N/A'})"
        )

    sell_alert_counts = {
        "zona_realizacao": sum(1 for a in consolidated_assets if a["risk"].get("sell_signal", {}).get("status_code") == "zona_realizacao"),
        "atencao_saida": sum(1 for a in consolidated_assets if a["risk"].get("sell_signal", {}).get("status_code") == "atencao_saida"),
        "neutro_saida": sum(1 for a in consolidated_assets if a["risk"].get("sell_signal", {}).get("status_code") == "neutro_saida"),
        "sem_esgotamento": sum(1 for a in consolidated_assets if a["risk"].get("sell_signal", {}).get("status_code") == "sem_esgotamento"),
    }

    region_payload = {
        "schema_version": "4.5",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "market": market_code,
        "currency": currency,
        "watchlist_name": market_title,
        "disclaimer": DISCLAIMER_TEXT,
        "discovery": discovery_report,
        "horizon_methodology": {
            "market": market_code,
            "currency": currency,
            "formulas": CRYPTO_ENGINE_FORMULAS if market_code == "CRYPTO" else HORIZON_FORMULAS,
            "technical_long_term_formula": TECHNICAL_LONG_TERM_FORMULA,
            "take_profit_formula": TAKE_PROFIT_FORMULA,
            "take_profit_warning": TAKE_PROFIT_WARNING,
            "threshold_janela_aporte": "> 80",
            "rule_one_never": (
                f"Ranking exclusivo do mercado {market_code} ({currency}). "
                "Nunca mistura classes distintas no mesmo Top 10 nem notas entre horizontes."
            ),
            "disclaimer": CONVICTION_DISCLAIMER,
        },
        "summary": {
            "market": market_code,
            "currency": currency,
            "total_assets": len(consolidated_assets),
            "horizon_status_counts": horizon_counts,
            "sell_alert_counts": sell_alert_counts,
            "avg_scores": {
                hk: (
                    round(
                        sum(v for v in (a["scores"].get(hk) for a in consolidated_assets) if v is not None)
                        / max(1, sum(1 for a in consolidated_assets if a["scores"].get(hk) is not None)),
                        1,
                    )
                    if any(a["scores"].get(hk) is not None for a in consolidated_assets)
                    else None
                )
                for hk in ("curto_prazo", "medio_prazo", "longo_prazo", "take_profit")
            },
            "macro_regime": macro_report.get("macro_regime"),
            "macro_headlines_collected": macro_report.get("total_headlines", 0),
            "macro_sources_ok": macro_report.get("sources_ok", 0),
            "macro_sources_total": macro_report.get("sources_total", 0),
        },
        "top10_by_horizon": top10_by_horizon,
        "top10_compra": top10_compra,
        "top10_venda": top10_venda,
        "sector_trends": sector_trends,
        "macro": macro_report,
        "macro_benchmarks": macro_benchmarks,
        "methodology_notes": METHODOLOGY_NOTES,
        "assets": consolidated_assets,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(region_payload, fh, ensure_ascii=False, indent=2)

    print(f"    [{market_code}] Salvo com sucesso em: {output_path}")
    return region_payload


def _load_existing_context_from_data(data_dir: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Reaproveita macro e benchmarks já gravados para inicialização ultra-rápida."""
    for fname in ("latest_radar.json", "radar_us.json"):
        path = data_dir / fname
        if path.exists():
            try:
                with path.open("r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                return raw.get("macro"), raw.get("macro_benchmarks")
            except Exception:
                continue
    return None, None


def generate_expanded_markets_radars(
    data_dir: Path | None = None,
    timeout: int = 10,
    history_period: str = "1y",
    sleep_between_calls: float = 0.2,
    macro_report: dict[str, Any] | None = None,
    macro_benchmarks: dict[str, Any] | None = None,
    include_crypto: bool = True,
    include_us_etfs: bool = True,
) -> dict[str, Any]:
    """Calcula Score, Zona Tática e Veredito para Cripto e ETFs & ADRs (EUA), sempre em USD.

    Chamado automaticamente na inicialização do `api_server.py` e também pelo `daily_radar.py`,
    gravando `data/radar_crypto.json` e `data/radar_us_etfs.json`.
    """
    target_dir = data_dir or (PROJECT_ROOT / "data")
    target_dir.mkdir(parents=True, exist_ok=True)
    crypto_file = target_dir / "radar_crypto.json"
    us_etfs_file = target_dir / "radar_us_etfs.json"

    cached_macro, cached_bench = _load_existing_context_from_data(target_dir)
    quant_strategist = QuantStrategist(history_period=history_period)
    risk_manager = RiskManager()

    if macro_report is None:
        macro_report = cached_macro
    if macro_report is None:
        try:
            macro_report = MacroAnalyst(timeout=timeout, max_per_source=4).analyze_macro()
        except Exception:
            macro_report = {"macro_regime": "Neutro", "sentiment_by_asset_class": {}, "sources": [], "headlines": []}

    if macro_benchmarks is None:
        macro_benchmarks = cached_bench or {}

    results: dict[str, Any] = {}

    if include_crypto:
        disc_crypto = {
            "source": "Lista Oficial — Mercado Cripto Top 15 (USD)",
            "total_universe_found": len(CRYPTO_OFFICIAL_ASSETS),
            "selected_count": len(CRYPTO_OFFICIAL_ASSETS),
            "assets": list(CRYPTO_OFFICIAL_ASSETS),
        }
        results["CRYPTO"] = _process_market_region(
            market_code="CRYPTO",
            market_title="Mercado Cripto — Top 15 Criptoativos (USD)",
            currency="USD",
            discovery_full=disc_crypto,
            macro_report=macro_report,
            macro_benchmarks=macro_benchmarks,
            quant_strategist=quant_strategist,
            risk_manager=risk_manager,
            sleep_between_calls=sleep_between_calls,
            output_path=crypto_file,
            include_tactical_zones=True,
        )

    if include_us_etfs:
        disc_us_etfs = {
            "source": "Lista Oficial — ETFs EUA (SPY, VOO, QQQ) & ADRs (PBR, BABA, TSM) em USD",
            "total_universe_found": len(US_ETFS_ADRS_OFFICIAL_ASSETS),
            "selected_count": len(US_ETFS_ADRS_OFFICIAL_ASSETS),
            "assets": list(US_ETFS_ADRS_OFFICIAL_ASSETS),
        }
        results["US_ETFS"] = _process_market_region(
            market_code="US_ETFS",
            market_title="ETFs & ADRs Globais — NYSE / Nasdaq (USD)",
            currency="USD",
            discovery_full=disc_us_etfs,
            macro_report=macro_report,
            macro_benchmarks=macro_benchmarks,
            quant_strategist=quant_strategist,
            risk_manager=risk_manager,
            sleep_between_calls=sleep_between_calls,
            output_path=us_etfs_file,
            include_tactical_zones=True,
        )

    return results


def run_daily_radar(
    top_n: int = 50,
    timeout: int = 12,
    history_period: str = "1y",
    sleep_between_calls: float = 0.35,
    markets: str = "all",
) -> dict[str, Any]:
    """Executa o Radar Diário para US, US ETFs e Crypto com isolamento completo em USD."""
    data_dir = PROJECT_ROOT / "data"
    us_file = data_dir / "radar_us.json"
    crypto_file = data_dir / "radar_crypto.json"
    latest_file = data_dir / "latest_radar.json"

    print("=" * 88)
    print("WATCHLIST ATIVOS — RADAR MULTI-MARKET (S&P 500 · US ETFs · CRYPTO · USD)")
    print("=" * 88)

    # 1. Analista Macro (1 vez para o dia, com pausa entre portais)
    print("\n[1/4] Analista Macro: coletando manchetes e sentimento por classe (US & Crypto)...")
    macro_analyst = MacroAnalyst(timeout=timeout)
    macro_report = macro_analyst.analyze_macro()
    print(
        f"      Fontes OK: {macro_report['sources_ok']}/{macro_report['sources_total']} | "
        f"Manchetes: {macro_report['total_headlines']} | Regime: {macro_report['macro_regime']}"
    )
    for cls_name, s_info in (macro_report.get("sentiment_by_asset_class") or {}).items():
        print(f"      Sentimento [{cls_name}]: {s_info['impact']} — {s_info['rationale']}")

    # 2. Benchmarks Macro (FRED)
    print("\n[2/4] Estrategista Quant: obtendo benchmarks FRED...")
    quant_strategist = QuantStrategist(history_period=history_period)
    macro_benchmarks = quant_strategist.fetch_macro_benchmarks()
    risk_manager = RiskManager()

    us_payload = None
    crypto_payload = None

    # 3. Mercado Global (EUA / S&P 500 Top 50 em USD)
    if markets in ("all", "us"):
        print(f"\n[3/4] Auto Discovery EUA: buscando Top {top_n} do S&P 500 por liquidez (USD)...")
        disc_us = discover_sp500_top_liquid(
            top_n=top_n,
            timeout=timeout,
            candidate_pool=max(top_n + 25, 75),
            batch_size=25,
            sleep_seconds=1.0,
        )
        print(
            f"      Fonte EUA: {disc_us['source']} | Universo: {disc_us['total_universe_found']} | "
            f"Selecionados: {disc_us['selected_count']}"
        )
        us_payload = _process_market_region(
            market_code="US",
            market_title=f"Mercado Global (S&P 500) — Top {disc_us['selected_count']} EUA",
            currency="USD",
            discovery_full=disc_us,
            macro_report=macro_report,
            macro_benchmarks=macro_benchmarks,
            quant_strategist=quant_strategist,
            risk_manager=risk_manager,
            sleep_between_calls=sleep_between_calls,
            output_path=us_file,
        )

    # 4. Mercados Expandidos: Crypto + US ETFs & ADRs (USD)
    us_etfs_file = data_dir / "radar_us_etfs.json"
    us_etfs_payload = None
    if markets in ("all", "crypto", "us_etfs"):
        print("\n[4/4] Mercados Expandidos: processando Crypto (USD) e US ETFs & ADRs (USD)...")
        expanded = generate_expanded_markets_radars(
            data_dir=data_dir,
            timeout=timeout,
            history_period=history_period,
            sleep_between_calls=min(sleep_between_calls, 0.25),
            macro_report=macro_report,
            macro_benchmarks=macro_benchmarks,
            include_crypto=markets in ("all", "crypto"),
            include_us_etfs=markets in ("all", "us_etfs"),
        )
        crypto_payload = expanded.get("CRYPTO")
        us_etfs_payload = expanded.get("US_ETFS")

    # Salva índice consolidado leve em data/latest_radar.json mantendo regiões segmentadas
    index_payload = {
        "schema_version": "5.2",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": DISCLAIMER_TEXT,
        "files": {
            "us": "radar_us.json",
            "crypto": "radar_crypto.json",
            "us_etfs": "radar_us_etfs.json",
        },
        "regions_summary": {
            "US": us_payload["summary"] if us_payload else None,
            "CRYPTO": crypto_payload["summary"] if crypto_payload else None,
            "US_ETFS": us_etfs_payload["summary"] if us_etfs_payload else None,
        },
        "top10_by_region": {
            "US": us_payload["top10_by_horizon"] if us_payload else None,
            "CRYPTO": crypto_payload["top10_by_horizon"] if crypto_payload else None,
            "US_ETFS": us_etfs_payload["top10_by_horizon"] if us_etfs_payload else None,
        },
        "macro": macro_report,
        "macro_benchmarks": macro_benchmarks,
    }
    with latest_file.open("w", encoding="utf-8") as fh:
        json.dump(index_payload, fh, ensure_ascii=False, indent=2)

    print("\n" + "=" * 88)
    print("RADAR MULTI-MARKET CONCLUÍDO!")
    if us_payload:
        print(f"  -> US ({us_file.name}): {us_payload['summary']['total_assets']} ativos (USD)")
    if crypto_payload:
        print(f"  -> CRYPTO ({crypto_file.name}): {crypto_payload['summary']['total_assets']} ativos (USD)")
    if us_etfs_payload:
        print(f"  -> US_ETFS ({us_etfs_file.name}): {us_etfs_payload['summary']['total_assets']} ativos (USD)")
    print(f"  -> Índice ({latest_file.name}) atualizado.")
    print("=" * 88)
    return index_payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Executa o Radar Diário Multi-Market (S&P 500, US ETFs & ADRs e Crypto em USD)."
    )
    parser.add_argument(
        "--top",
        type=int,
        default=50,
        help="Quantidade de ativos mais líquidos por mercado principal (padrão: 50 US).",
    )
    parser.add_argument(
        "--markets",
        choices=["all", "us", "crypto", "us_etfs"],
        default="all",
        help="Mercados a processar: all (padrão), us, crypto ou us_etfs.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=12,
        help="Timeout em segundos para requisições HTTP.",
    )
    parser.add_argument(
        "--period",
        type=str,
        default="1y",
        help="Período histórico do yfinance (padrão: 1y).",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.35,
        help="Pausa em segundos entre chamadas de fundamentos para proteção de Rate Limit.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run_daily_radar(
        top_n=args.top,
        timeout=args.timeout,
        history_period=args.period,
        sleep_between_calls=args.sleep,
        markets=args.markets,
    )
