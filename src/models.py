"""Modelos de dados, Configurações de E-mail (Alertas vs. Suporte) e Motor de Alertas (`src/models.py`).

Arquitetura limpa sem Telegram nem SMS:
1. Notificações no Portal (`notificacoes_portal` — sino e central de avisos recentes).
2. Alertas por E-mail via SMTP (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `ALERTS_FROM_EMAIL`)
   com cabeçalho `Reply-To` apontando para o e-mail de suporte oficial (`SUPPORT_EMAIL`).
3. Regras customizadas por usuário (`user_alerts`) comparadas contra o estado anterior
   salvo em `market_alert_snapshots` para disparar somente em transições reais (sem spam).
"""

from __future__ import annotations

import html
import json
import logging
import math
import os
import re
import smtplib
from datetime import datetime, time as dt_time, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, model_validator

from src.database import get_db_connection, init_db

DEFAULT_SUPPORT_EMAIL = "suporte@coreassets.com.br"
DEFAULT_ALERTS_FROM_EMAIL = "coreassets@coreassets.com.br"
EMAIL_BASIC_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

VALID_TRIGGER_TYPES: dict[str, dict[str, Any]] = {
    "NOTA_SUBIU": {
        "label": "Nota aumentou / atingiu patamar",
        "requires_horizon": True,
        "default_horizon": "curto",
    },
    "NOTA_CAIU": {
        "label": "Nota diminuiu / caiu para patamar",
        "requires_horizon": True,
        "default_horizon": "curto",
    },
    "PRECO_SUBIU_PCT": {
        "label": "Preço subiu (%)",
        "requires_horizon": False,
        "default_horizon": None,
    },
    "PRECO_CAIU_PCT": {
        "label": "Preço caiu (%)",
        "requires_horizon": False,
        "default_horizon": None,
    },
    "PRECO_ALVO_ACIMA": {
        "label": "Preço atingiu / superou alvo",
        "requires_horizon": False,
        "default_horizon": None,
    },
    "PRECO_ALVO_ABAIXO": {
        "label": "Preço caiu até / abaixo do alvo",
        "requires_horizon": False,
        "default_horizon": None,
    },
    "RANKING_SUBIU_CURTO": {
        "label": "Subiu posições no Ranking (Curto Prazo)",
        "requires_horizon": False,
        "default_horizon": "curto",
    },
    "RANKING_SUBIU_LONGO": {
        "label": "Subiu posições no Ranking (Longo Prazo)",
        "requires_horizon": False,
        "default_horizon": "longo",
    },
    "ESGOTAMENTO_ACIMA": {
        "label": "Score de Esgotamento (Saída) acima de patamar",
        "requires_horizon": False,
        "default_horizon": None,
    },
}

VALID_HORIZONS = {"curto", "medio", "longo"}
HORIZON_LABELS = {
    "curto": "Curto Prazo",
    "medio": "Médio Prazo",
    "longo": "Longo Prazo",
}


# =============================================================================
# CONFIGURAÇÕES DE E-MAIL VIA VARIÁVEIS DE AMBIENTE (ALERTAS vs. SUPORTE)
# =============================================================================

def get_support_email() -> str:
    """Retorna o e-mail oficial de suporte (`SUPPORT_EMAIL`) com fallback seguro."""
    raw = (os.environ.get("SUPPORT_EMAIL") or "").strip()
    return raw if raw and "@" in raw else DEFAULT_SUPPORT_EMAIL


