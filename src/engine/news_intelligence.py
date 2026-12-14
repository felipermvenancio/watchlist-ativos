"""Módulo leve e isolado de News Intelligence (`src/engine/news_intelligence.py`).

Coleta gratuita via Google News RSS (com complemento opcional via Finnhub para ativos dos EUA
quando `FINNHUB_API_KEY` estiver configurada no ambiente) e classificação determinística offline
compatível com `NewsSignalsPayload` (`src/models.py`) e com a regra regulatória "One Never".
"""

from __future__ import annotations

import email.utils
import html
import math
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from pydantic import Field

from src.models import NewsSignalsPayload, sanitize_json_numbers

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None  # type: ignore[assignment]

HTTP_TIMEOUT_SECONDS = 5
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Regra estrita "One Never": proíbe verbos imperativos ou recomendações de investimento.
ONE_NEVER_FORBIDDEN_RE = re.compile(
    r"\b("
    r"compre|comprar|venda|vender|aproveite|mantenha|manter|aloque|alocar|"
    r"recomenda-se|recomendamos|recomendacao|recomendação|indicamos|"
    r"retorno\s+garantido|lucro\s+garantido|"
    r"strong\s+buy|strong\s+sell|must\s+buy|buy\s+now|sell\s+now"
    r")\b",
    re.IGNORECASE,
)

# Léxico bilíngue (PT-BR / EN) para catalisadores positivos (Pilar C)
_POSITIVE_CATALYST_PATTERNS: tuple[tuple[re.Pattern[str], float, str], ...] = (
    (
        re.compile(
            r"\b(lucro\s+recorde|receita\s+recorde|record\s+profit|record\s+revenue|all[- ]time\s+high)\b",
            re.I,
        ),
        16.0,
        "resultados recordes",
    ),
    (
        re.compile(
            r"\b(supera\s+estimativas|acima\s+do\s+consenso|beats?\s+estimates?|earnings\s+beat|surpreende\s+positivamente)\b",
            re.I,
        ),
        15.0,
        "superação de consenso",
    ),
    (
        re.compile(
            r"\b(dividendo|dividendos|jcp|proventos|rendimentos|buyback|recompra\s+de\s+a[cç][oõ]es|dividend\s+hike)\b",
            re.I,
        ),
        11.0,
        "distribuição de proventos/recompra",
    ),
    (
        re.compile(
            r"\b(novo\s+contrato|aquisi[cç][aã]o|parceria|expans[aã]o|inaugura|acordo|merger|acquisition|new\s+deal|partnership)\b",
            re.I,
        ),
        12.0,
        "expansão e contratos",
    ),
    (
        re.compile(
            r"\b(alta\s+de|cresce|crescimento|avan[cç]a|sobe|valoriza|salta|surges?|rallies|jumps?|gains?|growth)\b",
            re.I,
        ),
        8.0,
        "tração operacional/mercado",
    ),
    (
        re.compile(
            r"\b(fluxo\s+positivo|capta[cç][aã]o|inflows?|acumula[cç][aã]o|institutional\s+demand|etf\s+inflow)\b",
            re.I,
        ),
        11.0,
        "fluxo institucional positivo",
    ),
    (
        re.compile(
            r"\b(aprova[cç][aã]o|aprovado|upgrade|eleva|otimismo|guidance\s+raised|raises?\s+guidance|outperform)\b",
            re.I,
        ),
        12.0,
        "revisões/eventos favoráveis",
    ),
)

# Léxico específico para revisões de lucros / guidance
_EARNINGS_POS_RE = re.compile(
    r"\b(supera|acima\s+do\s+esperado|beats?|raises?\s+guidance|guidance\s+positivo|lucro\s+sobe|lucro\s+cresce|upgrade|alta\s+no\s+lucro|eps\s+beat)\b",
    re.I,
)
_EARNINGS_NEG_RE = re.compile(
    r"\b(abaixo\s+do\s+esperado|frustra|misses?|cuts?\s+guidance|reduz\s+proje[cç][aã]o|preju[ií]zo|queda\s+no\s+lucro|downgrade|revis[aã]o\s+negativa)\b",
    re.I,
)

