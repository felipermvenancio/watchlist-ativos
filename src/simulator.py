"""Motor Matemático do Simulador de Aportes com "Alpha de Convicção" (`src/simulator.py`).

Funde a Convicção (Score 0-100 do RiskManager) com Estatística Histórica (Volatilidade e Drift):
- Regra do Alpha de Convicção:
  * Score > 70 (Janela de Aporte / Foco de Estudo): injeta um viés positivo (Alpha)
    no Drift do Cenário Base e do Cenário Otimista, modelando a Reversão à Média
    esperada para ativos descontados/oversold com alta convicção.
  * 50 <= Score <= 70 (Neutro / Monitorar): sem bônus de Alpha (drift histórico amortecido).
  * Score < 50 (Cautela): mantém o Drift punitivo (estatística pura, 0% de Alpha).

Regra e One Never:
- O Cenário Conservador (-1 desvio-padrão) NUNCA recebe bônus de Alpha: permanece
  100% matemático e estressado (estatística pura - 1σ) para exibir sempre o pior
  cenário real em caso de queda livre.
- Simulação estritamente educacional. Rentabilidade passada e scores não garantem lucro futuro.
"""

from __future__ import annotations

import math
from typing import Any


SIMULATOR_DISCLAIMER = (
    "Simulação estritamente educacional. Cenário Conservador (-1σ) sem bônus de Alpha. "
    "Rentabilidade passada e Score de Convicção NÃO garantem lucro futuro."
)

CALIBRATION_NOTE_ALPHA = (
    "Projeção calibrada com o Score de Convicção atual do ativo "
    "(Viés de Reversão à Média aplicado)."
)

CALIBRATION_NOTE_NEUTRAL = (
    "Projeção calibrada com o Score de Convicção atual do ativo "
    "(Zona neutra 50–70: sem viés extra de Alpha aplicado)."
)

CALIBRATION_NOTE_PUNITIVE = (
    "Projeção calibrada com o Score de Convicção atual do ativo "
    "(Score < 50 em Cautela: mantido Drift histórico punitivo sem bônus de Alpha)."
)


def resolve_horizon_for_days(horizon_days: int) -> tuple[str, str]:
    """Mapeia automaticamente o horizonte de convicção exclusivamente pela quantidade de dias.

    Regra de negócio:
    - Até 90 dias      -> Curto Prazo (`curto_prazo`)
    - De 91 a 365 dias -> Médio Prazo (`medio_prazo`)
    - Acima de 365     -> Longo Prazo (`longo_prazo`)
    """
    days = max(1, int(horizon_days))
    if days <= 90:
        return "curto_prazo", "Curto Prazo"
    if days <= 365:
        return "medio_prazo", "Médio Prazo"
    return "longo_prazo", "Longo Prazo"


def compute_conviction_alpha(
    conviction_score: float,
    pure_annual_drift: float,
    horizon_label: str = "Curto Prazo",
    horizon_days: int = 180,
) -> dict[str, Any]:
    """Calcula o Alpha de Convicção anualizado de forma 100% transparente.

    Parâmetros:
    - conviction_score: nota de 0 a 100 do horizonte mapeado automaticamente pelos dias.
    - pure_annual_drift: drift anualizado histórico já amortecido (-0.25 a +0.25).
    - horizon_label: rótulo legível do horizonte utilizado ("Curto Prazo", "Médio Prazo", "Longo Prazo").
    - horizon_days: número livre de dias selecionados pelo usuário.
    """
    score = max(0.0, min(100.0, float(conviction_score)))
    base_cal_note = f"Calibrado com Score de {horizon_label} baseado em {int(horizon_days)} dias selecionados."

    if score > 70.0:
        # Escala progressiva de +10% a.a. (score 71) até +24% a.a. (score 100)
        alpha_annual = 0.10 + ((score - 70.0) / 30.0) * 0.14
        # Em ativos oversold (drift histórico negativo), aplica piso de reversão à média positiva
        adjusted_drift = max(alpha_annual * 0.65, pure_annual_drift + alpha_annual)
        adjusted_drift = min(0.32, adjusted_drift)
        return {
            "alpha_applied": True,
            "alpha_mode": "reversao_a_media_positiva",
            "alpha_annual": round(alpha_annual, 4),
            "alpha_annual_pct": round(alpha_annual * 100.0, 2),
            "adjusted_base_annual_drift": round(adjusted_drift, 4),
            "adjusted_base_annual_drift_pct": round(adjusted_drift * 100.0, 2),
            "calibration_note": base_cal_note,
            "explanation": (
                f"Score de {horizon_label} {score:.0f}/100 (> 70): injetado Alpha de Reversão à Média de "
                f"+{alpha_annual * 100.0:.2f}% a.a. no Cenário Base e Otimista "
                f"(Drift Base ajustado para {adjusted_drift * 100.0:+.2f}% a.a.)."
            ),
        }

    if score < 50.0:
        # Cautela (< 50): mantém drift punitivo (estatística pura, zero Alpha)
        return {
            "alpha_applied": False,
            "alpha_mode": "punitivo_estatistica_pura",
            "alpha_annual": 0.0,
            "alpha_annual_pct": 0.0,
            "adjusted_base_annual_drift": round(pure_annual_drift, 4),
            "adjusted_base_annual_drift_pct": round(pure_annual_drift * 100.0, 2),
            "calibration_note": base_cal_note,
            "explanation": (
                f"Score de {horizon_label} {score:.0f}/100 (< 50 — Cautela): sem bônus de Alpha; "
                f"mantido Drift histórico punitivo de {pure_annual_drift * 100.0:+.2f}% a.a."
            ),
        }

    # Faixa intermediária (50 a 70): estatística pura amortecida sem bônus de Alpha
    return {
        "alpha_applied": False,
        "alpha_mode": "neutro_sem_alpha",
        "alpha_annual": 0.0,
        "alpha_annual_pct": 0.0,
        "adjusted_base_annual_drift": round(pure_annual_drift, 4),
        "adjusted_base_annual_drift_pct": round(pure_annual_drift * 100.0, 2),
        "calibration_note": base_cal_note,
        "explanation": (
            f"Score de {horizon_label} {score:.0f}/100 (faixa neutra 50–70): sem bônus de Alpha; "
            f"utilizado Drift histórico amortecido de {pure_annual_drift * 100.0:+.2f}% a.a."
        ),
    }


