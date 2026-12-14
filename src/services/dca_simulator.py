"""Simulador de Aportes (DCA) e Carteira via CSV com Retorno Real (Total Return) vs. S&P 500.

Lógica inspirada em `wolfpaulus/dca` e `wealthfolio`:
- Calcula "Retorno Real" (Total Return): lucro total já ajustado aos dividendos recebidos/reinvestidos no período.
- Compara diretamente o percentual final da carteira contra a rentabilidade do S&P 500 (`^GSPC`) no mesmo
  intervalo exato de tempo (tanto em aportes equivalentes DCA quanto na variação acumulada do índice).
- Isolamento Cripto: para pares `*-USD`, dividendos = 0 e não há cruzamento contra o S&P 500.
Educacional: desempenho passado não garante resultados futuros.
"""

from __future__ import annotations

import csv
import io
from typing import Any

import pandas as pd

from src.services import is_crypto_symbol, normalize_ticker, safe_float
from src.services.providers import get_price_history

FREQ_MAP = {"semanal": "W-MON", "quinzenal": "SMS", "mensal": "MS", "trimestral": "QS"}


def _fetch_cash_dividends(ticker: str, start_dt: pd.Timestamp, end_dt: pd.Timestamp) -> pd.Series:
    """Extrai série de dividendos em dinheiro por ação no período (retorna Series vazia se indisponível/cripto)."""
    if is_crypto_symbol(ticker):
        return pd.Series(dtype=float)
    try:
        import yfinance as yf

        divs = yf.Ticker(ticker).dividends
        if divs is None or divs.empty:
            return pd.Series(dtype=float)
        divs.index = pd.to_datetime(divs.index).tz_localize(None)
        return divs[(divs.index >= start_dt) & (divs.index <= end_dt)].astype(float)
    except Exception:
        return pd.Series(dtype=float)


def _compute_sp500_benchmark(
    start_dt: pd.Timestamp,
    end_dt: pd.Timestamp,
    cashflows: list[tuple[pd.Timestamp, float]],
    years_hint: int = 5,
) -> dict[str, Any]:
    """Calcula a rentabilidade do S&P 500 (`^GSPC`) exatamente no mesmo intervalo `[start_dt, end_dt]`."""
    df_sp, _ = get_price_history("^GSPC", years=max(2, years_hint + 1))
    if df_sp is None or df_sp.empty:
        return {"available": False, "period_return_pct": None, "dca_return_pct": None}

    sp = df_sp["Close"].astype(float)
    sp = sp[(sp.index >= start_dt - pd.Timedelta(days=7)) & (sp.index <= end_dt + pd.Timedelta(days=3))]
    if len(sp) < 2:
        return {"available": False, "period_return_pct": None, "dca_return_pct": None}

    p_start = float(sp.iloc[0])
    p_end = float(sp.iloc[-1])
    period_ret_pct = ((p_end / p_start) - 1.0) * 100.0 if p_start > 0 else None

    sp_units = 0.0
    sp_inv = 0.0
    sp_buy_events: list[tuple[pd.Timestamp, float]] = []
    for dt_cf, amt in cashflows:
        if amt <= 0:
            continue
        pos = sp.index.searchsorted(dt_cf)
        if pos >= len(sp):
            pos = len(sp) - 1
        px = float(sp.iloc[pos])
        if px > 0:
            u = amt / px
            sp_units += u
            sp_inv += amt
            sp_buy_events.append((sp.index[pos], u))

    dca_val = sp_units * p_end
    dca_ret_pct = ((dca_val - sp_inv) / sp_inv) * 100.0 if sp_inv > 0 else period_ret_pct

    return {
        "available": True,
        "ticker": "^GSPC",
        "label": "S&P 500 (USD)",
        "start_date": sp.index[0].strftime("%Y-%m-%d"),
        "end_date": sp.index[-1].strftime("%Y-%m-%d"),
        "period_return_pct": safe_float(period_ret_pct, 2),
        "dca_final_value": round(dca_val, 2) if sp_inv > 0 else None,
        "dca_return_pct": safe_float(dca_ret_pct, 2),
        "_series": sp,
        "_buy_events": sp_buy_events,
    }