def get_smtp_config() -> dict[str, Any]:
    """Lê as variáveis de ambiente de disparo automático de alertas por SMTP (`SMTP_SERVER`/`SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`/`SMTP_PASS`)."""
    smtp_host = (os.environ.get("SMTP_SERVER") or os.environ.get("SMTP_HOST") or "").strip()
    raw_port = (os.environ.get("SMTP_PORT") or "587").strip()
    try:
        smtp_port = int(raw_port) if raw_port else 587
    except ValueError:
        smtp_port = 587
    smtp_user = (os.environ.get("SMTP_USER") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASSWORD") or os.environ.get("SMTP_PASS") or "").strip()
    alerts_from = (
        os.environ.get("ALERTS_FROM_EMAIL")
        or os.environ.get("SMTP_FROM")
        or smtp_user
        or DEFAULT_ALERTS_FROM_EMAIL
    ).strip()
    use_tls = (os.environ.get("SMTP_USE_TLS") or "1").strip() != "0"
    configured = bool(smtp_host and smtp_user and smtp_pass)
    return {
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_user": smtp_user,
        "smtp_pass": smtp_pass,
        "alerts_from_email": alerts_from or DEFAULT_ALERTS_FROM_EMAIL,
        "support_email": get_support_email(),
        "use_tls": use_tls,
        "configured": configured,
    }


def get_public_email_config() -> dict[str, Any]:
    """Configuração pública segura (sem credenciais) para o frontend consumir dinamicamente."""
    cfg = get_smtp_config()
    return {
        "support_email": cfg["support_email"],
        "alerts_from_email": cfg["alerts_from_email"],
        "smtp_configured": cfg["configured"],
    }


# =============================================================================
# MODELOS PYDANTIC (CONTRATOS DA API MULTI-TENANT)
# =============================================================================

class NotificationItem(BaseModel):
    id: int
    user_id: int
    alert_id: int | None = None
    ticker: str | None = None
    tipo_gatilho: str | None = None
    titulo: str | None = None
    mensagem: str
    lida: bool = False
    email_enviado: bool = False
    data: str


class NotificationMarkReadPayload(BaseModel):
    email: str = ""
    user_id: int | None = None
    notification_id: int | None = None
    mark_all: bool = False


class NotificationCreatePayload(BaseModel):
    email: str = ""
    user_id: int | None = None
    mensagem: str = Field(..., min_length=1, max_length=1000)
    ticker: str | None = None
    titulo: str | None = None
    tipo_gatilho: str | None = None


class NotificationPreferencesPayload(BaseModel):
    email: str = ""
    user_id: int | None = None
    notification_email: str | None = None
    email_alerts_enabled: bool | None = None


class UserAlertCreatePayload(BaseModel):
    email: str = ""
    user_id: int | None = None
    ticker: str = Field(..., min_length=1, max_length=24)
    tipo_gatilho: str
    horizonte: str | None = None
    valor_parametro: float


class UserAlertTogglePayload(BaseModel):
    email: str = ""
    user_id: int | None = None
    ativo: bool


# =============================================================================
# CONTRATOS DO MOTOR OFICIAL DE AVALIAÇÃO QUANTITATIVA (COREASSETS 5 PILARES)
# =============================================================================

AssetClassCode = Literal[
    "us_acoes",
    "sp500_indice",
    "cripto",
    "etfs_eua",
]

IndicatorStatusCode = Literal["available", "unavailable", "proxy"]
NormalizationMethodCode = Literal["linear", "band", "log"]
MetricDirectionCode = Literal["higher_is_better", "lower_is_better", "optimal_range"]
SmartMoneyStateCode = Literal["confirmed", "partial", "proxy", "unavailable"]
ConfidenceLevelCode = Literal["alta", "media", "baixa"]


def sanitize_json_numbers(obj: Any) -> Any:
    """Remove recursivamente NaN e Infinity convertendo-os para None para serialização JSON/FastAPI segura."""
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {str(k): sanitize_json_numbers(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json_numbers(v) for v in obj]
    return obj


class QuantSafeBaseModel(BaseModel):
    """Base Pydantic com sanitização automática de NaN/Infinity para compatibilidade estrita com FastAPI."""

    @model_validator(mode="before")
    @classmethod
    def _scrub_non_finite(cls, data: Any) -> Any:
        return sanitize_json_numbers(data)


class MetricProvenance(QuantSafeBaseModel):
    """Rastreabilidade de origem, período e data de referência por métrica observada."""

    value: float | None = None
    source_used: str = "unavailable"
    reference_date: str | None = None
    period: str | None = None
    is_proxy: bool = False


class NewsSignalsPayload(QuantSafeBaseModel):
    """Contrato desacoplado de entrada para o módulo de News Intelligence (Fonte 3 / Prompt B2)."""

    corporate_catalysts_score: float | None = None
    earnings_revisions_score: float | None = None
    regulatory_tech_news_score: float | None = None
    macro_news_score: float | None = None
    protocol_events_score: float | None = None
    etf_components_news_score: float | None = None
    etf_methodology_events_score: float | None = None
    headlines_analyzed: int = 0
    source_used: str | None = None
    reference_date: str | None = None
    summary_notes: list[str] = Field(default_factory=list)


class AssetCollectedData(QuantSafeBaseModel):
    """Pacote padronizado da camada de coleta híbrida (`fetch_asset_data`) para consumo offline pelo motor."""

    ticker: str
    resolved_symbol: str | None = None
    underlying_symbol: str | None = None
    asset_class: AssetClassCode
    instrument_subtype: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, float | None] = Field(default_factory=dict)
    metric_sources: dict[str, MetricProvenance] = Field(default_factory=dict)
    news_signals: NewsSignalsPayload | None = None
    history_points: int = 0
    reference_date: str | None = None
    as_of_date: str | None = None
    evaluated_at: str | None = None
    primary_price_source: str = "unavailable"
    primary_fundamentals_source: str = "unavailable"
    collection_status: Literal["ok", "partial", "unavailable", "error"] = "ok"
    warnings: list[str] = Field(default_factory=list)
    quant_snapshot: dict[str, Any] | None = None


class PillarIndicatorScore(QuantSafeBaseModel):
    """Resultado individual auditável de um indicador dentro de um dos cinco pilares."""

    id: str
    nome: str
    valor_bruto: float | None = None
    score_0_100: float | None = None
    peso_nominal: float = Field(default=33.3333, ge=0.0, le=100.0)
    peso_efetivo: float = Field(default=0.0, ge=0.0, le=100.0)
    status: IndicatorStatusCode
    benchmark_ref: str
    normalization_method: NormalizationMethodCode
    direction: MetricDirectionCode
    calibration_bounds: dict[str, float] = Field(default_factory=dict)
    source_used: str | None = None
    reference_date: str | None = None
    unit: str | None = None
    note: str | None = None


class PillarEvaluation(QuantSafeBaseModel):
    """Resultado consolidado de um pilar (F, V, S, C ou R) com pesos redistribuídos e explicação descritiva."""

    code: Literal["F", "V", "S", "C", "R"]
    name: str
    score: float | None = None
    peso_nominal: float = Field(default=0.0, ge=0.0, le=100.0)
    peso_efetivo: float = Field(default=0.0, ge=0.0, le=100.0)
    status: Literal["available", "partial", "proxy", "unavailable"]
    available_indicators_count: int = 0
    proxy_indicators_count: int = 0
    indicators: list[PillarIndicatorScore] = Field(default_factory=list)
    score_explanation: str


class BoomComponentDetail(QuantSafeBaseModel):
    """Subcomponente auditável do `boom_potential_score`."""

    id: str
    label: str
    score_0_100: float | None = None
    peso_nominal: float = Field(default=0.0, ge=0.0, le=100.0)
    peso_efetivo: float = Field(default=0.0, ge=0.0, le=100.0)
    status: IndicatorStatusCode
    rationale: str


class ScoringErrorDetail(QuantSafeBaseModel):
    """Erro estruturado para solicitações incompatíveis (ex: horizonte médio em criptoativos)."""

    code: str
    message: str
    allowed_horizons: list[str] = Field(default_factory=list)


class MethodologicalDisclosures(QuantSafeBaseModel):
    """Declarações obrigatórias de integridade metodológica e conformidade regulatória SEC."""

    weights_hypothesis_notice: str
    boom_experimental_notice: str
    no_future_guarantee_notice: str
    backtester_separation_notice: str
    regulatory_compliance_notice: str


class PillarScoringResult(QuantSafeBaseModel):
    """Contrato oficial de saída do motor quantitativo `compute_pillar_scores`."""

    ticker: str
    asset_class: AssetClassCode
    instrument_subtype: str | None = None
    horizon: str
    horizon_label: str
    status: Literal["ok", "error"] = "ok"
    error: ScoringErrorDetail | None = None
    opportunity_score: float | None = None
    boom_potential_score: float | None = None
    boom_potential_components: list[BoomComponentDetail] = Field(default_factory=list)
    security_score: float | None = None
    pillars: dict[str, PillarEvaluation] = Field(default_factory=dict)
    smart_money_state: SmartMoneyStateCode = "unavailable"
    proxy_used: bool = False
    proxy_description: str | None = None
    smart_money_metadata: dict[str, Any] = Field(default_factory=dict)
    data_coverage_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    data_freshness_score: float = Field(default=0.0, ge=0.0, le=100.0)
    source_reliability_score: float = Field(default=0.0, ge=0.0, le=100.0)
    historical_depth_score: float = Field(default=0.0, ge=0.0, le=100.0)
    confidence_score: float = Field(default=0.0, ge=0.0, le=100.0)
    confidence_level: ConfidenceLevelCode = "baixa"
    positive_factors: list[str] = Field(default_factory=list)
    negative_factors: list[str] = Field(default_factory=list)
    unavailable_factors: list[str] = Field(default_factory=list)
    evaluated_at: str
    methodology_version: str = "1.0.0"
    weights_version: str = "1.0.0"
    methodological_disclosures: MethodologicalDisclosures
    sources_summary: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


# =============================================================================
# CACHE INTELIGENTE PERSISTENTE, MEMÓRIA TRANSPARENTE & TIMER DE ATUALIZAÇÃO
# =============================================================================

_quant_cache_logger = logging.getLogger("coreassets.quant_cache")

INDIVIDUAL_CACHE_TTL_SECONDS = 1800  # 30 minutos para análise individual
RADAR_CACHE_TTL_SECONDS = 3600       # 60 minutos para Top 10 / Daily Radar
BRT_TIMEZONE_NAME = "America/Sao_Paulo"
EXCHANGE_OPEN_TIME = dt_time(9, 30, 0)
EXCHANGE_CLOSE_TIME = dt_time(18, 30, 0)

_PROHIBITED_TECH_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\byfdataexception\b"), "instabilidade temporária na fonte de mercado"),
    (re.compile(r"(?i)yfdataexception"), "instabilidade_fonte_externa"),
    (re.compile(r"(?i)\byfinance\b"), "provedor público de mercado"),
    (re.compile(r"(?i)yfinance"), "provedor_mercado"),
    (re.compile(r"(?i)\bsqlite3?\b"), "armazenamento persistente"),
    (re.compile(r"(?i)sqlite3?"), "persistencia_dados"),
)

_SEC_IMPERATIVE_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\brecomendamos\s+(a\s+)?(compra|venda|entrada|sa[ií]da|aloca[cç][aã]o)\b"), "observa-se leitura quantitativa descritiva"),
    (re.compile(r"(?i)\brecomenda[cç][aã]o\s+de\s+(compra|venda|investimento)\b"), "classificação quantitativa descritiva"),
    (re.compile(r"(?i)\bforte\s+compra\b"), "pontuação quantitativa elevada"),
    (re.compile(r"(?i)\bforte\s+venda\b"), "sinal estatístico de cautela"),
    (re.compile(r"(?i)\bstrong[_\s-]?buy\b"), "consenso_positivo"),
    (re.compile(r"(?i)\bstrong[_\s-]?sell\b"), "consenso_cauteloso"),
    (re.compile(r"(?i)\bcompre\s+agora\b"), "faixa de desconto estatístico observado"),
    (re.compile(r"(?i)\bvenda\s+agora\b"), "faixa de esticamento estatístico observado"),
    (re.compile(r"(?i)\b(compre|invista|acumule|aloque)\b"), "acompanhamento analítico"),
    (re.compile(r"(?i)\bvenda\b"), "realização/esticamento"),
    (re.compile(r"(?i)\bsugerimos\b"), "destaca-se na leitura"),
    (re.compile(r"(?i)\bgarantia\s+de\s+(lucro|retorno)\b"), "dispersão histórica sem garantia futura"),
)


class TransparentMemoryBlock(QuantSafeBaseModel):
    """Memória Transparente auditável e 100% aderente às diretrizes SEC ('One Never')."""

    a_favor: list[str] = Field(default_factory=list, min_length=4, max_length=5)
    riscos_premissas: list[str] = Field(default_factory=list, min_length=3, max_length=4)


class RefreshMetadata(QuantSafeBaseModel):
    """Metadados padronizados de timer de atualização e status de pregão para o Frontend."""

    last_updated_at: str
    next_refresh_at: str
    seconds_until_next_refresh: int = Field(default=0, ge=0)
    market_status: Literal["open", "after_hours"]


