"""Motor de Score de Convicção Institucional (0 a 100) — Estilo Hedge Fund.

Cruza 3 pilares independentes com proteção defensiva (`try/except`):
1. Pilar Macro & Liquidez (Peso 30% -> 0–30 pts):
   - Consulta `fetch_us_macro_liquidity` (`fredapi`). Analisa a tendência da taxa de juros (FED Funds Rate).
   - Queda ou estabilidade (risk-on) = pontuação máxima; alta recente (risk-off) = penalidade severa/zero.
2. Pilar Sentimento & Risco (Peso 30% -> 0–30 pts):
   - Consulta `fetch_and_score_asset_news` (`FinBERT`) e `fetch_asset_fundamentals_and_sec` (`edgartools` Risk Factors).
   - Maioria de notícias Positivas/Neutras e ausência de novos riscos severos na SEC garantem os pontos.
   - Para ETFs/Índices sem SEC 10-K, o pilar redistribui a pontuação de risco de forma justa sem punir o ativo.
3. Pilar Fundamentos, Gráfico & Smart Money (Peso 40% -> 0–40 pts):
   - Lucro líquido positivo (`yfinance` / `FinanceToolkit`), `RSI(14) < 70` (não-sobrecomprado, via `pandas-ta`)
     e presença de compras de insiders (`Smart Money`).
"""

from __future__ import annotations

import logging
from typing import Any

from src.features.nlp_sentiment import fetch_and_score_asset_news
from src.features.technical_math import extract_latest_technical_snapshot
from src.ingestion.global_oracles import (
    fetch_asset_fundamentals_and_sec,
    fetch_us_macro_liquidity,
    fetch_us_ohlcv,
)

logger = logging.getLogger(__name__)


def _classify_conviction(score: int) -> tuple[str, str]:
    """Classifica o Score de Convicção (0-100) em rótulo institucional e tom visual."""
    if score >= 80:
        return "Convicção Máxima (Compra Institucional)", "emerald"
    if score >= 65:
        return "Convicção Favorável (Construtivo)", "sky"
    if score >= 45:
        return "Neutro / Seletivo (Aguardar Catalisador)", "amber"
    return "Cautela / Risk-Off (Baixa Convicção)", "red"


