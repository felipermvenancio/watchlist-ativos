"""Papel 1: Analista Macro.

Coleta manchetes macroeconômicas e de mercado a partir de feeds RSS abertos
(Bloomberg e Reuters) com fallback seguro e gera
links diretos de pesquisa financeira.

Regras:
- Nenhuma credencial ou chave hardcoded.
- Todas as requisições tratam exceções (timeout, paywall, anti-bot, erro HTTP)
  sem interromper a execução, retornando aviso amigável + link manual.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

import feedparser
import requests
from bs4 import BeautifulSoup

DEFAULT_TIMEOUT = 12
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36 watchlist-ativos/0.1"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

MACRO_SOURCES: list[dict[str, Any]] = [
    {
        "id": "infomoney",
        "name": "InfoMoney",
        "region": "Brasil",
        "feed_urls": [
            "https://www.infomoney.com.br/feed/",
            "https://www.infomoney.com.br/mercados/feed/",
            "https://news.google.com/rss/search?q=site:infomoney.com.br+mercados+OR+economia&hl=pt-BR&gl=BR&ceid=BR:pt-419",
        ],
        "manual_url": "https://www.infomoney.com.br/mercados/",
        "scrape_fallback_url": "https://www.infomoney.com.br/mercados/",
    },
    {
        "id": "bloomberg",
        "name": "Bloomberg Markets",
        "region": "Global",
        "feed_urls": [
            "https://feeds.bloomberg.com/markets/news.rss",
            "https://feeds.bloomberg.com/economics/news.rss",
        ],
        "manual_url": "https://www.bloomberg.com/markets",
        "scrape_fallback_url": None,
    },
    {
        "id": "reuters",
        "name": "Reuters",
        "region": "Global",
        "feed_urls": [
            "https://news.google.com/rss/search?q=site:reuters.com+markets+OR+economy&hl=en-US&gl=US&ceid=US:en",
        ],
        "manual_url": "https://www.reuters.com/markets/",
        "scrape_fallback_url": None,
    },
]

STRESS_KEYWORDS = [
    "inflação",
    "inflation",
    "ipca",
    "juros",
    "selic",
    "fed",
    "recessão",
    "recession",
    "risco fiscal",
    "déficit",
    "deficit",
    "tarifa",
    "tariff",
    "guerra",
    "war",
    "queda",
    "tombo",
    "selloff",
    "volatilidade",
    "volatility",
    "crise",
    "downgrade",
    "pressão",
]

CONSTRUCTIVE_KEYWORDS = [
    "alta",
    "avança",
    "sobe",
    "rally",
    "superávit",
    "corte de juros",
    "rate cut",
    "dividendos",
    "lucro",
    "crescimento",
    "growth",
    "recorde",
    "record",
    "estabilidade",
    "recuperação",
    "recovery",
    "rebound",
    "lifts mood",
    "best week",
    "alívio",
    "confiança",
]

ASSET_CLASS_PROFILES: dict[str, dict[str, Any]] = {
    "ETF": {
        "context_terms": [
            "s&p", "wall street", "fed", "estados unidos", "us ", "global",
            "markets", "tech", "ai", "emerging", "stocks", "economy", "dólar",
            "nasdaq", "treasury", "world",
        ],
        "positive_terms": [
            "rally", "rebound", "best week", "gain", "grow", "fastest rate",
            "growth", "record", "rate cut", "ai demand", "sobe", "alta",
            "crescimento", "lifts", "recovery",
        ],
        "negative_terms": [
            "recession", "recessão", "selloff", "bruising", "tariff", "tarifa",
            "inflation", "inflação", "war", "guerra", "crisis", "crise",
            "downgrade", "deficit", "tombo", "volatile",
        ],
    },
    "BDR": {
        "context_terms": [
            "wall street", "fed", "estados unidos", "tech", "ai", "global",
            "stocks", "markets", "earnings", "dólar", "nasdaq", "s&p", "economy",
        ],
        "positive_terms": [
            "rally", "rebound", "gain", "grow", "growth", "ai demand",
            "best week", "record", "rate cut", "lucro", "alta", "crescimento",
        ],
        "negative_terms": [
            "recession", "recessão", "selloff", "tariff", "tarifa", "inflation",
            "war", "crisis", "downgrade", "dólar cai", "bruising",
        ],
    },
    "Stock EUA": {
        "context_terms": [
            "s&p", "wall street", "fed", "us ", "u.s.", "united states", "nasdaq",
            "tech", "ai", "stocks", "markets", "treasury", "earnings", "economy",
            "global", "semiconductor", "nvidia", "apple",
        ],
        "positive_terms": [
            "rally", "rebound", "gain", "grow", "fastest rate", "growth", "ai demand",
            "best week", "record", "rate cut", "lifts", "recovery", "surge", "beat",
        ],
        "negative_terms": [
            "recession", "recessão", "selloff", "tariff", "tarifa", "inflation",
            "war", "crisis", "downgrade", "bruising", "slump", "drop", "deficit",
        ],
    },
}


def analyze_sentiment_by_asset_class(headlines: list[dict[str, Any]]) -> dict[str, Any]:
    """Classifica o impacto macro (Positivo, Negativo ou Neutro) para cada classe de ativo."""
    results: dict[str, Any] = {}

    if not headlines:
        for asset_class in ASSET_CLASS_PROFILES:
            results[asset_class] = {
                "impact": "Neutro",
                "positive_score": 0,
                "negative_score": 0,
                "net_score": 0,
                "matched_headlines": 0,
                "positive_drivers": [],
                "negative_drivers": [],
                "rationale": (
                    "Sem manchetes automáticas coletadas nesta execução; "
                    "impacto mantido como Neutro até checagem manual."
                ),
            }
        return results

    for asset_class, profile in ASSET_CLASS_PROFILES.items():
        ctx_terms = profile["context_terms"]
        pos_terms = profile["positive_terms"]
        neg_terms = profile["negative_terms"]

        relevant = []
        for item in headlines:
            blob = f"{item.get('title', '')} {item.get('summary', '')}".lower()
            if any(term in blob for term in ctx_terms):
                relevant.append((item, blob))

        # Se nenhuma manchete casar diretamente com o contexto da classe, avalia o conjunto geral
        used_fallback = False
        if not relevant:
            used_fallback = True
            relevant = [
                (item, f"{item.get('title', '')} {item.get('summary', '')}".lower())
                for item in headlines
            ]

        pos_hits: dict[str, int] = {}
        neg_hits: dict[str, int] = {}

        for _, blob in relevant:
            for kw in pos_terms:
                if kw in blob:
                    pos_hits[kw] = pos_hits.get(kw, 0) + 1
            for kw in neg_terms:
                if kw in blob:
                    neg_hits[kw] = neg_hits.get(kw, 0) + 1

        pos_score = sum(pos_hits.values())
        neg_score = sum(neg_hits.values())
        net = pos_score - neg_score

        if net >= 2:
            impact = "Positivo"
        elif net <= -2:
            impact = "Negativo"
        else:
            impact = "Neutro"

        top_pos = sorted(pos_hits, key=pos_hits.get, reverse=True)[:4]
        top_neg = sorted(neg_hits, key=neg_hits.get, reverse=True)[:4]

        scope_note = (
            "no noticiário geral"
            if used_fallback
            else f"em {len(relevant)} manchete(s) ligada(s) a {asset_class}"
        )
        rationale = (
            f"Impacto {impact} ({pos_score} sinais positivos vs {neg_score} negativos {scope_note}; "
            f"saldo {net:+d})."
        )

        results[asset_class] = {
            "impact": impact,
            "positive_score": pos_score,
            "negative_score": neg_score,
            "net_score": net,
            "matched_headlines": 0 if used_fallback else len(relevant),
            "positive_drivers": top_pos,
            "negative_drivers": top_neg,
            "rationale": rationale,
        }

    return results


def get_class_sentiment(macro_report: dict[str, Any] | None, asset_class: str) -> dict[str, Any]:
    """Recupera o impacto macro da classe do ativo com fallback seguro para Neutro."""
    default = {
        "asset_class_key": asset_class,
        "impact": "Neutro",
        "positive_score": 0,
        "negative_score": 0,
        "net_score": 0,
        "positive_drivers": [],
        "negative_drivers": [],
        "rationale": "Sentimento macro não disponível para a classe; tratado como Neutro.",
    }
    if not macro_report:
        return default
    sentiment_map = macro_report.get("sentiment_by_asset_class") or {}
    if asset_class in sentiment_map:
        return {"asset_class_key": asset_class, **sentiment_map[asset_class]}

    norm = (asset_class or "").lower()
    if "etf" in norm:
        key = "ETF"
    else:
        key = "Stock EUA"

    if key in sentiment_map:
        return {"asset_class_key": key, **sentiment_map[key]}
    return default


def _clean_html_text(raw: str | None, max_len: int = 240) -> str:
    if not raw:
        return ""
    try:
        text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    except Exception:
        text = str(raw).strip()
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def build_manual_search_links(query: str) -> list[dict[str, str]]:
    """Gera links diretos de pesquisa para Valor Econômico e Forbes Money."""
    clean_query = " ".join(query.split())
    encoded = quote_plus(clean_query)
    return [
        {
            "source": "Valor Econômico",
            "query": clean_query,
            "url": f"https://valor.globo.com/busca/?q={encoded}",
            "note": "Busca direta (conteúdo pode exigir assinatura/leitura manual).",
        },
        {
            "source": "Forbes Money",
            "query": clean_query,
            "url": f"https://forbes.com.br/?s={encoded}",
            "note": "Pesquisa editorial direta no portal Forbes Brasil / Money.",
        },
    ]


def build_asset_research_links(ticker: str, name: str | None = None) -> list[dict[str, str]]:
    """Links de pesquisa editorial — isola ferramentas Cripto de portais tradicionais de bolsa."""
    raw = str(ticker or "").upper().strip()
    if "-USD" in raw:
        from src.crypto_engine import build_crypto_research_links

        return [
            {"source": item["source"], "url": item["url"], "category": item["category"]}
            for item in build_crypto_research_links(raw)["curto_prazo"]
        ]
    clean_ticker = raw.strip()
    query = f"{clean_ticker} {name}".strip() if name else clean_ticker
    return build_manual_search_links(query)


def _friendly_http_warning(source_name: str, status_code: int) -> str:
    if status_code in (401, 402, 403):
        return (
            f"{source_name} restringiu o acesso automatizado (HTTP {status_code} — "
            "paywall ou proteção anti-bot). Use o link manual para leitura."
        )
    if status_code == 429:
        return (
            f"{source_name} aplicou limite de requisições (HTTP 429). "
            "Tente novamente mais tarde ou consulte o link manual."
        )
    return (
        f"{source_name} retornou HTTP {status_code} durante a coleta. "
        "Consulte o portal diretamente pelo link manual."
    )


class MacroAnalyst:
    """Agente lógico responsável pela leitura de manchetes e contexto macro."""

    def __init__(self, timeout: int = DEFAULT_TIMEOUT, max_per_source: int = 5) -> None:
        self.timeout = timeout
        self.max_per_source = max_per_source
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    def _parse_feed_url(self, url: str, source_name: str) -> tuple[list[dict[str, Any]], str | None]:
        try:
            response = self.session.get(url, timeout=self.timeout)
        except requests.exceptions.Timeout:
            return [], f"Tempo limite excedido ao consultar {source_name}. Use o link manual."
        except requests.exceptions.RequestException as exc:
            return [], f"Não foi possível conectar a {source_name} ({exc.__class__.__name__}). Use o link manual."

        if response.status_code >= 400:
            return [], _friendly_http_warning(source_name, response.status_code)

        try:
            parsed = feedparser.parse(response.content)
        except Exception as exc:
            return [], f"Falha ao interpretar o feed de {source_name} ({exc.__class__.__name__})."

        entries = getattr(parsed, "entries", []) or []
        if not entries:
            return [], f"Feed de {source_name} respondeu sem manchetes disponíveis no momento."

        items: list[dict[str, Any]] = []
        for entry in entries[: self.max_per_source]:
            title = _clean_html_text(entry.get("title"), max_len=200)
            link = entry.get("link") or url
            published = (
                entry.get("published")
                or entry.get("updated")
                or entry.get("pubDate")
                or ""
            )
            summary = _clean_html_text(
                entry.get("summary") or entry.get("description") or "",
                max_len=220,
            )
            if not title:
                continue
            items.append(
                {
                    "source": source_name,
                    "title": title,
                    "url": link,
                    "published": published,
                    "summary": summary,
                }
            )
        return items, None

    def _scrape_html_fallback(self, url: str, source_name: str) -> tuple[list[dict[str, Any]], str | None]:
        """Fallback leve via BeautifulSoup caso o RSS esteja indisponível."""
        try:
            response = self.session.get(url, timeout=self.timeout)
        except requests.exceptions.RequestException as exc:
            return [], f"Fallback HTML indisponível para {source_name} ({exc.__class__.__name__})."

        if response.status_code >= 400:
            return [], _friendly_http_warning(source_name, response.status_code)

        try:
            soup = BeautifulSoup(response.text, "html.parser")
            found: list[dict[str, Any]] = []
            seen_titles: set[str] = set()
            for heading in soup.select("article a, h2 a, h3 a"):
                title = _clean_html_text(heading.get_text(" ", strip=True), max_len=180)
                href = heading.get("href") or ""
                if len(title) < 25 or title in seen_titles:
                    continue
                if href.startswith("/"):
                    base = url.split("/", 3)[:3]
                    href = "/".join(base) + href
                if not href.startswith("http"):
                    continue
                seen_titles.add(title)
                found.append(
                    {
                        "source": source_name,
                        "title": title,
                        "url": href,
                        "published": "",
                        "summary": "Manchete obtida via leitura HTML pública.",
                    }
                )
                if len(found) >= self.max_per_source:
                    break
            if not found:
                return [], f"Não foi possível extrair manchetes HTML de {source_name}. Use o link manual."
            return found, None
        except Exception as exc:
            return [], f"Erro ao processar HTML de {source_name} ({exc.__class__.__name__})."

    def fetch_source(self, source_cfg: dict[str, Any]) -> dict[str, Any]:
        """Coleta manchetes de uma fonte específica com tratamento completo de falhas."""
        source_name = source_cfg["name"]
        manual_url = source_cfg["manual_url"]
        last_warning: str | None = None

        for feed_url in source_cfg.get("feed_urls", []):
            items, warning = self._parse_feed_url(feed_url, source_name)
            if items:
                return {
                    "id": source_cfg["id"],
                    "name": source_name,
                    "region": source_cfg["region"],
                    "status": "ok",
                    "method": "rss",
                    "manual_url": manual_url,
                    "warning": None,
                    "headline_count": len(items),
                    "headlines": items,
                }
            last_warning = warning

        fallback_url = source_cfg.get("scrape_fallback_url")
        if fallback_url:
            items, fb_warning = self._scrape_html_fallback(fallback_url, source_name)
            if items:
                return {
                    "id": source_cfg["id"],
                    "name": source_name,
                    "region": source_cfg["region"],
                    "status": "ok",
                    "method": "html_fallback",
                    "manual_url": manual_url,
                    "warning": None,
                    "headline_count": len(items),
                    "headlines": items,
                }
            last_warning = fb_warning or last_warning

        return {
            "id": source_cfg["id"],
            "name": source_name,
            "region": source_cfg["region"],
            "status": "manual_required",
            "method": "none",
            "manual_url": manual_url,
            "warning": last_warning
            or f"Fonte {source_name} indisponível no momento. Consulte manualmente pelo link.",
            "headline_count": 0,
            "headlines": [],
        }

    def analyze_macro(self) -> dict[str, Any]:
        """Executa a rotina completa do Analista Macro."""
        sources_report: list[dict[str, Any]] = []
        all_headlines: list[dict[str, Any]] = []
        warnings: list[dict[str, str]] = []

        for idx, source_cfg in enumerate(MACRO_SOURCES):
            result = self.fetch_source(source_cfg)
            sources_report.append(result)
            all_headlines.extend(result["headlines"])
            if result["status"] != "ok" and result["warning"]:
                warnings.append(
                    {
                        "source": result["name"],
                        "message": result["warning"],
                        "manual_url": result["manual_url"],
                    }
                )
            if idx + 1 < len(MACRO_SOURCES):
                time.sleep(0.4)

        stress_hits: dict[str, int] = {}
        constructive_hits: dict[str, int] = {}

        for item in all_headlines:
            blob = f"{item.get('title', '')} {item.get('summary', '')}".lower()
            for kw in STRESS_KEYWORDS:
                if kw in blob:
                    stress_hits[kw] = stress_hits.get(kw, 0) + 1
            for kw in CONSTRUCTIVE_KEYWORDS:
                if kw in blob:
                    constructive_hits[kw] = constructive_hits.get(kw, 0) + 1

        stress_score = sum(stress_hits.values())
        constructive_score = sum(constructive_hits.values())

        if not all_headlines:
            macro_regime = "indisponivel"
            macro_summary = (
                "Nenhuma manchete automática foi coletada nesta execução. "
                "Recomenda-se leitura manual nos portais listados."
            )
        elif stress_score >= constructive_score + 4:
            macro_regime = "atencao_elevada"
            macro_summary = (
                "Fluxo de manchetes concentra temas de pressão macro (juros, inflação, "
                "risco fiscal ou volatilidade). Convém reforçar leitura de contexto antes de estudos."
            )
        elif constructive_score >= stress_score + 3:
            macro_regime = "construtivo"
            macro_summary = (
                "Predomínio de manchetes neutras a construtivas nos feeds consultados, "
                "sem dispensa de verificação das fontes manuais."
            )
        else:
            macro_regime = "misto"
            macro_summary = (
                "Noticiário macro misto, alternando catalisadores positivos e pontos de atenção "
                "em juros, câmbio e atividade econômica."
            )

        manual_research_links = [
            *build_manual_search_links("Ibovespa Selic juros inflação"),
            *build_manual_search_links("dólar Fed mercados globais"),
        ]

        sentiment_by_asset_class = analyze_sentiment_by_asset_class(all_headlines)

        try:
            from src.scoring import linkify_famous_investors

            macro_summary = linkify_famous_investors(macro_summary)
            for hl in all_headlines:
                if isinstance(hl, dict) and hl.get("summary"):
                    hl["summary"] = linkify_famous_investors(str(hl["summary"]))
        except Exception:
            pass

        return {
            "collected_at": datetime.now(timezone.utc).isoformat(),
            "macro_regime": macro_regime,
            "summary": macro_summary,
            "total_headlines": len(all_headlines),
            "sources_ok": sum(1 for s in sources_report if s["status"] == "ok"),
            "sources_total": len(sources_report),
            "sentiment_by_asset_class": sentiment_by_asset_class,
            "signals": {
                "stress_mentions": stress_score,
                "constructive_mentions": constructive_score,
                "top_stress_terms": sorted(stress_hits, key=stress_hits.get, reverse=True)[:6],
                "top_constructive_terms": sorted(
                    constructive_hits, key=constructive_hits.get, reverse=True
                )[:6],
            },
            "sources": sources_report,
            "warnings": warnings,
            "manual_research_links": manual_research_links,
            "headlines": all_headlines,
        }


def match_headlines_for_asset(
    macro_report: dict[str, Any],
    ticker: str,
    name: str | None = None,
    keywords: list[str] | None = None,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Filtra manchetes do relatório macro associadas ao ativo/setor."""
    terms = set()
    clean_ticker = ticker.upper().strip().lower()
    if clean_ticker:
        terms.add(clean_ticker)
    if name:
        for token in name.lower().replace("/", " ").split():
            if len(token) >= 4:
                terms.add(token)
    for kw in keywords or []:
        if kw and len(kw.strip()) >= 3:
            terms.add(kw.strip().lower())

    matched: list[dict[str, Any]] = []
    for item in macro_report.get("headlines", []):
        blob = f"{item.get('title', '')} {item.get('summary', '')}".lower()
        hits = [t for t in terms if t in blob]
        if hits:
            matched.append(
                {
                    "source": item.get("source"),
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "published": item.get("published"),
                    "matched_terms": hits[:4],
                }
            )
            if len(matched) >= limit:
                break
    return matched