def get_brt_timezone() -> Any:
    """Retorna `ZoneInfo('America/Sao_Paulo')` com fallback seguro UTC-3."""
    try:
        return ZoneInfo(BRT_TIMEZONE_NAME)
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=-3))


def scrub_prohibited_technical_terms(text: str) -> str:
    """Remove referências internas proibidas (`yfinance`, `YFDataException`, `SQLite`) de qualquer string."""
    if not text:
        return text
    cleaned = str(text)
    for pattern, replacement in _PROHIBITED_TECH_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def enforce_sec_compliance(text: str) -> str:
    """Garante linguagem 100% descritiva e neutra (Regra 'One Never', zero verbos imperativos) e sem termos técnicos proibidos."""
    if not text:
        return ""
    cleaned = scrub_prohibited_technical_terms(str(text)).strip()
    for pattern, replacement in _SEC_IMPERATIVE_REPLACEMENTS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitize_public_api_payload(obj: Any) -> Any:
    """Sanitiza recursivamente NaN/Infinity para None e remove termos técnicos proibidos em chaves e valores."""
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, str):
        return scrub_prohibited_technical_terms(obj)
    if isinstance(obj, dict):
        return {
            scrub_prohibited_technical_terms(str(k)): sanitize_public_api_payload(v)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [sanitize_public_api_payload(v) for v in obj]
    return obj


def normalize_horizon_param(raw_horizon: str | None, *, default: str = "curto") -> str:
    """Normaliza parâmetro de horizonte (`curto`, `medio`, `longo` e aliases legados `*_prazo`)."""
    if raw_horizon is None or not str(raw_horizon).strip():
        return default
    h = str(raw_horizon).strip().lower()
    mapping = {
        "curto": "curto",
        "curto_prazo": "curto",
        "short": "curto",
        "medio": "medio",
        "médio": "medio",
        "medio_prazo": "medio",
        "médio_prazo": "medio",
        "medium": "medio",
        "longo": "longo",
        "longo_prazo": "longo",
        "long": "longo",
    }
    if h not in mapping:
        raise ValueError("Horizonte inválido. Valores aceitos: 'curto', 'medio' ou 'longo'.")
    return mapping[h]


def _parse_iso_datetime(raw_ts: str | datetime | None, *, fallback_dt: datetime) -> datetime:
    if isinstance(raw_ts, datetime):
        return raw_ts if raw_ts.tzinfo is not None else raw_ts.replace(tzinfo=timezone.utc)
    if isinstance(raw_ts, str) and raw_ts.strip():
        txt = raw_ts.strip()
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(txt)
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return fallback_dt
    return fallback_dt


def is_exchange_trading_hours(now_dt: datetime | None = None) -> bool:
    """Retorna True em dias úteis (segunda a sexta) entre 09:30 e 18:30 no horário de Brasília."""
    brt = get_brt_timezone()
    ref = (now_dt or datetime.now(brt)).astimezone(brt)
    if ref.weekday() >= 5:
        return False
    current_t = ref.time()
    return EXCHANGE_OPEN_TIME <= current_t <= EXCHANGE_CLOSE_TIME


def compute_next_exchange_open_brt(now_dt: datetime | None = None) -> datetime:
    """Retorna o próximo dia útil às 09:30:00 no fuso `America/Sao_Paulo`."""
    brt = get_brt_timezone()
    ref = (now_dt or datetime.now(brt)).astimezone(brt)
    candidate = ref.replace(hour=9, minute=30, second=0, microsecond=0)
    if ref.weekday() >= 5 or ref >= candidate:
        candidate += timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


def build_refresh_metadata(
    *,
    last_updated_at: str | datetime | None,
    ttl_seconds: int,
    is_crypto_asset: bool,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Constrói `refresh_metadata` consistente com pregão EUA (09:30–18:30 BRT) e Cripto 24/7."""
    brt = get_brt_timezone()
    now_brt = (now_dt or datetime.now(brt)).astimezone(brt)
    last_dt = _parse_iso_datetime(last_updated_at, fallback_dt=now_brt).astimezone(brt)

    if is_crypto_asset:
        market_status: Literal["open", "after_hours"] = "open"
        next_dt = last_dt + timedelta(seconds=max(1, int(ttl_seconds)))
    else:
        if is_exchange_trading_hours(now_brt):
            market_status = "open"
            next_dt = last_dt + timedelta(seconds=max(1, int(ttl_seconds)))
        else:
            market_status = "after_hours"
            next_dt = compute_next_exchange_open_brt(now_brt)

    remaining = max(0, int((next_dt - now_brt).total_seconds()))
    meta = RefreshMetadata(
        last_updated_at=last_dt.isoformat(),
        next_refresh_at=next_dt.isoformat(),
        seconds_until_next_refresh=remaining,
        market_status=market_status,
    )
    return meta.model_dump()


def log_quant_collection_event(
    ticker: str,
    *,
    data_coverage_pct: float | None = None,
    failure_reason: str | None = None,
) -> None:
    """Registra log simples sempre que `data_coverage_pct < 50%` ou ocorrer falha de coleta externa."""
    clean_tk = str(ticker or "").strip().upper()
    if failure_reason:
        safe_reason = scrub_prohibited_technical_terms(failure_reason)
        msg = f"[QuantCache] Falha de coleta para {clean_tk}: {safe_reason}"
        _quant_cache_logger.warning(msg)
        print(msg)
    if data_coverage_pct is not None and float(data_coverage_pct) < 50.0:
        msg = f"[QuantCache] Cobertura de dados reduzida para {clean_tk}: {float(data_coverage_pct):.1f}% (< 50%)."
        _quant_cache_logger.warning(msg)
        print(msg)


def build_transparent_memory(pillar_result: PillarScoringResult | dict[str, Any]) -> dict[str, list[str]]:
    """Extrai 4 a 5 pontos objetivos `a_favor` e 3 a 4 pontos `riscos_premissas` 100% compatíveis com SEC."""
    res = (
        pillar_result
        if isinstance(pillar_result, PillarScoringResult)
        else PillarScoringResult.model_validate(pillar_result)
    )

    a_favor: list[str] = []
    seen_pos: set[str] = set()

    def _add_pos(item: str) -> None:
        cleaned = enforce_sec_compliance(item)
        if not cleaned:
            return
        key = cleaned.lower()
        if key not in seen_pos:
            seen_pos.add(key)
            a_favor.append(cleaned)

    for pf in res.positive_factors:
        _add_pos(pf)
        if len(a_favor) >= 5:
            break

    # Complementa com os pilares mais fortes ordenados por pontuação
    ranked_pillars = sorted(
        [p for p in res.pillars.values() if p.score is not None],
        key=lambda x: float(x.score or 0.0),
        reverse=True,
    )
    for pil in ranked_pillars:
        if len(a_favor) >= 5:
            break
        _add_pos(
            f"Pilar {pil.name} ({pil.code}): leitura quantitativa em {float(pil.score):.1f}/100 "
            f"com {pil.available_indicators_count} indicador(es) observado(s)."
        )

    # Garante mínimo estrito de 4 pontos objetivos em `a_favor`
    opp_str = f"{float(res.opportunity_score):.1f}/100" if res.opportunity_score is not None else "em apuração"
    sec_str = f"{float(res.security_score):.1f}/100" if res.security_score is not None else "em apuração"
    boom_str = f"{float(res.boom_potential_score):.1f}/100" if res.boom_potential_score is not None else "0.0/100"
    fallback_positives = [
        f"Score de Oportunidade consolidado em {opp_str} no horizonte {res.horizon_label}.",
        f"Índice de Segurança estrutural aferido em {sec_str} segundo métricas de balanço e volatilidade.",
        f"Potencial de Assimetria (Boom Score experimental) mensurado em {boom_str}.",
        f"Cobertura auditável de dados em {float(res.data_coverage_pct):.1f}% com nível de confiança {res.confidence_level}.",
        f" Metodologia multicritério versão {res.methodology_version} aplicada com redistribuição proporcional de pesos.".strip(),
    ]
    for fb in fallback_positives:
        if len(a_favor) >= 4:
            break
        _add_pos(fb)

    riscos: list[str] = []
    seen_neg: set[str] = set()

    def _add_neg(item: str) -> None:
        cleaned = enforce_sec_compliance(item)
        if not cleaned:
            return
        key = cleaned.lower()
        if key not in seen_neg:
            seen_neg.add(key)
            riscos.append(cleaned)

    for nf in res.negative_factors:
        _add_neg(nf)
        if len(riscos) >= 4:
            break

    risk_pillar = res.pillars.get("R")
    if len(riscos) < 4 and risk_pillar is not None and risk_pillar.score is not None and risk_pillar.score < 60.0:
        _add_neg(
            f"Alerta de risco estrutural: Pilar {risk_pillar.name} ({risk_pillar.code}) pontuado em "
            f"{float(risk_pillar.score):.1f}/100, exigindo atenção à volatilidade e drawdown."
        )

    if len(riscos) < 4 and res.data_coverage_pct < 70.0:
        _add_neg(
            f"Cobertura parcial de indicadores ({float(res.data_coverage_pct):.1f}%): pesos redistribuídos "
            "automaticamente entre métricas públicas disponíveis."
        )

    if len(riscos) < 4 and res.proxy_used and res.proxy_description:
        _add_neg(f"Uso de proxy quantitativo declarado: {res.proxy_description}")

    for uf in res.unavailable_factors:
        if len(riscos) >= 4:
            break
        clean_uf = re.sub(r"^\[[^\]]+\]\s*", "", str(uf)).strip()
        _add_neg(f"Métrica não disponível na coleta atual (peso redistribuído): {clean_uf}.")

    for warn_item in res.warnings:
        if len(riscos) >= 4:
            break
        _add_neg(warn_item)

    fallback_risks = [
        "Premissa metodológica: pontuações refletem dados históricos e públicos, sem garantia de rentabilidade futura.",
        "Exposição natural a oscilações macroeconômicas, liquidez diária e revisões periódicas de resultados.",
        "Modelo quantitativo descritivo (conformidade SEC): resultados não configuram aconselhamento financeiro.",
        "Pesos dos pilares representam hipóteses analíticas sujeitas a calibração empírica por classe de ativo.",
    ]
    for fbr in fallback_risks:
        if len(riscos) >= 3:
            break
        _add_neg(fbr)

    block = TransparentMemoryBlock(
        a_favor=a_favor[:5],
        riscos_premissas=riscos[:4],
    )
    return block.model_dump()


def ensure_asset_analysis_cache_table(db_path: Path | None = None) -> None:
    """Garante a existência da tabela persistente `asset_analysis_cache` no banco configurado."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS asset_analysis_cache (
                ticker TEXT NOT NULL,
                horizon TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                data_source TEXT NOT NULL DEFAULT 'hybrid',
                data_coverage_pct REAL NOT NULL DEFAULT 0.0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (ticker, horizon)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_asset_analysis_cache_updated
            ON asset_analysis_cache (updated_at)
            """
        )


def get_asset_analysis_cache(
    ticker: str,
    horizon: str,
    *,
    ttl_seconds: int = INDIVIDUAL_CACHE_TTL_SECONDS,
    allow_stale: bool = False,
    now_dt: datetime | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Recupera análise persistida de `asset_analysis_cache` respeitando TTL (ou `allow_stale=True` para fallback)."""
    clean_ticker = str(ticker or "").strip().upper()
    clean_horizon = str(horizon or "curto").strip().lower()
    if not clean_ticker:
        return None

    ensure_asset_analysis_cache_table(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT ticker, horizon, payload_json, data_source, data_coverage_pct, updated_at
            FROM asset_analysis_cache
            WHERE UPPER(ticker) = ? AND LOWER(horizon) = ?
            """,
            (clean_ticker, clean_horizon),
        ).fetchone()

    if not row:
        return None

    ref_now = now_dt if now_dt is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    updated_at_str = str(row["updated_at"] or "")
    updated_dt = _parse_iso_datetime(updated_at_str, fallback_dt=ref_now)
    age_seconds = max(0.0, (ref_now - updated_dt).total_seconds())
    is_fresh = age_seconds < float(ttl_seconds)

    if not is_fresh and not allow_stale:
        return None

    try:
        raw_payload = json.loads(str(row["payload_json"]))
    except Exception:
        return None

    return {
        "ticker": str(row["ticker"]).upper(),
        "horizon": str(row["horizon"]).lower(),
        "payload": sanitize_public_api_payload(raw_payload),
        "data_source": scrub_prohibited_technical_terms(str(row["data_source"] or "hybrid")),
        "data_coverage_pct": float(row["data_coverage_pct"] or 0.0),
        "updated_at": updated_dt.isoformat(),
        "age_seconds": round(age_seconds, 2),
        "is_fresh": is_fresh,
    }


def upsert_asset_analysis_cache(
    ticker: str,
    horizon: str,
    payload: dict[str, Any],
    *,
    data_source: str = "hybrid",
    data_coverage_pct: float = 0.0,
    updated_at: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Salva ou atualiza registro em `asset_analysis_cache` com payload sanitizado sem NaN/Infinity."""
    clean_ticker = str(ticker or "").strip().upper()
    clean_horizon = str(horizon or "curto").strip().lower()
    safe_cov = float(data_coverage_pct or 0.0)
    if math.isnan(safe_cov) or math.isinf(safe_cov):
        safe_cov = 0.0
    safe_cov = round(max(0.0, min(100.0, safe_cov)), 2)
    safe_source = scrub_prohibited_technical_terms(str(data_source or "hybrid"))
    ts_iso = updated_at or datetime.now(get_brt_timezone()).isoformat()

    clean_payload = sanitize_public_api_payload(payload)
    serialized = json.dumps(clean_payload, ensure_ascii=False, allow_nan=False)

    if not clean_ticker.startswith("__RADAR_") and safe_cov < 50.0:
        log_quant_collection_event(clean_ticker, data_coverage_pct=safe_cov)

    ensure_asset_analysis_cache_table(db_path)
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO asset_analysis_cache
                (ticker, horizon, payload_json, data_source, data_coverage_pct, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker, horizon) DO UPDATE SET
                payload_json = excluded.payload_json,
                data_source = excluded.data_source,
                data_coverage_pct = excluded.data_coverage_pct,
                updated_at = excluded.updated_at
            """,
            (clean_ticker, clean_horizon, serialized, safe_source, safe_cov, ts_iso),
        )

    return {
        "ticker": clean_ticker,
        "horizon": clean_horizon,
        "data_source": safe_source,
        "data_coverage_pct": safe_cov,
        "updated_at": ts_iso,
    }


# =============================================================================
# WATCHLIST PESSOAL POR USUÁRIO (`user_id` + `ticker` + `data_adicao`)
# =============================================================================

def resolve_authenticated_user(
    *,
    email: str | None = None,
    user_id: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve e valida o usuário real na tabela `users` por `user_id` ou `email` normalizado."""
    if user_id is not None:
        user = get_user_by_id(int(user_id), db_path=db_path)
        if user:
            if email and str(email).strip().lower() != str(user["email"]).strip().lower():
                return None
            return user
    if email:
        return get_user_by_email(email, db_path=db_path)
    return None


def get_user_watchlist(
    user_id: int,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Carrega diretamente do SQLite todos os ativos salvos para o `user_id` (sem cache volátil)."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, ticker, COALESCE(data_adicao, created_at) AS data_adicao
            FROM user_watchlist
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (int(user_id),),
        ).fetchall()

    items = [
        {
            "id": int(r["id"]),
            "user_id": int(r["user_id"]),
            "ticker": str(r["ticker"]).strip().upper(),
            "data_adicao": str(r["data_adicao"] or ""),
        }
        for r in rows
        if r and r["ticker"]
    ]
    tickers = [it["ticker"] for it in items]
    return {"user_id": int(user_id), "tickers": tickers, "items": items}


def mutate_user_watchlist(
    user_id: int,
    user_email: str,
    ticker: str,
    *,
    action: str = "toggle",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Adiciona, remove ou alterna um ticker na `user_watchlist` vinculado estritamente ao `user_id`."""
    init_db(db_path)
    clean_email = str(user_email or "").strip().lower()
    clean_ticker = str(ticker or "").strip().upper()
    act = str(action or "toggle").strip().lower()
    now_iso = datetime.now(timezone.utc).isoformat()
    saved = False

    with get_db_connection(db_path) as conn:
        exists = conn.execute(
            "SELECT id FROM user_watchlist WHERE user_id = ? AND UPPER(ticker) = ?",
            (int(user_id), clean_ticker),
        ).fetchone()

        if act == "remove" or (act == "toggle" and exists):
            conn.execute(
                "DELETE FROM user_watchlist WHERE user_id = ? AND UPPER(ticker) = ?",
                (int(user_id), clean_ticker),
            )
            saved = False
        else:
            conn.execute(
                """
                INSERT OR IGNORE INTO user_watchlist (user_id, user_email, ticker, data_adicao)
                VALUES (?, ?, ?, ?)
                """,
                (int(user_id), clean_email, clean_ticker, now_iso),
            )
            saved = True

    wl = get_user_watchlist(int(user_id), db_path=db_path)
    return {
        "user_id": int(user_id),
        "email": clean_email,
        "ticker": clean_ticker,
        "saved": saved,
        "tickers": wl["tickers"],
        "items": wl["items"],
    }


# =============================================================================
# HELPERS DE USUÁRIO & PREFERÊNCIAS DE E-MAIL DE RECEBIMENTO
# =============================================================================

def _row_to_user_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    account_email = str(d.get("email") or "").strip().lower()
    notif_email = str(d.get("notification_email") or "").strip().lower() or account_email
    d["email"] = account_email
    d["notification_email"] = notif_email
    d["email_alerts_enabled"] = bool(d.get("email_alerts_enabled", 1))
    return d


def get_user_by_email(email: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """Busca o registro completo do usuário (tenant) por e-mail normalizado."""
    clean_email = str(email or "").strip().lower()
    if not clean_email:
        return None
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, email, notification_email, email_alerts_enabled, created_at
            FROM users
            WHERE LOWER(email) = ?
            """,
            (clean_email,),
        ).fetchone()
    return _row_to_user_dict(row) if row else None


def get_user_by_id(user_id: int, db_path: Path | None = None) -> dict[str, Any] | None:
    """Busca o registro completo do usuário (tenant) por ID."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, email, notification_email, email_alerts_enabled, created_at
            FROM users
            WHERE id = ?
            """,
            (int(user_id),),
        ).fetchone()
    return _row_to_user_dict(row) if row else None


def update_user_notification_preferences(
    user_id: int,
    *,
    notification_email: str | None = None,
    email_alerts_enabled: bool | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Atualiza o e-mail de recebimento de alertas e o flag de envio SMTP do usuário."""
    user = get_user_by_id(int(user_id), db_path=db_path)
    if not user:
        return None

    new_notif_email = user["notification_email"]
    if notification_email is not None:
        cleaned = str(notification_email).strip().lower()
        if not cleaned:
            new_notif_email = user["email"]
        elif not EMAIL_BASIC_RE.match(cleaned):
            raise ValueError("Informe um endereço de e-mail válido para recebimento de alertas.")
        else:
            new_notif_email = cleaned

    new_email_flag = (
        int(bool(email_alerts_enabled))
        if email_alerts_enabled is not None
        else int(bool(user.get("email_alerts_enabled", True)))
    )

    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE users
            SET notification_email = ?, email_alerts_enabled = ?
            WHERE id = ?
            """,
            (new_notif_email, new_email_flag, int(user["id"])),
        )

    return {
        "user_id": int(user["id"]),
        "email": user["email"],
        "notification_email": new_notif_email,
        "email_alerts_enabled": bool(new_email_flag),
    }


# =============================================================================
# REGRAS CUSTOMIZADAS DE ALERTA (`user_alerts`)
# =============================================================================

def _normalize_alert_ticker(raw_ticker: str) -> str:
    clean = str(raw_ticker or "").strip().upper().replace(" ", "")
    if clean in ("WATCHLIST", "MINHA_WATCHLIST", "ALL_WATCHLIST", "*WATCHLIST"):
        return "WATCHLIST"
    if clean in ("RANKING", "RANKING_GERAL", "TOP10", "ALL_RANKING"):
        return "RANKING"
    return clean


def _normalize_horizon(tipo_gatilho: str, raw_horizon: str | None) -> str | None:
    if tipo_gatilho == "RANKING_SUBIU_CURTO":
        return "curto"
    if tipo_gatilho == "RANKING_SUBIU_LONGO":
        return "longo"
    if tipo_gatilho in ("PRECO_SUBIU_PCT", "PRECO_CAIU_PCT", "PRECO_ALVO_ACIMA", "PRECO_ALVO_ABAIXO"):
        return None
    h = str(raw_horizon or "").strip().lower()
    if h in ("curto_prazo", "curto"):
        return "curto"
    if h in ("medio_prazo", "medio", "médio"):
        return "medio"
    if h in ("longo_prazo", "longo"):
        return "longo"
    return VALID_TRIGGER_TYPES[tipo_gatilho]["default_horizon"]


def _format_alert_row(row: Any) -> dict[str, Any]:
    tipo = str(row["tipo_gatilho"]).upper()
    horizonte = row["horizonte"]
    meta = VALID_TRIGGER_TYPES.get(tipo, {"label": tipo})
    return {
        "id": int(row["id"]),
        "user_id": int(row["user_id"]),
        "ticker": str(row["ticker"]).upper(),
        "tipo_gatilho": tipo,
        "tipo_label": meta["label"],
        "horizonte": horizonte,
        "horizonte_label": HORIZON_LABELS.get(str(horizonte or "").lower(), "—"),
        "valor_parametro": float(row["valor_parametro"]),
        "ativo": bool(row["ativo"]),
        "ultimo_disparo_em": row["ultimo_disparo_em"],
        "created_at": str(row["created_at"] or ""),
    }


def create_user_alert(
    user_id: int,
    *,
    ticker: str,
    tipo_gatilho: str,
    valor_parametro: float,
    horizonte: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Cria uma nova regra customizada em `user_alerts` vinculada ao `user_id`."""
    init_db(db_path)
    clean_ticker = _normalize_alert_ticker(ticker)
    if not clean_ticker or len(clean_ticker) > 24:
        raise ValueError("Informe um ticker válido (ex: AAPL, NVDA, BTC-USD) ou escolha WATCHLIST / RANKING.")

    clean_tipo = str(tipo_gatilho or "").strip().upper()
    if clean_tipo not in VALID_TRIGGER_TYPES:
        raise ValueError(f"Tipo de gatilho inválido: {clean_tipo}.")

    try:
        param_val = float(valor_parametro)
    except (TypeError, ValueError) as exc:
        raise ValueError("Valor do parâmetro inválido.") from exc

    if param_val <= 0:
        raise ValueError("O valor do parâmetro deve ser maior que zero.")
    if clean_tipo in ("NOTA_SUBIU", "NOTA_CAIU") and param_val > 100:
        raise ValueError("Para alertas de nota, informe um valor entre 1 e 100.")

    norm_horizon = _normalize_horizon(clean_tipo, horizonte)
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO user_alerts (user_id, ticker, tipo_gatilho, horizonte, valor_parametro, ativo, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (int(user_id), clean_ticker, clean_tipo, norm_horizon, param_val, now_iso),
        )
        new_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM user_alerts WHERE id = ?", (new_id,)).fetchone()

    return _format_alert_row(row)


def list_user_alerts(user_id: int, *, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Lista todas as regras de alerta configuradas por um usuário."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM user_alerts
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (int(user_id),),
        ).fetchall()
    return [_format_alert_row(r) for r in rows]


def toggle_user_alert(
    user_id: int,
    alert_id: int,
    *,
    ativo: bool,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Ativa ou pausa uma regra de alerta do usuário sem excluí-la."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            "UPDATE user_alerts SET ativo = ? WHERE id = ? AND user_id = ?",
            (1 if ativo else 0, int(alert_id), int(user_id)),
        )
        if not cur.rowcount:
            return None
        row = conn.execute("SELECT * FROM user_alerts WHERE id = ? AND user_id = ?", (int(alert_id), int(user_id))).fetchone()
    return _format_alert_row(row) if row else None


def delete_user_alert(
    user_id: int,
    alert_id: int,
    *,
    db_path: Path | None = None,
) -> bool:
    """Exclui permanentemente uma regra de alerta pertencente ao usuário."""
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM user_alerts WHERE id = ? AND user_id = ?",
            (int(alert_id), int(user_id)),
        )
    return bool(cur.rowcount)


# =============================================================================
# CANAL 1: NOTIFICAÇÕES NO PORTAL (`notificacoes_portal` — SINO & HISTÓRICO)
# =============================================================================

def create_in_app_notification(
    user_id: int,
    mensagem: str,
    *,
    ticker: str | None = None,
    titulo: str | None = None,
    tipo_gatilho: str | None = None,
    alert_id: int | None = None,
    email_enviado: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Registra uma notificação na tabela `notificacoes_portal` isolada pelo `user_id`."""
    init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_ticker = str(ticker).strip().upper() if ticker else None
    clean_titulo = str(titulo).strip() if titulo else None
    clean_tipo = str(tipo_gatilho).strip().upper() if tipo_gatilho else None
    clean_msg = str(mensagem or "").strip()

    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO notificacoes_portal
                (user_id, alert_id, ticker, tipo_gatilho, titulo, mensagem, lida, email_enviado, data)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                int(user_id),
                int(alert_id) if alert_id is not None else None,
                clean_ticker,
                clean_tipo,
                clean_titulo,
                clean_msg,
                1 if email_enviado else 0,
                now_iso,
            ),
        )
        notif_id = int(cur.lastrowid)

    return NotificationItem(
        id=notif_id,
        user_id=int(user_id),
        alert_id=int(alert_id) if alert_id is not None else None,
        ticker=clean_ticker,
        tipo_gatilho=clean_tipo,
        titulo=clean_titulo,
        mensagem=clean_msg,
        lida=False,
        email_enviado=bool(email_enviado),
        data=now_iso,
    ).model_dump()


def list_user_notifications(
    user_id: int,
    *,
    unread_only: bool = False,
    limit: int = 30,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Retorna notificações do portal (`notificacoes_portal`) + contador de não lidas."""
    init_db(db_path)
    safe_limit = max(1, min(100, int(limit)))

    with get_db_connection(db_path) as conn:
        unread_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notificacoes_portal WHERE user_id = ? AND lida = 0",
            (int(user_id),),
        ).fetchone()
        unread_count = int(unread_row["cnt"]) if unread_row else 0

        if unread_only:
            rows = conn.execute(
                """
                SELECT id, user_id, alert_id, ticker, tipo_gatilho, titulo, mensagem, lida, email_enviado, data
                FROM notificacoes_portal
                WHERE user_id = ? AND lida = 0
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(user_id), safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, user_id, alert_id, ticker, tipo_gatilho, titulo, mensagem, lida, email_enviado, data
                FROM notificacoes_portal
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(user_id), safe_limit),
            ).fetchall()

    items = [
        NotificationItem(
            id=int(r["id"]),
            user_id=int(r["user_id"]),
            alert_id=int(r["alert_id"]) if r["alert_id"] is not None else None,
            ticker=r["ticker"],
            tipo_gatilho=r["tipo_gatilho"],
            titulo=r["titulo"],
            mensagem=r["mensagem"],
            lida=bool(r["lida"]),
            email_enviado=bool(r["email_enviado"]),
            data=str(r["data"]),
        ).model_dump()
        for r in rows
    ]
    return {
        "user_id": int(user_id),
        "unread_count": unread_count,
        "notifications": items,
    }


