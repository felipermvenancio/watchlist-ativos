"""Engenharia de Features de NLP Financeiro (`FinBERT` + Extração RSS `feedparser`).

Componentes modulares:
1. `FinBERTSentimentAnalyzer` (e função direta `analyze_headline_sentiment`):
   - Carrega sob demanda (lazy-loading) o modelo `ProsusAI/finbert` via HuggingFace `transformers`
     (`AutoTokenizer` + `AutoModelForSequenceClassification` / `pipeline`), mapeando o resultado para
     `"Positivo"`, `"Negativo"` ou `"Neutro"` com nível de confiança (`0.0`–`1.0` e percentual).
   - Inclui fallback léxico financeiro bilíngue (EN/PT) defensivo caso `transformers`/`torch`
     ainda não estejam instalados no ambiente de execução, garantindo resiliência total.
2. `fetch_latest_rss_headlines`:
   - Usa `feedparser` (com `requests` e timeout defensivo) para extrair as 5 manchetes mais recentes
     de qualquer feed RSS de notícias financeiras.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import feedparser
import requests

logger = logging.getLogger(__name__)

DEFAULT_FINBERT_MODEL = "ProsusAI/finbert"
DEFAULT_FINANCIAL_RSS_URL = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC&region=US&lang=en-US"

_LABEL_MAP_PT: dict[str, str] = {
    "positive": "Positivo",
    "pos": "Positivo",
    "label_0": "Positivo",
    "negative": "Negativo",
    "neg": "Negativo",
    "label_1": "Negativo",
    "neutral": "Neutro",
    "neu": "Neutro",
    "label_2": "Neutro",
}

_POSITIVE_LEXICON = (
    "beat", "beats", "surge", "surges", "rally", "rallies", "record profit", "record revenue",
    "upgrade", "upgraded", "outperform", "bullish", "soar", "soars", "growth", "dividend hike",
    "buyback", "strong demand", "alta", "subiu", "dispara", "lucro recorde", "supera",
    "recomendação de compra", "expansão", "dividendos", "aprova", "otimismo",
)

_NEGATIVE_LEXICON = (
    "miss", "misses", "plunge", "plunges", "drop", "drops", "slump", "downgrade", "downgraded",
    "underperform", "bearish", "lawsuit", "investigation", "fraud", "layoffs", "bankruptcy",
    "default", "deficit", "recession", "queda", "cai", "desaba", "prejuízo", "fraude",
    "investigação", "demissões", "recuperação judicial", "falência", "corte", "risco",
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(text: str | None) -> str:
    """Remove tags HTML residuais e normaliza espaços em branco de manchetes/resumos RSS."""
    if not text:
        return ""
    no_tags = _HTML_TAG_RE.sub(" ", str(text))
    return re.sub(r"\s+", " ", no_tags).strip()


class FinBERTSentimentAnalyzer:
    """Wrapper modular com lazy-loading para inferência de sentimento financeiro via `FinBERT` (`transformers`)."""

    def __init__(self, model_name: str = DEFAULT_FINBERT_MODEL, device: int = -1) -> None:
        self.model_name = model_name
        self.device = device  # -1 = CPU por padrão; >= 0 = índice GPU CUDA
        self._pipeline: Any = None
        self._load_attempted: bool = False
        self._backend: str = "uninitialized"

    def _ensure_loaded(self) -> None:
        """Inicializa o pipeline HuggingFace na primeira chamada e mantém em memória."""
        if self._load_attempted:
            return
        self._load_attempted = True

        try:
            from transformers import AutoModelForSequenceClassification, AutoTokenizer, pipeline

            logger.info("[FinBERT] Carregando modelo HuggingFace '%s' (device=%s)...", self.model_name, self.device)
            tokenizer = AutoTokenizer.from_pretrained(self.model_name)
            model = AutoModelForSequenceClassification.from_pretrained(self.model_name)
            self._pipeline = pipeline(
                task="text-classification",
                model=model,
                tokenizer=tokenizer,
                device=self.device,
                top_k=None,
                truncation=True,
                max_length=512,
            )
            self._backend = f"transformers ({self.model_name})"
            logger.info("[FinBERT] Modelo '%s' carregado com sucesso.", self.model_name)
        except ImportError as exc:
            self._pipeline = None
            self._backend = "lexical_fallback (transformers/torch ausentes)"
            logger.info(
                "[FinBERT] Pacotes `transformers`/`torch` não instalados (%s); usando classificador léxico de contingência.",
                exc,
            )
        except Exception as exc:
            self._pipeline = None
            self._backend = f"lexical_fallback ({exc.__class__.__name__})"
            logger.warning(
                "[FinBERT] Não foi possível carregar pesos de '%s' (%s); usando classificador léxico de contingência.",
                self.model_name,
                exc,
            )

    @staticmethod
    def _lexical_fallback_score(headline: str) -> dict[str, Any]:
        """Heurística léxica determinística para contingência quando `transformers` não está disponível."""
        low = headline.lower()
        pos_hits = sum(1 for term in _POSITIVE_LEXICON if term in low)
        neg_hits = sum(1 for term in _NEGATIVE_LEXICON if term in low)

        if pos_hits > neg_hits:
            diff = pos_hits - neg_hits
            conf = min(0.92, 0.58 + 0.11 * diff)
            rem = round(1.0 - conf, 4)
            scores = {"Positivo": round(conf, 4), "Neutro": round(rem * 0.7, 4), "Negativo": round(rem * 0.3, 4)}
            return {"sentiment": "Positivo", "confidence": round(conf, 4), "scores": scores}
        if neg_hits > pos_hits:
            diff = neg_hits - pos_hits
            conf = min(0.92, 0.58 + 0.11 * diff)
            rem = round(1.0 - conf, 4)
            scores = {"Positivo": round(rem * 0.3, 4), "Neutro": round(rem * 0.7, 4), "Negativo": round(conf, 4)}
            return {"sentiment": "Negativo", "confidence": round(conf, 4), "scores": scores}

        conf = 0.68 if (pos_hits == 0 and neg_hits == 0) else 0.50
        rem = round((1.0 - conf) / 2.0, 4)
        scores = {"Positivo": rem, "Neutro": round(conf, 4), "Negativo": rem}
        return {"sentiment": "Neutro", "confidence": round(conf, 4), "scores": scores}

    def analyze(self, headline: str) -> dict[str, Any]:
        """Classifica uma manchete financeira em `Positivo`, `Negativo` ou `Neutro` com nível de confiança.

        Args:
            headline: Texto da manchete de notícia financeira.

        Returns:
            Dicionário contendo `headline`, `sentiment` (`Positivo` | `Negativo` | `Neutro`),
            `confidence` (`0.0`–`1.0`), `confidence_pct` (`0.0`–`100.0`), `scores` por classe e `backend`.
        """
        cleaned = _clean_text(headline)
        if not cleaned:
            return {
                "headline": "",
                "sentiment": "Neutro",
                "confidence": 0.0,
                "confidence_pct": 0.0,
                "scores": {"Positivo": 0.0, "Neutro": 0.0, "Negativo": 0.0},
                "backend": self._backend,
            }

        self._ensure_loaded()

        if self._pipeline is not None:
            try:
                raw_out = self._pipeline(cleaned)
                # Com `top_k=None`, o pipeline retorna `[[{'label': 'positive', 'score': 0.91}, ...]]`
                candidates = raw_out[0] if (isinstance(raw_out, list) and raw_out and isinstance(raw_out[0], list)) else raw_out
                if isinstance(candidates, dict):
                    candidates = [candidates]

                scores_pt: dict[str, float] = {"Positivo": 0.0, "Neutro": 0.0, "Negativo": 0.0}
                best_label = "Neutro"
                best_score = -1.0

                for item in candidates or []:
                    raw_lbl = str(item.get("label", "")).strip().lower()
                    mapped_lbl = _LABEL_MAP_PT.get(raw_lbl, "Neutro")
                    sc = float(item.get("score") or 0.0)
                    scores_pt[mapped_lbl] = round(sc, 4)
                    if sc > best_score:
                        best_score = sc
                        best_label = mapped_lbl

                conf = round(max(0.0, min(1.0, best_score)), 4)
                return {
                    "headline": cleaned,
                    "sentiment": best_label,
                    "confidence": conf,
                    "confidence_pct": round(conf * 100.0, 2),
                    "scores": scores_pt,
                    "backend": self._backend,
                }
            except Exception as exc:
                logger.error("[FinBERT] Erro na inferência do pipeline (%s); recorrendo ao fallback léxico.", exc)

        fb = self._lexical_fallback_score(cleaned)
        return {
            "headline": cleaned,
            "sentiment": fb["sentiment"],
            "confidence": fb["confidence"],
            "confidence_pct": round(fb["confidence"] * 100.0, 2),
            "scores": fb["scores"],
            "backend": self._backend,
        }

    def analyze_batch(self, headlines: list[str]) -> list[dict[str, Any]]:
        """Classifica uma lista de manchetes preservando a ordem original."""
        return [self.analyze(h) for h in (headlines or [])]


_DEFAULT_ANALYZER: FinBERTSentimentAnalyzer | None = None


def analyze_headline_sentiment(headline: str, model_name: str = DEFAULT_FINBERT_MODEL) -> dict[str, Any]:
    """Função utilitária direta que recebe uma manchete (`str`) e retorna sentimento + confiança via `FinBERT`."""
    global _DEFAULT_ANALYZER
    if _DEFAULT_ANALYZER is None or _DEFAULT_ANALYZER.model_name != model_name:
        _DEFAULT_ANALYZER = FinBERTSentimentAnalyzer(model_name=model_name)
    return _DEFAULT_ANALYZER.analyze(headline)


# ============================================================================
# EXTRAÇÃO DAS MANCHETES MAIS RECENTES DE UM FEED RSS (FEEDPARSER)
# ============================================================================
def fetch_latest_rss_headlines(
    rss_url: str = DEFAULT_FINANCIAL_RSS_URL,
    limit: int = 5,
    timeout: int = 10,
) -> list[dict[str, Any]]:
    """Extrai as `limit` (padrão: 5) manchetes mais recentes de um feed RSS de notícias financeiras via `feedparser`.

    Args:
        rss_url: URL do feed RSS/Atom (ou conteúdo XML bruto em testes).
        limit: Quantidade máxima de manchetes recentes a retornar (padrão: 5).
        timeout: Timeout HTTP em segundos quando `rss_url` for um endereço `http(s)://`.

    Returns:
        Lista com até `limit` dicionários contendo `title`, `link`, `published`, `summary` e `source`.
    """
    max_items = max(1, int(limit))
    target = str(rss_url or "").strip()
    if not target:
        logger.warning("[rss] URL de feed RSS vazia informada em fetch_latest_rss_headlines.")
        return []

    raw_content: Any = target
    if target.lower().startswith(("http://", "https://")):
        try:
            resp = requests.get(
                target,
                headers={"User-Agent": "Mozilla/5.0 WatchlistInstitutional/2.0 RSSReader"},
                timeout=timeout,
            )
            resp.raise_for_status()
            raw_content = resp.content
        except Exception as exc:
            logger.warning("[rss] Falha ao baixar feed RSS '%s' via requests (%s); tentando feedparser direto.", target, exc)
            raw_content = target

    try:
        parsed = feedparser.parse(raw_content)
        feed_title = _clean_text(getattr(parsed.feed, "title", None)) or "RSS Financeiro"
        headlines: list[dict[str, Any]] = []

        for entry in getattr(parsed, "entries", []) or []:
            title = _clean_text(entry.get("title"))
            if not title:
                continue
            src_obj = entry.get("source")
            entry_source = (
                _clean_text(src_obj.get("title"))
                if isinstance(src_obj, dict) and src_obj.get("title")
                else feed_title
            )
            headlines.append(
                {
                    "title": title,
                    "link": str(entry.get("link") or "").strip(),
                    "published": str(entry.get("published") or entry.get("updated") or "").strip() or None,
                    "summary": _clean_text(entry.get("summary") or entry.get("description"))[:320] or None,
                    "source": entry_source,
                }
            )
            if len(headlines) >= max_items:
                break

        return headlines
    except Exception as exc:
        logger.error("[rss] Erro ao interpretar feed RSS '%s' via feedparser: %s", target[:80], exc)
        return []


_SENTIMENT_FEMININE_MAP = {
    "Positivo": "Positiva",
    "Negativo": "Negativa",
    "Neutro": "Neutra",
}


def _extract_yfinance_news_fallback(ticker_yf: str, limit: int = 5) -> list[dict[str, Any]]:
    """Extrai notícias recentes diretamente de `yfinance.Ticker(ticker).news` (compatível com layouts antigos e novos)."""
    items_out: list[dict[str, Any]] = []
    try:
        import datetime as dt
        import yfinance as yf

        raw_news = yf.Ticker(ticker_yf).news or []
        for entry in raw_news:
            if not isinstance(entry, dict):
                continue
            content = entry.get("content") if isinstance(entry.get("content"), dict) else entry
            title = _clean_text(content.get("title") or entry.get("title"))
            if not title:
                continue

            link = ""
            canon = content.get("canonicalUrl") or content.get("clickThroughUrl")
            if isinstance(canon, dict):
                link = str(canon.get("url") or "").strip()
            if not link:
                link = str(entry.get("link") or content.get("link") or "").strip()

            provider = content.get("provider")
            if isinstance(provider, dict):
                source = _clean_text(provider.get("displayName")) or "Yahoo Finance"
            else:
                source = _clean_text(entry.get("publisher")) or "Yahoo Finance"

            pub_raw = content.get("pubDate") or entry.get("providerPublishTime")
            if isinstance(pub_raw, (int, float)):
                pub_str = dt.datetime.fromtimestamp(float(pub_raw), tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            else:
                pub_str = str(pub_raw or "").strip() or None

            summary = _clean_text(content.get("summary") or content.get("description"))[:320] or None
            items_out.append(
                {
                    "title": title,
                    "link": link,
                    "published": pub_str,
                    "summary": summary,
                    "source": source,
                }
            )
            if len(items_out) >= limit:
                break
    except Exception as exc:
        logger.warning("[nlp_sentiment] Fallback yfinance.news indisponível para %s: %s", ticker_yf, exc)
    return items_out


def fetch_and_score_asset_news(
    ticker: str,
    limit: int = 5,
    model_name: str = DEFAULT_FINBERT_MODEL,
) -> dict[str, Any]:
    """Busca as `limit` (padrão: 5) notícias mais recentes de um ativo (EUA ou Cripto) e classifica com `FinBERT`.

    Combina o feed RSS oficial por ticker (`feedparser`) com fallback automático para `yfinance.Ticker.news`,
    aplicando o `FinBERTSentimentAnalyzer` sobre cada manchete.
    """
    clean_tk = str(ticker or "").strip().upper()
    if not clean_tk:
        return {"status": "error", "error": "Ticker vazio.", "headlines": []}

    max_items = max(1, min(10, int(limit)))
    region = "US"
    lang = "en-US"

    # 1. Tenta feed RSS oficial do Yahoo Finance para o ativo
    rss_url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={clean_tk}&region={region}&lang={lang}"
    raw_items = fetch_latest_rss_headlines(rss_url, limit=max_items)

    # 2. Complementa/fallback com `yfinance.Ticker(clean_tk).news` caso o RSS traga menos que `max_items`
    seen_titles = {it["title"].lower() for it in raw_items if it.get("title")}
    if len(raw_items) < max_items:
        for yf_item in _extract_yfinance_news_fallback(clean_tk, limit=max_items):
            key = yf_item["title"].lower()
            if key not in seen_titles:
                seen_titles.add(key)
                raw_items.append(yf_item)
            if len(raw_items) >= max_items:
                break

    raw_items = raw_items[:max_items]
    scored_headlines: list[dict[str, Any]] = []
    counts = {"Positiva": 0, "Negativa": 0, "Neutra": 0}
    backend_used = "uninitialized"

    for item in raw_items:
        sent_res = analyze_headline_sentiment(item["title"], model_name=model_name)
        backend_used = sent_res.get("backend", backend_used)
        masc_label = sent_res.get("sentiment", "Neutro")
        fem_label = _SENTIMENT_FEMININE_MAP.get(masc_label, "Neutra")
        counts[fem_label] = counts.get(fem_label, 0) + 1

        scored_headlines.append(
            {
                "title": item["title"],
                "link": item.get("link") or "",
                "published": item.get("published"),
                "source": item.get("source") or "Mercado",
                "summary": item.get("summary"),
                "sentiment": fem_label,            # "Positiva" | "Negativa" | "Neutra"
                "sentiment_code": masc_label.lower(),  # "positivo" | "negativo" | "neutro"
                "confidence": sent_res.get("confidence", 0.0),
                "confidence_pct": sent_res.get("confidence_pct", 0.0),
                "scores": sent_res.get("scores", {}),
            }
        )

    if counts["Positiva"] > counts["Negativa"]:
        overall = "Positiva"
    elif counts["Negativa"] > counts["Positiva"]:
        overall = "Negativa"
    else:
        overall = "Neutra"

    return {
        "status": "ok",
        "ticker": clean_tk,
        "market": region,
        "sentiment_engine": backend_used,
        "count": len(scored_headlines),
        "summary": {
            "predominant_sentiment": overall,
            "positive_count": counts["Positiva"],
            "negative_count": counts["Negativa"],
            "neutral_count": counts["Neutra"],
        },
        "headlines": scored_headlines,
    }


__all__ = [
    "DEFAULT_FINBERT_MODEL",
    "DEFAULT_FINANCIAL_RSS_URL",
    "FinBERTSentimentAnalyzer",
    "analyze_headline_sentiment",
    "fetch_and_score_asset_news",
    "fetch_latest_rss_headlines",
]
