"""Gráficos profissionais com Plotly (retornam JSON compatível com Plotly.js).

- Preço 5a + barras de volume + benchmark S&P 500 / Ibovespa rebaseado (cripto NUNCA é comparado com bolsa).
- Receita e lucro trimestrais.
- Gráfico Macro Principal: cruzamento em duplo eixo entre Taxa de Juros do FED (`FEDFUNDS`) e
  Expansão/Contração da Oferta Monetária M2 (`M2SL` YoY %), além dos gráficos individuais de CPI e Desemprego.
"""

from __future__ import annotations

import json
from typing import Any

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from src.services import is_crypto_symbol
from src.services.providers import get_price_history

BG, PANEL, GRID, TXT = "#0B1120", "#0A192F", "#1E293B", "#F1F5F9"


def _to_json(fig: go.Figure) -> dict[str, Any]:
    return json.loads(fig.to_json())


def _theme(fig: go.Figure, title: str) -> None:
    fig.update_layout(
        title={"text": title, "font": {"size": 13, "color": TXT}},
        paper_bgcolor=BG, plot_bgcolor=PANEL, font={"color": "#94A3B8", "size": 11},
        margin={"l": 48, "r": 48, "t": 44, "b": 36}, hovermode="x unified",
        legend={"orientation": "h", "y": 1.1, "x": 0},
    )
    fig.update_xaxes(gridcolor=GRID, showspikes=True)
    fig.update_yaxes(gridcolor=GRID)


def build_price_chart(ticker: str, years: int = 5) -> dict[str, Any]:
    t = str(ticker).upper()
    years = max(1, min(10, int(years)))
    df, source = get_price_history(t, years=years)
    if df is None or df.empty:
        return {"status": "no_data", "message": f"Sem histórico para {t}."}

    close = df["Close"].astype(float)
    fig = make_subplots(specs=[[{"secondary_y": True}]])

    if "Volume" in df.columns and df["Volume"].notna().sum() > 10:
        up = close.diff().fillna(0) >= 0
        fig.add_trace(
            go.Bar(x=df.index, y=df["Volume"], name="Volume", marker_color=["rgba(16,185,129,.35)" if u else "rgba(239,68,68,.35)" for u in up]),
            secondary_y=False,
        )
    fig.add_trace(go.Scatter(x=close.index, y=close, name=f"{t} (preço)", line={"color": "#2563EB", "width": 2}), secondary_y=True)

    bench_name = None
    if not is_crypto_symbol(t):
        bench = "^GSPC"
        bench_name = "S&P 500"
        bdf, _ = get_price_history(bench, years=years)
        if bdf is not None and not bdf.empty:
            b = bdf["Close"].astype(float)
            idx = close.index.intersection(b.index)
            if len(idx) > 20:
                fig.add_trace(
                    go.Scatter(
                        x=idx, y=(b.loc[idx] / b.loc[idx].iloc[0]) * close.loc[idx].iloc[0],
                        name=f"{bench_name} (rebaseado)", line={"color": "#D97706", "width": 1.5, "dash": "dot"},
                    ),
                    secondary_y=True,
                )
            else:
                bench_name = None
        else:
            bench_name = None

    _theme(fig, f"{t} — Preço, Volume e Benchmark ({years}a)")
    fig.update_yaxes(title_text="Volume", secondary_y=False, showgrid=False)
    fig.update_yaxes(title_text="Preço", secondary_y=True)
    fig.update_xaxes(rangeslider={"visible": False})
    return {"status": "ok", "ticker": t, "source": source, "benchmark": bench_name, "figure": _to_json(fig)}


def build_revenue_chart(ticker: str) -> dict[str, Any]:
    t = str(ticker).upper()
    if is_crypto_symbol(t):
        return {"status": "not_applicable"}
    try:
        import yfinance as yf

        q = yf.Ticker(t).quarterly_financials
        if q is None or q.empty:
            return {"status": "no_data"}
        rev = q.loc["Total Revenue"].dropna().sort_index() if "Total Revenue" in q.index else None
        ni = q.loc["Net Income"].dropna().sort_index() if "Net Income" in q.index else None
        if rev is None or rev.empty:
            return {"status": "no_data"}
        fig = go.Figure()
        fig.add_trace(go.Bar(x=[d.strftime("%Y-%m") for d in rev.index], y=rev.values, name="Receita trimestral", marker_color="#2563EB"))
        if ni is not None and not ni.empty:
            fig.add_trace(go.Bar(x=[d.strftime("%Y-%m") for d in ni.index], y=ni.values, name="Lucro líquido", marker_color="#10B981"))
        fig.update_layout(barmode="group")
        _theme(fig, f"{t} — Receita e Lucro Trimestrais")
        return {"status": "ok", "ticker": t, "figure": _to_json(fig)}
    except Exception as exc:
        return {"status": "error", "message": exc.__class__.__name__}


def build_fed_vs_m2_chart(series: dict[str, Any]) -> dict[str, Any]:
    """Cruza Taxa de Juros do FED (%) com a Expansão/Contração anual do M2 (%) — motor de liquidez global."""
    fed = series.get("fed_funds") or {}
    m2 = series.get("m2") or {}
    if fed.get("status") != "ok" and m2.get("status") != "ok":
        return {"status": "unavailable"}

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    if m2.get("status") == "ok":
        m2_vals = [float(v) if v is not None else 0.0 for v in m2["values"]]
        bar_colors = ["rgba(16,185,129,0.52)" if v >= 0 else "rgba(239,68,68,0.58)" for v in m2_vals]
        fig.add_trace(
            go.Bar(x=m2["dates"], y=m2_vals, name="M2 Expansão/Contração (YoY %)", marker_color=bar_colors),
            secondary_y=False,
        )
        fig.add_hline(y=0, line_dash="dot", line_color="#475569", secondary_y=False)

    if fed.get("status") == "ok":
        fig.add_trace(
            go.Scatter(x=fed["dates"], y=fed["values"], mode="lines", name="FED Funds Rate (%)", line={"color": "#F59E0B", "width": 2.4}),
            secondary_y=True,
        )

    _theme(fig, "Motor de Liquidez Global: Juros do FED (%) × Oferta Monetária M2 (YoY %)")
    fig.update_yaxes(title_text="M2 YoY (%)", secondary_y=False)
    fig.update_yaxes(title_text="FED Funds (%)", secondary_y=True, showgrid=False)
    return {"status": "ok", "figure": _to_json(fig)}


def build_macro_chart(series: dict[str, Any], key: str) -> dict[str, Any]:
    s = series.get(key) or {}
    if s.get("status") != "ok":
        return {"status": "unavailable"}
    fig = go.Figure(
        go.Scatter(
            x=s["dates"], y=s["values"], mode="lines", name=s["label"],
            line={"color": "#06B6D4", "width": 2}, fill="tozeroy", fillcolor="rgba(6,182,212,.08)",
        )
    )
    _theme(fig, s["label"])
    return {"status": "ok", "figure": _to_json(fig)}
