"""Motor Fundamentalista Institucional (ações americanas e ADRs).

Camadas (todas com fallback seguro):
1. FinanceToolkit (JerBouma) — múltiplos profundos de 5 anos, quando `FMP_API_KEY` está definida.
2. yfinance (demonstrativos anuais) — margens, dívida, ROE e fluxo de caixa de ~4-5 anos (sempre disponível).
3. Camada "Português Claro" (`plain_summary_pt`) — resume numa frase direta a evolução de 5 anos
   (ex.: "Nos últimos 5 anos, as margens de lucro aumentaram, mas a dívida dobrou").
4. EdgarTools (dgunning) — lê os dois últimos relatórios anuais `10-K` da SEC (Item 1A — Risk Factors),
   compara o relatório atual contra o do ano anterior e destaca apenas os NOVOS riscos inseridos (`new_risks`).
   Identidade SEC via env `SEC_USER_AGENT="Nome email@dominio.com"`.
Cripto retorna `not_applicable` (motor cripto permanece 100% isolado).
"""

from __future__ import annotations

import difflib
import os
import re
from typing import Any

import pandas as pd

from src.services import is_crypto_symbol, safe_float

_CACHE: dict[str, dict[str, Any]] = {}

_STOPWORDS = {
    "the", "and", "for", "that", "with", "our", "from", "this", "are", "have", "has",
    "been", "may", "will", "could", "would", "such", "any", "into", "their", "its",
    "other", "which", "also", "more", "than", "these", "those", "including", "business",
    "company", "operations", "results", "financial", "condition",
}

_RISK_KEYWORDS = (
    "could", "may", "adversely", "risk", "depend", "competition", "regulat",
    "cyber", "artificial intelligence", "tariff", "sanction", "supply", "litigation",
    "inflation", "interest rate", "geopolit", "breach", "shortage", "indebtedness",
)


def _row(df: pd.DataFrame, names: list[str]) -> pd.Series | None:
    for n in names:
        if n in df.index:
            return df.loc[n]
    return None


def _yf_history_5y(ticker: str) -> dict[str, Any]:
    import yfinance as yf

    t = yf.Ticker(ticker)
    inc, bal, cf = t.financials, t.balance_sheet, t.cashflow
    if inc is None or inc.empty:
        return {}
    cols = sorted(inc.columns)[-5:]
    out: list[dict[str, Any]] = []
    rev = _row(inc, ["Total Revenue", "Operating Revenue"])
    gp = _row(inc, ["Gross Profit"])
    op = _row(inc, ["Operating Income", "EBIT"])
    ni = _row(inc, ["Net Income", "Net Income Common Stockholders"])
    debt = _row(bal, ["Total Debt"]) if bal is not None and not bal.empty else None
    eq = _row(bal, ["Stockholders Equity", "Common Stock Equity"]) if bal is not None and not bal.empty else None
    cash = _row(bal, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]) if bal is not None and not bal.empty else None
    fcf = _row(cf, ["Free Cash Flow"]) if cf is not None and not cf.empty else None

    def g(s: pd.Series | None, c: Any) -> float | None:
        return safe_float(s.get(c)) if s is not None else None

    for c in cols:
        r, n, d, e = g(rev, c), g(ni, c), g(debt, c), g(eq, c)
        out.append(
            {
                "year": str(pd.to_datetime(c).year),
                "revenue": r,
                "gross_margin_pct": safe_float(g(gp, c) / r * 100, 2) if r and g(gp, c) is not None else None,
                "operating_margin_pct": safe_float(g(op, c) / r * 100, 2) if r and g(op, c) is not None else None,
                "net_margin_pct": safe_float(n / r * 100, 2) if r and n is not None else None,
                "net_income": n,
                "total_debt": d,
                "cash": g(cash, c),
                "debt_to_equity": safe_float(d / e, 2) if d is not None and e else None,
                "roe_pct": safe_float(n / e * 100, 2) if n is not None and e else None,
                "free_cash_flow": g(fcf, c),
            }
        )
    return {"years": out, "currency": (t.fast_info.get("currency") if hasattr(t, "fast_info") else None)}


