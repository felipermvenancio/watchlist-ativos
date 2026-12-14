"""Simulador Matemático de Dollar-Cost Averaging (DCA) vs. Aporte Único — Fase 3.

Recebe o histórico de preços de um ativo, o valor do aporte mensal e a data de início,
calculando de forma exata:
- Total Investido (`total_invested`)
- Preço Médio (`average_price`)
- Quantidade Acumulada (`accumulated_quantity`)
- Valor Atual do Patrimônio (`current_portfolio_value`) e Rentabilidade DCA (`dca_return_pct`)
- Comparação direta com Aporte Único (`lump_sum`) do mesmo montante total na data inicial.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import pandas as pd

from src.ml_engine.forecaster import extract_close_series

logger = logging.getLogger(__name__)

DCA_DISCLAIMER = (
    "Simulação histórica educacional baseada em cotações reais passadas. "
    "Rentabilidade passada não representa garantia de resultados futuros; não inclui taxas ou impostos."
)


def _parse_start_timestamp(start_date: str | dt.date | dt.datetime | pd.Timestamp) -> pd.Timestamp:
    """Converte `start_date` (ISO `YYYY-MM-DD`, formato BR `DD/MM/YYYY` ou objeto `date`) em `pd.Timestamp`."""
    if isinstance(start_date, pd.Timestamp):
        return start_date.tz_localize(None).normalize()
    if isinstance(start_date, (dt.date, dt.datetime)):
        return pd.Timestamp(start_date).tz_localize(None).normalize()
    raw = str(start_date or "").strip()
    if not raw:
        raise ValueError("`start_date` não pode ser vazio.")
    ts = pd.to_datetime(raw, dayfirst=("/" in raw), errors="raise")
    return pd.Timestamp(ts).tz_localize(None).normalize()


def _build_monthly_dates(first_dt: pd.Timestamp, last_dt: pd.Timestamp) -> list[pd.Timestamp]:
    """Gera datas mensais recorrentes preservando o dia-âncora de `first_dt` até `last_dt`."""
    dates: list[pd.Timestamp] = []
    step = 0
    while True:
        candidate = first_dt + pd.DateOffset(months=step)
        if candidate > last_dt:
            break
        dates.append(candidate)
        step += 1
    return dates


def simulate_dca_monthly(
    price_history: Any,
    monthly_amount: float,
    start_date: str | dt.date | dt.datetime | pd.Timestamp,
) -> dict[str, Any]:
    """Simula aportes mensais constantes (DCA) desde `start_date` e compara contra um Aporte Único inicial.

    Args:
        price_history: Histórico de preços (`DataFrame`, `Series`, `list[dict]` ou retorno dos oráculos).
        monthly_amount: Valor financeiro de cada aporte mensal (ex.: `500.0`).
        start_date: Data inicial dos aportes (ex.: `'2023-01-15'` ou `datetime.date(2023, 1, 15)`).

    Returns:
        Dicionário com `total_invested`, `average_price`, `accumulated_quantity`, `current_portfolio_value`,
        `dca_return_pct`, bloco completo `lump_sum_comparison`, `contributions` e `equity_curve`.
    """
    try:
        amount = float(monthly_amount)
    except Exception:
        return {"status": "error", "message": "`monthly_amount` deve ser numérico."}

    if amount <= 0:
        return {"status": "error", "message": "O valor do aporte mensal (`monthly_amount`) deve ser maior que zero."}

    try:
        start_ts = _parse_start_timestamp(start_date)
    except Exception as exc:
        logger.warning("[dca_simulator] Data de início inválida (%s): %s", start_date, exc)
        return {"status": "error", "message": f"Data de início inválida: {start_date}."}

    try:
        full_series = extract_close_series(price_history)
    except Exception as exc:
        logger.error("[dca_simulator] Falha ao extrair série de preços: %s", exc)
        return {"status": "error", "message": f"Histórico de preços inválido ({exc})."}

    if full_series.empty:
        return {"status": "no_data", "message": "Histórico de preços vazio."}

    window = full_series[full_series.index >= start_ts]
    if window.empty:
        return {
            "status": "no_data",
            "message": (
                f"Não há cotações a partir de {start_ts.strftime('%Y-%m-%d')} "
                f"(última data disponível: {full_series.index[-1].strftime('%Y-%m-%d')})."
            ),
        }

    end_ts = window.index[-1]
    scheduled_dates = _build_monthly_dates(start_ts, end_ts)

    contributions: list[dict[str, Any]] = []
    used_exec_dates: set[pd.Timestamp] = set()
    total_invested = 0.0
    accumulated_qty = 0.0

    for sched_dt in scheduled_dates:
        pos = int(window.index.searchsorted(sched_dt))
        if pos >= len(window):
            break
        exec_dt = window.index[pos]
        # Evita duplicar compra no mesmo pregão caso dois agendamentos caiam no mesmo dia útil
        if exec_dt in used_exec_dates:
            continue
        px = float(window.iloc[pos])
        if px <= 0:
            continue

        used_exec_dates.add(exec_dt)
        bought_qty = amount / px
        total_invested += amount
        accumulated_qty += bought_qty

        contributions.append(
            {
                "scheduled_date": sched_dt.strftime("%Y-%m-%d"),
                "execution_date": exec_dt.strftime("%Y-%m-%d"),
                "execution_price": round(px, 4),
                "amount_invested": round(amount, 2),
                "units_bought": round(bought_qty, 8),
                "cumulative_invested": round(total_invested, 2),
                "cumulative_units": round(accumulated_qty, 8),
            }
        )

    if not contributions or accumulated_qty <= 0:
        return {"status": "no_data", "message": "Nenhum aporte mensal pôde ser executado no intervalo informado."}

    current_price = float(window.iloc[-1])
    average_price = total_invested / accumulated_qty
    current_portfolio_value = accumulated_qty * current_price
    dca_profit = current_portfolio_value - total_invested
    dca_return_pct = (dca_profit / total_invested) * 100.0

    # Comparação contra Aporte Único (Lump Sum): todo o capital (`total_invested`) aplicado no 1º dia de execução
    first_exec_price = float(contributions[0]["execution_price"])
    first_exec_date = contributions[0]["execution_date"]
    lump_sum_qty = total_invested / first_exec_price
    lump_sum_final_value = lump_sum_qty * current_price
    lump_sum_profit = lump_sum_final_value - total_invested
    lump_sum_return_pct = (lump_sum_profit / total_invested) * 100.0

    value_diff = current_portfolio_value - lump_sum_final_value
    return_diff_pp = dca_return_pct - lump_sum_return_pct
    better_strategy = "DCA (Aportes Mensais)" if current_portfolio_value >= lump_sum_final_value else "Aporte Único"

    # Curva patrimonial enxuta (até ~150 pontos) para eventual plotagem no frontend
    exec_idx = pd.to_datetime([c["execution_date"] for c in contributions])
    units_timeline = pd.Series([c["cumulative_units"] for c in contributions], index=exec_idx).reindex(window.index, method="ffill").fillna(0.0)
    inv_timeline = pd.Series([c["cumulative_invested"] for c in contributions], index=exec_idx).reindex(window.index, method="ffill").fillna(0.0)
    stride = max(1, len(window) // 150)
    indices = list(range(0, len(window), stride))
    if indices[-1] != len(window) - 1:
        indices.append(len(window) - 1)

    equity_curve = [
        {
            "date": window.index[i].strftime("%Y-%m-%d"),
            "invested": round(float(inv_timeline.iloc[i]), 2),
            "dca_value": round(float(units_timeline.iloc[i] * window.iloc[i]), 2),
            "lump_sum_value": round(float(lump_sum_qty * window.iloc[i]), 2),
        }
        for i in indices
    ]

    return {
        "status": "ok",
        "period": {
            "requested_start_date": start_ts.strftime("%Y-%m-%d"),
            "first_execution_date": first_exec_date,
            "end_date": end_ts.strftime("%Y-%m-%d"),
            "months_contributed": len(contributions),
        },
        "monthly_amount": round(amount, 2),
        "total_invested": round(total_invested, 2),
        "average_price": round(average_price, 4),
        "last_price": round(current_price, 4),
        "accumulated_quantity": round(accumulated_qty, 8),
        "current_portfolio_value": round(current_portfolio_value, 2),
        "dca_profit": round(dca_profit, 2),
        "dca_return_pct": round(dca_return_pct, 2),
        "lump_sum_comparison": {
            "entry_date": first_exec_date,
            "entry_price": round(first_exec_price, 4),
            "total_invested": round(total_invested, 2),
            "accumulated_quantity": round(lump_sum_qty, 8),
            "final_portfolio_value": round(lump_sum_final_value, 2),
            "profit": round(lump_sum_profit, 2),
            "return_pct": round(lump_sum_return_pct, 2),
            "dca_vs_lump_sum_value_diff": round(value_diff, 2),
            "dca_vs_lump_sum_return_diff_pp": round(return_diff_pp, 2),
            "better_strategy": better_strategy,
        },
        "contributions": contributions,
        "equity_curve": equity_curve,
        "disclaimer": DCA_DISCLAIMER,
    }


__all__ = [
    "DCA_DISCLAIMER",
    "simulate_dca_monthly",
]