# Léxicos temáticos por classe de ativo
_CRYPTO_REG_TECH_POS_RE = re.compile(
    r"\b(etf|institucional|ado[cç][aã]o|aprova[cç][aã]o|regula[cç][aã]o|sec|inflows?|cust[oó]dia|tesouraria|treasury|spot\s+etf)\b",
    re.I,
)
_CRYPTO_PROTOCOL_POS_RE = re.compile(
    r"\b(halving|mainnet|upgrade|layer\s*2|hashrate|tvl|rede|protocolo|lightning|staking|atualiza[cç][aã]o)\b",
    re.I,
)
_MACRO_POS_RE = re.compile(
    r"\b(corte\s+de\s+juros|rate\s+cut|desinfla[cç][aã]o|cooling\s+inflation|soft\s+landing|pib\s+acima|emprego\s+forte|fed\s+signals|rally)\b",
    re.I,
)
_ETF_METHODOLOGY_RE = re.compile(
    r"\b(rebalanceamento|rebalance|composi[cç][aã]o|metodologia|[ií]ndice|index|taxa\s+de\s+administra[cç][aã]o|expense\s+ratio|liquidez|capta[cç][aã]o)\b",
    re.I,
)

# Léxico bilíngue para eventos de risco (Pilar R)
_RISK_EVENT_PATTERNS: tuple[tuple[re.Pattern[str], float, str], ...] = (
    (
        re.compile(
            r"\b(fraude|investiga[cç][aã]o|corrup[cç][aã]o|multa|processo|a[cç][aã]o\s+judicial|probe|lawsuit|fraud|subpoena|antitrust)\b",
            re.I,
        ),
        22.0,
        "eventos jurídico-regulatórios",
    ),
    (
        re.compile(
            r"\b(inadimpl[eê]ncia|calote|default|recupera[cç][aã]o\s+judicial|fal[eê]ncia|bankruptcy|insolvency|distrato)\b",
            re.I,
        ),
        25.0,
        "estresse de crédito/inadimplência",
    ),
    (
        re.compile(
            r"\b(hack|exploit|ataque|vazamento|outage|falha\s+na\s+rede|breach|halt|banimento|proibi[cç][aã]o)\b",
            re.I,
        ),
        24.0,
        "incidentes operacionais/tecnológicos",
    ),
    (
        re.compile(
            r"\b(preju[ií]zo|queda\s+forte|desaba|recua|cai|plummets?|plunges?|slumps?|sell[- ]?off|downgrade|rebaixamento)\b",
            re.I,
        ),
        14.0,
        "pressão negativa de resultados/preços",
    ),
    (
        re.compile(
            r"\b(recess[aã]o|infla[cç][aã]o\s+acima|alta\s+de\s+juros|rate\s+hike|crise|guerra|tarifa|tariffs?|estresse|volatilidade)\b",
            re.I,
        ),
        13.0,
        "incerteza macroeconômica",
    ),
)

_KNOWN_TICKER_ALIASES: dict[str, str] = {
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "NVDA": "Nvidia",
    "^GSPC": "S&P 500",
    "SPY": "SPY S&P 500 ETF",
    "BTC-USD": "Bitcoin BTC",
    "ETH-USD": "Ethereum ETH",
}


class NewsIntelligencePayload(NewsSignalsPayload):
    """Extensão retrocompatível de `NewsSignalsPayload` com scores consolidados C/R e manchetes."""

    catalyst_score_0_100: float = Field(default=50.0, ge=0.0, le=100.0)
    risk_event_score_0_100: float = Field(default=0.0, ge=0.0, le=100.0)
    news_count: int = Field(default=0, ge=0)
    recent_headlines: list[str] = Field(default_factory=list)
    summary: str = ""


def _clamp_0_100(value: float) -> float:
    if not isinstance(value, (int, float)) or math.isnan(value) or math.isinf(value):
        return 50.0
    return round(max(0.0, min(100.0, float(value))), 2)