def build_plain_portuguese_summary(
    years_rows: list[dict[str, Any]],
    ft_multiples: dict[str, Any] | None = None,
) -> str:
    """Gera resumo executivo em Português Claro ('Plain English') da mudança estrutural em até 5 anos."""
    if not years_rows or len(years_rows) < 2:
        return "Histórico plurianual insuficiente para resumir a evolução de margens e endividamento."

    first, last = years_rows[0], years_rows[-1]
    span = max(2, len(years_rows))
    period_lbl = f"Nos últimos {span} anos ({first.get('year')}–{last.get('year')})"

    # 1. Evolução das margens de lucro (prioriza margem líquida; fallback margem operacional)
    m0 = first.get("net_margin_pct") if first.get("net_margin_pct") is not None else first.get("operating_margin_pct")
    m1 = last.get("net_margin_pct") if last.get("net_margin_pct") is not None else last.get("operating_margin_pct")
    margin_tone = "neutral"
    if m0 is not None and m1 is not None:
        diff_pp = m1 - m0
        if diff_pp >= 1.5:
            margin_clause = f"as margens de lucro aumentaram (de {m0:.1f}% para {m1:.1f}%)"
            margin_tone = "positive"
        elif diff_pp <= -1.5:
            margin_clause = f"as margens de lucro recuaram (de {m0:.1f}% para {m1:.1f}%)"
            margin_tone = "negative"
        else:
            margin_clause = f"as margens de lucro ficaram estáveis (em torno de {m1:.1f}%)"
    else:
        margin_clause = "as margens de lucro não tiveram série completa disponível"

    # 2. Evolução da dívida total
    d0, d1 = first.get("total_debt"), last.get("total_debt")
    debt_tone = "neutral"
    if d0 is not None and d1 is not None and d0 > 0:
        ratio = d1 / d0
        chg_pct = (ratio - 1.0) * 100.0
        if ratio >= 1.85:
            debt_clause = f"a dívida praticamente dobrou ({chg_pct:+.0f}%)" if ratio < 2.25 else f"a dívida multiplicou por {ratio:.1f}x ({chg_pct:+.0f}%)"
            debt_tone = "negative"
        elif ratio >= 1.15:
            debt_clause = f"a dívida aumentou {chg_pct:.0f}%"
            debt_tone = "negative"
        elif ratio <= 0.85:
            debt_clause = f"a dívida caiu {abs(chg_pct):.0f}%"
            debt_tone = "positive"
        else:
            debt_clause = "o endividamento permaneceu estável"
    elif d1 == 0:
        debt_clause = "a empresa encerrou o período sem dívida bruta relevante"
        debt_tone = "positive"
    else:
        debt_clause = "sem dados completos de dívida para comparação"

    # Conector natural contrastivo ("mas") quando margem e dívida caminham em sentidos opostos
    contrast = (margin_tone == "positive" and debt_tone == "negative") or (margin_tone == "negative" and debt_tone == "positive")
    connector = ", mas " if contrast else " e "

    # Complemento opcional de receita ou múltiplos do FinanceToolkit
    extra = ""
    r0, r1 = first.get("revenue"), last.get("revenue")
    if r0 and r1 and r0 > 0:
        rev_chg = ((r1 / r0) - 1.0) * 100.0
        if abs(rev_chg) >= 10:
            extra = f", com a receita {'avançando' if rev_chg > 0 else 'recuando'} {abs(rev_chg):.0f}% no período"

    if ft_multiples and isinstance(ft_multiples.get("valuation"), dict):
        pe_series = ft_multiples["valuation"].get("Price-to-Earnings Ratio (P/E)") or {}
        vals = [v for v in pe_series.values() if isinstance(v, (int, float))]
        if len(vals) >= 2:
            extra += f" (P/L variou de {vals[0]:.1f}x para {vals[-1]:.1f}x)"

    return f"{period_lbl}, {margin_clause}{connector}{debt_clause}{extra}."


def _financetoolkit_multiples(ticker: str) -> dict[str, Any] | None:
    key = os.environ.get("FMP_API_KEY", "").strip()
    if not key:
        return None
    try:
        from financetoolkit import Toolkit

        tk = Toolkit([ticker], api_key=key, start_date="2019-01-01")
        ratios = tk.ratios.collect_valuation_ratios()
        prof = tk.ratios.collect_profitability_ratios()

        def last_vals(df: pd.DataFrame, names: list[str]) -> dict[str, Any]:
            res: dict[str, Any] = {}
            for n in names:
                if n in df.index.get_level_values(0):
                    s = df.loc[n]
                    res[n] = {str(k): safe_float(v, 3) for k, v in s.iloc[0].tail(5).items()} if isinstance(s, pd.DataFrame) else {}
            return res

        return {
            "valuation": last_vals(ratios, ["Price-to-Earnings Ratio (P/E)", "Price-to-Book Ratio (P/B)", "EV-to-EBITDA", "Price-to-Sales Ratio (P/S)"]),
            "profitability": last_vals(prof, ["Return on Equity (ROE)", "Return on Invested Capital (ROIC)"]),
        }
    except Exception:
        return None