def mark_notifications_read(
    user_id: int,
    *,
    notification_id: int | None = None,
    mark_all: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Marca uma notificação específica ou todas como lidas (`lida = 1`) respeitando isolamento de tenant."""
    init_db(db_path)
    updated = 0
    with get_db_connection(db_path) as conn:
        if mark_all:
            cur = conn.execute(
                "UPDATE notificacoes_portal SET lida = 1 WHERE user_id = ? AND lida = 0",
                (int(user_id),),
            )
            updated = int(cur.rowcount or 0)
        elif notification_id is not None:
            cur = conn.execute(
                "UPDATE notificacoes_portal SET lida = 1 WHERE id = ? AND user_id = ?",
                (int(notification_id), int(user_id)),
            )
            updated = int(cur.rowcount or 0)

        unread_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notificacoes_portal WHERE user_id = ? AND lida = 0",
            (int(user_id),),
        ).fetchone()
        unread_count = int(unread_row["cnt"]) if unread_row else 0

    return {
        "user_id": int(user_id),
        "updated_count": updated,
        "unread_count": unread_count,
    }


# =============================================================================
# CANAL 2: DISPARO DE ALERTAS POR E-MAIL VIA SMTP (`ALERTS_FROM_EMAIL` + `Reply-To: SUPPORT_EMAIL`)
# =============================================================================

def build_alert_email_html(
    *,
    title: str,
    ticker: str,
    message: str,
    support_email: str,
) -> str:
    """Gera corpo HTML limpo em tema escuro institucional para alertas do CoreAssets."""
    safe_title = html.escape(title)
    safe_ticker = html.escape(ticker)
    safe_msg = html.escape(message).replace("\n", "<br/>")
    safe_support = html.escape(support_email)
    return f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background:#0B1120; color:#F1F5F9; padding:24px;">
      <div style="max-width:580px; margin:0 auto; background:#0A192F; border:1px solid #1E293B; border-radius:6px; overflow:hidden;">
        <div style="background:#070E1C; border-bottom:1px solid #1E293B; padding:16px 20px;">
          <span style="display:inline-block; background:#2563EB; color:#FFFFFF; font-size:11px; font-weight:700; padding:3px 8px; border-radius:4px; letter-spacing:0.06em;">COREASSETS</span>
          <span style="display:inline-block; margin-left:8px; color:#06B6D4; font-size:12px; font-weight:700;">{safe_ticker}</span>
        </div>
        <div style="padding:20px;">
          <h2 style="margin:0 0 10px; font-size:18px; color:#F1F5F9;">{safe_title}</h2>
          <p style="margin:0 0 16px; font-size:14px; line-height:1.6; color:#CBD5E1;">{safe_msg}</p>
          <div style="border-top:1px solid #1E293B; padding-top:12px; font-size:12px; color:#94A3B8;">
            Aviso Educacional: este alerta é estritamente informativo e não constitui recomendação de compra ou venda.<br/>
            Dúvidas ou problemas? Responda este e-mail ou fale com nosso suporte:
            <a href="mailto:{safe_support}" style="color:#06B6D4; text-decoration:none;">{safe_support}</a>
          </div>
        </div>
      </div>
    </div>
    """.strip()


def send_email_notification(
    to_email: str,
    subject: str,
    body_text: str,
    *,
    body_html: str | None = None,
    ticker: str | None = None,
) -> dict[str, Any]:
    """Envia e-mail transacional via SMTP usando variáveis de ambiente separadas.

    Variáveis suportadas:
      - SMTP_HOST         (ex: smtp.zoho.com, smtp.gmail.com, smtp.resend.com)
      - SMTP_PORT         (padrão: 587 STARTTLS ou 465 SSL)
      - SMTP_USER         (usuário/e-mail de autenticação SMTP)
      - SMTP_PASS         (senha ou App Password; aceita também SMTP_PASSWORD)
      - ALERTS_FROM_EMAIL (remetente automático dos alertas)
      - SUPPORT_EMAIL     (definido em `Reply-To` para atendimento ao usuário)
      - SMTP_USE_TLS      ("1" padrão para porta 587)

    Se as credenciais SMTP ainda não estiverem preenchidas, retorna `mode="portal_only"`
    sem quebrar a execução.
    """
    recipient = str(to_email or "").strip().lower()
    if not recipient or not EMAIL_BASIC_RE.match(recipient):
        return {"sent": False, "mode": "invalid", "configured": False, "error": "Destinatário inválido."}

    cfg = get_smtp_config()
    alerts_from = cfg["alerts_from_email"]
    support_email = cfg["support_email"]

    if not cfg["configured"]:
        print(
            f"[NOTIFY][EMAIL-PORTAL-ONLY] SMTP não configurado. "
            f"From={alerts_from} | Reply-To={support_email} | Para={recipient} | "
            f"Ticker={ticker or '-'} | Assunto={subject}"
        )
        return {
            "sent": False,
            "mode": "portal_only",
            "configured": False,
            "recipient": recipient,
            "from_email": alerts_from,
            "reply_to": support_email,
        }

    try:
        html_content = body_html or build_alert_email_html(
            title=subject,
            ticker=ticker or "WATCHLIST",
            message=body_text,
            support_email=support_email,
        )
        msg: Any = MIMEMultipart("alternative")
        msg.attach(MIMEText(body_text, "plain", "utf-8"))
        msg.attach(MIMEText(html_content, "html", "utf-8"))

        from_header = alerts_from if "<" in alerts_from else f"CoreAssets <{alerts_from}>"
        msg["Subject"] = subject
        msg["From"] = from_header
        msg["To"] = recipient
        msg["Reply-To"] = support_email

        if cfg["smtp_port"] == 465:
            with smtplib.SMTP_SSL(cfg["smtp_host"], cfg["smtp_port"], timeout=12) as server:
                server.login(cfg["smtp_user"], cfg["smtp_pass"])
                server.sendmail(alerts_from, [recipient], msg.as_string())
        else:
            with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=12) as server:
                if cfg["use_tls"]:
                    server.starttls()
                server.login(cfg["smtp_user"], cfg["smtp_pass"])
                server.sendmail(alerts_from, [recipient], msg.as_string())

        print(f"[NOTIFY][EMAIL-ENVIADO] From={alerts_from} | Para={recipient} | Ticker={ticker or '-'}")
        return {
            "sent": True,
            "mode": "smtp",
            "configured": True,
            "recipient": recipient,
            "from_email": alerts_from,
            "reply_to": support_email,
        }
    except Exception as exc:
        print(f"[NOTIFY][EMAIL-ERRO] Para={recipient} | {exc}")
        return {
            "sent": False,
            "mode": "error",
            "configured": True,
            "recipient": recipient,
            "error": str(exc),
        }