def _load_env_safely() -> None:
    if load_dotenv is not None:
        try:
            load_dotenv(override=False)
        except Exception:
            pass


def _build_rss_query(ticker: str, asset_name: str | None, asset_class: str | None) -> tuple[str, bool]:
    raw_ticker = str(ticker or "").strip().upper()
    base_sym = raw_ticker
    alias = (asset_name or "").strip() or _KNOWN_TICKER_ALIASES.get(raw_ticker, "")
    cls = (asset_class or "").strip().lower()

    if raw_ticker == "^GSPC" or cls == "sp500_indice":
        return '"S&P 500" (earnings OR Fed OR market OR economy)', False
    if cls == "cripto" or raw_ticker.endswith("-USD"):
        coin = base_sym.split("-")[0]
        extra = alias if alias else coin
        return f'({coin} OR "{extra}") (crypto OR ETF OR market)', False

    if cls == "etfs_eua":
        if alias and alias.upper() != base_sym.upper():
            return f'"{base_sym}" ETF OR "{alias}"', False
        return f'"{base_sym}" ETF stock market', False

    if alias and alias.upper() != base_sym.upper():
        return f'"{base_sym}" OR "{alias}" stock', False
    return f'"{base_sym}" stock', False


def _clean_headline_title(raw_title: str) -> tuple[str, str | None]:
    txt = html.unescape(str(raw_title or "")).strip()
    txt = re.sub(r"\s+", " ", txt)
    publisher: str | None = None
    if " - " in txt:
        parts = txt.rsplit(" - ", 1)
        if len(parts) == 2 and 1 < len(parts[1]) <= 45:
            txt = parts[0].strip()
            publisher = parts[1].strip()
    return txt, publisher


def _normalize_dedup_key(title: str) -> str:
    lowered = title.lower()
    lowered = re.sub(r"[^\w\s]", "", lowered)
    lowered = re.sub(r"\s+", " ", lowered).strip()
    return lowered[:90]


def _parse_pub_date(raw_date: str | None) -> str | None:
    if not raw_date:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).date().isoformat()
    except Exception:
        return None