def _split_risk_sentences(raw_text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", str(raw_text or "")).strip()
    if len(cleaned) < 120:
        return []
    return [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", cleaned)
        if 65 <= len(s.strip()) <= 340 and any(k in s.lower() for k in _RISK_KEYWORDS)
    ]


def _tokens(sentence: str) -> set[str]:
    words = re.findall(r"[a-zA-Z]{4,}", sentence.lower())
    return {w for w in words if w not in _STOPWORDS}


def compute_sec_risk_diff(current_text: str, previous_text: str, max_items: int = 6) -> list[str]:
    """Compara o Item 1A (Risk Factors) do 10-K atual com o 10-K anterior e retorna apenas riscos NOVOS."""
    curr_sents = _split_risk_sentences(current_text)
    prev_sents = _split_risk_sentences(previous_text)
    if not curr_sents:
        return []
    if not prev_sents:
        return curr_sents[:max_items]

    prev_tokens = [_tokens(s) for s in prev_sents]
    prev_lower = [s.lower() for s in prev_sents]
    novel: list[tuple[float, str]] = []
    seen_curr: list[set[str]] = []

    for s in curr_sents:
        toks = _tokens(s)
        if len(toks) < 5:
            continue
        # Evita duplicatas dentro do próprio relatório atual
        if any(len(toks & st) / max(1, len(toks | st)) > 0.6 for st in seen_curr):
            continue

        max_jacc = max((len(toks & pt) / max(1, len(toks | pt)) for pt in prev_tokens if pt), default=0.0)
        if max_jacc >= 0.42:
            continue

        # Checagem extra por subsequência real apenas contra sentenças com alguma sobreposição lexical
        s_low = s.lower()
        max_seq = max(
            (
                difflib.SequenceMatcher(None, s_low, prev_lower[idx_p]).ratio()
                for idx_p, pt in enumerate(prev_tokens)
                if pt and (len(toks & pt) / max(1, len(toks | pt))) >= 0.18
            ),
            default=0.0,
        )
        if max_seq >= 0.68:
            continue

        seen_curr.append(toks)
        novel.append((max_jacc, s))

    # Ordena pelos mais inéditos (menor similaridade com o ano anterior)
    novel.sort(key=lambda x: x[0])
    return [s for _, s in novel[:max_items]]


def _edgar_risk_factors(ticker: str, max_items: int = 6) -> dict[str, Any]:
    ua = os.environ.get("SEC_USER_AGENT", "").strip() or "WatchlistTerminal contato@watchlist-ativos.com"
    link = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={ticker}&type=10-K"
    try:
        from edgar import Company, set_identity

        set_identity(ua)
        filings = Company(ticker).get_filings(form="10-K").latest(2)
        # `latest(2)` pode devolver objeto único ou coleção dependendo do histórico
        filing_list = list(filings) if hasattr(filings, "__iter__") and not hasattr(filings, "obj") else ([filings] if filings else [])
        if not filing_list:
            return {"available": False, "link": link, "source": "SEC EDGAR"}

        curr_filing = filing_list[0]
        curr_obj = curr_filing.obj()
        curr_text = str(getattr(curr_obj, "risk_factors", "") or "")
        if len(curr_text.strip()) < 200:
            return {"available": False, "link": link, "filing_url": getattr(curr_filing, "filing_url", None), "source": "SEC EDGAR"}

        prev_text = ""
        prev_date = None
        if len(filing_list) >= 2:
            try:
                prev_filing = filing_list[1]
                prev_date = str(getattr(prev_filing, "filing_date", "") or "") or None
                prev_obj = prev_filing.obj()
                prev_text = str(getattr(prev_obj, "risk_factors", "") or "")
            except Exception:
                prev_text = ""

        has_prev = len(prev_text.strip()) >= 200
        new_risks = compute_sec_risk_diff(curr_text, prev_text, max_items=max_items) if has_prev else []
        general_highlights = _split_risk_sentences(curr_text)[:max_items]

        return {
            "available": True,
            "form": "10-K",
            "filing_date": str(getattr(curr_filing, "filing_date", "")),
            "previous_filing_date": prev_date,
            "diff_performed": has_prev,
            "new_risks_count": len(new_risks),
            "new_risks": new_risks,
            "filing_url": getattr(curr_filing, "filing_url", None) or link,
            "highlights": new_risks if new_risks else general_highlights,
            "source": "SEC EDGAR (Diff Item 1A: 10-K Atual vs Anterior)" if has_prev else "SEC EDGAR (Item 1A — Risk Factors)",
        }
    except Exception as exc:
        return {"available": False, "link": link, "error": exc.__class__.__name__, "source": "SEC EDGAR"}


def get_institutional_fundamentals(ticker: str) -> dict[str, Any]:
    t = str(ticker or "").strip().upper()
    if is_crypto_symbol(t):
        return {"status": "not_applicable", "message": "Criptoativos usam o motor cripto isolado (sem múltiplos tradicionais)."}
    if t in _CACHE:
        return _CACHE[t]

    try:
        hist = _yf_history_5y(t)
    except Exception:
        hist = {}
    deep = _financetoolkit_multiples(t)
    risks = _edgar_risk_factors(t)
    years_list = hist.get("years", [])
    plain_pt = build_plain_portuguese_summary(years_list, deep)

    if not years_list and not deep:
        res = {
            "status": "no_data",
            "ticker": t,
            "message": "Demonstrativos indisponíveis.",
            "plain_summary_pt": plain_pt,
            "sec_risk_factors": risks,
        }
    else:
        res = {
            "status": "ok",
            "ticker": t,
            "plain_summary_pt": plain_pt,
            "history_5y": years_list,
            "financetoolkit_multiples": deep,
            "sources": ["Yahoo Finance (demonstrativos anuais)"]
            + (["FinanceToolkit (FMP)"] if deep else [])
            + ([risks["source"]] if risks.get("available") else []),
            "sec_risk_factors": risks,
        }
    _CACHE[t] = res
    return res