def _evaluate_macro_pillar(macro_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pilar 1: Macro & Liquidez (Peso 30% -> 0 a 30 pontos)."""
    max_pts = 30
    try:
        data = macro_data if isinstance(macro_data, dict) else fetch_us_macro_liquidity(years=2)
        ind = (data or {}).get("indicators", {}).get("fed_funds_rate", {})
        history = ind.get("history") or []
        fed_now = ind.get("latest_value")

        if len(history) >= 4:
            # Compara a taxa atual contra a média de 3 a 6 meses atrás para detectar ciclo de aperto ou afrouxamento
            lookback = history[-6:-1] if len(history) >= 6 else history[:-1]
            prev_avg = sum(float(p["value"]) for p in lookback if p.get("value") is not None) / max(1, len(lookback))
            curr_val = float(fed_now if fed_now is not None else history[-1]["value"])
            delta_bps = round((curr_val - prev_avg) * 100.0, 1)

            if delta_bps <= -15.0:
                pts = 30
                regime = "Risk-On (Ciclo de Corte de Juros)"
                reason = f"FED Funds em queda ({curr_val:.2f}%, {delta_bps:+.0f} bps vs média recente) — liquidez favorável."
            elif delta_bps <= 10.0:
                pts = 26
                regime = "Risk-On / Estável"
                reason = f"FED Funds estável em {curr_val:.2f}% ({delta_bps:+.0f} bps) — ambiente previsível para ativos de risco."
            elif delta_bps <= 40.0:
                pts = 10
                regime = "Aperto Moderado (Cautela)"
                reason = f"FED Funds em elevação ({curr_val:.2f}%, {delta_bps:+.0f} bps) — pressão sobre múltiplos."
            else:
                pts = 0
                regime = "Risk-Off Severo (Alta Forte de Juros)"
                reason = f"FED Funds em forte alta ({curr_val:.2f}%, {delta_bps:+.0f} bps) — drenagem de liquidez."

            return {
                "pilar": "Macro & Liquidez",
                "peso_pct": 30,
                "score": pts,
                "max_score": max_pts,
                "regime": regime,
                "fed_funds_pct": round(curr_val, 2),
                "delta_bps": delta_bps,
                "detalhe": reason,
            }

        if fed_now is not None:
            return {
                "pilar": "Macro & Liquidez",
                "peso_pct": 30,
                "score": 20,
                "max_score": max_pts,
                "regime": "Leitura Pontual",
                "fed_funds_pct": round(float(fed_now), 2),
                "detalhe": f"FED Funds em {float(fed_now):.2f}% (série histórica curta para tendência).",
            }
    except Exception as exc:
        logger.warning("[conviction] Falha no Pilar Macro & Liquidez: %s", exc)

    return {
        "pilar": "Macro & Liquidez",
        "peso_pct": 30,
        "score": 15,
        "max_score": max_pts,
        "regime": "Indisponível (Neutro)",
        "detalhe": "Dados do FRED indisponíveis no momento; aplicada pontuação neutra (15/30).",
    }


def _evaluate_sentiment_risk_pillar(
    ticker: str,
    news_data: dict[str, Any] | None = None,
    fund_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pilar 2: Sentimento & Risco (Peso 30% -> 0 a 30 pontos)."""
    max_pts = 30
    news_pts = 10
    sec_pts = 10
    reasons: list[str] = []

    # 2A. Sentimento das notícias via FinBERT (até 18 pts)
    try:
        ndata = news_data if isinstance(news_data, dict) else fetch_and_score_asset_news(ticker, limit=5)
        summary = (ndata or {}).get("summary") or {}
        pos = int(summary.get("positive_count") or 0)
        neg = int(summary.get("negative_count") or 0)
        neu = int(summary.get("neutral_count") or 0)
        total = pos + neg + neu

        if total > 0:
            if neg == 0 and pos >= neu:
                news_pts = 18
                reasons.append(f"FinBERT positivo ({pos} positivas, {neu} neutras, 0 negativas).")
            elif (pos + neu) > neg:
                news_pts = 14 if neg == 1 else 11
                reasons.append(f"FinBERT construtivo/neutro ({pos} pos, {neu} neu, {neg} neg).")
            elif neg == (pos + neu):
                news_pts = 8
                reasons.append(f"FinBERT dividido ({pos} pos, {neu} neu, {neg} neg).")
            else:
                news_pts = max(0, 5 - (neg - pos) * 2)
                reasons.append(f"FinBERT negativo ({neg} manchetes negativas de {total}).")
        else:
            news_pts = 11
            reasons.append("Sem manchetes recentes no RSS; peso neutro para notícias.")
    except Exception as exc:
        logger.warning("[conviction] Falha no FinBERT para %s: %s", ticker, exc)
        news_pts = 10
        reasons.append("Sentimento de notícias indisponível (neutro).")

    # 2B. Fatores de Risco SEC via edgartools (até 12 pts)
    try:
        fdata = fund_data if isinstance(fund_data, dict) else fetch_asset_fundamentals_and_sec(ticker, competitors_limit=5)
        sec = (fdata or {}).get("sec_risk_factors") or {}
        if not sec.get("applicable", False):
            sec_pts = 10
            reasons.append("Ativo sem 10-K SEC aplicável (ETF/Índice) — sem penalidade regulatória.")
        else:
            new_risks = sec.get("summary_points") or []
            interim_risks = sec.get("interim_10q_new_risks") or []
            n_new = len(new_risks) + len(interim_risks)
            if n_new == 0:
                sec_pts = 12
                reasons.append("SEC 10-K/10-Q sem novos fatores de risco materiais.")
            elif n_new <= 2:
                sec_pts = 6
                reasons.append(f"SEC detectou {n_new} novo(s) fator(es) de risco no 10-K/10-Q.")
            else:
                sec_pts = 0
                reasons.append(f"Alerta SEC: {n_new} novos fatores de risco inseridos no relatório.")
    except Exception as exc:
        logger.warning("[conviction] Falha nos Riscos SEC para %s: %s", ticker, exc)
        sec_pts = 8
        reasons.append("Leitura SEC indisponível (pontuação conservadora).")

    total_pts = max(0, min(max_pts, news_pts + sec_pts))
    return {
        "pilar": "Sentimento & Risco",
        "peso_pct": 30,
        "score": total_pts,
        "max_score": max_pts,
        "news_score": news_pts,
        "sec_risk_score": sec_pts,
        "detalhe": " ".join(reasons),
    }


def _evaluate_fundamentals_tech_smart_money_pillar(
    ticker: str,
    fund_data: dict[str, Any] | None = None,
    ohlcv_data: dict[str, Any] | None = None,
    smart_money_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pilar 3: Fundamentos, Gráfico & Smart Money (Peso 40% -> 0 a 40 pontos)."""
    max_pts = 40
    fund_pts = 0
    tech_pts = 0
    sm_pts = 0
    reasons: list[str] = []

    # 3A. Lucro Líquido positivo via yfinance/FinanceToolkit (até 15 pts)
    try:
        fdata = fund_data if isinstance(fund_data, dict) else fetch_asset_fundamentals_and_sec(ticker, competitors_limit=5)
        mult = (fdata or {}).get("multiples") or {}
        hist = (fdata or {}).get("annual_history") or []
        latest_ni = hist[-1].get("net_income") if hist else None
        profit_margin = mult.get("profit_margin_pct")
        roe = mult.get("roe_pct")

        has_profit = (latest_ni is not None and float(latest_ni) > 0) or (profit_margin is not None and float(profit_margin) > 0)
        if has_profit:
            fund_pts = 15 if (roe is None or float(roe) >= 10.0) else 12
            reasons.append(
                f"Empresa lucrativa (Margem: {profit_margin if profit_margin is not None else 'N/D'}%, "
                f"ROE: {roe if roe is not None else 'N/D'}%)."
            )
        elif latest_ni is not None or profit_margin is not None:
            fund_pts = 3
            reasons.append("Lucro líquido negativo/pressionado no último exercício.")
        else:
            fund_pts = 8
            reasons.append("Lucro líquido não reportado na base; peso neutro.")
    except Exception as exc:
        logger.warning("[conviction] Falha nos Fundamentos para %s: %s", ticker, exc)
        fund_pts = 8
        reasons.append("Fundamentos indisponíveis.")

    # 3B. Gráfico: RSI(14) em zona não-sobrecomprada (< 70) via pandas-ta (até 15 pts)
    rsi_val: float | None = None
    try:
        odata = ohlcv_data if isinstance(ohlcv_data, dict) else fetch_us_ohlcv(ticker, period="1y", interval="1d")
        candles = (odata or {}).get("ohlcv") or []
        if len(candles) >= 20:
            import pandas as pd

            df_c = pd.DataFrame(candles)
            snap = extract_latest_technical_snapshot(df_c)
            rsi_val = (snap.get("indicators") or {}).get("rsi_14")
            if rsi_val is not None:
                if 35.0 <= rsi_val < 70.0:
                    tech_pts = 15
                    reasons.append(f"RSI(14) saudável em {rsi_val:.1f} (< 70, sem sobrecompra).")
                elif rsi_val < 35.0:
                    tech_pts = 12
                    reasons.append(f"RSI(14) em {rsi_val:.1f} (sobrevendido, espaço para repique).")
                else:
                    tech_pts = 3
                    reasons.append(f"RSI(14) sobrecomprado em {rsi_val:.1f} (>= 70 — risco de correção).")
            else:
                tech_pts = 8
                reasons.append("RSI(14) indisponível.")
        else:
            tech_pts = 8
            reasons.append("Histórico curto para cálculo de RSI(14).")
    except Exception as exc:
        logger.warning("[conviction] Falha no RSI(14) para %s: %s", ticker, exc)
        tech_pts = 8
        reasons.append("Indicador técnico indisponível.")

    # 3C. Smart Money: presença de compras de Insiders (até 10 pts)
    try:
        sm = smart_money_data or {}
        ins = sm.get("insider") or {}
        ins_buys = int(ins.get("buys") or 0)
        ins_sells = int(ins.get("sells") or 0)
        if ins_buys > 0 and ins_buys >= ins_sells:
            sm_pts = 10
            reasons.append(f"Smart Money: {ins_buys} compra(s) de insiders detectada(s).")
        elif ins_buys > 0:
            sm_pts = 7
            reasons.append(f"Smart Money misto ({ins_buys} compras vs {ins_sells} vendas de insiders).")
        elif ins_sells > 0:
            sm_pts = 2
            reasons.append(f"Smart Money vendedor ({ins_sells} venda(s) de insiders, 0 compras).")
        else:
            sm_pts = 5
            reasons.append("Sem movimentação recente relevante de insiders.")
    except Exception as exc:
        logger.warning("[conviction] Falha no Smart Money para %s: %s", ticker, exc)
        sm_pts = 5

    total_pts = max(0, min(max_pts, fund_pts + tech_pts + sm_pts))
    return {
        "pilar": "Fundamentos, Gráfico & Smart Money",
        "peso_pct": 40,
        "score": total_pts,
        "max_score": max_pts,
        "fundamentals_score": fund_pts,
        "technical_score": tech_pts,
        "smart_money_score": sm_pts,
        "rsi_14": rsi_val,
        "detalhe": " ".join(reasons),
    }


def calculate_institutional_conviction_score(
    ticker: str,
    *,
    macro_data: dict[str, Any] | None = None,
    news_data: dict[str, Any] | None = None,
    fund_data: dict[str, Any] | None = None,
    ohlcv_data: dict[str, Any] | None = None,
    smart_money_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Calcula o Score de Convicção Institucional (0 a 100) cruzando os 3 pilares estilo Hedge Fund."""
    clean_tk = str(ticker or "").strip().upper()
    if not clean_tk:
        return {"status": "error", "error": "Ticker inválido.", "score_total": 0}

    # Reaproveita os fundamentos entre o Pilar 2 (SEC) e o Pilar 3 (Lucro/ROE) para evitar chamadas duplicadas
    resolved_fund = fund_data
    if resolved_fund is None:
        try:
            resolved_fund = fetch_asset_fundamentals_and_sec(clean_tk, competitors_limit=5)
        except Exception as exc:
            logger.warning("[conviction] Erro ao buscar fundamentos base de %s: %s", clean_tk, exc)
            resolved_fund = {}

    p1 = _evaluate_macro_pillar(macro_data=macro_data)
    p2 = _evaluate_sentiment_risk_pillar(clean_tk, news_data=news_data, fund_data=resolved_fund)
    p3 = _evaluate_fundamentals_tech_smart_money_pillar(
        clean_tk,
        fund_data=resolved_fund,
        ohlcv_data=ohlcv_data,
        smart_money_data=smart_money_data,
    )

    score_total = max(0, min(100, int(p1["score"] + p2["score"] + p3["score"])))
    label, tone = _classify_conviction(score_total)

    return {
        "status": "ok",
        "ticker": clean_tk,
        "score_total": score_total,
        "classification": label,
        "tone": tone,
        "pilares": {
            "macro_liquidez": p1,
            "sentimento_risco": p2,
            "fundamentos_grafico_smart_money": p3,
        },
        "disclaimer": "Score quantitativo educacional estilo Hedge Fund (Macro 30% + Sentimento/SEC 30% + Fundamentos/RSI/Smart Money 40%).",
    }


__all__ = ["calculate_institutional_conviction_score"]
