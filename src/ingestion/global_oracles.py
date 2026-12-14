"""Oráculos de ingestão internacional, macroeconomia EUA e SEC (Fase 1.5).

Conectores implementados com logs defensivos (`logging`) e tratamento rigoroso de exceções:
1. `fetch_us_ohlcv`: Histórico OHLCV (abertura, máxima, mínima, fechamento e volume) de ações americanas,
   ETFs e índices (ex.: `^GSPC` — S&P 500, `SPY`, `AAPL`) via `yfinance`.
2. `fetch_us_macro_liquidity`: Extração dos 4 indicadores vitais de liquidez e macroeconomia dos EUA via `fredapi`
   (`FEDFUNDS` — Juros FED, `CPIAUCSL` — Inflação CPI, `UNRATE` — Desemprego e `M2SL` — Oferta Monetária M2),
   com fallback defensivo para o CSV público oficial do FRED quando `FRED_API_KEY` não estiver configurada.
3. `fetch_sec_fundamentals_and_risk_diff`: Análise fundamentalista profunda via `edgartools` nos relatórios `10-K` e `10-Q`
   da SEC, extraindo receitas recentes (anuais e trimestrais) e comparando os Fatores de Risco (`Item 1A — Risk Factors`)
   do relatório atual contra o do ano anterior para retornar apenas o "Diff" (`new_risks`).
"""

from __future__ import annotations

import datetime as dt
import difflib
import io
import logging
import math
import os
import re
from pathlib import Path
from typing import Any

import pandas as pd
import requests

logger = logging.getLogger(__name__)

FRED_PUBLIC_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
DEFAULT_SEC_USER_AGENT = "WatchlistInstitutional/2.0 contato@watchlist-ativos.com"

US_MACRO_SERIES: dict[str, dict[str, str]] = {
    "fed_funds_rate": {
        "series_id": "FEDFUNDS",
        "label": "Taxa de Juros (FED Funds Rate, %)",
        "unit": "%",
        "transform": "level",
    },
    "cpi_inflation": {
        "series_id": "CPIAUCSL",
        "label": "Inflação ao Consumidor (CPI YoY, %)",
        "unit": "% YoY",
        "transform": "yoy_pct",
    },
    "unemployment_rate": {
        "series_id": "UNRATE",
        "label": "Taxa de Desemprego EUA (%)",
        "unit": "%",
        "transform": "level",
    },
    "m2_money_supply": {
        "series_id": "M2SL",
        "label": "Oferta Monetária M2 (US$ Bilhões & YoY %)",
        "unit": "US$ Bilhões",
        "transform": "level_and_yoy",
    },
}

_STOPWORDS_EN = {
    "the", "and", "for", "that", "with", "our", "from", "this", "are", "have", "has",
    "been", "may", "will", "could", "would", "such", "any", "into", "their", "its",
    "other", "which", "also", "more", "than", "these", "those", "including", "business",
    "company", "operations", "results", "financial", "condition", "were", "there",
    "about", "upon", "within", "certain", "future", "period", "periods", "fiscal",
}

_RISK_SENTENCE_CUES = (
    "risk", "could", "may", "might", "adversely", "uncertainty", "uncertainties",
    "cyber", "artificial intelligence", "regulat", "tariff", "sanction", "export",
    "litigation", "supply chain", "competition", "inflation", "interest rate",
    "geopolit", "breach", "indebtedness", "liquidity", "compliance", "disrupt",
    "shortage", "impairment", "macroeconomic", "tax", "climate", "patent",
)


def _safe_float(value: Any, decimals: int | None = None) -> float | None:
    """Converte qualquer valor numérico em `float` finito (sem `NaN`/`Inf`)."""
    if value is None or value == "":
        return None
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            return None
        return round(num, decimals) if decimals is not None else num
    except Exception:
        return None


def _normalize_global_ticker(ticker: str) -> str:
    """Padroniza o símbolo do ativo internacional preservando índices como `^GSPC`."""
    clean = str(ticker or "").strip().upper()
    # Converte classes com ponto apenas se necessário no Yahoo Finance (ex: BRK.B -> BRK-B), exceto sufixos conhecidos
    if "." in clean and not clean.startswith("^") and not clean.endswith((".L", ".TO", ".PA", ".DE")):
        parts = clean.split(".")
        if len(parts) == 2 and len(parts[1]) == 1:
            clean = f"{parts[0]}-{parts[1]}"
    return clean


def _ensure_edgar_writable_dir() -> Path:
    """Garante um diretório local gravável (`data/.edgar`) antes de importar `edgartools`."""
    project_root = Path(__file__).resolve().parents[2]
    target_dir = Path(os.environ.get("EDGAR_LOCAL_DATA_DIR") or (project_root / "data" / ".edgar"))
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        os.environ["EDGAR_LOCAL_DATA_DIR"] = str(target_dir)
    except Exception as exc:
        logger.warning("[edgartools] Não foi possível criar diretório %s: %s", target_dir, exc)
    return target_dir


# Inicializa imediatamente o diretório local gravável para evitar PermissionError em ambientes restritos/nuvem
_ensure_edgar_writable_dir()


