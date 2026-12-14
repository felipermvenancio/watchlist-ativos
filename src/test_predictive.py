"""Teste Isolado de Terminal & Auditoria Jurídica SEC — `src/test_predictive.py`.

Executa sem necessidade de servidor FastAPI:
    python src/test_predictive.py

Validações executadas para AAPL:
1. Contrato exato do dicionário preditivo de `calculate_future_projection('AAPL')`.
2. Ponderação multivariável Ensemble (30% Técnica | 30% Fluxo 5d vs 30d | 40% Notícias).
3. Guilhotina de Risco: veto absoluto por falta de fundamentos ou baixíssima liquidez.
4. Eliminação integral da flag 'A Favor' e restrição estrita aos 3 status SEC:
   'Alinhamento Técnico', 'Monitorar' ou 'Cautela'.
5. Scanner Jurídico Regra 'One Never' (proibição de linguagem imperativa como 'compre' ou 'venda').
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

# Garante importação limpa de `src.*` ao rodar `python src/test_predictive.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

import numpy as np
import pandas as pd

from src.engine.predictive_model import (
    WEIGHT_NEWS_SENTIMENT,
    WEIGHT_TECHNICAL,
    WEIGHT_VOLUME_FLOW,
    calculate_future_projection,
)
from src.risk_manager import ALLOWED_SEC_STATUSES, RiskManager

# Termos imperativos ou vedados pela Regra 'One Never' (SEC)
FORBIDDEN_IMPERATIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("compre", re.compile(r"\bcompre\b", re.IGNORECASE)),
    ("comprar", re.compile(r"\bcomprar\b", re.IGNORECASE)),
    ("venda", re.compile(r"\bvenda\b", re.IGNORECASE)),
    ("vender", re.compile(r"\bvender\b", re.IGNORECASE)),
    ("aporte", re.compile(r"\baporte\b", re.IGNORECASE)),
    ("aportar", re.compile(r"\baportar\b", re.IGNORECASE)),
    ("a favor", re.compile(r"\ba\s+favor\b", re.IGNORECASE)),
    ("janela de aporte", re.compile(r"\bjanela\s+de\s+aporte\b", re.IGNORECASE)),
    ("foco de estudo", re.compile(r"\bfoco\s+de\s+estudo\b", re.IGNORECASE)),
    ("fique de fora", re.compile(r"\bfique\s+de\s+fora\b", re.IGNORECASE)),
    ("recomendamos", re.compile(r"\brecomendamos\b", re.IGNORECASE)),
    ("recomendação de compra", re.compile(r"\brecomenda[çc][aã]o\s+de\s+compra\b", re.IGNORECASE)),
    ("recomendação de venda", re.compile(r"\brecomenda[çc][aã]o\s+de\s+venda\b", re.IGNORECASE)),
)


def collect_text_violations(obj: Any, path: str = "root") -> list[str]:
    """Percorre recursivamente chaves e textos em busca de termos vedados pela SEC."""
    violations: list[str] = []
    if isinstance(obj, str):
        for label, pat in FORBIDDEN_IMPERATIVE_PATTERNS:
            if pat.search(obj):
                violations.append(f"{path}: termo proibido '{label}' encontrado em -> {obj!r}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            violations.extend(collect_text_violations(item, f"{path}[{idx}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            if key_str.lower() in ("a_favor", "a favor"):
                violations.append(f"{path}: chave proibida '{key_str}' encontrada.")
            violations.extend(collect_text_violations(v, f"{path}.{key_str}"))
    return violations


def build_simulated_aapl_scenario() -> tuple[pd.DataFrame, dict[str, Any], dict[str, Any]]:
    """Constrói simulação controlada de AAPL com expansão de volume 5d vs 30d e fundamentos sólidos."""
    rng = np.random.default_rng(42)
    dates = pd.bdate_range(end="2026-12-04", periods=90)

    # Trajetória construtiva gradual + aceleração de fluxo comprador nos últimos 5 pregões
    base_steps = np.concatenate([
        rng.normal(0.0012, 0.011, size=85),
        np.array([0.008, 0.011, 0.006, 0.013, 0.010]),
    ])
    closes = 220.0 * np.cumprod(1.0 + base_steps)
    highs = closes * 1.012
    lows = closes * 0.992
    opens = np.roll(closes, 1)
    opens[0] = closes[0] * 0.997

    volumes = np.concatenate([
        rng.normal(42_000_000, 3_500_000, size=85),
        np.array([61_000_000, 65_000_000, 63_500_000, 67_000_000, 68_500_000]),
    ])

    hist_df = pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": volumes},
        index=dates,
    )

    last_px = round(float(closes[-1]), 2)
    quant_sim: dict[str, Any] = {
        "ticker": "AAPL",
        "name": "Apple Inc.",
        "asset_class": "US Stock",
        "sector": "Technology",
        "currency": "USD",
        "status": "ok",
        "history_points": len(hist_df),
        "price": {
            "last": last_px,
            "daily_change_pct": 1.0,
            "return_1m_pct": 4.8,
            "return_3m_pct": 8.2,
            "return_6m_pct": 14.5,
            "return_12m_pct": 22.4,
        },
        "fair_price": {"estimated_fair_price": round(last_px * 1.09, 2), "discount_pct": 8.25},
        "indicators": {
            "sma_20": round(float(pd.Series(closes).tail(20).mean()), 2),
            "sma_50": round(float(pd.Series(closes).tail(50).mean()), 2),
            "sma_200": round(float(closes.mean() * 0.96), 2),
            "ema_9": round(float(pd.Series(closes).ewm(span=9, adjust=False).mean().iloc[-1]), 2),
            "ema_21": round(float(pd.Series(closes).ewm(span=21, adjust=False).mean().iloc[-1]), 2),
            "rsi_14": 58.4,
            "volatility_21d_pct": 26.8,
            "volatility_annualized_pct": 28.4,
            "max_drawdown_12m_pct": -14.2,
            "volume_ratio_20_60": 1.18,
            "avg_volume_5d": float(volumes[-5:].mean()),
            "avg_volume_30d": float(volumes[-30:].mean()),
            "volume_change_5d_vs_30d_pct": round(((volumes[-5:].mean() - volumes[-30:].mean()) / volumes[-30:].mean()) * 100.0, 2),
            "avg_financial_volume_30d": round(float((closes[-30:] * volumes[-30:]).mean()), 2),
        },
        "fundamentals": {
            "p_l": 28.5,
            "p_vp": 42.1,
            "roe_pct": 145.0,
            "div_yield_pct": 0.48,
            "net_margin_pct": 25.3,
            "market_cap": 3_400_000_000_000.0,
            "coverage_count": 4,
        },
    }

    news_sim: dict[str, Any] = {
        "status": "ok",
        "ticker": "AAPL",
        "headlines": [
            {
                "title": "Apple reports strong services revenue growth and resilient hardware demand",
                "sentiment": "Positiva",
                "sentiment_code": "positivo",
                "confidence": 0.68,
                "scores": {"Positivo": 0.68, "Neutro": 0.22, "Negativo": 0.10},
            },
            {
                "title": "US tech sector monitors Treasury yields and quarterly margin guidance",
                "sentiment": "Neutra",
                "sentiment_code": "neutro",
                "confidence": 0.74,
                "scores": {"Positivo": 0.16, "Neutro": 0.74, "Negativo": 0.10},
            },
            {
                "title": "Supply chain metrics remain stable ahead of product refresh cycle",
                "sentiment": "Neutra",
                "sentiment_code": "neutro",
                "confidence": 0.72,
                "scores": {"Positivo": 0.18, "Neutro": 0.72, "Negativo": 0.10},
            },
        ],
    }
    return hist_df, quant_sim, news_sim


def validate_predictive_contract(pred: dict[str, Any], label: str) -> None:
    """Valida chaves, formatos percentuais e status SEC permitido."""
    expected_keys = {"expected_return_pct", "confidence_score", "timeframe", "driving_factor", "compliance_status"}
    assert set(pred.keys()) == expected_keys, (
        f"[{label}] Chaves incorretas: esperadas {expected_keys}, obtidas {set(pred.keys())}"
    )
    assert re.match(r"^[+-]?\d+\.\d{2}%$", pred["expected_return_pct"]), (
        f"[{label}] Formato inválido em expected_return_pct: {pred['expected_return_pct']}"
    )
    assert re.match(r"^\d{1,3}%$", pred["confidence_score"]), (
        f"[{label}] Formato inválido em confidence_score: {pred['confidence_score']}"
    )
    assert pred["timeframe"] == "15 dias", f"[{label}] Timeframe inesperado: {pred['timeframe']}"
    assert pred["compliance_status"] in ALLOWED_SEC_STATUSES, (
        f"[{label}] Status SEC fora do conjunto permitido {ALLOWED_SEC_STATUSES}: {pred['compliance_status']}"
    )


def main() -> int:
    print("=" * 78)
    print(" AUDITORIA QUANTITATIVA & JURÍDICA SEC (REGRA 'ONE NEVER') — AAPL")
    print("=" * 78)

    total_weight = round(WEIGHT_TECHNICAL + WEIGHT_VOLUME_FLOW + WEIGHT_NEWS_SENTIMENT, 4)
    assert total_weight == 1.0, f"Pesos do Ensemble devem somar 1.0, obtido {total_weight}"
    print(
        f"[PESOS ENSEMBLE] Análise Técnica: {int(WEIGHT_TECHNICAL * 100)}% | "
        f"Fluxo/Volume (5d vs 30d): {int(WEIGHT_VOLUME_FLOW * 100)}% | "
        f"Sentimento de Notícias: {int(WEIGHT_NEWS_SENTIMENT * 100)}%"
    )

    # 1. Execução direta da função principal para AAPL (online ou fallback local data/radar_us.json)
    print("\n[1] Execução Direta -> calculate_future_projection('AAPL'):")
    live_or_cached_out = calculate_future_projection("AAPL")
    print("    Saída Preditiva:", live_or_cached_out)
    validate_predictive_contract(live_or_cached_out, "AAPL-Direto")

    # 2. Simulação controlada de AAPL com Pressão Compradora + Alinhamento Técnico + Auditoria Detalhada
    print("\n[2] Simulação Controlada AAPL (Expansão de Volume 5d vs 30d + Fundamentos):")
    hist_df, quant_sim, news_sim = build_simulated_aapl_scenario()
    sim_clean = calculate_future_projection(
        "AAPL",
        quant_data=quant_sim,
        news_data=news_sim,
        history_df=hist_df,
    )
    sim_detailed = calculate_future_projection(
        "AAPL",
        quant_data=quant_sim,
        news_data=news_sim,
        history_df=hist_df,
        include_details=True,
    )
    print("    Saída Exata:", sim_clean)
    validate_predictive_contract(sim_clean, "AAPL-Simulado")
    assert sim_clean["compliance_status"] == "Alinhamento Técnico", (
        f"Esperado 'Alinhamento Técnico' no cenário construtivo, obtido {sim_clean['compliance_status']}"
    )
    assert sim_clean["driving_factor"] == "Pressão compradora", (
        f"Esperado driving_factor 'Pressão compradora', obtido {sim_clean['driving_factor']}"
    )

    pillars = sim_detailed["details"]["pillars"]
    print(
        f"    Auditoria Pilares -> Técnica: {pillars['analise_tecnica']['score']:.1f}/100 | "
        f"Fluxo 5d/30d ({pillars['fluxo_pressao_compradora']['volume_change_5d_vs_30d_pct']:+.1f}%): "
        f"{pillars['fluxo_pressao_compradora']['score']:.1f}/100 | "
        f"Notícias: {pillars['sentimento_noticias']['score']:.1f}/100"
    )

    # 3. Teste da Guilhotina de Risco (Veto por Falta de Fundamentos e por Baixíssima Liquidez)
    print("\n[3] Teste da Guilhotina de Risco (Veto Absoluto):")
    quant_no_fund = {**quant_sim, "fundamentals": {}}
    veto_fund = calculate_future_projection("AAPL", quant_data=quant_no_fund, news_data=news_sim, history_df=hist_df)
    print("    3A. Sem Fundamentos ->", veto_fund)
    validate_predictive_contract(veto_fund, "Veto-Fundamentos")
    assert veto_fund["compliance_status"] == "Cautela" and veto_fund["confidence_score"] == "0%", (
        "Guilhotina de Risco falhou em vetar ativo sem dados fundamentais!"
    )

    quant_low_liq = {
        **quant_sim,
        "indicators": {
            **quant_sim["indicators"],
            "avg_financial_volume_30d": 45_000.0,  # US$ 45k/day (< US$ 500k min)
            "avg_volume_30d": 1_000.0,
        },
    }
    veto_liq = calculate_future_projection("AAPL", quant_data=quant_low_liq, news_data=news_sim)
    print("    3B. Baixíssima Liquidez ->", veto_liq)
    validate_predictive_contract(veto_liq, "Veto-Liquidez")
    assert veto_liq["compliance_status"] == "Cautela" and veto_liq["confidence_score"] == "0%", (
        "Guilhotina de Risco falhou em vetar ativo com baixíssima liquidez!"
    )

    # 4. Auditoria Completa do RiskManager e Scanner Jurídico SEC ('One Never')
    print("\n[4] Scanner de Segurança Jurídica SEC (Regra 'One Never'):")
    rm = RiskManager()
    risk_report = rm.evaluate_asset(
        asset_meta={"ticker": "AAPL", "name": "Apple Inc.", "asset_class": "US Stock", "market": "US"},
        quant_data=quant_sim,
        debug=False,
    )
    risk_vetoed = rm.evaluate_asset(
        asset_meta={"ticker": "AAPL", "name": "Apple Inc.", "asset_class": "US Stock", "market": "US"},
        quant_data=quant_no_fund,
        debug=False,
    )
    assert all(
        risk_vetoed["horizons"][hk]["score"] == 0 and risk_vetoed["horizons"][hk]["status_label"] == "Cautela"
        for hk in ("curto_prazo", "medio_prazo", "longo_prazo")
    ), "Guilhotina de Risco deve zerar todos os horizontes e fixar status 'Cautela'."

    for hk in ("curto_prazo", "medio_prazo", "longo_prazo"):
        st_lbl = risk_report["horizons"][hk]["status_label"]
        assert st_lbl in ALLOWED_SEC_STATUSES, f"Status inválido em {hk}: {st_lbl}"
        assert "a_favor" not in risk_report["horizons"][hk], f"Chave proibida 'a_favor' presente em {hk}"

    all_violations: list[str] = []
    for name_tag, payload in (
        ("predictive_direct", live_or_cached_out),
        ("predictive_simulated_detailed", sim_detailed),
        ("predictive_veto_fundamentals", veto_fund),
        ("predictive_veto_liquidity", veto_liq),
        ("risk_manager_aapl", risk_report),
        ("risk_manager_vetoed", risk_vetoed),
    ):
        all_violations.extend(collect_text_violations(payload, path=name_tag))

    if all_violations:
        print("    [FALHA JURÍDICA] Termos imperativos ou chaves proibidas detectados:")
        for v in all_violations:
            print("      -", v)
        return 1

    print("    [APROVADO] Zero termos imperativos ('compre', 'venda', 'aporte', 'a favor', etc.) detectados.")
    print(f"    [APROVADO] Status finais restritos exclusivamente a: {list(ALLOWED_SEC_STATUSES)}")
    print("\nResumo JSON Preditivo Oficial (AAPL):")
    print(json.dumps(live_or_cached_out, ensure_ascii=False, indent=2))
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