def simulate_contribution(
    ticker: str,
    initial_amount: float,
    horizon_days: int,
    conviction_score: float,
    volatility_annualized_pct: float | None,
    return_12m_pct: float | None = None,
    max_drawdown_12m_pct: float | None = None,
    last_price: float | None = None,
    monthly_contribution: float = 0.0,
    horizon_key: str | None = None,
    horizon_label: str | None = None,
    currency: str = "USD",
) -> dict[str, Any]:
    """Projeta 3 cenários (Conservador puro -1σ, Base ajustado pela IA e Otimista +1σ)."""
    init_val = max(1.0, float(initial_amount))
    monthly_val = max(0.0, float(monthly_contribution))
    days = max(1, int(horizon_days))
    mapped_key, mapped_label = resolve_horizon_for_days(days)
    eff_key = horizon_key or mapped_key
    eff_label = horizon_label or mapped_label

    months = max(1, round(days / 30.0))
    trading_days = max(1, round(days * (252.0 / 365.0)))
    years = days / 365.0

    vol_ann_pct = float(volatility_annualized_pct) if volatility_annualized_pct is not None else 25.0
    vol_ann = max(0.05, vol_ann_pct / 100.0)
    horizon_vol = vol_ann * math.sqrt(years)

    # Drift histórico anualizado puro (limitado a [-25%, +25%] a.a. para evitar explosão estatística)
    raw_ret_12m = float(return_12m_pct) if return_12m_pct is not None else 0.0
    pure_annual_drift = max(-0.25, min(0.25, raw_ret_12m / 100.0))

    # Regra do Alpha de Convicção (apenas Base e Otimista)
    alpha_info = compute_conviction_alpha(
        conviction_score,
        pure_annual_drift,
        horizon_label=eff_label,
        horizon_days=days,
    )
    adj_base_annual_drift = alpha_info["adjusted_base_annual_drift"]

    # ONE NEVER: Cenário Conservador (-1σ) é 100% estatística pura (SEM Alpha!)
    stress_factor = max(0.15, 1.0 + (pure_annual_drift * years - horizon_vol))
    base_factor = max(0.25, 1.0 + (adj_base_annual_drift * years))
    opt_factor = 1.0 + (adj_base_annual_drift * years + horizon_vol)

    total_invested = init_val + (monthly_val * months)

    def _project(factor: float) -> dict[str, Any]:
        r_total = factor - 1.0
        final_initial = init_val * factor
        # Aportes mensais têm exposição média de metade do horizonte
        final_monthly = (monthly_val * months) * (1.0 + r_total * 0.5)
        projected = max(0.0, final_initial + final_monthly)
        profit = projected - total_invested
        variation_pct = (profit / total_invested) * 100.0 if total_invested > 0 else 0.0
        return {
            "projected_value": round(projected, 2),
            "profit_loss": round(profit, 2),
            "variation_pct": round(variation_pct, 2),
        }

    stress_proj = _project(stress_factor)
    base_proj = _project(base_factor)
    opt_proj = _project(opt_factor)

    dd_impact = (
        round(total_invested * (1.0 + (float(max_drawdown_12m_pct) / 100.0)), 2)
        if max_drawdown_12m_pct is not None
        else None
    )
    est_units = round(init_val / float(last_price), 4) if last_price and float(last_price) > 0 else None

    return {
        "ticker": ticker.upper().strip(),
        "currency": currency.upper(),
        "horizon_key": eff_key,
        "horizon_label": eff_label,
        "conviction_score": round(float(conviction_score), 1),
        "initial_amount": round(init_val, 2),
        "monthly_contribution": round(monthly_val, 2),
        "horizon_days": days,
        "months": months,
        "estimated_trading_days": trading_days,
        "total_invested": round(total_invested, 2),
        "estimated_initial_units": est_units,
        "volatility_annualized_pct": round(vol_ann_pct, 2),
        "horizon_volatility_pct": round(horizon_vol * 100.0, 2),
        "pure_annual_drift_pct": round(pure_annual_drift * 100.0, 2),
        "conviction_alpha": alpha_info,
        "cenario_estresse_1dp": {
            "label": "Cenário Conservador / Estresse (-1σ · Estatística Pura, Sem Alpha)",
            **stress_proj,
        },
        "cenario_base_ia": {
            "label": "Cenário Base (Ajustado pela IA)",
            **base_proj,
        },
        "cenario_expansao_1dp": {
            "label": "Cenário Otimista / Expansão (+1σ)",
            **opt_proj,
        },
        "historical_drawdown_impact": dd_impact,
        "calibration_note": alpha_info["calibration_note"],
        "formula": (
            "Conservador (-1σ) = Estatística Pura (Drift_Hist * t - σ*√t, SEM Alpha) | "
            "Base (IA) = (Drift_Hist + Alpha_Conviccao) * t | "
            "Otimista (+1σ) = (Drift_Hist + Alpha_Conviccao) * t + σ*√t"
        ),
        "disclaimer": SIMULATOR_DISCLAIMER,
    }