# =============================================================================
# ORQUESTRADOR DE DESPACHO (PORTAL IN-APP + E-MAIL SMTP)
# =============================================================================

def dispatch_multi_channel_alert(
    user_email: str,
    *,
    ticker: str,
    title: str,
    message: str,
    tipo_gatilho: str | None = None,
    alert_id: int | None = None,
    email_subject: str | None = None,
    email_body: str | None = None,
    user_id: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Registra a notificação em `notificacoes_portal` e envia e-mail SMTP (se configurado e habilitado)."""
    user = (
        get_user_by_id(int(user_id), db_path=db_path)
        if user_id is not None
        else get_user_by_email(user_email, db_path=db_path)
    )
    target_email = (
        user["notification_email"]
        if user
        else str(user_email or "").strip().lower()
    )
    support_email = get_support_email()
    subject = email_subject or f"[CoreAssets] Alerta {ticker}: {title}"
    full_body_text = email_body or (
        f"{title}\n\n"
        f"Ativo: {ticker}\n"
        f"{message}\n\n"
        f"Aviso Educacional: este alerta é estritamente informativo e não constitui recomendação de investimento.\n"
        f"Suporte oficial: {support_email}"
    )

    result: dict[str, Any] = {
        "email": target_email,
        "ticker": ticker,
        "in_app": None,
        "smtp": None,
    }

    smtp_sent = False
    if user:
        if bool(user.get("email_alerts_enabled", True)):
            result["smtp"] = send_email_notification(
                to_email=target_email,
                subject=subject,
                body_text=full_body_text,
                body_html=build_alert_email_html(
                    title=title,
                    ticker=ticker,
                    message=message,
                    support_email=support_email,
                ),
                ticker=ticker,
            )
            smtp_sent = bool(result["smtp"].get("sent"))

        result["in_app"] = create_in_app_notification(
            user_id=int(user["id"]),
            ticker=ticker,
            tipo_gatilho=tipo_gatilho,
            alert_id=alert_id,
            titulo=title,
            mensagem=message,
            email_enviado=smtp_sent,
            db_path=db_path,
        )
    elif target_email:
        result["smtp"] = send_email_notification(
            to_email=target_email,
            subject=subject,
            body_text=full_body_text,
            ticker=ticker,
        )

    return result


# =============================================================================
# MOTOR DE VERIFICAÇÃO DE REGRAS CUSTOMIZADAS (`user_alerts` vs `market_alert_snapshots`)
# =============================================================================

RADAR_FILES = (
    ("US", "radar_us.json"),
    ("CRYPTO", "radar_crypto.json"),
    ("US_ETFS", "radar_us_etfs.json"),
)


def _safe_float(val: Any) -> float | None:
    try:
        if val is None or val == "":
            return None
        num = float(val)
        return num if num == num else None
    except (TypeError, ValueError):
        return None


def collect_radar_market_snapshots(data_dir: Path) -> dict[str, dict[str, Any]]:
    """Extrai preço atual, notas (curto/médio/longo) e posições no ranking de todos os radares JSON."""
    snapshots: dict[str, dict[str, Any]] = {}

    for market_code, filename in RADAR_FILES:
        fpath = data_dir / filename
        if not fpath.exists():
            continue
        try:
            payload = json.loads(fpath.read_text(encoding="utf-8"))
        except Exception:
            continue

        assets = payload.get("assets") or []
        if not isinstance(assets, list):
            continue

        parsed_entries: list[dict[str, Any]] = []
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            ticker = str(asset.get("ticker") or "").strip().upper()
            if not ticker:
                continue

            quant = asset.get("quant") or {}
            price_obj = quant.get("price") or {}
            last_price = _safe_float(price_obj.get("last") if isinstance(price_obj, dict) else asset.get("price"))

            risk = asset.get("risk") or {}
            scores_sum = risk.get("scores_summary") or asset.get("scores") or {}
            horizons = risk.get("horizons") or {}

            score_curto = _safe_float(
                scores_sum.get("curto_prazo")
                if scores_sum.get("curto_prazo") is not None
                else (horizons.get("curto_prazo") or {}).get("score")
            )
            score_medio = _safe_float(
                scores_sum.get("medio_prazo")
                if scores_sum.get("medio_prazo") is not None
                else (horizons.get("medio_prazo") or {}).get("score")
            )
            score_longo = _safe_float(
                scores_sum.get("longo_prazo")
                if scores_sum.get("longo_prazo") is not None
                else (horizons.get("longo_prazo") or {}).get("score")
            )

            parsed_entries.append(
                {
                    "ticker": ticker,
                    "market": str(asset.get("market") or market_code).upper(),
                    "currency": str(asset.get("currency") or "USD").upper(),
                    "last_price": last_price,
                    "score_curto": score_curto,
                    "score_medio": score_medio,
                    "score_longo": score_longo,
                }
            )

        # Calcula posições 1-based no ranking de Curto e Longo Prazo dentro do mercado
        curto_ranked = sorted(
            [e for e in parsed_entries if e["score_curto"] is not None],
            key=lambda x: (x["score_curto"], x["ticker"]),
            reverse=True,
        )
        longo_ranked = sorted(
            [e for e in parsed_entries if e["score_longo"] is not None],
            key=lambda x: (x["score_longo"], x["ticker"]),
            reverse=True,
        )
        rank_curto_map = {e["ticker"]: idx + 1 for idx, e in enumerate(curto_ranked)}
        rank_longo_map = {e["ticker"]: idx + 1 for idx, e in enumerate(longo_ranked)}

        for entry in parsed_entries:
            tk = entry["ticker"]
            entry["rank_curto"] = rank_curto_map.get(tk)
            entry["rank_longo"] = rank_longo_map.get(tk)
            snapshots[tk] = entry

    return snapshots


def _format_price_usd(val: float, currency: str = "USD") -> str:
    return f"US$ {val:,.2f}"


def _evaluate_rule_against_state(
    rule: dict[str, Any],
    ticker: str,
    curr: dict[str, Any],
    prev: dict[str, Any] | None,
) -> tuple[bool, str, str]:
    """Compara estado atual vs estado anterior salvo; retorna `(disparou, titulo, mensagem)`."""
    if not prev:
        # Primeiro snapshot registrado (baseline): evita disparo falso/spam na captura inicial
        return False, "", ""

    tipo = str(rule["tipo_gatilho"]).upper()
    horizonte = str(rule.get("horizonte") or "curto").lower()
    param = float(rule["valor_parametro"])
    currency = str(curr.get("currency") or "USD").upper()

    if tipo in ("NOTA_SUBIU", "NOTA_CAIU"):
        score_key = f"score_{horizonte}" if horizonte in ("curto", "medio", "longo") else "score_curto"
        h_label = HORIZON_LABELS.get(horizonte, "Curto Prazo")
        curr_s = _safe_float(curr.get(score_key))
        prev_s = _safe_float(prev.get(score_key))
        if curr_s is None or prev_s is None:
            return False, "", ""

        delta = curr_s - prev_s
        if tipo == "NOTA_SUBIU":
            crossed = prev_s < param <= curr_s
            jumped = param <= 30 and delta >= param
            if crossed or jumped:
                title = f"Nota de {h_label} subiu — {ticker}"
                msg = (
                    f"{ticker} avançou de {prev_s:.0f} para {curr_s:.0f} pontos no {h_label} "
                    f"(+{delta:.0f} pts · regra: {param:g})."
                )
                return True, title, msg
        else:
            crossed = prev_s > param >= curr_s
            dropped = param <= 30 and (-delta) >= param
            if crossed or dropped:
                title = f"Nota de {h_label} caiu — {ticker}"
                msg = (
                    f"{ticker} recuou de {prev_s:.0f} para {curr_s:.0f} pontos no {h_label} "
                    f"({delta:.0f} pts · regra: {param:g})."
                )
                return True, title, msg
        return False, "", ""

    if tipo in ("PRECO_SUBIU_PCT", "PRECO_CAIU_PCT", "PRECO_ALVO_ACIMA", "PRECO_ALVO_ABAIXO"):
        curr_p = _safe_float(curr.get("last_price"))
        prev_p = _safe_float(prev.get("last_price"))
        if curr_p is None or prev_p is None or prev_p <= 0:
            return False, "", ""

        pct_change = ((curr_p - prev_p) / prev_p) * 100.0
        if tipo == "PRECO_SUBIU_PCT" and pct_change >= abs(param):
            title = f"Alta de preço (+{pct_change:.2f}%) — {ticker}"
            msg = (
                f"{ticker} subiu +{pct_change:.2f}% (de {_format_price_usd(prev_p, currency)} "
                f"para {_format_price_usd(curr_p, currency)} · gatilho: +{abs(param):g}%)."
            )
            return True, title, msg

        if tipo == "PRECO_CAIU_PCT" and pct_change <= -abs(param):
            title = f"Queda de preço ({pct_change:.2f}%) — {ticker}"
            msg = (
                f"{ticker} caiu {pct_change:.2f}% (de {_format_price_usd(prev_p, currency)} "
                f"para {_format_price_usd(curr_p, currency)} · gatilho: -{abs(param):g}%)."
            )
            return True, title, msg

        if tipo == "PRECO_ALVO_ACIMA" and prev_p < param <= curr_p:
            title = f"Preço-alvo atingido — {ticker}"
            msg = (
                f"{ticker} superou o preço-alvo de {_format_price_usd(param, currency)}, "
                f"passando de {_format_price_usd(prev_p, currency)} para {_format_price_usd(curr_p, currency)}."
            )
            return True, title, msg

        if tipo == "PRECO_ALVO_ABAIXO" and prev_p > param >= curr_p:
            title = f"Preço caiu até o alvo — {ticker}"
            msg = (
                f"{ticker} atingiu/ficou abaixo do preço-alvo de {_format_price_usd(param, currency)}, "
                f"recuando de {_format_price_usd(prev_p, currency)} para {_format_price_usd(curr_p, currency)}."
            )
            return True, title, msg

        return False, "", ""

    if tipo in ("RANKING_SUBIU_CURTO", "RANKING_SUBIU_LONGO"):
        rank_key = "rank_curto" if tipo == "RANKING_SUBIU_CURTO" else "rank_longo"
        h_label = "Curto Prazo" if tipo == "RANKING_SUBIU_CURTO" else "Longo Prazo"
        curr_r = curr.get(rank_key)
        prev_r = prev.get(rank_key)
        if curr_r is None or prev_r is None:
            return False, "", ""
        positions_gained = int(prev_r) - int(curr_r)
        if positions_gained >= int(round(param)):
            title = f"Subiu {positions_gained} posições no Ranking ({h_label}) — {ticker}"
            msg = (
                f"{ticker} subiu de #{int(prev_r)} para #{int(curr_r)} no ranking de oportunidades de {h_label} "
                f"(+{positions_gained} posições · gatilho: ≥ {int(round(param))})."
            )
            return True, title, msg

    return False, "", ""


def evaluate_user_alerts_cycle(
    *,
    current_snapshots: dict[str, dict[str, Any]],
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Avalia todas as regras ativas em `user_alerts` contra `market_alert_snapshots` e atualiza o estado salvo."""
    init_db(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    stats: dict[str, Any] = {
        "checked_at": now_iso,
        "snapshots_seen": len(current_snapshots),
        "rules_evaluated": 0,
        "alerts_triggered": 0,
        "emails_sent": 0,
        "portal_saved": 0,
        "triggered_details": [],
    }

    if not current_snapshots:
        return stats

    with get_db_connection(db_path) as conn:
        prev_rows = conn.execute("SELECT * FROM market_alert_snapshots").fetchall()
        previous_snapshots = {str(r["ticker"]).upper(): dict(r) for r in prev_rows}

        active_rules = conn.execute(
            """
            SELECT a.*, u.email AS account_email,
                   COALESCE(NULLIF(TRIM(u.notification_email), ''), u.email) AS notification_email,
                   u.email_alerts_enabled
            FROM user_alerts a
            INNER JOIN users u ON u.id = a.user_id
            WHERE a.ativo = 1
            ORDER BY a.id ASC
            """
        ).fetchall()

        wl_rows = conn.execute("SELECT user_id, ticker FROM user_watchlist").fetchall()
        watchlist_by_user: dict[int, list[str]] = {}
        for wr in wl_rows:
            uid = int(wr["user_id"])
            tk = str(wr["ticker"]).strip().upper()
            watchlist_by_user.setdefault(uid, []).append(tk)

    rules_to_touch: list[int] = []

    for rule_row in active_rules:
        rule = dict(rule_row)
        stats["rules_evaluated"] += 1
        uid = int(rule["user_id"])
        rule_id = int(rule["id"])
        scope_ticker = str(rule["ticker"]).strip().upper()

        if scope_ticker == "WATCHLIST":
            candidate_tickers = watchlist_by_user.get(uid, [])
        elif scope_ticker == "RANKING":
            candidate_tickers = sorted(current_snapshots.keys())
        else:
            candidate_tickers = [scope_ticker]

        for tk in candidate_tickers:
            curr = current_snapshots.get(tk)
            if not curr:
                continue
            prev = previous_snapshots.get(tk)
            triggered, title, msg = _evaluate_rule_against_state(rule, tk, curr, prev)
            if not triggered:
                continue

            dispatch = dispatch_multi_channel_alert(
                str(rule["account_email"]),
                user_id=uid,
                ticker=tk,
                tipo_gatilho=str(rule["tipo_gatilho"]),
                alert_id=rule_id,
                title=title,
                message=msg,
                db_path=db_path,
            )
            stats["alerts_triggered"] += 1
            if dispatch.get("in_app"):
                stats["portal_saved"] += 1
            if dispatch.get("smtp") and dispatch["smtp"].get("sent"):
                stats["emails_sent"] += 1
            stats["triggered_details"].append(
                {
                    "alert_id": rule_id,
                    "user_id": uid,
                    "ticker": tk,
                    "tipo_gatilho": rule["tipo_gatilho"],
                    "title": title,
                    "email_mode": (dispatch.get("smtp") or {}).get("mode", "disabled"),
                }
            )
            rules_to_touch.append(rule_id)

    # Atualiza timestamps de disparo das regras acionadas + persiste o novo snapshot de mercado
    with get_db_connection(db_path) as conn:
        for rid in set(rules_to_touch):
            conn.execute(
                "UPDATE user_alerts SET ultimo_disparo_em = ? WHERE id = ?",
                (now_iso, int(rid)),
            )

        for tk, snap in current_snapshots.items():
            conn.execute(
                """
                INSERT INTO market_alert_snapshots
                    (ticker, market, last_price, score_curto, score_medio, score_longo, rank_curto, rank_longo, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ticker) DO UPDATE SET
                    market = COALESCE(excluded.market, market_alert_snapshots.market),
                    last_price = COALESCE(excluded.last_price, market_alert_snapshots.last_price),
                    score_curto = COALESCE(excluded.score_curto, market_alert_snapshots.score_curto),
                    score_medio = COALESCE(excluded.score_medio, market_alert_snapshots.score_medio),
                    score_longo = COALESCE(excluded.score_longo, market_alert_snapshots.score_longo),
                    rank_curto = COALESCE(excluded.rank_curto, market_alert_snapshots.rank_curto),
                    rank_longo = COALESCE(excluded.rank_longo, market_alert_snapshots.rank_longo),
                    updated_at = excluded.updated_at
                """,
                (
                    tk,
                    snap.get("market"),
                    _safe_float(snap.get("last_price")),
                    _safe_float(snap.get("score_curto")),
                    _safe_float(snap.get("score_medio")),
                    _safe_float(snap.get("score_longo")),
                    int(snap["rank_curto"]) if snap.get("rank_curto") is not None else None,
                    int(snap["rank_longo"]) if snap.get("rank_longo") is not None else None,
                    now_iso,
                ),
            )

    return stats