def _fetch_finnhub_us_news_optional(
    ticker: str,
    asset_class: str | None,
    max_items: int,
) -> list[dict[str, Any]]:
    """Complemento opcional via Finnhub caso `FINNHUB_API_KEY` exista para ativos dos EUA."""
    _load_env_safely()
    api_key = (os.getenv("FINNHUB_API_KEY") or "").strip()
    if not api_key:
        return []

    raw_ticker = str(ticker or "").strip().upper()
    cls = (asset_class or "").strip().lower()
    if raw_ticker.startswith("^") or "-USD" in raw_ticker:
        return []
    if cls and cls not in {"us_acoes", "etfs_eua"}:
        return []

    today = datetime.now(timezone.utc).date()
    start_dt = today - timedelta(days=10)
    url = "https://finnhub.io/api/v1/company-news"
    try:
        resp = requests.get(
            url,
            params={
                "symbol": raw_ticker,
                "from": start_dt.isoformat(),
                "to": today.isoformat(),
                "token": api_key,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        if not isinstance(payload, list):
            return []
        items: list[dict[str, Any]] = []
        for entry in payload[: max_items * 2]:
            if not isinstance(entry, dict):
                continue
            headline, _ = _clean_headline_title(str(entry.get("headline") or ""))
            if not headline:
                continue
            ts = entry.get("datetime")
            pub_iso = None
            if isinstance(ts, (int, float)) and ts > 0:
                pub_iso = datetime.fromtimestamp(float(ts), tz=timezone.utc).date().isoformat()
            items.append(
                {
                    "title": headline,
                    "source": str(entry.get("source") or "Finnhub").strip(),
                    "published_at": pub_iso,
                    "url": str(entry.get("url") or "").strip(),
                    "provider": "finnhub",
                }
            )
            if len(items) >= max_items:
                break
        return items
    except Exception:
        return []


def fetch_asset_news(
    ticker: str,
    asset_name: str | None = None,
    asset_class: str | None = None,
    max_items: int = 8,
) -> list[dict[str, Any]]:
    """Coleta manchetes recentes via Google News RSS (+ Finnhub opcional para EUA) com fallback silencioso."""
    try:
        clean_ticker = str(ticker or "").strip()
        if not clean_ticker or max_items <= 0:
            return []
        cap = max(1, min(25, int(max_items)))
        query, is_br = _build_rss_query(clean_ticker, asset_name, asset_class)
        params = {
            "q": query,
            "hl": "pt-BR" if is_br else "en-US",
            "gl": "BR" if is_br else "US",
            "ceid": "BR:pt-419" if is_br else "US:en",
        }
        rss_url = f"https://news.google.com/rss/search?{urllib.parse.urlencode(params)}"

        collected: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        try:
            resp = requests.get(
                rss_url,
                headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if resp.status_code == 200 and resp.content:
                root = ET.fromstring(resp.content)
                for item_el in root.findall(".//item"):
                    raw_title = item_el.findtext("title") or ""
                    title, extracted_pub = _clean_headline_title(raw_title)
                    if not title:
                        continue
                    dedup_key = _normalize_dedup_key(title)
                    if not dedup_key or dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    source_el = item_el.find("source")
                    source_name = (
                        (source_el.text or "").strip()
                        if source_el is not None and source_el.text
                        else (extracted_pub or "Google News RSS")
                    )
                    pub_date = _parse_pub_date(item_el.findtext("pubDate"))
                    link = (item_el.findtext("link") or "").strip()
                    collected.append(
                        {
                            "title": title,
                            "source": source_name,
                            "published_at": pub_date,
                            "url": link,
                            "provider": "google_news_rss",
                        }
                    )
                    if len(collected) >= cap:
                        break
        except Exception:
            pass

        if len(collected) < cap:
            finnhub_items = _fetch_finnhub_us_news_optional(clean_ticker, asset_class, cap)
            for fh_item in finnhub_items:
                dedup_key = _normalize_dedup_key(fh_item.get("title", ""))
                if not dedup_key or dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                collected.append(fh_item)
                if len(collected) >= cap:
                    break

        return sanitize_json_numbers(collected[:cap])
    except Exception:
        return []


def _enforce_one_never_summary(text: str) -> str:
    """Garante conformidade estrita com a regra regulatória 'One Never' (texto 100% descritivo)."""
    cleaned = ONE_NEVER_FORBIDDEN_RE.sub("observação de mercado", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def analyze_news_signals(
    news_items: list[dict[str, Any] | str] | None,
    asset_class: str | None = None,
) -> NewsIntelligencePayload:
    """Classifica manchetes offline (PT-BR e EN) gerando scores para Pilar C e Pilar R."""
    cls = (asset_class or "").strip().lower()
    headlines: list[str] = []
    providers: set[str] = set()
    latest_date: str | None = None

    for item in news_items or []:
        if isinstance(item, str):
            t, _ = _clean_headline_title(item)
            if t:
                headlines.append(t)
        elif isinstance(item, dict):
            t, _ = _clean_headline_title(str(item.get("title") or item.get("headline") or ""))
            if t:
                headlines.append(t)
            prov = str(item.get("provider") or "").strip().lower()
            if prov:
                providers.add(prov)
            dt_val = item.get("published_at")
            if isinstance(dt_val, str) and len(dt_val) >= 10:
                d_iso = dt_val[:10]
                if latest_date is None or d_iso > latest_date:
                    latest_date = d_iso

    count = len(headlines)
    today_iso = datetime.now(timezone.utc).date().isoformat()
    ref_date = latest_date or today_iso

    if count == 0:
        neutral_summary = _enforce_one_never_summary(
            "Nenhuma manchete recente identificada na janela consultada; sinais de notícias mantidos em estado neutro."
        )
        return NewsIntelligencePayload(
            headlines_analyzed=0,
            source_used="unavailable",
            reference_date=ref_date,
            summary_notes=[neutral_summary],
            catalyst_score_0_100=50.0,
            risk_event_score_0_100=0.0,
            news_count=0,
            recent_headlines=[],
            summary=neutral_summary,
        )

    pos_points = 0.0
    risk_points = 0.0
    earnings_delta = 0.0
    crypto_reg_delta = 0.0
    crypto_proto_delta = 0.0
    macro_delta = 0.0
    etf_method_delta = 0.0

    pos_themes: list[str] = []
    risk_themes: list[str] = []

    for h in headlines:
        h_pos = 0.0
        for pattern, weight, label in _POSITIVE_CATALYST_PATTERNS:
            if pattern.search(h):
                h_pos += weight
                if label not in pos_themes:
                    pos_themes.append(label)

        h_risk = 0.0
        for pattern, weight, label in _RISK_EVENT_PATTERNS:
            if pattern.search(h):
                h_risk += weight
                if label not in risk_themes:
                    risk_themes.append(label)

        pos_points += min(28.0, h_pos)
        risk_points += min(35.0, h_risk)

        if _EARNINGS_POS_RE.search(h):
            earnings_delta += 14.0
        if _EARNINGS_NEG_RE.search(h):
            earnings_delta -= 15.0

        if _CRYPTO_REG_TECH_POS_RE.search(h):
            crypto_reg_delta += 13.0
        if _CRYPTO_PROTOCOL_POS_RE.search(h):
            crypto_proto_delta += 12.0
        if _MACRO_POS_RE.search(h):
            macro_delta += 13.0
        if _ETF_METHODOLOGY_RE.search(h):
            etf_method_delta += 10.0

    # Normalização suave amortecida pelo tamanho da amostra
    norm_factor = max(1.0, math.sqrt(count / 2.0))
    net_catalyst = 54.0 + (pos_points - 0.55 * risk_points) / norm_factor
    catalyst_score = _clamp_0_100(net_catalyst)
    risk_score = _clamp_0_100((risk_points / norm_factor) * 1.35)
    earnings_score = _clamp_0_100(52.0 + (earnings_delta + 0.30 * pos_points - 0.35 * risk_points) / norm_factor)

    source_tag = "finnhub+news_signals" if "finnhub" in providers else "google_news_rss/news_signals"

    # Mapeamento direcionado aos campos de NewsSignalsPayload conforme a classe do ativo
    corp_score: float | None = catalyst_score
    earn_rev_score: float | None = None
    reg_tech_score: float | None = None
    macro_score: float | None = None
    proto_score: float | None = None
    etf_comp_score: float | None = None
    etf_method_score: float | None = None

    if cls in {"us_acoes", ""}:
        earn_rev_score = earnings_score
    elif cls == "sp500_indice":
        macro_score = _clamp_0_100(0.55 * catalyst_score + 0.45 * _clamp_0_100(52.0 + (macro_delta - 0.4 * risk_points) / norm_factor))
        earn_rev_score = earnings_score
    elif cls == "cripto":
        reg_tech_score = _clamp_0_100(0.55 * catalyst_score + 0.45 * _clamp_0_100(52.0 + (crypto_reg_delta - 0.45 * risk_points) / norm_factor))
        proto_score = _clamp_0_100(0.50 * catalyst_score + 0.50 * _clamp_0_100(52.0 + crypto_proto_delta / norm_factor))
    elif cls == "etfs_eua":
        etf_comp_score = catalyst_score
        earn_rev_score = earnings_score
        etf_method_score = _clamp_0_100(0.50 * catalyst_score + 0.50 * _clamp_0_100(52.0 + etf_method_delta / norm_factor))

    pos_desc = ", ".join(pos_themes[:3]) if pos_themes else "fluxo informacional neutro"
    risk_desc = ", ".join(risk_themes[:2]) if risk_themes else "sem alertas agudos predominantes"
    raw_summary = (
        f"Leitura descritiva de {count} manchete(s) recente(s): "
        f"score de catalisadores em {catalyst_score:.1f}/100 ({pos_desc}) e "
        f"intensidade de eventos de risco em {risk_score:.1f}/100 ({risk_desc})."
    )
    safe_summary = _enforce_one_never_summary(raw_summary)

    return NewsIntelligencePayload(
        corporate_catalysts_score=corp_score,
        earnings_revisions_score=earn_rev_score,
        regulatory_tech_news_score=reg_tech_score,
        macro_news_score=macro_score,
        protocol_events_score=proto_score,
        etf_components_news_score=etf_comp_score,
        etf_methodology_events_score=etf_method_score,
        headlines_analyzed=count,
        source_used=source_tag,
        reference_date=ref_date,
        summary_notes=[safe_summary],
        catalyst_score_0_100=catalyst_score,
        risk_event_score_0_100=risk_score,
        news_count=count,
        recent_headlines=headlines[:8],
        summary=safe_summary,
    )


def _assert_finite_payload(payload: NewsIntelligencePayload) -> None:
    dumped = payload.model_dump()
    for key, val in dumped.items():
        if isinstance(val, float):
            assert not math.isnan(val) and not math.isinf(val), f"NaN/Inf detectado em {key}"
            assert 0.0 <= val <= 100.0, f"Score fora de [0, 100] em {key}: {val}"


def run_offline_tests() -> None:
    """Testes determinísticos offline com fixtures fixas (sem chamadas de rede)."""
    # 1. Fixture otimista US + tentativa de injeção de verbo imperativo na manchete
    b3_fixture = [
        {"title": "Petrobras registra lucro recorde, supera estimativas e anuncia dividendos", "published_at": "2026-12-01"},
        {"title": "Analistas citam compre agora, mas balanço mostra crescimento e novo contrato", "published_at": "2026-12-02"},
    ]
    res_b3 = analyze_news_signals(b3_fixture, asset_class="b3_acoes")
    assert isinstance(res_b3, NewsSignalsPayload)
    _assert_finite_payload(res_b3)
    assert res_b3.news_count == 2
    assert res_b3.catalyst_score_0_100 > 60.0
    assert res_b3.corporate_catalysts_score == res_b3.catalyst_score_0_100
    assert res_b3.earnings_revisions_score is not None and 0.0 <= res_b3.earnings_revisions_score <= 100.0
    assert ONE_NEVER_FORBIDDEN_RE.search(res_b3.summary) is None, f"Violação One Never: {res_b3.summary}"
    for note in res_b3.summary_notes:
        assert ONE_NEVER_FORBIDDEN_RE.search(note) is None

    # 2. Fixture de estresse / risco elevado em Cripto (EN + PT-BR)
    crypto_risk_fixture = [
        {"title": "Major exchange suffers hack and exploit; regulatory lawsuit probe widens", "published_at": "2026-12-03"},
        {"title": "Protocolo enfrenta investigação, multa e queda forte após falha na rede", "published_at": "2026-12-04"},
    ]
    res_cry = analyze_news_signals(crypto_risk_fixture, asset_class="cripto")
    _assert_finite_payload(res_cry)
    assert res_cry.risk_event_score_0_100 >= 45.0
    assert res_cry.catalyst_score_0_100 < 50.0
    assert res_cry.regulatory_tech_news_score is not None
    assert res_cry.protocol_events_score is not None
    assert ONE_NEVER_FORBIDDEN_RE.search(res_cry.summary) is None

    # 3. Fixture FII e lista vazia
    res_fii = analyze_news_signals(
        ["HGLG11 fecha novo contrato de locação em galpão logístico com vacância zero"],
        asset_class="fiis",
    )
    _assert_finite_payload(res_fii)
    assert res_fii.fii_contracts_news_score is not None and res_fii.fii_contracts_news_score > 55.0
    assert res_fii.fii_real_estate_cri_news_score is not None

    res_empty = analyze_news_signals([], asset_class="us_acoes")
    _assert_finite_payload(res_empty)
    assert res_empty.news_count == 0
    assert res_empty.catalyst_score_0_100 == 50.0
    assert res_empty.risk_event_score_0_100 == 0.0
    assert res_empty.corporate_catalysts_score is None
    assert ONE_NEVER_FORBIDDEN_RE.search(res_empty.summary) is None


if __name__ == "__main__":
    run_offline_tests()
    print("[OK] news_intelligence.py: todos os testes offline determinísticos aprovados.")