def simulate_dca(ticker: str, amount: float, frequency: str = "mensal", years: float = 3.0) -> dict[str, Any]:
    amount = float(amount)
    years = max(0.25, min(10.0, float(years)))
    freq = str(frequency or "mensal").lower()
    if amount <= 0:
        return {"status": "error", "message": "O valor do aporte deve ser maior que zero."}
    if freq not in FREQ_MAP:
        return {"status": "error", "message": f"Frequência inválida. Use: {', '.join(FREQ_MAP)}."}

    # `get_price_history` usa `auto_adjust=True` em ações/ETFs, incorporando reinvestimento de dividendos (Total Return)
    df, source = get_price_history(ticker, years=int(years) + 1)
    if df is None or df.empty:
        return {"status": "no_data", "message": f"Histórico indisponível para {ticker}."}

    close = df["Close"].astype(float)
    start = close.index[-1] - pd.Timedelta(days=int(years * 365.25))
    close = close[close.index >= start]
    if len(close) < 10:
        return {"status": "no_data", "message": "Histórico insuficiente para o período solicitado."}

    start_dt, end_dt = close.index[0], close.index[-1]
    schedule = pd.date_range(start_dt, end_dt, freq=FREQ_MAP[freq])
    if len(schedule) == 0:
        schedule = pd.DatetimeIndex([start_dt])

    buys: list[dict[str, Any]] = []
    cashflows: list[tuple[pd.Timestamp, float]] = []
    units_total, invested = 0.0, 0.0
    for d in schedule:
        pos = close.index.searchsorted(d)
        if pos >= len(close):
            break
        px = float(close.iloc[pos])
        if px <= 0:
            continue
        dt_exec = close.index[pos]
        units = amount / px
        units_total += units
        invested += amount
        cashflows.append((dt_exec, amount))
        buys.append(
            {
                "date": dt_exec.strftime("%Y-%m-%d"),
                "price": round(px, 4),
                "units": round(units, 8),
                "invested": round(invested, 2),
            }
        )

    if not buys:
        return {"status": "no_data", "message": "Nenhuma compra simulada."}

    # Estimativa explícita dos proventos em dinheiro recebidos sobre o saldo acumulado de cotas no período
    divs = _fetch_cash_dividends(ticker, start_dt, end_dt)
    buy_idx = pd.to_datetime([b["date"] for b in buys])
    cum_units = pd.Series([b["units"] for b in buys], index=buy_idx).cumsum()
    dividends_cash_received = 0.0
    if not divs.empty:
        for div_dt, div_per_share in divs.items():
            held = float(cum_units[cum_units.index <= div_dt].iloc[-1]) if (cum_units.index <= div_dt).any() else 0.0
            if held > 0 and div_per_share > 0:
                dividends_cash_received += held * float(div_per_share)

    last_px = float(close.iloc[-1])
    value_now = units_total * last_px  # Já em base Total Return (ajustado a dividendos)
    avg_price = invested / units_total
    pnl = value_now - invested
    real_return_pct = safe_float((pnl / invested) * 100.0, 2)

    # Aporte único (Lump Sum) em base Total Return
    first_px = float(close.iloc[0])
    lump_units = invested / first_px
    lump_value = lump_units * last_px
    lump_pnl = lump_value - invested

    # Comparação direta contra S&P 500 no mesmo intervalo (apenas para ativos tradicionais — preserva isolamento Cripto)
    is_crypto = is_crypto_symbol(ticker)
    sp_bench: dict[str, Any] = {"available": False, "applicable": not is_crypto}
    sp_series_on_idx: pd.Series | None = None
    if not is_crypto:
        raw_sp = _compute_sp500_benchmark(start_dt, end_dt, cashflows, years_hint=int(years) + 1)
        sp_raw_s = raw_sp.pop("_series", None)
        sp_buys = raw_sp.pop("_buy_events", [])
        sp_bench = {**raw_sp, "applicable": True}
        if raw_sp.get("available") and real_return_pct is not None:
            ref_pct = raw_sp.get("dca_return_pct") if raw_sp.get("dca_return_pct") is not None else raw_sp.get("period_return_pct")
            sp_bench["alpha_dca_vs_sp500_pct"] = safe_float(real_return_pct - ref_pct, 2) if ref_pct is not None else None
            if raw_sp.get("period_return_pct") is not None:
                sp_bench["alpha_vs_sp500_index_pct"] = safe_float(real_return_pct - raw_sp["period_return_pct"], 2)
        if sp_raw_s is not None and sp_buys:
            sp_u = pd.Series([u for _, u in sp_buys], index=pd.to_datetime([d for d, _ in sp_buys])).groupby(level=0).sum().cumsum()
            sp_aligned_px = sp_raw_s.reindex(close.index, method="ffill").bfill()
            sp_aligned_u = sp_u.reindex(close.index, method="ffill").fillna(0.0)
            sp_series_on_idx = sp_aligned_u * sp_aligned_px

    cum_inv = pd.Series([b["invested"] for b in buys], index=buy_idx)
    units_s = cum_units.reindex(close.index, method="ffill").fillna(0.0)
    inv_s = cum_inv.reindex(close.index, method="ffill").fillna(0.0)
    step = max(1, len(close) // 160)
    curve = []
    for i in range(0, len(close), step):
        pt: dict[str, Any] = {
            "date": close.index[i].strftime("%Y-%m-%d"),
            "dca_value": round(float(units_s.iloc[i] * close.iloc[i]), 2),
            "invested": round(float(inv_s.iloc[i]), 2),
            "lump_value": round(float(lump_units * close.iloc[i]), 2),
        }
        if sp_series_on_idx is not None:
            pt["sp500_dca_value"] = round(float(sp_series_on_idx.iloc[i]), 2)
        curve.append(pt)

    return {
        "status": "ok",
        "ticker": ticker,
        "return_methodology": "Retorno Real (Total Return ajustado a dividendos reinvestidos)" if not is_crypto else "Retorno de Preço (Cripto sem dividendos)",
        "source": source,
        "frequency": freq,
        "years": years,
        "contributions": len(buys),
        "amount_per_contribution": amount,
        "total_invested": round(invested, 2),
        "units_accumulated": round(units_total, 8),
        "average_price": round(avg_price, 4),
        "last_price": round(last_px, 4),
        "current_value": round(value_now, 2),
        "dividends_received_estimate": round(dividends_cash_received, 2),
        "pnl": round(pnl, 2),
        "pnl_pct": real_return_pct,
        "real_total_return_pct": real_return_pct,
        "lump_sum": {
            "entry_price": round(first_px, 4),
            "current_value": round(lump_value, 2),
            "pnl": round(lump_pnl, 2),
            "pnl_pct": safe_float((lump_pnl / invested) * 100.0, 2),
        },
        "sp500_benchmark": sp_bench,
        "dca_vs_lump_diff": round(pnl - lump_pnl, 2),
        "winner": "DCA" if pnl >= lump_pnl else "Aporte único",
        "period": {"start": start_dt.strftime("%Y-%m-%d"), "end": end_dt.strftime("%Y-%m-%d")},
        "purchases_sample": buys[-12:],
        "curve": curve,
        "disclaimer": (
            "Retorno Real calculado sobre preços ajustados a dividendos/proventos históricos e comparado ao S&P 500 "
            "na mesma janela. Desempenho passado não garante resultados futuros; sem corretagem/impostos."
        ),
    }


# ---------------------------------------------------------------------------
# Importação de CSV de corretoras com cálculo de Retorno Real vs. S&P 500
# ---------------------------------------------------------------------------
CSV_COLUMN_ALIASES = {
    "date": ["date", "data", "trade date", "data da operação", "data operacao"],
    "ticker": ["ticker", "symbol", "ativo", "código", "codigo", "produto"],
    "side": ["side", "type", "tipo", "operação", "operacao", "c/v"],
    "quantity": ["quantity", "qty", "quantidade", "qtde", "shares"],
    "price": ["price", "preço", "preco", "unit price", "preço unitário"],
}


def _match_column(header: list[str], key: str) -> str | None:
    low = {h.strip().lower(): h for h in header}
    for alias in CSV_COLUMN_ALIASES[key]:
        if alias in low:
            return low[alias]
    return None


def parse_broker_csv(content: str, *, evaluate_market: bool = False) -> dict[str, Any]:
    """Interpreta CSV de corretora, consolida posição/preço médio e (se `evaluate_market=True`) calcula Retorno Real vs S&P 500."""
    try:
        sample = content[:2048]
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        reader = csv.DictReader(io.StringIO(content), dialect=dialect)
    except Exception:
        reader = csv.DictReader(io.StringIO(content))
    header = reader.fieldnames or []
    cols = {k: _match_column(header, k) for k in CSV_COLUMN_ALIASES}
    missing = [k for k, v in cols.items() if v is None]
    if missing:
        return {"status": "error", "message": f"Colunas não reconhecidas: {', '.join(missing)}.", "header": header}

    def _num(s: Any) -> float | None:
        try:
            raw = str(s).replace("R$", "").replace("US$", "").replace("$", "").strip()
            return float(raw.replace(".", "").replace(",", ".")) if "," in raw else float(raw)
        except Exception:
            return None

    positions: dict[str, dict[str, Any]] = {}
    cashflows: list[tuple[pd.Timestamp, float]] = []
    rows_ok = 0
    min_dt: pd.Timestamp | None = None

    for row in reader:
        tk = str(row.get(cols["ticker"], "")).strip().upper()
        qty, px = _num(row.get(cols["quantity"])), _num(row.get(cols["price"]))
        side = str(row.get(cols["side"], "")).strip().lower()
        raw_dt = str(row.get(cols["date"], "")).strip()
        if not tk or qty is None or px is None:
            continue
        dt_parsed = pd.to_datetime(raw_dt, dayfirst=("/" in raw_dt), errors="coerce")
        if pd.notna(dt_parsed):
            dt_clean = dt_parsed.tz_localize(None)
            min_dt = dt_clean if (min_dt is None or dt_clean < min_dt) else min_dt
        else:
            dt_clean = pd.Timestamp.today().normalize()

        sell = side in {"sell", "venda", "v", "s"}
        pos = positions.setdefault(tk, {"qty": 0.0, "cost": 0.0, "first_date": dt_clean})
        if dt_clean < pos["first_date"]:
            pos["first_date"] = dt_clean
        if sell:
            avg = pos["cost"] / pos["qty"] if pos["qty"] else 0.0
            pos["qty"] -= qty
            pos["cost"] -= avg * qty
        else:
            pos["qty"] += qty
            pos["cost"] += qty * px
            cashflows.append((dt_clean, qty * px))
        rows_ok += 1

    out: list[dict[str, Any]] = []
    total_cost = 0.0
    total_market_val = 0.0
    total_divs = 0.0
    end_dt = pd.Timestamp.today().normalize()

    for t, p in positions.items():
        if p["qty"] <= 1e-9:
            continue
        avg_px = p["cost"] / p["qty"]
        item: dict[str, Any] = {
            "ticker": t,
            "quantity": round(p["qty"], 8),
            "average_price": round(avg_px, 4),
            "invested_cost": round(p["cost"], 2),
        }
        total_cost += p["cost"]

        if evaluate_market:
            norm_t = normalize_ticker(t)
            years_span = max(1, int((end_dt - p["first_date"]).days / 365.25) + 1)
            df_p, _ = get_price_history(norm_t, years=min(10, years_span))
            last_px = float(df_p["Close"].iloc[-1]) if (df_p is not None and not df_p.empty) else avg_px
            divs = _fetch_cash_dividends(norm_t, p["first_date"], end_dt)
            div_cash = float(divs.sum() * p["qty"]) if not divs.empty else 0.0
            mkt_val = p["qty"] * last_px
            real_val = mkt_val + div_cash
            real_ret_pct = ((real_val - p["cost"]) / p["cost"]) * 100.0 if p["cost"] > 0 else 0.0
            item.update(
                {
                    "resolved_ticker": norm_t,
                    "last_price": round(last_px, 4),
                    "dividends_received": round(div_cash, 2),
                    "real_total_value": round(real_val, 2),
                    "real_return_pct": safe_float(real_ret_pct, 2),
                }
            )
            total_market_val += mkt_val
            total_divs += div_cash

        out.append(item)

    result: dict[str, Any] = {"status": "ok", "rows_processed": rows_ok, "positions": out}
    if evaluate_market and total_cost > 0:
        real_portfolio_val = total_market_val + total_divs
        real_pnl = real_portfolio_val - total_cost
        real_pct = safe_float((real_pnl / total_cost) * 100.0, 2)
        start_ref = min_dt or (end_dt - pd.Timedelta(days=365))
        years_ref = max(1, int((end_dt - start_ref).days / 365.25) + 1)
        sp_bench = _compute_sp500_benchmark(start_ref, end_dt, cashflows, years_hint=min(10, years_ref))
        sp_bench.pop("_series", None)
        sp_bench.pop("_buy_events", None)
        if sp_bench.get("available") and real_pct is not None:
            ref_sp = sp_bench.get("dca_return_pct") if sp_bench.get("dca_return_pct") is not None else sp_bench.get("period_return_pct")
            sp_bench["alpha_vs_sp500_pct"] = safe_float(real_pct - ref_sp, 2) if ref_sp is not None else None
        result["portfolio_summary"] = {
            "return_methodology": "Retorno Real (lucro total ajustado aos dividendos recebidos no período)",
            "start_date": start_ref.strftime("%Y-%m-%d"),
            "end_date": end_dt.strftime("%Y-%m-%d"),
            "total_invested": round(total_cost, 2),
            "market_value_ex_dividends": round(total_market_val, 2),
            "dividends_received": round(total_divs, 2),
            "real_total_value": round(real_portfolio_val, 2),
            "real_pnl": round(real_pnl, 2),
            "real_total_return_pct": real_pct,
            "sp500_benchmark": sp_bench,
        }
    return result