# ============================================================================
# 1. ORÁCULO YFINANCE — HISTÓRICO OHLCV (AÇÕES AMERICANAS, ETFs E ÍNDICES)
# ============================================================================
def fetch_us_ohlcv(
    ticker: str,
    period: str = "5y",
    interval: str = "1d",
    auto_adjust: bool = True,
) -> dict[str, Any]:
    """Baixa o histórico OHLCV (preços e volume) de ações americanas, ETFs e índices (ex.: `^GSPC`) via `yfinance`.

    Args:
        ticker: Símbolo no Yahoo Finance (ex.: `'AAPL'`, `'MSFT'`, `'SPY'`, `'^GSPC'`).
        period: Janela histórica (`'1mo'`, `'6mo'`, `'1y'`, `'2y'`, `'5y'`, `'10y'`, `'max'`).
        interval: Intervalo dos candles (`'1d'`, `'1wk'`, `'1mo'`).
        auto_adjust: Se `True`, ajusta OHLC automaticamente a dividendos e desdobramentos (Total Return).

    Returns:
        Dicionário padronizado com `status`, metadados de preço/volume e lista `ohlcv`.
    """
    clean_tk = _normalize_global_ticker(ticker)
    if not clean_tk:
        logger.warning("[yfinance] Ticker vazio informado em fetch_us_ohlcv.")
        return {"status": "error", "source": "yfinance", "ticker": "", "message": "Ticker vazio.", "ohlcv": []}

    try:
        import yfinance as yf
    except ImportError as exc:
        logger.error("[yfinance] Biblioteca `yfinance` não instalada: %s", exc)
        return {"status": "error", "source": "yfinance", "ticker": clean_tk, "message": "yfinance não instalado.", "ohlcv": []}

    try:
        logger.info("[yfinance] Baixando OHLCV de %s (period=%s, interval=%s, auto_adjust=%s)", clean_tk, period, interval, auto_adjust)
        yf_obj = yf.Ticker(clean_tk)
        hist = yf_obj.history(period=period, interval=interval, auto_adjust=auto_adjust)

        if hist is None or hist.empty:
            logger.warning("[yfinance] Histórico OHLCV vazio para %s.", clean_tk)
            return {
                "status": "no_data",
                "source": "yfinance",
                "ticker": clean_tk,
                "message": f"Nenhum dado histórico encontrado para {clean_tk}.",
                "ohlcv": [],
            }

        if isinstance(hist.columns, pd.MultiIndex):
            hist.columns = hist.columns.get_level_values(0)

        hist = hist.dropna(subset=["Close"]).copy()
        hist.index = pd.to_datetime(hist.index).tz_localize(None)
        hist = hist.sort_index()

        if hist.empty:
            logger.warning("[yfinance] Série sem preços de fechamento válidos para %s.", clean_tk)
            return {
                "status": "no_data",
                "source": "yfinance",
                "ticker": clean_tk,
                "message": f"Sem fechamentos válidos para {clean_tk}.",
                "ohlcv": [],
            }

        records: list[dict[str, Any]] = []
        for idx_dt, row in hist.iterrows():
            close_val = _safe_float(row.get("Close"), 4)
            if close_val is None:
                continue
            records.append(
                {
                    "date": idx_dt.strftime("%Y-%m-%d"),
                    "open": _safe_float(row.get("Open"), 4),
                    "high": _safe_float(row.get("High"), 4),
                    "low": _safe_float(row.get("Low"), 4),
                    "close": close_val,
                    "volume": _safe_float(row.get("Volume"), 0),
                }
            )

        currency = "USD"
        market_cap = None
        exchange = None
        quote_type = "INDEX" if clean_tk.startswith("^") else "EQUITY_OR_ETF"
        try:
            fi = yf_obj.fast_info
            if fi:
                currency = str(fi.get("currency") or "USD")
                market_cap = _safe_float(fi.get("marketCap"), 2)
                exchange = fi.get("exchange")
                quote_type = str(fi.get("quoteType") or quote_type)
        except Exception as exc_fi:
            logger.debug("[yfinance] Metadados fast_info indisponíveis para %s: %s", clean_tk, exc_fi)

        last_close = records[-1]["close"] if records else None
        prev_close = records[-2]["close"] if len(records) >= 2 else None
        daily_chg_pct = (
            round(((last_close - prev_close) / prev_close) * 100.0, 2)
            if (last_close is not None and prev_close and prev_close > 0)
            else None
        )

        tail_252 = hist.tail(252)
        high_52w = _safe_float(tail_252["High"].max(), 4) if "High" in tail_252.columns else None
        low_52w = _safe_float(tail_252["Low"].min(), 4) if "Low" in tail_252.columns else None
        avg_vol_20d = _safe_float(hist["Volume"].tail(20).mean(), 0) if "Volume" in hist.columns else None

        return {
            "status": "ok",
            "source": "yfinance",
            "ticker": clean_tk,
            "quote_type": quote_type,
            "exchange": exchange,
            "currency": currency,
            "auto_adjusted": bool(auto_adjust),
            "period": period,
            "interval": interval,
            "candles_count": len(records),
            "start_date": records[0]["date"] if records else None,
            "end_date": records[-1]["date"] if records else None,
            "last_close": last_close,
            "daily_change_pct": daily_chg_pct,
            "high_52w": high_52w,
            "low_52w": low_52w,
            "avg_volume_20d": avg_vol_20d,
            "market_cap": market_cap,
            "ohlcv": records,
        }
    except Exception as exc:
        logger.exception("[yfinance] Falha ao extrair OHLCV de %s: %s", clean_tk, exc)
        return {
            "status": "error",
            "source": "yfinance",
            "ticker": clean_tk,
            "message": f"Erro ao consultar yfinance ({exc.__class__.__name__}).",
            "ohlcv": [],
        }


# ============================================================================
# 2. ORÁCULO FREDAPI — LIQUIDEZ E MACROECONOMIA DOS EUA (FED, CPI, UNRATE, M2)
# ============================================================================
def _fetch_single_fred_series(
    series_id: str,
    observation_start: str,
    fred_client: Any | None,
) -> tuple[pd.Series | None, str]:
    """Busca uma série temporal do FRED via `fredapi.Fred` com fallback defensivo para o CSV público oficial."""
    if fred_client is not None:
        try:
            raw_series = fred_client.get_series(series_id, observation_start=observation_start)
            if raw_series is not None and not raw_series.dropna().empty:
                s = raw_series.dropna().astype(float)
                s.index = pd.to_datetime(s.index).tz_localize(None)
                return s.sort_index(), "fredapi"
        except Exception as exc:
            logger.warning("[fredapi] Falha via cliente fredapi na série %s (%s); tentando CSV público FRED.", series_id, exc)

    try:
        resp = requests.get(
            FRED_PUBLIC_CSV_URL,
            params={"id": series_id, "cosd": observation_start},
            headers={"User-Agent": DEFAULT_SEC_USER_AGENT},
            timeout=15,
        )
        resp.raise_for_status()
        df = pd.read_csv(io.StringIO(resp.text))
        if df.shape[1] < 2:
            return None, "unavailable"
        date_col, val_col = df.columns[0], df.columns[1]
        s = pd.Series(
            pd.to_numeric(df[val_col], errors="coerce").values,
            index=pd.to_datetime(df[date_col], errors="coerce"),
        ).dropna()
        if s.empty:
            return None, "unavailable"
        return s.sort_index(), "FRED CSV Público (fallback sem chave)"
    except Exception as exc:
        logger.error("[fredapi] Falha ao obter série %s no fallback público do FRED: %s", series_id, exc)
        return None, "unavailable"


def fetch_us_macro_liquidity(
    years: int = 10,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Extrai os 4 indicadores vitais de liquidez e macroeconomia dos EUA via `fredapi`:
    1. Taxa de Juros (`FEDFUNDS` — FED Funds Rate)
    2. Inflação (`CPIAUCSL` — CPI YoY % e índice)
    3. Desemprego (`UNRATE` — Unemployment Rate %)
    4. Oferta Monetária (`M2SL` — Estoque M2 em US$ Bilhões e expansão/contração YoY %)

    Args:
        years: Janela histórica em anos (padrão: 10 anos; busca +14 meses extras para cálculo exato de YoY).
        api_key: Chave da API do FRED. Se omitida, utiliza `FRED_API_KEY` do ambiente.
    """
    horizon_years = max(1, min(30, int(years)))
    obs_start = (dt.date.today() - dt.timedelta(days=int((horizon_years + 1.25) * 365.25))).isoformat()
    cutoff_display = pd.Timestamp(dt.date.today() - dt.timedelta(days=int(horizon_years * 365.25)))

    resolved_key = (api_key or os.environ.get("FRED_API_KEY") or "").strip()
    fred_client = None

    if resolved_key:
        try:
            from fredapi import Fred

            fred_client = Fred(api_key=resolved_key)
        except ImportError as exc:
            logger.error("[fredapi] Biblioteca `fredapi` não instalada (%s); usando fallback CSV oficial.", exc)
        except Exception as exc:
            logger.warning("[fredapi] Erro ao inicializar `fredapi.Fred` (%s); usando fallback CSV oficial.", exc)
    else:
        logger.info("[fredapi] Variável FRED_API_KEY ausente; utilizando fallback CSV oficial do St. Louis Fed.")

    indicators: dict[str, Any] = {}
    sources_used: set[str] = set()

    for key_name, meta in US_MACRO_SERIES.items():
        sid = meta["series_id"]
        try:
            raw_s, src_label = _fetch_single_fred_series(sid, obs_start, fred_client)
            if raw_s is None or len(raw_s) < 2:
                logger.warning("[fredapi] Série %s (%s) indisponível ou insuficiente.", key_name, sid)
                indicators[key_name] = {
                    "status": "unavailable",
                    "series_id": sid,
                    "label": meta["label"],
                    "latest_value": None,
                    "history": [],
                }
                continue

            sources_used.add(src_label)
            transform = meta["transform"]

            if transform == "yoy_pct":
                yoy_s = (raw_s.pct_change(12) * 100.0).dropna()
                vis_yoy = yoy_s[yoy_s.index >= cutoff_display]
                vis_lvl = raw_s.reindex(vis_yoy.index)
                history = [
                    {
                        "date": d.strftime("%Y-%m-%d"),
                        "value": _safe_float(v, 2),
                        "index_level": _safe_float(vis_lvl.loc[d], 3),
                    }
                    for d, v in vis_yoy.items()
                ]
                indicators[key_name] = {
                    "status": "ok",
                    "series_id": sid,
                    "label": meta["label"],
                    "unit": meta["unit"],
                    "latest_date": history[-1]["date"] if history else None,
                    "latest_value": history[-1]["value"] if history else None,
                    "latest_index_level": _safe_float(raw_s.iloc[-1], 3),
                    "observations": len(history),
                    "history": history,
                }
            elif transform == "level_and_yoy":
                yoy_s = raw_s.pct_change(12) * 100.0
                vis_lvl = raw_s[raw_s.index >= cutoff_display]
                history = [
                    {
                        "date": d.strftime("%Y-%m-%d"),
                        "value": _safe_float(v, 2),
                        "yoy_pct": _safe_float(yoy_s.loc[d], 2) if d in yoy_s.index else None,
                    }
                    for d, v in vis_lvl.items()
                ]
                latest_yoy = history[-1]["yoy_pct"] if history else None
                indicators[key_name] = {
                    "status": "ok",
                    "series_id": sid,
                    "label": meta["label"],
                    "unit": meta["unit"],
                    "latest_date": history[-1]["date"] if history else None,
                    "latest_value": history[-1]["value"] if history else None,
                    "latest_yoy_pct": latest_yoy,
                    "observations": len(history),
                    "history": history,
                }
            else:
                vis_lvl = raw_s[raw_s.index >= cutoff_display]
                history = [
                    {"date": d.strftime("%Y-%m-%d"), "value": _safe_float(v, 2)}
                    for d, v in vis_lvl.items()
                ]
                indicators[key_name] = {
                    "status": "ok",
                    "series_id": sid,
                    "label": meta["label"],
                    "unit": meta["unit"],
                    "latest_date": history[-1]["date"] if history else None,
                    "latest_value": history[-1]["value"] if history else None,
                    "observations": len(history),
                    "history": history,
                }
        except Exception as exc:
            logger.exception("[fredapi] Erro inesperado ao processar indicador %s (%s): %s", key_name, sid, exc)
            indicators[key_name] = {
                "status": "error",
                "series_id": sid,
                "label": meta["label"],
                "latest_value": None,
                "history": [],
            }

    ok_count = sum(1 for v in indicators.values() if v.get("status") == "ok")
    fed_now = indicators.get("fed_funds_rate", {}).get("latest_value")
    cpi_now = indicators.get("cpi_inflation", {}).get("latest_value")
    unemp_now = indicators.get("unemployment_rate", {}).get("latest_value")
    m2_yoy_now = indicators.get("m2_money_supply", {}).get("latest_yoy_pct")
    m2_lvl_now = indicators.get("m2_money_supply", {}).get("latest_value")

    real_fed_rate = round(fed_now - cpi_now, 2) if (fed_now is not None and cpi_now is not None) else None
    liquidity_regime = "Indefinido"
    if m2_yoy_now is not None and fed_now is not None:
        if m2_yoy_now > 2.5 and (real_fed_rate is None or real_fed_rate <= 1.5):
            liquidity_regime = "Expansão de Liquidez (M2 em crescimento com juro real acomodatício)"
        elif m2_yoy_now <= 0:
            liquidity_regime = "Contração Monetária (M2 anual negativo — aperto de liquidez)"
        else:
            liquidity_regime = "Transição Monetária (M2 positivo sob taxa real restritiva do FED)"

    return {
        "status": "ok" if ok_count == 4 else ("partial" if ok_count > 0 else "unavailable"),
        "source": " + ".join(sorted(sources_used)) if sources_used else "fredapi",
        "years": horizon_years,
        "summary": {
            "fed_funds_rate_pct": fed_now,
            "cpi_yoy_pct": cpi_now,
            "unemployment_rate_pct": unemp_now,
            "m2_stock_billions_usd": m2_lvl_now,
            "m2_yoy_pct": m2_yoy_now,
            "real_fed_funds_rate_pct": real_fed_rate,
            "liquidity_regime": liquidity_regime,
        },
        "indicators": indicators,
    }


# ============================================================================
# 3. ORÁCULO EDGARTOOLS — RECEITAS SEC (10-K/10-Q) E DIFF DE FATORES DE RISCO
# ============================================================================
def _extract_section_text(section_obj: Any) -> str:
    """Converte um objeto `Section` ou texto retornado pelo `edgartools` em string limpa."""
    if section_obj is None:
        return ""
    try:
        if isinstance(section_obj, str):
            return section_obj
        if hasattr(section_obj, "text") and callable(section_obj.text):
            return str(section_obj.text() or "")
        return str(section_obj)
    except Exception as exc:
        logger.debug("[edgartools] Falha ao converter seção em texto: %s", exc)
        return ""


def _split_risk_paragraphs_and_sentences(raw_text: str) -> list[str]:
    """Segmenta o texto de `Item 1A — Risk Factors` em sentenças/tópicos materiais limpos."""
    if not raw_text:
        return []
    cleaned = re.sub(r"\s+", " ", str(raw_text)).strip()
    if len(cleaned) < 100:
        return []

    candidates = re.split(r"(?<=[.!?])\s+", cleaned)
    filtered: list[str] = []
    for sent in candidates:
        s = sent.strip(" \t\r\n•-*")
        if not (65 <= len(s) <= 420):
            continue
        s_low = s.lower()
        # Ignora cabeçalhos burocráticos de sumário ou referências cruzadas
        if "table of contents" in s_low or "item 1a." in s_low and len(s) < 95:
            continue
        if any(cue in s_low for cue in _RISK_SENTENCE_CUES):
            filtered.append(s)
    return filtered


def _tokenize_risk_sentence(sentence: str) -> set[str]:
    words = re.findall(r"[a-zA-Z]{4,}", sentence.lower())
    return {w for w in words if w not in _STOPWORDS_EN}


def compute_risk_factors_diff(
    current_text: str,
    previous_text: str,
    max_items: int = 8,
) -> list[str]:
    """Compara o `Item 1A (Risk Factors)` atual com o do ano anterior e devolve APENAS riscos novos.

    Combina distância lexical de Jaccard em tokens significativos com `difflib.SequenceMatcher.ratio()`
    para descartar parágrafos reciclados ou levemente reescritos de um ano para o outro.
    """
    curr_sentences = _split_risk_paragraphs_and_sentences(current_text)
    prev_sentences = _split_risk_paragraphs_and_sentences(previous_text)
    if not curr_sentences:
        return []
    if not prev_sentences:
        return curr_sentences[:max_items]

    prev_tokens = [_tokenize_risk_sentence(s) for s in prev_sentences]
    prev_lower = [s.lower() for s in prev_sentences]

    novel_candidates: list[tuple[float, str]] = []
    accepted_curr_tokens: list[set[str]] = []

    for sent in curr_sentences:
        toks = _tokenize_risk_sentence(sent)
        if len(toks) < 5:
            continue

        # Evita redundância interna entre frases do mesmo relatório atual
        if any((len(toks & seen) / max(1, len(toks | seen))) > 0.58 for seen in accepted_curr_tokens):
            continue

        max_jaccard = max(
            ((len(toks & pt) / max(1, len(toks | pt))) for pt in prev_tokens if pt),
            default=0.0,
        )
        if max_jaccard >= 0.42:
            continue

        s_low = sent.lower()
        max_seq_ratio = max(
            (
                difflib.SequenceMatcher(None, s_low, prev_lower[idx_p]).ratio()
                for idx_p, pt in enumerate(prev_tokens)
                if pt and (len(toks & pt) / max(1, len(toks | pt))) >= 0.16
            ),
            default=0.0,
        )
        if max_seq_ratio >= 0.66:
            continue

        accepted_curr_tokens.append(toks)
        novel_candidates.append((max_jaccard, sent))

    # Ordena pelos riscos mais inéditos (menor sobreposição com o 10-K anterior)
    novel_candidates.sort(key=lambda item: item[0])
    return [text for _, text in novel_candidates[:max_items]]


def _extract_revenue_series_from_df(df: pd.DataFrame | None) -> list[dict[str, Any]]:
    """Extrai série cronológica de receitas a partir do DataFrame retornado por `Company.income_statement`."""
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return []
    try:
        work = df.copy()
        label_cols = [c for c in ("label", "concept", "item", "line_item") if c in work.columns]
        if label_cols:
            mask = pd.Series(False, index=work.index)
            for lc in label_cols:
                col_str = work[lc].astype(str).str.lower()
                mask = mask | col_str.str.contains(
                    r"\b(?:total\s+revenues?|revenues?|net\s+sales|sales\s+revenue|operating\s+revenues?)\b",
                    regex=True,
                    na=False,
                ) & ~col_str.str.contains("cost|deferred|unearned|tax|per share", regex=True, na=False)
            matched = work[mask]
        else:
            idx_str = work.index.astype(str).str.lower()
            matched = work[
                idx_str.str.contains(r"revenue|net sales", regex=True, na=False)
                & ~idx_str.str.contains("cost|deferred|unearned", regex=True, na=False)
            ]

        if matched.empty:
            return []

        first_row = matched.iloc[0]
        date_like_cols = [
            c for c in matched.columns if re.search(r"\b20\d{2}\b|q[1-4]|fy", str(c), flags=re.IGNORECASE)
        ]
        out: list[dict[str, Any]] = []
        for col in date_like_cols:
            val = _safe_float(first_row.get(col), 2)
            if val is not None:
                out.append({"period": str(col), "revenue_usd": val})
        return out
    except Exception as exc:
        logger.debug("[edgartools] Não foi possível extrair série de receita do DataFrame: %s", exc)
        return []


def fetch_sec_fundamentals_and_risk_diff(
    ticker: str,
    max_new_risks: int = 8,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """Acessa os relatórios `10-K` e `10-Q` da SEC via `edgartools`, extraindo receitas recentes e o Diff de Riscos.

    Pipeline:
    1. Configura identidade exigida pela SEC (`SEC_USER_AGENT`) e cache local seguro (`EDGAR_LOCAL_DATA_DIR`).
    2. Instancia `edgar.Company(ticker)` e extrai receitas recentes anuais (`10-K`) e trimestrais (`10-Q`).
    3. Obtém os 2 últimos relatórios anuais (`10-K`, ou `20-F` para ADRs estrangeiros), extrai `Item 1A — Risk Factors`
       e executa `compute_risk_factors_diff(atual, anterior)` para isolar apenas os **novos fatores de risco**.
    4. Verifica opcionalmente o último `10-Q` (`Part II, Item 1A`) para capturar atualizações materiais trimestrais de risco.
    """
    clean_tk = _normalize_global_ticker(ticker)
    if not clean_tk or clean_tk.startswith("^") or clean_tk.endswith(("-USD", "-USDT")):
        logger.warning("[edgartools] Ticker %s não elegível para relatórios SEC 10-K/10-Q.", ticker)
        return {
            "status": "not_applicable",
            "source": "edgartools (SEC EDGAR)",
            "ticker": clean_tk,
            "message": "Relatórios SEC (10-K/10-Q) aplicam-se apenas a empresas e ADRs listados nos EUA.",
        }

    _ensure_edgar_writable_dir()
    sec_identity = (user_agent or os.environ.get("SEC_USER_AGENT") or DEFAULT_SEC_USER_AGENT).strip()

    try:
        from edgar import Company, set_identity

        set_identity(sec_identity)
    except ImportError as exc:
        logger.error("[edgartools] Biblioteca `edgartools` não instalada: %s", exc)
        return {
            "status": "error",
            "source": "edgartools (SEC EDGAR)",
            "ticker": clean_tk,
            "message": "Biblioteca edgartools não instalada.",
        }
    except Exception as exc:
        logger.error("[edgartools] Falha ao inicializar edgartools (%s): %s", clean_tk, exc)
        return {
            "status": "error",
            "source": "edgartools (SEC EDGAR)",
            "ticker": clean_tk,
            "message": f"Erro ao inicializar edgartools ({exc.__class__.__name__}).",
        }

    try:
        logger.info("[edgartools] Consultando entidade SEC para %s", clean_tk)
        company = Company(clean_tk)
        cik_str = str(getattr(company, "cik", "")).zfill(10)
        company_name = getattr(company, "name", None) or clean_tk
    except Exception as exc:
        logger.error("[edgartools] Empresa %s não encontrada ou inacessível na SEC: %s", clean_tk, exc)
        return {
            "status": "not_found",
            "source": "edgartools (SEC EDGAR)",
            "ticker": clean_tk,
            "message": f"Empresa {clean_tk} não localizada na base SEC EDGAR ({exc.__class__.__name__}).",
        }

    # --- A. Extração de Receitas Recentes (10-K Anual + 10-Q Trimestral + XBRL Facts) ---
    latest_annual_rev: float | None = None
    latest_annual_ni: float | None = None
    latest_quarterly_rev: float | None = None
    latest_quarterly_ni: float | None = None
    annual_rev_series: list[dict[str, Any]] = []
    quarterly_rev_series: list[dict[str, Any]] = []

    try:
        fin_annual = company.get_financials()
        if fin_annual is not None:
            latest_annual_rev = _safe_float(fin_annual.get_revenue(), 2)
            latest_annual_ni = _safe_float(fin_annual.get_net_income(), 2)
    except Exception as exc:
        logger.warning("[edgartools] Falha ao extrair `get_financials()` anual de %s: %s", clean_tk, exc)

    try:
        fin_quarter = company.get_quarterly_financials()
        if fin_quarter is not None and hasattr(fin_quarter, "get_revenue"):
            latest_quarterly_rev = _safe_float(fin_quarter.get_revenue(), 2)
            if hasattr(fin_quarter, "get_net_income"):
                latest_quarterly_ni = _safe_float(fin_quarter.get_net_income(), 2)
    except Exception as exc:
        logger.warning("[edgartools] Falha ao extrair `get_quarterly_financials()` (10-Q) de %s: %s", clean_tk, exc)

    try:
        df_ann = company.income_statement(periods=4, period="annual", as_dataframe=True)
        annual_rev_series = _extract_revenue_series_from_df(df_ann)
        if latest_annual_rev is None and annual_rev_series:
            latest_annual_rev = annual_rev_series[0]["revenue_usd"]
    except Exception as exc:
        logger.debug("[edgartools] Série anual `income_statement` indisponível para %s: %s", clean_tk, exc)

    try:
        df_qtr = company.income_statement(periods=4, period="quarterly", as_dataframe=True)
        quarterly_rev_series = _extract_revenue_series_from_df(df_qtr)
        if latest_quarterly_rev is None and quarterly_rev_series:
            latest_quarterly_rev = quarterly_rev_series[0]["revenue_usd"]
    except Exception as exc:
        logger.debug("[edgartools] Série trimestral `income_statement` indisponível para %s: %s", clean_tk, exc)

    # --- B. Extração dos Fatores de Risco (10-K Atual vs. 10-K Ano Anterior + 10-Q Updates) ---
    annual_form_used = "10-K"
    curr_filing_date: str | None = None
    prev_filing_date: str | None = None
    curr_filing_url: str | None = None
    curr_risk_text = ""
    prev_risk_text = ""
    diff_performed = False
    new_risks: list[str] = []
    tenq_risk_updates: list[str] = []
    tenq_filing_date: str | None = None

    try:
        filings_10k = company.get_filings(form="10-K", amendments=False).latest(2)
        filing_list = (
            list(filings_10k)
            if (filings_10k is not None and hasattr(filings_10k, "__iter__") and not hasattr(filings_10k, "obj"))
            else ([filings_10k] if filings_10k is not None else [])
        )

        # Fallback para emissores estrangeiros (ADRs como TSM, BABA, VALE, PBR) que arquivam 20-F
        if not filing_list:
            annual_form_used = "20-F"
            filings_20f = company.get_filings(form="20-F", amendments=False).latest(2)
            filing_list = (
                list(filings_20f)
                if (filings_20f is not None and hasattr(filings_20f, "__iter__") and not hasattr(filings_20f, "obj"))
                else ([filings_20f] if filings_20f is not None else [])
            )

        if filing_list:
            curr_f = filing_list[0]
            curr_filing_date = str(getattr(curr_f, "filing_date", "") or "") or None
            curr_filing_url = str(getattr(curr_f, "filing_url", "") or getattr(curr_f, "url", "") or "") or None
            curr_obj = curr_f.obj()
            curr_risk_text = _extract_section_text(getattr(curr_obj, "risk_factors", None))
            if not curr_risk_text and hasattr(curr_obj, "get"):
                curr_risk_text = _extract_section_text(curr_obj.get("Item 1A"))

            if len(filing_list) >= 2:
                try:
                    prev_f = filing_list[1]
                    prev_filing_date = str(getattr(prev_f, "filing_date", "") or "") or None
                    prev_obj = prev_f.obj()
                    prev_risk_text = _extract_section_text(getattr(prev_obj, "risk_factors", None))
                    if not prev_risk_text and hasattr(prev_obj, "get"):
                        prev_risk_text = _extract_section_text(prev_obj.get("Item 1A"))
                except Exception as exc_prev:
                    logger.warning("[edgartools] Falha ao ler %s anterior de %s: %s", annual_form_used, clean_tk, exc_prev)

            if len(curr_risk_text.strip()) >= 120 and len(prev_risk_text.strip()) >= 120:
                diff_performed = True
                new_risks = compute_risk_factors_diff(
                    current_text=curr_risk_text,
                    previous_text=prev_risk_text,
                    max_items=max(1, int(max_new_risks)),
                )
            elif len(curr_risk_text.strip()) >= 120:
                new_risks = _split_risk_paragraphs_and_sentences(curr_risk_text)[: max(1, int(max_new_risks))]
    except Exception as exc:
        logger.error("[edgartools] Erro ao processar Fatores de Risco (%s) de %s: %s", annual_form_used, clean_tk, exc)

    # Leitura complementar do último 10-Q (Part II, Item 1A — atualizações trimestrais de fatores de risco)
    try:
        latest_10q = company.get_filings(form="10-Q", amendments=False).latest(1)
        q_filing = (
            list(latest_10q)[0]
            if (latest_10q is not None and hasattr(latest_10q, "__iter__") and not hasattr(latest_10q, "obj"))
            else latest_10q
        )
        if q_filing is not None:
            tenq_filing_date = str(getattr(q_filing, "filing_date", "") or "") or None
            tenq_obj = q_filing.obj()
            q_risk_sec = None
            if hasattr(tenq_obj, "get_item_with_part"):
                q_risk_sec = tenq_obj.get_item_with_part("Part II", "Item 1A")
            elif hasattr(tenq_obj, "sections") and isinstance(tenq_obj.sections, dict):
                q_risk_sec = tenq_obj.sections.get("part_ii_item_1a")
            q_risk_txt = _extract_section_text(q_risk_sec)
            if len(q_risk_txt.strip()) >= 120:
                # Filtra frases genéricas de "There have been no material changes to our risk factors"
                if "no material changes" not in q_risk_txt.lower()[:380]:
                    tenq_risk_updates = compute_risk_factors_diff(
                        current_text=q_risk_txt,
                        previous_text=curr_risk_text,
                        max_items=4,
                    )
    except Exception as exc_q:
        logger.debug("[edgartools] Sem atualização incremental de riscos em 10-Q para %s: %s", clean_tk, exc_q)

    has_any_data = any(
        [
            latest_annual_rev is not None,
            latest_quarterly_rev is not None,
            bool(annual_rev_series),
            bool(quarterly_rev_series),
            bool(new_risks),
        ]
    )

    return {
        "status": "ok" if has_any_data else "no_data",
        "source": "edgartools (SEC EDGAR 10-K / 10-Q)",
        "ticker": clean_tk,
        "cik": cik_str,
        "company_name": company_name,
        "revenues": {
            "latest_annual_usd": latest_annual_rev,
            "latest_annual_net_income_usd": latest_annual_ni,
            "latest_quarterly_usd": latest_quarterly_rev,
            "latest_quarterly_net_income_usd": latest_quarterly_ni,
            "annual_series": annual_rev_series,
            "quarterly_series": quarterly_rev_series,
        },
        "risk_factors_diff": {
            "form": annual_form_used,
            "current_filing_date": curr_filing_date,
            "previous_filing_date": prev_filing_date,
            "filing_url": curr_filing_url or f"https://www.sec.gov/edgar/browse/?CIK={cik_str}",
            "diff_performed": diff_performed,
            "new_risks_count": len(new_risks),
            "new_risks": new_risks,
            "latest_10q_filing_date": tenq_filing_date,
            "interim_10q_new_risks": tenq_risk_updates,
        },
    }


# ============================================================================
# 4. FUNDAMENTOS INSTITUCIONAIS + SCREENER DE CONCORRENTES (/api/asset/*/fundamentals)
# ============================================================================
_FINANCEDB_EQUITIES_CACHE: Any = None


def _get_financedb_equities() -> Any:
    """Inicializa e mantém em cache o dataset `financedatabase.Equities()`."""
    global _FINANCEDB_EQUITIES_CACHE
    if _FINANCEDB_EQUITIES_CACHE is None:
        import financedatabase as fd

        _FINANCEDB_EQUITIES_CACHE = fd.Equities()
    return _FINANCEDB_EQUITIES_CACHE


def _extract_financetoolkit_ratios(ticker: str) -> dict[str, float | None]:
    """Extrai múltiplos via `FinanceToolkit` caso `FMP_API_KEY` esteja configurada no ambiente."""
    fmp_key = os.environ.get("FMP_API_KEY", "").strip()
    if not fmp_key or ticker.endswith(("-USD", "-USDT")) or ticker.startswith("^"):
        return {}
    try:
        from financetoolkit import Toolkit

        tk = Toolkit([ticker], api_key=fmp_key, start_date=f"{dt.date.today().year - 5}-01-01", progress_bar=False)
        val_df = tk.ratios.collect_valuation_ratios()
        prof_df = tk.ratios.collect_profitability_ratios()

        def _latest_metric(df_src: Any, label: str) -> float | None:
            if df_src is None or getattr(df_src, "empty", True):
                return None
            if label in df_src.index.get_level_values(0):
                sub = df_src.loc[label]
                series = sub.iloc[0] if isinstance(sub, pd.DataFrame) else sub
                clean_s = pd.to_numeric(series, errors="coerce").dropna()
                if not clean_s.empty:
                    return _safe_float(clean_s.iloc[-1], 4)
            return None

        pe = _latest_metric(val_df, "Price-to-Earnings Ratio (P/E)")
        pb = _latest_metric(val_df, "Price-to-Book Ratio (P/B)")
        ev_ebitda = _latest_metric(val_df, "EV-to-EBITDA")
        roe_dec = _latest_metric(prof_df, "Return on Equity (ROE)")
        roic_dec = _latest_metric(prof_df, "Return on Invested Capital (ROIC)")
        return {
            "pe_ratio": _safe_float(pe, 2),
            "pb_ratio": _safe_float(pb, 2),
            "ev_to_ebitda": _safe_float(ev_ebitda, 2),
            "roe_pct": _safe_float(roe_dec * 100.0, 2) if roe_dec is not None else None,
            "roic_pct": _safe_float(roic_dec * 100.0, 2) if roic_dec is not None else None,
        }
    except Exception as exc:
        logger.warning("[FinanceToolkit] Fallback para yfinance em %s (%s).", ticker, exc)
        return {}


def fetch_sector_competitors_screener(ticker: str, limit: int = 5) -> dict[str, Any]:
    """Usa `FinanceDatabase` para retornar os `limit` (padrão: 5) maiores concorrentes do mesmo setor.

    Funciona para ações dos EUA (`AAPL`, `NVDA`, `MSFT`),
    enriquecendo os pares com Market Cap, P/L e ROE recentes via `yfinance`.
    """
    clean_tk = _normalize_global_ticker(ticker)
    max_peers = max(1, min(10, int(limit)))

    if not clean_tk or clean_tk.endswith(("-USD", "-USDT")) or clean_tk.startswith("^"):
        return {
            "status": "not_applicable",
            "ticker": clean_tk,
            "sector": None,
            "industry": None,
            "competitors": [],
            "message": "Screener setorial de ações não aplicável a criptoativos ou índices.",
        }

    try:
        eq = _get_financedb_equities()
        db = eq.data
        lookup_candidates = [clean_tk]

        matched_sym = next((c for c in lookup_candidates if c in db.index), None)
        sector = None
        industry = None
        country = None
        candidates_syms: list[tuple[str, str | None, str | None]] = []

        if matched_sym is not None:
            row_me = db.loc[matched_sym]
            if isinstance(row_me, pd.DataFrame):
                row_me = row_me.iloc[0]
            sector = str(row_me.get("sector") or "") or None
            industry = str(row_me.get("industry") or "") or None
            country = str(row_me.get("country") or "") or None

            pool = db[db.index != matched_sym].copy()
            if country:
                pool_mkt = pool[pool["country"] == country]
                if country == "United States":
                    pool_mkt = pool_mkt[~pool_mkt.index.astype(str).str.contains(r"\.", regex=True)]
            else:
                pool_mkt = pool

            sub = pool_mkt[pool_mkt["industry"] == industry] if industry else pool_mkt.iloc[0:0]
            if len(sub) < max_peers and sector:
                sub = pool_mkt[pool_mkt["sector"] == sector]
            if len(sub) < max_peers and sector:
                sub = pool[pool["sector"] == sector]

            cap_rank = {"Mega Cap": 0, "Large Cap": 1, "Mid Cap": 2, "Small Cap": 3, "Micro Cap": 4, "Nano Cap": 5}
            sub = sub.copy()
            sub["_cap_order"] = sub["market_cap"].map(cap_rank).fillna(9)
            sub = sub.sort_values("_cap_order").head(15)
            for sym, r in sub.iterrows():
                candidates_syms.append((str(sym), str(r.get("name") or sym), str(r.get("market_cap") or "") or None))
        else:
            logger.info("[FinanceDatabase] %s ausente no índice local; tentando setor via yfinance.", clean_tk)

        import yfinance as yf

        # Caso o ativo não esteja no índice da FinanceDatabase, descobre o setor no yfinance e filtra a FinanceDatabase
        if not candidates_syms:
            try:
                info_me = yf.Ticker(clean_tk).info or {}
                sector = info_me.get("sector") or sector
                industry = info_me.get("industry") or industry
                if sector and not db.empty:
                    pool = db[~db.index.astype(str).str.contains(r"\.", regex=True)]
                    sub = pool[(pool["sector"] == sector) & (pool.index != clean_tk)].head(12)
                    for sym, r in sub.iterrows():
                        candidates_syms.append((str(sym), str(r.get("name") or sym), str(r.get("market_cap") or "") or None))
            except Exception as exc_yf_sec:
                logger.debug("[FinanceDatabase] Fallback de setor via yfinance falhou para %s: %s", clean_tk, exc_yf_sec)

        enriched_peers: list[dict[str, Any]] = []
        for sym, name_str, cap_tier in candidates_syms[:12]:
            mcap = None
            last_px = None
            curr = "USD"
            try:
                fi = yf.Ticker(sym).fast_info
                if fi:
                    mcap = _safe_float(fi.get("marketCap"), 0)
                    last_px = _safe_float(fi.get("lastPrice"), 2)
                    curr = str(fi.get("currency") or curr)
            except Exception:
                pass
            enriched_peers.append(
                {
                    "ticker": sym,
                    "name": name_str,
                    "market_cap_tier": cap_tier,
                    "market_cap": mcap,
                    "last_price": last_px,
                    "currency": curr,
                }
            )

        enriched_peers.sort(key=lambda item: -(item.get("market_cap") or 0.0))
        top_peers = enriched_peers[:max_peers]

        return {
            "status": "ok" if top_peers else "not_found",
            "source": "FinanceDatabase + yfinance",
            "ticker": clean_tk,
            "sector": sector,
            "industry": industry,
            "competitors_count": len(top_peers),
            "competitors": top_peers,
        }
    except Exception as exc:
        logger.error("[FinanceDatabase] Erro no Screener de concorrentes para %s: %s", clean_tk, exc)
        return {
            "status": "error",
            "source": "FinanceDatabase",
            "ticker": clean_tk,
            "sector": None,
            "industry": None,
            "competitors": [],
            "error": f"Screener indisponível ({exc.__class__.__name__}).",
        }


def fetch_asset_fundamentals_and_sec(ticker: str, competitors_limit: int = 5) -> dict[str, Any]:
    """Consolida Múltiplos (`FinanceToolkit` / `yfinance`), Resumo `Risk Factors` SEC (`edgartools`) e Top 5 Concorrentes.

    Opera exclusivamente com ações/ETFs/ADRs dos EUA em USD, mantendo criptoativos isolados (`not_applicable`).
    """
    clean_tk = _normalize_global_ticker(ticker)
    if not clean_tk:
        return {"status": "error", "error": "Ticker inválido."}

    if clean_tk.endswith(("-USD", "-USDT")):
        return {
            "status": "not_applicable",
            "ticker": clean_tk,
            "is_crypto": True,
            "message": "Criptoativos utilizam exclusivamente o Motor Cripto Isolado (Tokenomics/On-Chain), sem múltiplos corporativos ou SEC.",
            "multiples": {},
            "sec_risk_factors": {"applicable": False, "available": False},
            "competitors": [],
        }

    currency = "USD"
    company_name = clean_tk
    sector = None
    industry = None

    # 1. Múltiplos via FinanceToolkit (se FMP_API_KEY disponível) + complemento universal via yfinance
    ft_ratios = _extract_financetoolkit_ratios(clean_tk)
    yf_multiples: dict[str, Any] = {}
    annual_history: list[dict[str, Any]] = []

    try:
        import yfinance as yf

        t_obj = yf.Ticker(clean_tk)
        info = t_obj.info or {}
        company_name = str(info.get("longName") or info.get("shortName") or clean_tk)
        currency = str(info.get("currency") or currency)
        sector = info.get("sector")
        industry = info.get("industry")

        raw_dy = _safe_float(info.get("dividendYield"))
        # No yfinance, `dividendYield` pode vir em decimal (0.045) ou percentual (4.5) dependendo da versão/ativo
        if raw_dy is not None:
            dy_pct = round(raw_dy * 100.0, 2) if raw_dy <= 1.0 else round(raw_dy, 2)
        else:
            dy_pct = None

        raw_roe = _safe_float(info.get("returnOnEquity"))
        raw_pm = _safe_float(info.get("profitMargins"))
        raw_om = _safe_float(info.get("operatingMargins"))

        yf_multiples = {
            "pe_ratio": _safe_float(info.get("trailingPE") or info.get("forwardPE"), 2),
            "forward_pe": _safe_float(info.get("forwardPE"), 2),
            "pb_ratio": _safe_float(info.get("priceToBook"), 2),
            "ev_to_ebitda": _safe_float(info.get("enterpriseToEbitda"), 2),
            "roe_pct": _safe_float(raw_roe * 100.0, 2) if raw_roe is not None else None,
            "profit_margin_pct": _safe_float(raw_pm * 100.0, 2) if raw_pm is not None else None,
            "operating_margin_pct": _safe_float(raw_om * 100.0, 2) if raw_om is not None else None,
            "dividend_yield_pct": dy_pct,
            "debt_to_equity": _safe_float(info.get("debtToEquity"), 2),
            "market_cap": _safe_float(info.get("marketCap"), 0),
        }

        # Histórico resumido de receita e lucro líquido anual (últimos 4-5 exercícios)
        inc_df = t_obj.financials
        if inc_df is not None and not inc_df.empty:
            cols = sorted(inc_df.columns)[-5:]
            rev_row = next((inc_df.loc[r] for r in ("Total Revenue", "Operating Revenue") if r in inc_df.index), None)
            ni_row = next((inc_df.loc[r] for r in ("Net Income", "Net Income Common Stockholders") if r in inc_df.index), None)
            for c in cols:
                rev_v = _safe_float(rev_row.get(c), 0) if rev_row is not None else None
                ni_v = _safe_float(ni_row.get(c), 0) if ni_row is not None else None
                if rev_v is not None or ni_v is not None:
                    annual_history.append(
                        {
                            "year": str(getattr(c, "year", str(c)[:4])),
                            "revenue": rev_v,
                            "net_income": ni_v,
                            "net_margin_pct": round((ni_v / rev_v) * 100.0, 2) if (rev_v and rev_v > 0 and ni_v is not None) else None,
                        }
                    )
    except Exception as exc:
        logger.warning("[fundamentals] Falha parcial ao consultar múltiplos no yfinance para %s: %s", clean_tk, exc)

    multiples = {
        "pe_ratio": ft_ratios.get("pe_ratio") if ft_ratios.get("pe_ratio") is not None else yf_multiples.get("pe_ratio"),
        "forward_pe": yf_multiples.get("forward_pe"),
        "pb_ratio": ft_ratios.get("pb_ratio") if ft_ratios.get("pb_ratio") is not None else yf_multiples.get("pb_ratio"),
        "roe_pct": ft_ratios.get("roe_pct") if ft_ratios.get("roe_pct") is not None else yf_multiples.get("roe_pct"),
        "roic_pct": ft_ratios.get("roic_pct"),
        "ev_to_ebitda": ft_ratios.get("ev_to_ebitda") if ft_ratios.get("ev_to_ebitda") is not None else yf_multiples.get("ev_to_ebitda"),
        "profit_margin_pct": yf_multiples.get("profit_margin_pct"),
        "operating_margin_pct": yf_multiples.get("operating_margin_pct"),
        "dividend_yield_pct": yf_multiples.get("dividend_yield_pct"),
        "debt_to_equity": yf_multiples.get("debt_to_equity"),
        "market_cap": yf_multiples.get("market_cap"),
        "source": "FinanceToolkit + yfinance" if ft_ratios else "yfinance",
    }

    # 2. Fatores de Risco da SEC via `edgartools` (somente para ativos dos EUA / ADRs)
    if clean_tk.startswith("^"):
        sec_block: dict[str, Any] = {
            "applicable": False,
            "available": False,
            "message": "Index ticker — SEC filings (10-K/10-Q) apply exclusively to US-listed companies.",
            "summary_points": [],
        }
    else:
        sec_raw = fetch_sec_fundamentals_and_risk_diff(clean_tk, max_new_risks=5)
        rf = sec_raw.get("risk_factors_diff") if isinstance(sec_raw, dict) else {}
        rf = rf if isinstance(rf, dict) else {}
        pts = rf.get("new_risks") or []
        sec_block = {
            "applicable": True,
            "available": bool(pts),
            "form": rf.get("form", "10-K"),
            "current_filing_date": rf.get("current_filing_date"),
            "previous_filing_date": rf.get("previous_filing_date"),
            "diff_performed": bool(rf.get("diff_performed")),
            "filing_url": rf.get("filing_url"),
            "summary_points": pts,
            "interim_10q_new_risks": rf.get("interim_10q_new_risks") or [],
            "revenues_sec": sec_raw.get("revenues") if isinstance(sec_raw, dict) else {},
        }

    # 3. Screener de Concorrentes do mesmo setor via `FinanceDatabase`
    screener = fetch_sector_competitors_screener(clean_tk, limit=competitors_limit)

    return {
        "status": "ok",
        "ticker": clean_tk,
        "company_name": company_name,
        "market": "BR" if is_b3 else "US",
        "currency": currency,
        "sector": sector or screener.get("sector"),
        "industry": industry or screener.get("industry"),
        "multiples": multiples,
        "annual_history": annual_history,
        "sec_risk_factors": sec_block,
        "competitors": screener.get("competitors", []),
        "screener_source": screener.get("source", "FinanceDatabase"),
    }


__all__ = [
    "US_MACRO_SERIES",
    "compute_risk_factors_diff",
    "fetch_asset_fundamentals_and_sec",
    "fetch_sec_fundamentals_and_risk_diff",
    "fetch_sector_competitors_screener",
    "fetch_us_macro_liquidity",
    "fetch_us_ohlcv",
]
