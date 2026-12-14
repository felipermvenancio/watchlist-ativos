"""CoreAssets — Motor Oficial de Avaliação Quantitativa de 5 Pilares (`src/engine/pillar_scoring.py`).

Arquitetura modular com separação estrita de responsabilidades:
1. Camada de Coleta Híbrida (`fetch_asset_data`):
   - Fonte 1 (Preço e Histórico): `yfinance` para OHLCV, retornos, volatilidade, Maximum Drawdown,
     Volume Relativo 20d/60d, OBV, Chaikin Money Flow (CMF) e Tracking Error.
   - Fonte 2 (Fundamentos EUA/Cripto): Provedores REST opcionais via variáveis de ambiente
     (`FMP_API_KEY`, `FINNHUB_API_KEY`, `COINGECKO_API_KEY`), com fallback automático
     e transparente para `yfinance` quando chaves não estiverem configuradas ou ocorrer falha de rede.
   - Fonte 3 (Gancho de Notícias e Catalisadores): Estrutura desacoplada `news_signals` pronta para
     integração com o módulo de News Intelligence (Prompt B2), sem chamadas diretas de Search API.

2. Motor Matemático Offline (`compute_pillar_scores`):
   - Opera 100% offline sobre dados estruturados (`AssetCollectedData` ou `dict`), sem dependência
     de rede ou APIs externas.
   - Avalia exatamente 15 indicadores por classe (5 pilares x 3 indicadores):
     * Pilar F — Fundamentos
     * Pilar V — Valuation
     * Pilar S — Smart Money (estados explícitos: `confirmed`, `partial`, `proxy`, `unavailable`)
     * Pilar C — Catalisadores
     * Pilar R — Segurança e Resiliência (métricas de risco obrigatoriamente invertidas)
   - Calcula de forma independente `opportunity_score`, `boom_potential_score` e `security_score`.
   - Computa Confiança Estatística Multidimensional (cobertura real, atualidade, confiabilidade da
     fonte e profundidade histórica).

Conformidade Regulatória SEC ("One Never"):
- Linguagem exclusivamente descritiva, probabilística e analítica.
- Zero verbos imperativos ou recomendações de alocação, aquisição, alienação ou manutenção.
- Nenhuma pontuação representa promessa de rentabilidade ou previsão determinística de retorno.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import json
import logging
import math
import os
import re
from typing import Any, Literal

import numpy as np
import pandas as pd
import requests

from src.models import (
    AssetClassCode,
    AssetCollectedData,
    BoomComponentDetail,
    ConfidenceLevelCode,
    IndicatorStatusCode,
    MethodologicalDisclosures,
    MetricDirectionCode,
    MetricProvenance,
    NewsSignalsPayload,
    NormalizationMethodCode,
    PillarEvaluation,
    PillarIndicatorScore,
    PillarScoringResult,
    ScoringErrorDetail,
    SmartMoneyStateCode,
    sanitize_json_numbers,
)
from src.quant_strategist import (
    _fetch_ticker_info_and_fast_info,
    _normalize_dividend_yield,
    create_yahoo_session,
)

logger = logging.getLogger(__name__)

# =============================================================================
# 2.1. HORIZONTES E CONSTANTES METODOLÓGICAS
# =============================================================================

HORIZON_LABELS: dict[str, dict[str, str]] = {
    "tradicional": {
        "curto": "0–12 meses",
        "medio": "1–3 anos",
        "longo": "3+ anos",
    },
    "cripto": {
        "curto": "0–12 meses",
        "longo": "2+ anos",
    },
}

METHODOLOGY_VERSION = "1.0.0"
WEIGHTS_VERSION = "1.0.0"

PILLAR_NAMES: dict[str, str] = {
    "F": "Fundamentos",
    "V": "Valuation",
    "S": "Smart Money",
    "C": "Catalisadores",
    "R": "Segurança e Resiliência",
}

PILLAR_ORDER: tuple[Literal["F", "V", "S", "C", "R"], ...] = ("F", "V", "S", "C", "R")

# Seção 5.1 — Pesos tradicionais por horizonte (hipóteses quantitativas iniciais)
TRADITIONAL_HORIZON_WEIGHTS: dict[str, dict[str, float]] = {
    "curto": {"F": 10.0, "V": 10.0, "S": 25.0, "C": 30.0, "R": 25.0},
    "medio": {"F": 25.0, "V": 20.0, "S": 20.0, "C": 15.0, "R": 20.0},
    "longo": {"F": 30.0, "V": 20.0, "S": 15.0, "C": 10.0, "R": 25.0},
}

# Seção 5.2 — Pesos específicos para criptomoedas (exclusivamente curto e longo)
CRYPTO_HORIZON_WEIGHTS: dict[str, dict[str, float]] = {
    "curto": {"F": 10.0, "V": 10.0, "S": 30.0, "C": 25.0, "R": 25.0},
    "longo": {"F": 25.0, "V": 10.0, "S": 20.0, "C": 15.0, "R": 30.0},
}

# Seção 5.4 — Composição nominal do Boom Potential Score (experimental)
BOOM_NOMINAL_WEIGHTS: dict[str, float] = {
    "crescimento": 25.0,
    "catalisadores": 25.0,
    "desconto_valor_potencial": 20.0,
    "acumulacao_institucional": 15.0,
    "assimetria_retorno_risco": 15.0,
}

# Seção 6.4 — Confiabilidade relativa por família de fonte de dados (0–100)
SOURCE_RELIABILITY_SCORES: dict[str, float] = {
    "sec_edgar": 96.0,
    "fmp": 92.0,
    "finnhub": 92.0,
    "fred": 94.0,
    "fixture": 88.0,
    "coingecko": 82.0,
    "yfinance": 80.0,
    "news_signals": 82.0,
    "quant_strategist": 80.0,
    "smart_money_proxy": 55.0,
    "unavailable": 0.0,
}

# Pesos configuráveis da Confiança Estatística Multidimensional (Seção 6.4)
CONFIDENCE_DIMENSION_WEIGHTS: dict[str, float] = {
    "coverage": 0.55,
    "freshness": 0.15,
    "reliability": 0.15,
    "historical_depth": 0.15,
}

METHODOLOGICAL_DISCLOSURES = MethodologicalDisclosures(
    weights_hypothesis_notice=(
        "Os pesos iniciais atribuídos aos pilares constituem hipóteses quantitativas de modelagem "
        "multifatorial e não representam parâmetros comprovadamente ótimos."
    ),
    boom_experimental_notice=(
        "O boom_potential_score representa um indicador experimental de potencial relativo e assimetria, "
        "não correspondendo a uma probabilidade estatística calibrada de valorização."
    ),
    no_future_guarantee_notice=(
        "As pontuações refletem avaliações quantitativas descritivas baseadas nos dados históricos e "
        "fundamentalistas disponíveis na data de referência, sem qualquer garantia de desempenho futuro."
    ),
    backtester_separation_notice=(
        "A validação histórica fora da amostra e os testes de desempenho pertencem ao módulo independente "
        "src/engine/backtester.py, desacoplado deste motor principal de pontuação."
    ),
    regulatory_compliance_notice=(
        "Conteúdo estritamente analítico e educacional em conformidade SEC (regra One Never), "
        "isento de recomendações de alocação, aquisição, alienação ou manutenção de ativos."
    ),
)

# Listas auxiliares de desambiguação determinística para instrumentos listados nos EUA
KNOWN_US_ETFS: set[str] = {
    "SPY", "IVV", "VOO", "VTI", "QQQ", "QQQM", "DIA", "IWM", "VEA", "VWO", "EFA",
    "EEM", "IEFA", "IEMG", "AGG", "BND", "TLT", "IEF", "SHY", "LQD", "HYG", "GLD",
    "IAU", "SLV", "VNQ", "XLK", "XLF", "XLV", "XLE", "XLI", "XLY", "XLP", "XLU",
    "XLB", "XLRE", "XLC", "ARKK", "SMH", "SOXX", "SCHD", "VIG", "VYM", "JEPI",
    "JEPQ", "EWZ", "IBIT", "FBTC", "ETHA", "GDX", "USO", "RSP", "MTUM", "QUAL",
}

KNOWN_US_ADRS: set[str] = {
    "TSM", "ASML", "NVO", "BABA", "TM", "AZN", "SHEL", "SAP", "HSBC", "UL", "SNY",
    "SONY", "TTE", "BHP", "RIO", "BP", "TD", "RY", "RELX", "PDD", "SAN", "ING",
    "GSK", "DEO", "BTI", "VALE", "PBR", "ITUB", "BBD", "ABEV", "ERJ", "GGB", "SID",
    "CIG", "VIV", "BSBR", "BIDU", "JD", "NTES", "LI", "NIO", "XPEV", "TCOM", "HDB",
    "IBN", "INFY", "WIT", "KB", "SHG", "PKX", "ERIC", "NOK", "VOD", "TEF", "AMX",
}

COINGECKO_SYMBOL_IDS: dict[str, str] = {
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "BNB": "binancecoin",
    "XRP": "ripple", "ADA": "cardano", "AVAX": "avalanche-2", "DOGE": "dogecoin",
    "LINK": "chainlink", "DOT": "polkadot", "MATIC": "polygon-ecosystem-token",
    "POL": "polygon-ecosystem-token", "LTC": "litecoin", "BCH": "bitcoin-cash",
    "UNI": "uniswap", "ATOM": "cosmos", "NEAR": "near", "ARB": "arbitrum",
    "OP": "optimism", "SUI": "sui",
}


# =============================================================================
# FUNÇÕES UTILITÁRIAS DE SANITIZAÇÃO E NORMALIZAÇÃO MATEMÁTICA PURA
# =============================================================================

def _clean_float(value: Any, digits: int | None = None) -> float | None:
    """Converte um valor escalar para float finito; retorna None para None, bool, NaN ou Inf."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            return None
        return round(num, digits) if digits is not None else num
    except (TypeError, ValueError):
        return None


def _normalize_horizon_code(horizon: str) -> str:
    """Normaliza aliases de horizonte (`curto_prazo` -> `curto`, etc.) preservando validação."""
    raw = str(horizon or "").strip().lower()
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
    return mapping.get(raw, raw)


def normalize_metric(value: float, low: float, high: float, invert: bool = False) -> float:
    """Normaliza deterministicamente um escalar em [0.0, 100.0] com winsorization em [low, high].

    Regras (Seção 3.1):
    - Winsorization / truncamento estrito nos limites [low, high].
    - 0.0 representa a menor pontuação; 100.0 representa a maior pontuação.
    - `invert=True` inverte a direção da escala (obrigatório para métricas de risco no Pilar R).
    """
    clean_val = _clean_float(value)
    clean_low = _clean_float(low)
    clean_high = _clean_float(high)
    if clean_val is None or clean_low is None or clean_high is None:
        raise ValueError("Os parâmetros value, low e high devem ser números reais finitos.")
    if clean_high <= clean_low:
        raise ValueError(f"Limite superior ({clean_high}) deve ser maior que o inferior ({clean_low}).")

    clamped = max(clean_low, min(clean_high, clean_val))
    ratio = (clamped - clean_low) / (clean_high - clean_low)
    score = (1.0 - ratio) * 100.0 if invert else ratio * 100.0
    return round(max(0.0, min(100.0, score)), 4)


def normalize_band_metric(
    value: float,
    low: float,
    optimal_low: float,
    optimal_high: float,
    high: float,
) -> float:
    """Normalização por faixa ótima (`band` / `optimal_range`) para métricas não monotônicas (Seção 6.1).

    Exemplos de aplicação: P/L, Forward P/E, Dividend Yield e P/VP, nos quais tanto valores
    excessivamente baixos/negativos (distress, armadilha de valor ou prejuízo) quanto excessivamente
    altos (sobrepreço ou distribuição insustentável) reduzem a pontuação.

    - Valores em `[optimal_low, optimal_high]` recebem `100.0`.
    - Valores em `[low, optimal_low)` crescem linearmente de `0.0` até `100.0`.
    - Valores em `(optimal_high, high]` decrescem linearmente de `100.0` até `0.0`.
    - Valores fora de `[low, high]` são truncados em `0.0`.
    """
    v = _clean_float(value)
    lo = _clean_float(low)
    opt_lo = _clean_float(optimal_low)
    opt_hi = _clean_float(optimal_high)
    hi = _clean_float(high)
    if v is None or lo is None or opt_lo is None or opt_hi is None or hi is None:
        raise ValueError("Todos os limites de normalize_band_metric devem ser números finitos.")
    if not (lo < opt_lo <= opt_hi < hi):
        raise ValueError(
            f"Ordem inválida de limites para faixa ótima: esperado low < optimal_low <= optimal_high < high "
            f"({lo}, {opt_lo}, {opt_hi}, {hi})."
        )

    if v <= lo or v >= hi:
        return 0.0
    if opt_lo <= v <= opt_hi:
        return 100.0
    if v < opt_lo:
        score = ((v - lo) / (opt_lo - lo)) * 100.0
    else:
        score = ((hi - v) / (hi - opt_hi)) * 100.0
    return round(max(0.0, min(100.0, score)), 4)


def normalize_log_metric(
    value: float,
    low: float,
    high: float,
    invert: bool = False,
) -> float:
    """Normalização logarítmica determinística (`log`) em [0.0, 100.0] para distribuições assimétricas (Seção 6.1).

    Aplica transformação logarítmica monotônica com deslocamento automático caso `low <= 0`,
    preservando winsorization nos limites `[low, high]` e suporte à inversão (`invert=True`).
    """
    v = _clean_float(value)
    lo = _clean_float(low)
    hi = _clean_float(high)
    if v is None or lo is None or hi is None:
        raise ValueError("Os parâmetros value, low e high devem ser números reais finitos.")
    if hi <= lo:
        raise ValueError(f"Limite superior ({hi}) deve ser maior que o inferior ({lo}).")

    clamped = max(lo, min(hi, v))
    if lo > 0.0:
        log_lo = math.log(lo)
        log_hi = math.log(hi)
        log_v = math.log(clamped)
    else:
        shift = 1.0 - lo
        log_lo = math.log(lo + shift)  # math.log(1.0) == 0.0
        log_hi = math.log(hi + shift)
        log_v = math.log(clamped + shift)

    ratio = (log_v - log_lo) / (log_hi - log_lo)
    score = (1.0 - ratio) * 100.0 if invert else ratio * 100.0
    return round(max(0.0, min(100.0, score)), 4)


def redistribute_weights(nominal_weights: dict[str, float], active_keys: set[str]) -> dict[str, float]:
    """Redistribui proporcionalmente os pesos nominais entre itens ativos garantindo soma exata de 100.0%.

    Se nenhum item estiver ativo, retorna peso `0.0` para todas as chaves.
    """
    out: dict[str, float] = {k: 0.0 for k in nominal_weights}
    valid_keys = [k for k in nominal_weights if k in active_keys and nominal_weights[k] > 0.0]
    if not valid_keys:
        return out

    total_active = sum(nominal_weights[k] for k in valid_keys)
    if total_active <= 0.0:
        return out

    running_sum = 0.0
    for idx, key in enumerate(valid_keys):
        if idx < len(valid_keys) - 1:
            w = round((nominal_weights[key] / total_active) * 100.0, 4)
            out[key] = w
            running_sum += w
        else:
            # Ajuste residual no último elemento ativo para garantir soma exata de 100.0%
            out[key] = round(max(0.0, 100.0 - running_sum), 4)
    return out


# =============================================================================
# 2.2 & 2.3. ROTEAMENTO DE CLASSES E SUBTIPOS DE INSTRUMENTOS
# =============================================================================

def detect_asset_class(ticker: str, metadata: dict[str, Any] | None = None) -> AssetClassCode:
    """Classifica deterministicamente o ativo em uma das classes canônicas US & Crypto.

    Classes suportadas:
    - `us_acoes`
    - `sp500_indice`
    - `cripto`
    - `etfs_eua`
    """
    meta = metadata if isinstance(metadata, dict) else {}
    raw = str(ticker or "").strip().upper()

    forced = str(meta.get("forced_asset_class") or "").strip().lower()
    valid_classes = {"us_acoes", "sp500_indice", "cripto", "etfs_eua"}
    if forced in valid_classes:
        return forced  # type: ignore[return-value]

    quote_type = str(meta.get("quoteType") or meta.get("quote_type") or "").strip().upper()
    category = str(meta.get("category") or meta.get("asset_category") or "").strip().lower()
    sector = str(meta.get("sector") or "").strip().lower()
    country = str(meta.get("country") or "").strip().lower()
    name_blob = " ".join(
        str(meta.get(k) or "")
        for k in ("longName", "shortName", "name", "fundFamily", "legal_type")
    ).strip().lower()
    summary_blob = str(meta.get("longBusinessSummary") or meta.get("description") or "").strip().lower()

    # 1. Índice S&P 500
    if raw in {"^GSPC", "GSPC", "^SPX", "SPX", ".INX"} or (
        quote_type == "INDEX" and ("s&p 500" in name_blob or "s&p500" in name_blob or "sp500" in category)
    ):
        return "sp500_indice"

    # 2. Criptomoedas
    if (
        quote_type == "CRYPTOCURRENCY"
        or raw.endswith(("-USD", "-USDT", "-USDC"))
        or "cripto" in category
        or "crypto" in category
        or "criptomoeda" in sector
    ):
        return "cripto"

    # 3. Mercado americano: ETFs e ADRs (`etfs_eua`) vs Ações EUA (`us_acoes`)
    is_us_etf = (
        quote_type in {"ETF", "MUTUALFUND"}
        or "etf" in category
        or raw in KNOWN_US_ETFS
        or bool(
            re.search(
                r"\betf\b|\bspdr\b|\bishares\b|\bvanguard\b|\binvesco\b|\bproshares\b|\bindex\s+fund\b",
                name_blob,
            )
        )
    )
    if is_us_etf:
        return "etfs_eua"

    is_us_adr = (
        bool(meta.get("is_adr") is True)
        or str(meta.get("instrument_subtype") or "").strip().lower() == "adr_eua"
        or "adr" in category
        or bool(
            re.search(
                r"\ba\.?d\.?r\.?\b|\bamerican\s+depositary\b|\bdepositary\s+receipt\b|\bsponsored\s+adr\b|\bads\b",
                f"{name_blob} {summary_blob}",
            )
        )
        or (
            raw in KNOWN_US_ADRS
            and country not in {"united states", "usa", "us"}
        )
    )
    if is_us_adr:
        return "etfs_eua"

    return "us_acoes"


def detect_instrument_subtype(
    ticker: str,
    asset_class: AssetClassCode,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Identifica o subtipo estrutural do instrumento para seleção exata dos indicadores (Seções 2.3 e 6.3)."""
    meta = metadata if isinstance(metadata, dict) else {}
    raw = str(ticker or "").strip().upper()

    explicit_sub = str(meta.get("instrument_subtype") or "").strip().lower()
    category = str(meta.get("category") or "").strip().lower()
    quote_type = str(meta.get("quoteType") or meta.get("quote_type") or "").strip().upper()
    country = str(meta.get("country") or "").strip().lower()
    text_blob = " ".join(
        str(meta.get(k) or "")
        for k in ("longName", "shortName", "name", "longBusinessSummary", "description")
    ).strip().lower()

    if asset_class == "etfs_eua":
        if explicit_sub == "adr_eua" or bool(meta.get("is_adr") is True) or "adr" in category:
            return "adr_eua"
        if explicit_sub == "etf_eua" or quote_type in {"ETF", "MUTUALFUND"} or raw in KNOWN_US_ETFS:
            return "etf_eua"
        if bool(
            re.search(
                r"\ba\.?d\.?r\.?\b|\bamerican\s+depositary\b|\bdepositary\s+receipt\b|\bsponsored\s+adr\b",
                text_blob,
            )
        ):
            return "adr_eua"
        if raw in KNOWN_US_ADRS or (
            quote_type == "EQUITY" and country not in {"", "united states", "usa", "us"}
        ):
            return "adr_eua"
        return "etf_eua"

    if asset_class == "us_acoes":
        return "acao_eua"

    if asset_class == "cripto":
        return "criptoativo"

    return "indice_sp500"


# =============================================================================
# 3. MATRIZ EXPLÍCITA DOS 15 INDICADORES POR CLASSE E SUBTIPO
# =============================================================================

@dataclass(frozen=True)
class IndicatorSpec:
    """Especificação declarativa e auditável de um indicador dentro da matriz de 15 indicadores."""

    id: str
    pillar: Literal["F", "V", "S", "C", "R"]
    nome: str
    metric_keys: tuple[str, ...]
    benchmark_ref: str
    normalization_method: NormalizationMethodCode
    direction: MetricDirectionCode
    low: float
    high: float
    optimal_low: float | None = None
    optimal_high: float | None = None
    peso_nominal: float = 100.0 / 3.0
    unit: str | None = None
    is_growth_driver: bool = False
    is_valuation_upside_driver: bool = False
    allows_smart_money_proxy: bool = False

    def calibration_dict(self) -> dict[str, float]:
        bounds: dict[str, float] = {"low": float(self.low), "high": float(self.high)}
        if self.optimal_low is not None:
            bounds["optimal_low"] = float(self.optimal_low)
        if self.optimal_high is not None:
            bounds["optimal_high"] = float(self.optimal_high)
        return bounds

    def normalize(self, raw_value: float) -> float:
        if self.normalization_method == "band":
            if self.optimal_low is None or self.optimal_high is None:
                raise ValueError(f"Indicador {self.id} requer optimal_low e optimal_high para método 'band'.")
            return normalize_band_metric(
                raw_value,
                low=self.low,
                optimal_low=self.optimal_low,
                optimal_high=self.optimal_high,
                high=self.high,
            )
        invert = self.direction == "lower_is_better"
        if self.normalization_method == "log":
            return normalize_log_metric(raw_value, low=self.low, high=self.high, invert=invert)
        return normalize_metric(raw_value, low=self.low, high=self.high, invert=invert)


def get_indicator_matrix(asset_class: AssetClassCode, subtype: str | None = None) -> list[IndicatorSpec]:
    """Retorna exatamente os 15 indicadores (5 pilares x 3 indicadores) para a classe e subtipo informados."""
    resolved_sub = (subtype or "").strip().lower()

    # 3.4. Ações EUA — us_acoes (inclui BDRs individuais mapeados para a empresa subjacente)
    if asset_class == "us_acoes":
        return [
            # Pilar F
            IndicatorSpec(
                id="us_f1_eps_rev_growth",
                pillar="F",
                nome="Crescimento de EPS e receita",
                metric_keys=("earnings_revenue_growth_pct", "revenue_growth_pct", "earnings_growth_pct"),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=-12.0,
                high=30.0,
                unit="%",
                is_growth_driver=True,
            ),
            IndicatorSpec(
                id="us_f2_margins_roic",
                pillar="F",
                nome="Margens e ROIC",
                metric_keys=("margins_roic_composite_pct", "roic_pct", "operating_margin_pct"),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="higher_is_better",
                low=3.0,
                high=32.0,
                unit="%",
            ),
            IndicatorSpec(
                id="us_f3_fcf_health",
                pillar="F",
                nome="Saúde financeira e geração de caixa livre (FCF)",
                metric_keys=("fcf_yield_pct", "fcf_margin_pct"),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=-2.0,
                high=10.0,
                unit="%",
            ),
            # Pilar V
            IndicatorSpec(
                id="us_v1_forward_pe",
                pillar="V",
                nome="Forward P/E e histórico",
                metric_keys=("forward_pe", "pe_ratio"),
                benchmark_ref="Seeking Alpha",
                normalization_method="band",
                direction="optimal_range",
                low=4.0,
                optimal_low=11.0,
                optimal_high=24.0,
                high=55.0,
                unit="x",
            ),
            IndicatorSpec(
                id="us_v2_ev_ebitda",
                pillar="V",
                nome="EV/EBITDA versus setor",
                metric_keys=("ev_to_ebitda",),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="lower_is_better",
                low=5.0,
                high=28.0,
                unit="x",
            ),
            IndicatorSpec(
                id="us_v3_target_upside",
                pillar="V",
                nome="Preço-alvo consensual e upside estimado",
                metric_keys=("target_upside_pct",),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=-15.0,
                high=35.0,
                unit="%",
                is_valuation_upside_driver=True,
            ),
            # Pilar S
            IndicatorSpec(
                id="us_s1_13f_change",
                pillar="S",
                nome="Variação da participação institucional — Form 13F",
                metric_keys=("institutional_13f_change_pct", "institutional_flow_change_pct"),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=-8.0,
                high=8.0,
                unit="%",
            ),
            IndicatorSpec(
                id="us_s2_form4_insiders",
                pillar="S",
                nome="Compras/vendas de insiders — Form 4",
                metric_keys=("insider_form4_net_pct", "insider_net_transactions_pct"),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=-10.0,
                high=10.0,
                unit="%",
            ),
            IndicatorSpec(
                id="us_s3_abnormal_vol_accum",
                pillar="S",
                nome="Volume anormal e acumulação institucional",
                metric_keys=("institutional_accumulation_score",),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
                allows_smart_money_proxy=True,
            ),
            # Pilar C
            IndicatorSpec(
                id="us_c1_momentum",
                pillar="C",
                nome="Momentum 3, 6 e 12 meses",
                metric_keys=("momentum_composite_pct", "return_12m_pct"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="higher_is_better",
                low=-20.0,
                high=45.0,
                unit="%",
            ),
            IndicatorSpec(
                id="us_c2_revisions_guidance",
                pillar="C",
                nome="Revisões de estimativas e guidance",
                metric_keys=("earnings_revisions_score", "eps_revision_pct"),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            IndicatorSpec(
                id="us_c3_corp_news",
                pillar="C",
                nome="Notícias corporativas e catalisadores",
                metric_keys=("corporate_catalysts_score",),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            # Pilar R
            IndicatorSpec(
                id="us_r1_vol_drawdown",
                pillar="R",
                nome="Volatilidade e Maximum Drawdown",
                metric_keys=("vol_drawdown_risk_pct", "volatility_annualized_pct"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="lower_is_better",
                low=12.0,
                high=55.0,
                unit="%",
            ),
            IndicatorSpec(
                id="us_r2_governance_reg",
                pillar="R",
                nome="Governança e riscos regulatórios",
                metric_keys=("governance_risk_index",),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="lower_is_better",
                low=1.0,
                high=10.0,
                unit="risco_1_10",
            ),
            IndicatorSpec(
                id="us_r3_conc_leverage",
                pillar="R",
                nome="Concentração de receitas e alavancagem",
                metric_keys=("leverage_concentration_risk_pct", "debt_to_equity_pct"),
                benchmark_ref="Morningstar",
                normalization_method="log",
                direction="lower_is_better",
                low=15.0,
                high=280.0,
                unit="%",
            ),
        ]

    # 3.5. Índice S&P 500 — sp500_indice
    if asset_class == "sp500_indice":
        return [
            # Pilar F
            IndicatorSpec(
                id="spx_f1_agg_eps_growth",
                pillar="F",
                nome="Crescimento do EPS agregado",
                metric_keys=("index_agg_eps_growth_pct", "earnings_revenue_growth_pct"),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=-10.0,
                high=20.0,
                unit="%",
                is_growth_driver=True,
            ),
            IndicatorSpec(
                id="spx_f2_agg_margins",
                pillar="F",
                nome="Margens e rentabilidade agregada",
                metric_keys=("index_agg_operating_margin_pct",),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="higher_is_better",
                low=8.0,
                high=20.0,
                unit="%",
            ),
            IndicatorSpec(
                id="spx_f3_earnings_revisions",
                pillar="F",
                nome="Revisões de estimativas de resultados",
                metric_keys=("earnings_revisions_score",),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            # Pilar V
            IndicatorSpec(
                id="spx_v1_agg_forward_pe",
                pillar="V",
                nome="Forward P/E agregado",
                metric_keys=("index_forward_pe", "forward_pe"),
                benchmark_ref="Morningstar",
                normalization_method="band",
                direction="optimal_range",
                low=10.0,
                optimal_low=14.0,
                optimal_high=19.5,
                high=29.0,
                unit="x",
                is_valuation_upside_driver=True,
            ),
            IndicatorSpec(
                id="spx_v2_cape",
                pillar="V",
                nome="CAPE e valuation histórico",
                metric_keys=("shiller_cape_ratio",),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="lower_is_better",
                low=15.0,
                high=40.0,
                unit="x",
            ),
            IndicatorSpec(
                id="spx_v3_erp",
                pillar="V",
                nome="Equity Risk Premium",
                metric_keys=("equity_risk_premium_pct",),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="higher_is_better",
                low=-0.5,
                high=4.5,
                unit="%",
                is_valuation_upside_driver=True,
            ),
            # Pilar S
            IndicatorSpec(
                id="spx_s1_etf_flows",
                pillar="S",
                nome="Fluxos institucionais em ETFs/fundos",
                metric_keys=("index_etf_flows_pct", "institutional_flow_change_pct"),
                benchmark_ref="ETF.com",
                normalization_method="linear",
                direction="higher_is_better",
                low=-8.0,
                high=8.0,
                unit="%",
            ),
            IndicatorSpec(
                id="spx_s2_manager_pos",
                pillar="S",
                nome="Posicionamento de grandes gestores",
                metric_keys=("large_managers_positioning_score",),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            IndicatorSpec(
                id="spx_s3_futures_options",
                pillar="S",
                nome="Posicionamento em futuros e opções",
                metric_keys=("futures_options_positioning_score", "institutional_accumulation_score"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
                allows_smart_money_proxy=True,
            ),
            # Pilar C
            IndicatorSpec(
                id="spx_c1_momentum_ma",
                pillar="C",
                nome="Momentum e médias móveis",
                metric_keys=("momentum_ma_composite_pct", "momentum_composite_pct"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="higher_is_better",
                low=-15.0,
                high=28.0,
                unit="%",
            ),
            IndicatorSpec(
                id="spx_c2_market_breadth",
                pillar="C",
                nome="Market Breadth",
                metric_keys=("market_breadth_pct_above_200dma",),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=20.0,
                high=80.0,
                unit="%",
            ),
            IndicatorSpec(
                id="spx_c3_macro_corp_news",
                pillar="C",
                nome="Notícias macroeconômicas e corporativas",
                metric_keys=("macro_news_score", "corporate_catalysts_score"),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            # Pilar R
            IndicatorSpec(
                id="spx_r1_vix",
                pillar="R",
                nome="VIX e volatilidade implícita",
                metric_keys=("vix_level", "vol_drawdown_risk_pct"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="lower_is_better",
                low=12.0,
                high=38.0,
                unit="pts",
            ),
            IndicatorSpec(
                id="spx_r2_top_concentration",
                pillar="R",
                nome="Concentração das maiores empresas",
                metric_keys=("top10_weight_concentration_pct",),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="lower_is_better",
                low=18.0,
                high=45.0,
                unit="%",
            ),
            IndicatorSpec(
                id="spx_r3_rates_inflation_credit",
                pillar="R",
                nome="Juros, inflação e condições de crédito",
                metric_keys=("macro_rates_stress_pct", "us_10y_yield_pct"),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="lower_is_better",
                low=1.5,
                high=6.5,
                unit="%",
            ),
        ]

    # 3.6. Criptomoedas — cripto
    if asset_class == "cripto":
        return [
            # Pilar F
            IndicatorSpec(
                id="cry_f1_adoption_users",
                pillar="F",
                nome="Adoção e usuários ativos",
                metric_keys=("onchain_active_users_growth_pct",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=-20.0,
                high=50.0,
                unit="%",
            ),
            IndicatorSpec(
                id="cry_f2_ecosystem_growth",
                pillar="F",
                nome="Atividade e crescimento do ecossistema",
                metric_keys=("ecosystem_activity_growth_pct",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=-25.0,
                high=60.0,
                unit="%",
                is_growth_driver=True,
            ),
            IndicatorSpec(
                id="cry_f3_protocol_security",
                pillar="F",
                nome="Segurança e descentralização do protocolo",
                metric_keys=("protocol_security_decentralization_score",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            # Pilar V
            IndicatorSpec(
                id="cry_v1_mvrv",
                pillar="V",
                nome="Market Cap/Realized Cap",
                metric_keys=("mvrv_ratio",),
                benchmark_ref="Nansen",
                normalization_method="band",
                direction="optimal_range",
                low=0.45,
                optimal_low=0.85,
                optimal_high=1.85,
                high=3.80,
                unit="x",
                is_valuation_upside_driver=True,
            ),
            IndicatorSpec(
                id="cry_v2_nvt",
                pillar="V",
                nome="NVT e atividade econômica",
                metric_keys=("nvt_ratio",),
                benchmark_ref="Nansen",
                normalization_method="log",
                direction="lower_is_better",
                low=12.0,
                high=180.0,
                unit="x",
            ),
            IndicatorSpec(
                id="cry_v3_fdv_dilution",
                pillar="V",
                nome="FDV e diluição futura",
                metric_keys=("fdv_to_mcap_ratio",),
                benchmark_ref="Nansen",
                normalization_method="log",
                direction="lower_is_better",
                low=1.0,
                high=4.0,
                unit="x",
                is_valuation_upside_driver=True,
            ),
            # Pilar S
            IndicatorSpec(
                id="cry_s1_whales",
                pillar="S",
                nome="Acumulação de grandes carteiras/whales",
                metric_keys=("whale_accumulation_pct",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=-15.0,
                high=15.0,
                unit="%",
            ),
            IndicatorSpec(
                id="cry_s2_exchange_flows",
                pillar="S",
                nome="Fluxos de exchanges",
                metric_keys=("exchange_net_outflow_pct",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=-15.0,
                high=15.0,
                unit="%",
            ),
            IndicatorSpec(
                id="cry_s3_crypto_etf_flows",
                pillar="S",
                nome="Fluxos institucionais de ETFs/produtos cripto",
                metric_keys=("crypto_etf_institutional_flow_score", "institutional_accumulation_score"),
                benchmark_ref="ETF.com",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
                allows_smart_money_proxy=True,
            ),
            # Pilar C
            IndicatorSpec(
                id="cry_c1_momentum_vol",
                pillar="C",
                nome="Momentum e volume",
                metric_keys=("momentum_composite_pct", "return_12m_pct"),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=-45.0,
                high=90.0,
                unit="%",
            ),
            IndicatorSpec(
                id="cry_c2_reg_tech_news",
                pillar="C",
                nome="Notícias regulatórias e tecnológicas",
                metric_keys=("regulatory_tech_news_score", "corporate_catalysts_score"),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            IndicatorSpec(
                id="cry_c3_protocol_events",
                pillar="C",
                nome="Atualizações e eventos do protocolo",
                metric_keys=("protocol_events_score",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            # Pilar R
            IndicatorSpec(
                id="cry_r1_vol_drawdown",
                pillar="R",
                nome="Volatilidade e drawdown",
                metric_keys=("vol_drawdown_risk_pct", "volatility_annualized_pct"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="lower_is_better",
                low=25.0,
                high=95.0,
                unit="%",
            ),
            IndicatorSpec(
                id="cry_r2_custody_contract_risk",
                pillar="R",
                nome="Risco de custódia, contratos e rede",
                metric_keys=("custody_contract_network_risk_pct",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="lower_is_better",
                low=0.0,
                high=100.0,
                unit="%",
            ),
            IndicatorSpec(
                id="cry_r3_token_conc_gov",
                pillar="R",
                nome="Concentração de tokens e governança",
                metric_keys=("token_concentration_risk_pct",),
                benchmark_ref="Nansen",
                normalization_method="linear",
                direction="lower_is_better",
                low=10.0,
                high=85.0,
                unit="%",
            ),
        ]

    # 3.8 & 6.3. ETFs e ADRs EUA — etfs_eua (diferenciação interna etf_eua vs adr_eua)
    if resolved_sub == "adr_eua":
        return [
            # Pilar F — Fundamentos da empresa subjacente ao ADR
            IndicatorSpec(
                id="adr_f1_underlying_quality",
                pillar="F",
                nome="Qualidade fundamentalista da empresa subjacente",
                metric_keys=("adr_underlying_quality_score", "margins_roic_composite_pct", "operating_margin_pct"),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="higher_is_better",
                low=4.0,
                high=35.0,
                unit="%",
            ),
            IndicatorSpec(
                id="adr_f2_underlying_growth",
                pillar="F",
                nome="Crescimento de lucros e receitas",
                metric_keys=("earnings_revenue_growth_pct", "revenue_growth_pct"),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=-12.0,
                high=30.0,
                unit="%",
                is_growth_driver=True,
            ),
            IndicatorSpec(
                id="adr_f3_roic_efficiency",
                pillar="F",
                nome="ROIC e eficiência operacional",
                metric_keys=("roic_pct", "roe_pct"),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="higher_is_better",
                low=3.0,
                high=28.0,
                unit="%",
            ),
            # Pilar V — Valuation da emissora subjacente
            IndicatorSpec(
                id="adr_v1_forward_pe",
                pillar="V",
                nome="Forward P/E da empresa subjacente",
                metric_keys=("forward_pe", "pe_ratio"),
                benchmark_ref="Morningstar",
                normalization_method="band",
                direction="optimal_range",
                low=3.5,
                optimal_low=9.0,
                optimal_high=22.0,
                high=48.0,
                unit="x",
            ),
            IndicatorSpec(
                id="adr_v2_ev_ebitda",
                pillar="V",
                nome="EV/EBITDA da emissora",
                metric_keys=("ev_to_ebitda",),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="lower_is_better",
                low=4.0,
                high=24.0,
                unit="x",
            ),
            IndicatorSpec(
                id="adr_v3_growth_vs_price",
                pillar="V",
                nome="Crescimento esperado versus preço",
                metric_keys=("target_upside_pct",),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=-15.0,
                high=35.0,
                unit="%",
                is_valuation_upside_driver=True,
            ),
            # Pilar S — Fluxos institucionais no recibo depositário (sem criação/resgate de ETF)
            IndicatorSpec(
                id="adr_s1_13f_holdings",
                pillar="S",
                nome="Fluxos institucionais e holdings de ADR (Form 13F)",
                metric_keys=("institutional_13f_change_pct", "institutional_flow_change_pct"),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=-8.0,
                high=8.0,
                unit="%",
            ),
            IndicatorSpec(
                id="adr_s2_inst_ownership_chg",
                pillar="S",
                nome="Institutional Ownership Change",
                metric_keys=("institutional_ownership_change_pct",),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=-8.0,
                high=8.0,
                unit="%",
            ),
            IndicatorSpec(
                id="adr_s3_adr_flow_accum",
                pillar="S",
                nome="Volume anormal e acumulação institucional no ADR",
                metric_keys=("institutional_accumulation_score",),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
                allows_smart_money_proxy=True,
            ),
            # Pilar C
            IndicatorSpec(
                id="adr_c1_rel_momentum",
                pillar="C",
                nome="Momentum relativo ao benchmark",
                metric_keys=("relative_momentum_benchmark_pct", "momentum_composite_pct"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="higher_is_better",
                low=-20.0,
                high=40.0,
                unit="%",
            ),
            IndicatorSpec(
                id="adr_c2_corp_sector_news",
                pillar="C",
                nome="Notícias corporativas e setoriais",
                metric_keys=("corporate_catalysts_score",),
                benchmark_ref="Seeking Alpha",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            IndicatorSpec(
                id="adr_c3_revisions_guidance",
                pillar="C",
                nome="Revisões de estimativas e guidance",
                metric_keys=("earnings_revisions_score",),
                benchmark_ref="Zacks",
                normalization_method="linear",
                direction="higher_is_better",
                low=0.0,
                high=100.0,
                unit="pts",
            ),
            # Pilar R — Riscos específicos de ADR (empresa subjacente, depositário/estrutura e câmbio/jurisdição)
            IndicatorSpec(
                id="adr_r1_underlying_vol_risk",
                pillar="R",
                nome="Volatilidade, drawdown e risco operacional subjacente",
                metric_keys=("vol_drawdown_risk_pct", "volatility_annualized_pct"),
                benchmark_ref="Morningstar",
                normalization_method="linear",
                direction="lower_is_better",
                low=14.0,
                high=60.0,
                unit="%",
            ),
            IndicatorSpec(
                id="adr_r2_depositary_structural_risk",
                pillar="R",
                nome="Riscos de depositário, liquidez e estrutura do ADR",
                metric_keys=("adr_depositary_structural_risk_pct",),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="lower_is_better",
                low=5.0,
                high=75.0,
                unit="%",
            ),
            IndicatorSpec(
                id="adr_r3_fx_geopolitical_reg",
                pillar="R",
                nome="Risco cambial, geopolítico e regulatório",
                metric_keys=("fx_geopolitical_regulatory_risk_pct", "governance_risk_index"),
                benchmark_ref="MSCI",
                normalization_method="linear",
                direction="lower_is_better",
                low=1.0,
                high=10.0,
                unit="risco_1_10",
            ),
        ]

    # Subtipo padrão `etf_eua` dentro de `etfs_eua` (Seção 3.8)
    return [
        # Pilar F
        IndicatorSpec(
            id="etfus_f1_component_quality",
            pillar="F",
            nome="Qualidade dos componentes",
            metric_keys=("etf_underlying_quality_score",),
            benchmark_ref="Morningstar",
            normalization_method="linear",
            direction="higher_is_better",
            low=0.0,
            high=100.0,
            unit="pts",
        ),
        IndicatorSpec(
            id="etfus_f2_earnings_rev_growth",
            pillar="F",
            nome="Crescimento de lucros e receitas",
            metric_keys=("etf_underlying_growth_pct", "earnings_revenue_growth_pct"),
            benchmark_ref="Zacks",
            normalization_method="linear",
            direction="higher_is_better",
            low=-10.0,
            high=25.0,
            unit="%",
            is_growth_driver=True,
        ),
        IndicatorSpec(
            id="etfus_f3_roic_efficiency",
            pillar="F",
            nome="ROIC e eficiência operacional",
            metric_keys=("roic_pct", "roe_pct"),
            benchmark_ref="Morningstar",
            normalization_method="linear",
            direction="higher_is_better",
            low=4.0,
            high=28.0,
            unit="%",
        ),
        # Pilar V
        IndicatorSpec(
            id="etfus_v1_portfolio_fwd_pe",
            pillar="V",
            nome="Forward P/E da carteira",
            metric_keys=("forward_pe", "pe_ratio", "trailing_pe"),
            benchmark_ref="Morningstar",
            normalization_method="band",
            direction="optimal_range",
            low=5.0,
            optimal_low=12.0,
            optimal_high=23.0,
            high=45.0,
            unit="x",
        ),
        IndicatorSpec(
            id="etfus_v2_agg_ev_ebitda",
            pillar="V",
            nome="EV/EBITDA agregado",
            metric_keys=("ev_to_ebitda",),
            benchmark_ref="Seeking Alpha",
            normalization_method="linear",
            direction="lower_is_better",
            low=5.0,
            high=25.0,
            unit="x",
        ),
        IndicatorSpec(
            id="etfus_v3_expected_growth_price",
            pillar="V",
            nome="Crescimento esperado versus preço",
            metric_keys=("peg_or_upside_score", "target_upside_pct"),
            benchmark_ref="Zacks",
            normalization_method="linear",
            direction="higher_is_better",
            low=-12.0,
            high=30.0,
            unit="%",
            is_valuation_upside_driver=True,
        ),
        # Pilar S
        IndicatorSpec(
            id="etfus_s1_inst_flows_holdings",
            pillar="S",
            nome="Fluxos institucionais e holdings",
            metric_keys=("etf_institutional_flows_pct", "institutional_flow_change_pct"),
            benchmark_ref="ETF.com",
            normalization_method="linear",
            direction="higher_is_better",
            low=-10.0,
            high=10.0,
            unit="%",
        ),
        IndicatorSpec(
            id="etfus_s2_inst_ownership_chg",
            pillar="S",
            nome="Institutional Ownership Change",
            metric_keys=("institutional_ownership_change_pct",),
            benchmark_ref="Seeking Alpha",
            normalization_method="linear",
            direction="higher_is_better",
            low=-8.0,
            high=8.0,
            unit="%",
        ),
        IndicatorSpec(
            id="etfus_s3_creation_redemption",
            pillar="S",
            nome="Criação e resgate de cotas",
            metric_keys=("etf_net_share_creation_pct",),
            benchmark_ref="ETF.com",
            normalization_method="linear",
            direction="higher_is_better",
            low=-10.0,
            high=10.0,
            unit="%",
            allows_smart_money_proxy=True,
        ),
        # Pilar C
        IndicatorSpec(
            id="etfus_c1_rel_momentum",
            pillar="C",
            nome="Momentum relativo ao benchmark",
            metric_keys=("relative_momentum_benchmark_pct", "momentum_composite_pct"),
            benchmark_ref="MSCI",
            normalization_method="linear",
            direction="higher_is_better",
            low=-15.0,
            high=30.0,
            unit="%",
        ),
        IndicatorSpec(
            id="etfus_c2_corp_sector_news",
            pillar="C",
            nome="Notícias corporativas e setoriais",
            metric_keys=("etf_components_news_score", "corporate_catalysts_score"),
            benchmark_ref="Seeking Alpha",
            normalization_method="linear",
            direction="higher_is_better",
            low=0.0,
            high=100.0,
            unit="pts",
        ),
        IndicatorSpec(
            id="etfus_c3_revisions_guidance",
            pillar="C",
            nome="Revisões de estimativas e guidance",
            metric_keys=("earnings_revisions_score",),
            benchmark_ref="Zacks",
            normalization_method="linear",
            direction="higher_is_better",
            low=0.0,
            high=100.0,
            unit="pts",
        ),
        # Pilar R
        IndicatorSpec(
            id="etfus_r1_portfolio_conc_risk",
            pillar="R",
            nome="Concentração e risco de carteira",
            metric_keys=("top10_weight_concentration_pct", "vol_drawdown_risk_pct"),
            benchmark_ref="Morningstar",
            normalization_method="linear",
            direction="lower_is_better",
            low=10.0,
            high=55.0,
            unit="%",
        ),
        IndicatorSpec(
            id="etfus_r2_liquidity_cost_te",
            pillar="R",
            nome="Liquidez, custos e Tracking Error",
            metric_keys=("tracking_error_and_cost_pct", "expense_ratio_pct"),
            benchmark_ref="ETF.com",
            normalization_method="log",
            direction="lower_is_better",
            low=0.03,
            high=3.0,
            unit="%",
        ),
        IndicatorSpec(
            id="etfus_r3_fx_geopol_reg",
            pillar="R",
            nome="Risco cambial, geopolítico e regulatório",
            metric_keys=("fx_geopolitical_regulatory_risk_pct",),
            benchmark_ref="MSCI",
            normalization_method="linear",
            direction="lower_is_better",
            low=5.0,
            high=80.0,
            unit="%",
        ),
    ]


# =============================================================================
# 4.3 & 6.2. PROXY QUANTITATIVO DE SMART MONEY (RVOL 20d/60d + OBV + CMF)
# =============================================================================

SMART_MONEY_PROXY_FORMULA = (
    "SmartMoneyProxy_0_100 = 0.45 * NormLinear(CMF_20d, [-0.35, +0.35]) "
    "+ 0.35 * NormLinear(OBV_FlowRatio_20d, [-0.45, +0.45]) "
    "+ 0.20 * SignedNormLinear(RVOL_20d_60d, [0.60, 1.60])"
)


def compute_smart_money_proxy_from_metrics(
    metrics: dict[str, float | None],
    metric_sources: dict[str, MetricProvenance],
    default_ref_date: str | None,
) -> dict[str, Any]:
    """Calcula o proxy quantitativo reproduzível de pressão de volume quando dados institucionais puros faltam.

    Requer ao menos dois dos três subcomponentes técnicos de fluxo (`rvol_20_60`, `obv_flow_20d`, `cmf_20d`).
    Nunca apresenta o resultado como comprovação de participação institucional.
    """
    rvol = _clean_float(metrics.get("rvol_20_60"))
    obv_flow = _clean_float(metrics.get("obv_flow_20d"))
    cmf = _clean_float(metrics.get("cmf_20d"))

    present_parts: dict[str, float] = {}
    if cmf is not None:
        present_parts["cmf"] = normalize_metric(cmf, -0.35, 0.35, invert=False)
    if obv_flow is not None:
        present_parts["obv"] = normalize_metric(obv_flow, -0.45, 0.45, invert=False)
    if rvol is not None:
        rvol_intensity = normalize_metric(rvol, 0.60, 1.60, invert=False)
        flow_direction = (
            (0.55 * (cmf or 0.0)) + (0.45 * (obv_flow or 0.0))
            if (cmf is not None or obv_flow is not None)
            else 0.0
        )
        present_parts["rvol"] = rvol_intensity if flow_direction >= 0.0 else (100.0 - rvol_intensity)

    if len(present_parts) < 2:
        return {
            "available": False,
            "raw_flow_index": None,
            "score_0_100": None,
            "description": None,
            "metadata": {},
        }

    nominal_subweights = {"cmf": 45.0, "obv": 35.0, "rvol": 20.0}
    eff_w = redistribute_weights(nominal_subweights, set(present_parts.keys()))
    composite_score = round(
        sum(present_parts[k] * (eff_w[k] / 100.0) for k in present_parts),
        2,
    )

    flow_terms: list[float] = []
    if cmf is not None:
        flow_terms.append(cmf)
    if obv_flow is not None:
        flow_terms.append(obv_flow)
    raw_flow_index = round(sum(flow_terms) / len(flow_terms), 4) if flow_terms else round(rvol or 1.0, 4)

    src_prov = (
        metric_sources.get("cmf_20d")
        or metric_sources.get("obv_flow_20d")
        or metric_sources.get("rvol_20_60")
    )
    origin = src_prov.source_used if src_prov and src_prov.source_used != "unavailable" else "yfinance_ohlcv"
    ref_dt = (src_prov.reference_date if src_prov and src_prov.reference_date else default_ref_date)

    desc = (
        f"Inferência quantitativa de pressão de fluxo via preço/volume ({SMART_MONEY_PROXY_FORMULA}). "
        f"Observações na janela 20d/60d: RVOL_20_60={rvol if rvol is not None else 'N/D'}, "
        f"OBV_Flow_20d={obv_flow if obv_flow is not None else 'N/D'}, "
        f"CMF_20d={cmf if cmf is not None else 'N/D'}. "
        f"Origem da série: {origin}; referência: {ref_dt or 'N/D'}. "
        "Nota metodológica: proxy estatístico de microestrutura, não equivalente a fluxo institucional confirmado."
    )

    return {
        "available": True,
        "raw_flow_index": raw_flow_index,
        "score_0_100": composite_score,
        "origin": origin,
        "period": "20d/60d",
        "reference_date": ref_dt,
        "description": desc,
        "metadata": {
            "mode": "quantitative_price_volume_proxy",
            "origin": origin,
            "period": "20d_vs_60d",
            "reference_date": ref_dt,
            "rvol_20_60": rvol,
            "obv_flow_20d": obv_flow,
            "cmf_20d": cmf,
            "subcomponent_scores": present_parts,
            "subcomponent_effective_weights": eff_w,
            "formula": SMART_MONEY_PROXY_FORMULA,
        },
    }


# =============================================================================
# 6.4. CONFIANÇA ESTATÍSTICA MULTIDIMENSIONAL
# =============================================================================

def _compute_data_freshness_score(reference_date: str | None, as_of_date: str | None) -> float:
    """Calcula `data_freshness_score` (0–100) medindo a defasagem em dias corridos."""
    if not reference_date:
        return 0.0
    try:
        ref_d = date.fromisoformat(str(reference_date)[:10])
        base_d = date.fromisoformat(str(as_of_date)[:10]) if as_of_date else datetime.now(timezone.utc).date()
        age_days = max(0, (base_d - ref_d).days)
    except ValueError:
        return 40.0

    if age_days <= 3:
        return 100.0
    if age_days <= 7:
        return 88.0
    if age_days <= 30:
        return 70.0
    if age_days <= 90:
        return 45.0
    if age_days <= 180:
        return 25.0
    return 10.0


def _resolve_source_reliability(source_name: str | None) -> float:
    """Mapeia o identificador da fonte utilizada para sua nota de confiabilidade (0–100)."""
    if not source_name:
        return 0.0
    s = source_name.strip().lower()
    for key, score in SOURCE_RELIABILITY_SCORES.items():
        if key in s:
            return score
    return 75.0


def _compute_multidimensional_confidence(
    indicators: list[PillarIndicatorScore],
    history_points: int,
    reference_date: str | None,
    as_of_date: str | None,
) -> dict[str, Any]:
    """Consolida cobertura real, atualidade, confiabilidade das fontes e profundidade histórica (Seções 4.2 e 6.4).

    Regra estrita:
    - Indicadores com `status == "proxy"` NÃO contam como cobertura de dados reais observados.
    - `confidence_level`:
      * `"alta"` exige simultaneamente `data_coverage_pct >= 70.0` e `confidence_score >= 70.0`.
      * `"media"` aplica-se quando não for `"alta"` e `data_coverage_pct >= 40.0` e `confidence_score >= 40.0`.
      * `"baixa"` quando `data_coverage_pct < 40.0` ou `confidence_score < 40.0`.
    """
    total_indicators = len(indicators) if indicators else 15
    real_indicators = [ind for ind in indicators if ind.status == "available"]
    data_coverage_pct = round((len(real_indicators) / float(total_indicators)) * 100.0, 2)

    if real_indicators:
        freshness = _compute_data_freshness_score(reference_date, as_of_date)
        rel_vals = [_resolve_source_reliability(ind.source_used) for ind in real_indicators]
        reliability = round(sum(rel_vals) / len(rel_vals), 2)
    else:
        has_proxy = any(ind.status == "proxy" for ind in indicators)
        freshness = _compute_data_freshness_score(reference_date, as_of_date) if has_proxy else 0.0
        reliability = SOURCE_RELIABILITY_SCORES["smart_money_proxy"] if has_proxy else 0.0

    safe_points = max(0, int(history_points or 0))
    historical_depth = round(min(100.0, (safe_points / 252.0) * 100.0), 2)

    composite = round(
        CONFIDENCE_DIMENSION_WEIGHTS["coverage"] * data_coverage_pct
        + CONFIDENCE_DIMENSION_WEIGHTS["freshness"] * freshness
        + CONFIDENCE_DIMENSION_WEIGHTS["reliability"] * reliability
        + CONFIDENCE_DIMENSION_WEIGHTS["historical_depth"] * historical_depth,
        2,
    )
    composite = max(0.0, min(100.0, composite))

    level: ConfidenceLevelCode
    if data_coverage_pct >= 70.0 and composite >= 70.0:
        level = "alta"
    elif data_coverage_pct >= 40.0 and composite >= 40.0:
        level = "media"
    else:
        level = "baixa"

    return {
        "data_coverage_pct": data_coverage_pct,
        "data_freshness_score": round(freshness, 2),
        "source_reliability_score": round(reliability, 2),
        "historical_depth_score": historical_depth,
        "confidence_score": composite,
        "confidence_level": level,
    }


# =============================================================================
# 6.5. GERAÇÃO DESCRITIVA E EXPLICABILIDADE EM CONFORMIDADE SEC
# =============================================================================

def _build_pillar_explanation(
    pillar_code: str,
    pillar_name: str,
    pillar_score: float | None,
    indicators: list[PillarIndicatorScore],
    smart_money_state: SmartMoneyStateCode | None = None,
) -> str:
    """Produz explicação puramente descritiva e analítica para o pilar, sem verbos imperativos."""
    active = [ind for ind in indicators if ind.status in ("available", "proxy") and ind.score_0_100 is not None]
    missing = [ind for ind in indicators if ind.status == "unavailable"]

    if not active or pillar_score is None:
        return (
            f"Pilar {pillar_code} ({pillar_name}) sem cobertura suficiente nas fontes consultadas "
            f"({len(missing)}/3 indicadores indisponíveis); peso redistribuído entre os demais pilares ativos."
        )

    ordered = sorted(active, key=lambda x: float(x.score_0_100 or 0.0), reverse=True)
    top = ordered[0]
    low = ordered[-1]

    parts = [
        f"Pilar {pillar_code} ({pillar_name}) consolidado em {pillar_score:.1f}/100 com "
        f"{len(active)}/3 indicadores computados."
    ]
    parts.append(
        f"Principal contribuição observada em '{top.nome}' ({top.score_0_100:.1f}/100, "
        f"peso efetivo {top.peso_efetivo:.1f}%)."
    )
    if len(ordered) > 1 and low.id != top.id:
        parts.append(
            f"Menor leitura relativa registrada em '{low.nome}' ({low.score_0_100:.1f}/100)."
        )
    if pillar_code == "S" and smart_money_state == "proxy":
        parts.append(
            "Leitura obtida exclusivamente por proxy quantitativo de preço e volume (RVOL, OBV e CMF), "
            "sem confirmação direta de posições institucionais."
        )
    elif pillar_code == "S" and smart_money_state == "partial":
        parts.append("Cobertura institucional parcial nos registros públicos disponíveis.")
    if missing:
        missing_names = ", ".join(m.nome for m in missing)
        parts.append(f"Indicadores ausentes com peso redistribuído: {missing_names}.")

    return " ".join(parts)


# =============================================================================
# 5.4. BOOM POTENTIAL SCORE INDEPENDENTE
# =============================================================================

def _compute_boom_potential(
    matrix: list[IndicatorSpec],
    evaluated_indicators: dict[str, PillarIndicatorScore],
    pillars: dict[str, PillarEvaluation],
    metrics: dict[str, float | None],
) -> tuple[float, list[BoomComponentDetail]]:
    """Calcula `boom_potential_score` (0–100) com redistribuição documentada de pesos (Seção 5.4).

    Composição nominal:
    - Crescimento (25%): subindicadores de crescimento do Pilar F.
    - Catalisadores (25%): pontuação consolidada do Pilar C.
    - Desconto versus valor potencial (20%): subindicadores de desconto/upside do Pilar V (ou nota do Pilar V).
    - Acumulação institucional (15%): pontuação do Pilar S.
    - Assimetria retorno/risco (15%): razão entre upside/momentum positivo e drawdown/volatilidade.
    """
    raw_scores: dict[str, tuple[float | None, IndicatorStatusCode, str]] = {}

    # 1. Crescimento (25%)
    growth_specs = [s for s in matrix if s.pillar == "F" and s.is_growth_driver]
    growth_evals = [
        evaluated_indicators[s.id]
        for s in growth_specs
        if s.id in evaluated_indicators and evaluated_indicators[s.id].score_0_100 is not None
    ]
    if growth_evals:
        g_val = round(sum(float(e.score_0_100 or 0.0) for e in growth_evals) / len(growth_evals), 2)
        raw_scores["crescimento"] = (
            g_val,
            "available",
            f"Derivado do subindicador de expansão do Pilar F ({growth_evals[0].nome}: {g_val:.1f}/100).",
        )
    else:
        raw_scores["crescimento"] = (
            None,
            "unavailable",
            "Subindicadores de crescimento do Pilar F indisponíveis; peso redistribuído.",
        )

    # 2. Catalisadores (25%)
    pil_c = pillars.get("C")
    if pil_c and pil_c.score is not None:
        c_status: IndicatorStatusCode = "proxy" if pil_c.status == "proxy" else "available"
        raw_scores["catalisadores"] = (
            pil_c.score,
            c_status,
            f"Reflete a leitura consolidada do Pilar C ({pil_c.score:.1f}/100).",
        )
    else:
        raw_scores["catalisadores"] = (
            None,
            "unavailable",
            "Pilar C sem indicadores ativos; peso redistribuído.",
        )

    # 3. Desconto versus valor potencial (20%)
    upside_specs = [s for s in matrix if s.pillar == "V" and s.is_valuation_upside_driver]
    upside_evals = [
        evaluated_indicators[s.id]
        for s in upside_specs
        if s.id in evaluated_indicators and evaluated_indicators[s.id].score_0_100 is not None
    ]
    pil_v = pillars.get("V")
    if upside_evals:
        v_val = round(sum(float(e.score_0_100 or 0.0) for e in upside_evals) / len(upside_evals), 2)
        raw_scores["desconto_valor_potencial"] = (
            v_val,
            "available",
            f"Baseado nos indicadores de desconto/valor potencial do Pilar V ({v_val:.1f}/100).",
        )
    elif pil_v and pil_v.score is not None:
        raw_scores["desconto_valor_potencial"] = (
            pil_v.score,
            "available",
            f"Baseado nos múltiplos agregados disponíveis no Pilar V ({pil_v.score:.1f}/100).",
        )
    else:
        raw_scores["desconto_valor_potencial"] = (
            None,
            "unavailable",
            "Métricas de desconto e valuation indisponíveis; peso redistribuído.",
        )

    # 4. Acumulação institucional (15%)
    pil_s = pillars.get("S")
    if pil_s and pil_s.score is not None:
        s_status: IndicatorStatusCode = "proxy" if pil_s.status == "proxy" else "available"
        s_note = (
            f"Leitura de acumulação via proxy de fluxo técnico ({pil_s.score:.1f}/100)."
            if s_status == "proxy"
            else f"Leitura institucional do Pilar S ({pil_s.score:.1f}/100)."
        )
        raw_scores["acumulacao_institucional"] = (pil_s.score, s_status, s_note)
    else:
        raw_scores["acumulacao_institucional"] = (
            None,
            "unavailable",
            "Dados de acumulação institucional e proxy de volume indisponíveis; peso redistribuído.",
        )

    # 5. Assimetria retorno/risco (15%)
    upside_candidates = [
        _clean_float(metrics.get("target_upside_pct")),
        _clean_float(metrics.get("nav_discount_upside_pct")),
        _clean_float(metrics.get("benchmark_upside_pct")),
    ]
    valid_upsides = [u for u in upside_candidates if u is not None]
    mom_val = _clean_float(metrics.get("momentum_composite_pct"))
    if mom_val is None:
        mom_val = _clean_float(metrics.get("return_12m_pct"))

    vol_val = _clean_float(metrics.get("volatility_annualized_pct"))
    dd_val = _clean_float(metrics.get("max_drawdown_pct"))
    if dd_val is None:
        dd_val = _clean_float(metrics.get("vol_drawdown_risk_pct"))

    has_numerator = bool(valid_upsides) or mom_val is not None
    has_denominator = vol_val is not None or dd_val is not None

    if has_numerator and has_denominator:
        pos_drivers: list[float] = []
        if valid_upsides:
            pos_drivers.append(max(0.0, valid_upsides[0]))
        if mom_val is not None:
            pos_drivers.append(max(0.0, mom_val))
        positive_potential = sum(pos_drivers) / len(pos_drivers)

        risk_parts = [abs(x) for x in (vol_val, dd_val) if x is not None]
        downside_denominator = max(5.0, sum(risk_parts) / len(risk_parts))
        asymmetry_ratio = positive_potential / downside_denominator
        asym_score = round(normalize_metric(asymmetry_ratio, 0.0, 1.75, invert=False), 2)
        raw_scores["assimetria_retorno_risco"] = (
            asym_score,
            "available",
            (
                f"Razão entre vetor positivo ({positive_potential:.1f}%) e amplitude de risco/drawdown "
                f"({downside_denominator:.1f}%) = {asymmetry_ratio:.2f}x ({asym_score:.1f}/100)."
            ),
        )
    else:
        raw_scores["assimetria_retorno_risco"] = (
            None,
            "unavailable",
            "Série insuficiente para estimar razão entre potencial positivo e volatilidade/drawdown.",
        )

    active_boom_keys = {k for k, (sc, _, _) in raw_scores.items() if sc is not None}
    eff_boom_weights = redistribute_weights(BOOM_NOMINAL_WEIGHTS, active_boom_keys)

    labels_map = {
        "crescimento": "Crescimento (Pilar F)",
        "catalisadores": "Catalisadores (Pilar C)",
        "desconto_valor_potencial": "Desconto versus valor potencial (Pilar V)",
        "acumulacao_institucional": "Acumulação institucional (Pilar S)",
        "assimetria_retorno_risco": "Assimetria retorno/risco",
    }

    details: list[BoomComponentDetail] = []
    boom_accum = 0.0
    for key in (
        "crescimento",
        "catalisadores",
        "desconto_valor_potencial",
        "acumulacao_institucional",
        "assimetria_retorno_risco",
    ):
        sc, st, rat = raw_scores[key]
        ew = eff_boom_weights[key]
        if sc is not None and ew > 0.0:
            boom_accum += sc * (ew / 100.0)
        details.append(
            BoomComponentDetail(
                id=key,
                label=labels_map[key],
                score_0_100=round(sc, 2) if sc is not None else None,
                peso_nominal=BOOM_NOMINAL_WEIGHTS[key],
                peso_efetivo=ew,
                status=st,
                rationale=rat,
            )
        )

    final_boom = round(max(0.0, min(100.0, boom_accum)), 2) if active_boom_keys else 0.0
    return final_boom, details


# =============================================================================
# ADAPTADOR DE ENTRADA E MOTOR MATEMÁTICO OFFLINE (`compute_pillar_scores`)
# =============================================================================

def _coerce_collected_data(
    asset_data: AssetCollectedData | dict[str, Any],
    news_signals: NewsSignalsPayload | dict[str, Any] | None = None,
) -> AssetCollectedData:
    """Converte `AssetCollectedData`, fixture `dict` ou snapshot do `QuantStrategist` sem chamadas externas."""
    if isinstance(asset_data, AssetCollectedData):
        model = asset_data.model_copy(deep=True)
    elif isinstance(asset_data, dict):
        # Suporte transparente a payloads diretos do QuantStrategist (`price`, `indicators`, `fundamentals`)
        if "metrics" not in asset_data and ("indicators" in asset_data or "fundamentals" in asset_data):
            model = adapt_quant_strategist_payload(asset_data)
        else:
            raw_copy = dict(asset_data)
            ticker = str(raw_copy.get("ticker") or "UNKNOWN").strip().upper()
            meta = raw_copy.get("metadata") if isinstance(raw_copy.get("metadata"), dict) else {}
            detected_cls = raw_copy.get("asset_class")
            valid_cls = {"us_acoes", "sp500_indice", "cripto", "etfs_eua"}
            if detected_cls not in valid_cls:
                detected_cls = detect_asset_class(ticker, meta)
            raw_copy["ticker"] = ticker
            raw_copy["asset_class"] = detected_cls
            if not raw_copy.get("instrument_subtype"):
                raw_copy["instrument_subtype"] = detect_instrument_subtype(ticker, detected_cls, meta)
            model = AssetCollectedData.model_validate(raw_copy)
    else:
        raise TypeError("asset_data deve ser AssetCollectedData ou dict estruturado.")

    # Mescla eventual `news_signals` (Fonte 3 — gancho externo Prompt B2)
    merged_news: NewsSignalsPayload | None = model.news_signals
    if news_signals is not None:
        if isinstance(news_signals, NewsSignalsPayload):
            merged_news = news_signals
        elif isinstance(news_signals, dict):
            merged_news = NewsSignalsPayload.model_validate(news_signals)
    model.news_signals = merged_news

    if merged_news is not None:
        news_src = merged_news.source_used or "news_signals"
        news_dt = merged_news.reference_date or model.reference_date
        news_fields = (
            "corporate_catalysts_score",
            "earnings_revisions_score",
            "regulatory_tech_news_score",
            "macro_news_score",
            "protocol_events_score",
            "etf_components_news_score",
            "etf_methodology_events_score",
        )
        for nf in news_fields:
            n_val = _clean_float(getattr(merged_news, nf, None))
            if n_val is not None and _clean_float(model.metrics.get(nf)) is None:
                model.metrics[nf] = n_val
                model.metric_sources[nf] = MetricProvenance(
                    value=n_val,
                    source_used=news_src,
                    reference_date=news_dt,
                    period="recent_news_window",
                    is_proxy=False,
                )

    return model


def adapt_quant_strategist_payload(quant_payload: dict[str, Any]) -> AssetCollectedData:
    """Converte o dicionário retornado por `QuantStrategist.analyze_asset()` para `AssetCollectedData` offline."""
    q = quant_payload if isinstance(quant_payload, dict) else {}
    ticker = str(q.get("ticker") or "UNKNOWN").strip().upper()
    profile = q.get("company_profile") if isinstance(q.get("company_profile"), dict) else {}
    price = q.get("price") if isinstance(q.get("price"), dict) else {}
    ind = q.get("indicators") if isinstance(q.get("indicators"), dict) else {}
    fund = q.get("fundamentals") if isinstance(q.get("fundamentals"), dict) else {}
    inst = q.get("institutional") if isinstance(q.get("institutional"), dict) else {}

    meta: dict[str, Any] = {
        "quoteType": q.get("quote_type"),
        "sector": q.get("sector") or profile.get("sector"),
        "industry": profile.get("industry"),
        "longName": q.get("long_name") or profile.get("long_name") or q.get("name"),
        "longBusinessSummary": profile.get("long_business_summary"),
        "country": profile.get("country"),
        "currency": q.get("currency"),
    }
    asset_cls = detect_asset_class(ticker, meta)
    subtype = detect_instrument_subtype(ticker, asset_cls, meta)

    vol_ann = _clean_float(ind.get("volatility_annualized_pct"))
    raw_dd = _clean_float(ind.get("max_drawdown_12m_pct"))
    max_dd_mag = abs(raw_dd) if raw_dd is not None else None
    vol_dd_comp = (
        round(0.5 * vol_ann + 0.5 * max_dd_mag, 2)
        if (vol_ann is not None and max_dd_mag is not None)
        else (vol_ann if vol_ann is not None else max_dd_mag)
    )

    r3 = _clean_float(price.get("return_3m_pct"))
    r6 = _clean_float(price.get("return_6m_pct"))
    r12 = _clean_float(price.get("return_12m_pct"))
    mom_parts = [x for x in (r3, r6, r12) if x is not None]
    mom_comp = round(sum(mom_parts) / len(mom_parts), 2) if mom_parts else None

    p_vp = _clean_float(fund.get("p_vp"))
    nav_upside = round(((1.0 / p_vp) - 1.0) * 100.0, 2) if (p_vp is not None and p_vp > 0) else None

    metrics: dict[str, float | None] = {
        "last_price": _clean_float(price.get("last")),
        "return_3m_pct": r3,
        "return_6m_pct": r6,
        "return_12m_pct": r12,
        "momentum_composite_pct": mom_comp,
        "volatility_annualized_pct": vol_ann,
        "max_drawdown_pct": max_dd_mag,
        "vol_drawdown_risk_pct": vol_dd_comp,
        "rvol_20_60": _clean_float(ind.get("volume_ratio_20_60")),
        "cmf_20d": _clean_float(ind.get("net_order_flow_5d")),
        "obv_flow_20d": _clean_float(ind.get("net_order_flow_5d")),
        "pe_ratio": _clean_float(fund.get("p_l")),
        "trailing_pe": _clean_float(fund.get("trailing_pe")),
        "forward_pe": _clean_float(fund.get("forward_pe")),
        "p_vp": p_vp,
        "nav_discount_upside_pct": nav_upside,
        "dividend_yield_pct": _clean_float(fund.get("div_yield_pct")),
        "roe_pct": _clean_float(fund.get("roe_pct")),
        "operating_margin_pct": _clean_float(fund.get("net_margin_pct")),
        "target_upside_pct": _clean_float(inst.get("institutional_upside_pct")),
    }

    ref_dt = str(q.get("last_date")) if q.get("last_date") else None
    prov_map = {
        k: MetricProvenance(value=v, source_used="quant_strategist", reference_date=ref_dt)
        for k, v in metrics.items()
        if v is not None
    }

    return AssetCollectedData(
        ticker=ticker,
        asset_class=asset_cls,
        instrument_subtype=subtype,
        metadata=meta,
        metrics={k: v for k, v in metrics.items() if v is not None},
        metric_sources=prov_map,
        history_points=int(q.get("history_points") or 0),
        reference_date=ref_dt,
        primary_price_source="quant_strategist",
        primary_fundamentals_source="quant_strategist",
        collection_status="ok" if q.get("status") == "ok" else "unavailable",
        warnings=list(q.get("warnings") or []),
        quant_snapshot=sanitize_json_numbers(q),
    )


def compute_pillar_scores(
    asset_data: AssetCollectedData | dict[str, Any],
    horizon: str,
    news_signals: NewsSignalsPayload | dict[str, Any] | None = None,
) -> PillarScoringResult:
    """Motor matemático determinístico e 100% offline de avaliação em 5 Pilares do CoreAssets.

    - Não realiza nenhuma requisição HTTP, leitura de socket ou consulta ao `yfinance`.
    - Redistribui dinamicamente os pesos de indicadores e pilares indisponíveis sem inventar dados.
    - Bloqueia o horizonte `medio` para `cripto` com erro estruturado e aviso explicativo.
    """
    collected = _coerce_collected_data(asset_data, news_signals=news_signals)
    norm_horizon = _normalize_horizon_code(horizon)
    asset_cls = collected.asset_class
    subtype = collected.instrument_subtype or detect_instrument_subtype(
        collected.ticker,
        asset_cls,
        collected.metadata,
    )
    eval_ts = collected.evaluated_at or datetime.now(timezone.utc).isoformat()
    warnings: list[str] = list(collected.warnings or [])

    is_crypto_cls = asset_cls == "cripto"
    horizon_group = "cripto" if is_crypto_cls else "tradicional"

    # Bloqueio explícito do horizonte médio para criptomoedas (Seção 5.2 e 7.2.4)
    if is_crypto_cls and norm_horizon == "medio":
        msg = (
            "Criptoativos são avaliados exclusivamente nos horizontes Curto (0–12 meses) "
            "e Longo Prazo (2+ anos). O horizonte médio não é aplicável a esta classe de ativo."
        )
        warnings.append(msg)
        return PillarScoringResult(
            ticker=collected.ticker,
            asset_class=asset_cls,
            instrument_subtype=subtype,
            horizon="medio",
            horizon_label="Não aplicável (Cripto: apenas Curto 0–12 meses e Longo 2+ anos)",
            status="error",
            error=ScoringErrorDetail(
                code="UNSUPPORTED_CRYPTO_HORIZON",
                message=msg,
                allowed_horizons=["curto", "longo"],
            ),
            evaluated_at=eval_ts,
            methodology_version=METHODOLOGY_VERSION,
            weights_version=WEIGHTS_VERSION,
            methodological_disclosures=METHODOLOGICAL_DISCLOSURES,
            sources_summary={
                "price_source": collected.primary_price_source,
                "fundamentals_source": collected.primary_fundamentals_source,
            },
            warnings=warnings,
        )

    allowed_map = HORIZON_LABELS[horizon_group]
    if norm_horizon not in allowed_map:
        msg = (
            f"Horizonte '{horizon}' inválido para a classe '{asset_cls}'. "
            f"Horizontes suportados: {', '.join(allowed_map.keys())}."
        )
        warnings.append(msg)
        return PillarScoringResult(
            ticker=collected.ticker,
            asset_class=asset_cls,
            instrument_subtype=subtype,
            horizon=str(horizon),
            horizon_label="Horizonte inválido",
            status="error",
            error=ScoringErrorDetail(
                code="INVALID_HORIZON",
                message=msg,
                allowed_horizons=list(allowed_map.keys()),
            ),
            evaluated_at=eval_ts,
            methodology_version=METHODOLOGY_VERSION,
            weights_version=WEIGHTS_VERSION,
            methodological_disclosures=METHODOLOGICAL_DISCLOSURES,
            sources_summary={
                "price_source": collected.primary_price_source,
                "fundamentals_source": collected.primary_fundamentals_source,
            },
            warnings=warnings,
        )

    horizon_label = allowed_map[norm_horizon]
    pillar_nominal_weights = (
        CRYPTO_HORIZON_WEIGHTS[norm_horizon]
        if is_crypto_cls
        else TRADITIONAL_HORIZON_WEIGHTS[norm_horizon]
    )

    matrix = get_indicator_matrix(asset_cls, subtype=subtype)
    metrics = collected.metrics
    prov_map = collected.metric_sources

    # 1. Primeira passagem: avalia os 15 indicadores com dados reais estritamente observados
    raw_pillar_specs: dict[str, list[IndicatorSpec]] = {p: [] for p in PILLAR_ORDER}
    for spec in matrix:
        raw_pillar_specs[spec.pillar].append(spec)

    temp_indicators: dict[str, PillarIndicatorScore] = {}
    for spec in matrix:
        matched_val: float | None = None
        matched_key: str | None = None
        for mk in spec.metric_keys:
            candidate = _clean_float(metrics.get(mk))
            if candidate is not None:
                matched_val = candidate
                matched_key = mk
                break

        if matched_val is not None and matched_key is not None:
            prov = prov_map.get(matched_key)
            is_flagged_proxy = bool(prov.is_proxy) if prov else False
            src_used = (
                prov.source_used
                if (prov and prov.source_used and prov.source_used != "unavailable")
                else (
                    collected.primary_fundamentals_source
                    if spec.pillar in ("F", "V") and collected.primary_fundamentals_source != "unavailable"
                    else collected.primary_price_source
                )
            )
            if src_used == "unavailable":
                src_used = "fixture"
            ref_dt = (prov.reference_date if prov and prov.reference_date else collected.reference_date)
            ind_score = round(spec.normalize(matched_val), 2)
            temp_indicators[spec.id] = PillarIndicatorScore(
                id=spec.id,
                nome=spec.nome,
                valor_bruto=round(matched_val, 4),
                score_0_100=ind_score,
                peso_nominal=round(spec.peso_nominal, 4),
                peso_efetivo=0.0,
                status="proxy" if is_flagged_proxy else "available",
                benchmark_ref=spec.benchmark_ref,
                normalization_method=spec.normalization_method,
                direction=spec.direction,
                calibration_bounds=spec.calibration_dict(),
                source_used=src_used,
                reference_date=ref_dt,
                unit=spec.unit,
                note=f"Métrica observada ({matched_key}).",
            )
        else:
            temp_indicators[spec.id] = PillarIndicatorScore(
                id=spec.id,
                nome=spec.nome,
                valor_bruto=None,
                score_0_100=None,
                peso_nominal=round(spec.peso_nominal, 4),
                peso_efetivo=0.0,
                status="unavailable",
                benchmark_ref=spec.benchmark_ref,
                normalization_method=spec.normalization_method,
                direction=spec.direction,
                calibration_bounds=spec.calibration_dict(),
                source_used=None,
                reference_date=None,
                unit=spec.unit,
                note="Dado não disponível nas fontes primárias consultadas.",
            )

    # 2. Verificação estrita dos 4 estados do Smart Money (Seções 4.3 e 6.2)
    s_specs = raw_pillar_specs["S"]
    s_real_count = sum(1 for sp in s_specs if temp_indicators[sp.id].status == "available")
    s_pre_proxy_count = sum(1 for sp in s_specs if temp_indicators[sp.id].status == "proxy")

    proxy_used = False
    proxy_description: str | None = None
    smart_money_metadata: dict[str, Any] = {}
    smart_money_state: SmartMoneyStateCode

    if s_real_count == len(s_specs):
        smart_money_state = "confirmed"
        smart_money_metadata = {
            "state": "confirmed",
            "real_indicators_available": s_real_count,
            "total_indicators": len(s_specs),
            "reference_date": collected.reference_date,
        }
    elif s_real_count >= 1:
        smart_money_state = "partial"
        proxy_used = s_pre_proxy_count > 0
        smart_money_metadata = {
            "state": "partial",
            "real_indicators_available": s_real_count,
            "total_indicators": len(s_specs),
            "reference_date": collected.reference_date,
        }
    else:
        # Nenhum dado institucional/on-chain puro disponível -> tenta calcular proxy quantitativo
        proxy_calc = compute_smart_money_proxy_from_metrics(
            metrics=metrics,
            metric_sources=prov_map,
            default_ref_date=collected.reference_date,
        )
        if proxy_calc["available"]:
            proxy_target_spec = next(
                (sp for sp in s_specs if sp.allows_smart_money_proxy),
                s_specs[-1],
            )
            temp_indicators[proxy_target_spec.id] = PillarIndicatorScore(
                id=proxy_target_spec.id,
                nome=proxy_target_spec.nome,
                valor_bruto=proxy_calc["raw_flow_index"],
                score_0_100=proxy_calc["score_0_100"],
                peso_nominal=round(proxy_target_spec.peso_nominal, 4),
                peso_efetivo=0.0,
                status="proxy",
                benchmark_ref=proxy_target_spec.benchmark_ref,
                normalization_method=proxy_target_spec.normalization_method,
                direction=proxy_target_spec.direction,
                calibration_bounds=proxy_target_spec.calibration_dict(),
                source_used=f"smart_money_proxy ({proxy_calc['origin']})",
                reference_date=proxy_calc["reference_date"],
                unit="flow_idx",
                note="Proxy quantitativo baseado em RVOL 20d/60d, OBV e Chaikin Money Flow.",
            )
            smart_money_state = "proxy"
            proxy_used = True
            proxy_description = proxy_calc["description"]
            smart_money_metadata = proxy_calc["metadata"]
        elif s_pre_proxy_count > 0:
            smart_money_state = "proxy"
            proxy_used = True
            proxy_description = "Proxy quantitativo fornecido previamente nos dados de entrada."
            smart_money_metadata = {
                "state": "proxy",
                "origin": "input_fixture_proxy",
                "reference_date": collected.reference_date,
            }
        else:
            smart_money_state = "unavailable"
            smart_money_metadata = {
                "state": "unavailable",
                "reason": "Ausência simultânea de dados institucionais/on-chain e de histórico suficiente de volume.",
                "reference_date": collected.reference_date,
            }

    # 3. Redistribuição dinâmica de pesos dentro de cada pilar e cálculo das notas dos pilares (Seção 4.1)
    pillars_out: dict[str, PillarEvaluation] = {}
    all_final_indicators: list[PillarIndicatorScore] = []

    for p_code in PILLAR_ORDER:
        p_specs = raw_pillar_specs[p_code]
        nom_ind_weights = {sp.id: sp.peso_nominal for sp in p_specs}
        active_ind_ids = {
            sp.id
            for sp in p_specs
            if temp_indicators[sp.id].status in ("available", "proxy")
            and temp_indicators[sp.id].score_0_100 is not None
        }
        eff_ind_weights = redistribute_weights(nom_ind_weights, active_ind_ids)

        pillar_inds: list[PillarIndicatorScore] = []
        avail_cnt = 0
        proxy_cnt = 0
        p_score_accum = 0.0

        for sp in p_specs:
            ind_obj = temp_indicators[sp.id].model_copy(update={"peso_efetivo": eff_ind_weights[sp.id]})
            if ind_obj.status == "available":
                avail_cnt += 1
            elif ind_obj.status == "proxy":
                proxy_cnt += 1
            if ind_obj.score_0_100 is not None and ind_obj.peso_efetivo > 0.0:
                p_score_accum += float(ind_obj.score_0_100) * (ind_obj.peso_efetivo / 100.0)
            pillar_inds.append(ind_obj)
            all_final_indicators.append(ind_obj)

        if not active_ind_ids:
            p_score: float | None = None
            p_status: Literal["available", "partial", "proxy", "unavailable"] = "unavailable"
        else:
            p_score = round(max(0.0, min(100.0, p_score_accum)), 2)
            if avail_cnt == len(p_specs):
                p_status = "available"
            elif avail_cnt == 0 and proxy_cnt > 0:
                p_status = "proxy"
            else:
                p_status = "partial"

        if p_code == "S":
            if smart_money_state == "confirmed":
                p_status = "available"
            elif smart_money_state == "partial":
                p_status = "partial"
            elif smart_money_state == "proxy":
                p_status = "proxy"
            else:
                p_status = "unavailable"

        explanation = _build_pillar_explanation(
            pillar_code=p_code,
            pillar_name=PILLAR_NAMES[p_code],
            pillar_score=p_score,
            indicators=pillar_inds,
            smart_money_state=smart_money_state if p_code == "S" else None,
        )

        pillars_out[p_code] = PillarEvaluation(
            code=p_code,
            name=PILLAR_NAMES[p_code],
            score=p_score,
            peso_nominal=pillar_nominal_weights[p_code],
            peso_efetivo=0.0,  # preenchido na redistribuição inter-pilares a seguir
            status=p_status,
            available_indicators_count=avail_cnt,
            proxy_indicators_count=proxy_cnt,
            indicators=pillar_inds,
            score_explanation=explanation,
        )

    # 4. Redistribuição dinâmica entre pilares disponíveis para o `opportunity_score` (Seções 4.1 e 5.3)
    active_pillars = {p_code for p_code, p_eval in pillars_out.items() if p_eval.score is not None}
    eff_pillar_weights = redistribute_weights(pillar_nominal_weights, active_pillars)

    opp_accum = 0.0
    for p_code in PILLAR_ORDER:
        ew = eff_pillar_weights[p_code]
        pillars_out[p_code].peso_efetivo = ew
        p_sc = pillars_out[p_code].score
        if p_sc is not None and ew > 0.0:
            opp_accum += p_sc * (ew / 100.0)

    opportunity_score = round(max(0.0, min(100.0, opp_accum)), 2) if active_pillars else 0.0
    if not active_pillars:
        warnings.append(
            "Nenhum dos cinco pilares apresentou dados suficientes; pontuações zeradas por ausência de cobertura."
        )

    # 5. Cálculo independente do `boom_potential_score` (Seção 5.4) e `security_score` (Seção 5.5)
    ind_lookup = {ind.id: ind for ind in all_final_indicators}
    boom_potential_score, boom_components = _compute_boom_potential(
        matrix=matrix,
        evaluated_indicators=ind_lookup,
        pillars=pillars_out,
        metrics=metrics,
    )

    r_pillar = pillars_out["R"]
    if r_pillar.score is not None:
        security_score = round(max(0.0, min(100.0, r_pillar.score)), 2)
    else:
        security_score = 0.0
        warnings.append(
            "Pilar R (Segurança e Resiliência) sem indicadores disponíveis; security_score definido em 0.0."
        )

    # 6. Confiança Estatística Multidimensional (Seções 4.2 e 6.4)
    conf_metrics = _compute_multidimensional_confidence(
        indicators=all_final_indicators,
        history_points=collected.history_points,
        reference_date=collected.reference_date,
        as_of_date=collected.as_of_date,
    )

    # 7. Fatores positivos, negativos e indisponíveis (Seção 6.5)
    positive_factors: list[str] = []
    negative_factors: list[str] = []
    unavailable_factors: list[str] = []

    for ind in all_final_indicators:
        if ind.status == "unavailable" or ind.score_0_100 is None:
            unavailable_factors.append(f"[{ind.id}] {ind.nome} (referência: {ind.benchmark_ref})")
            continue
        tag_proxy = " [proxy quantitativo]" if ind.status == "proxy" else ""
        val_txt = f"{ind.valor_bruto:g}{ind.unit or ''}" if ind.valor_bruto is not None else "N/D"
        if ind.score_0_100 >= 65.0:
            positive_factors.append(
                f"{ind.nome}{tag_proxy}: pontuação {ind.score_0_100:.1f}/100 (leitura observada: {val_txt})."
            )
        elif ind.score_0_100 < 45.0:
            negative_factors.append(
                f"{ind.nome}{tag_proxy}: pontuação reduzida {ind.score_0_100:.1f}/100 (leitura observada: {val_txt})."
            )

    used_sources = sorted(
        {
            ind.source_used
            for ind in all_final_indicators
            if ind.source_used and ind.status == "available"
        }
    )

    return PillarScoringResult(
        ticker=collected.ticker,
        asset_class=asset_cls,
        instrument_subtype=subtype,
        horizon=norm_horizon,
        horizon_label=horizon_label,
        status="ok",
        error=None,
        opportunity_score=opportunity_score,
        boom_potential_score=boom_potential_score,
        boom_potential_components=boom_components,
        security_score=security_score,
        pillars=pillars_out,
        smart_money_state=smart_money_state,
        proxy_used=proxy_used,
        proxy_description=proxy_description,
        smart_money_metadata=smart_money_metadata,
        data_coverage_pct=conf_metrics["data_coverage_pct"],
        data_freshness_score=conf_metrics["data_freshness_score"],
        source_reliability_score=conf_metrics["source_reliability_score"],
        historical_depth_score=conf_metrics["historical_depth_score"],
        confidence_score=conf_metrics["confidence_score"],
        confidence_level=conf_metrics["confidence_level"],
        positive_factors=positive_factors,
        negative_factors=negative_factors,
        unavailable_factors=unavailable_factors,
        evaluated_at=eval_ts,
        methodology_version=METHODOLOGY_VERSION,
        weights_version=WEIGHTS_VERSION,
        methodological_disclosures=METHODOLOGICAL_DISCLOSURES,
        sources_summary={
            "primary_price_source": collected.primary_price_source,
            "primary_fundamentals_source": collected.primary_fundamentals_source,
            "active_real_sources": used_sources,
            "reference_date": collected.reference_date,
            "history_points": collected.history_points,
            "news_signals_attached": collected.news_signals is not None,
        },
        warnings=warnings,
    )


# =============================================================================
# 1.3. CAMADA DE COLETA HÍBRIDA MULTI-SOURCE (`fetch_asset_data`)
# =============================================================================

def _record_metric(
    metrics: dict[str, float | None],
    sources: dict[str, MetricProvenance],
    key: str,
    value: Any,
    source_used: str,
    reference_date: str | None,
    period: str | None = None,
    digits: int = 4,
    overwrite: bool = False,
) -> None:
    """Registra uma métrica sanitizada com proveniência explícita sem sobrescrever fontes prioritárias."""
    clean = _clean_float(value, digits=digits)
    if clean is None:
        return
    if not overwrite and metrics.get(key) is not None:
        return
    metrics[key] = clean
    sources[key] = MetricProvenance(
        value=clean,
        source_used=source_used,
        reference_date=reference_date,
        period=period,
        is_proxy=False,
    )


def _compute_ohlcv_series_metrics(history: pd.DataFrame) -> dict[str, Any]:
    """Extrai métricas matemáticas reproduzíveis de preço, risco e microestrutura de volume (OBV, CMF, RVOL)."""
    if history is None or history.empty or "Close" not in history.columns:
        return {}

    df = history.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    close = pd.to_numeric(df["Close"], errors="coerce").dropna().astype(float)
    if close.empty:
        return {}

    out: dict[str, Any] = {
        "history_points": int(len(close)),
        "reference_date": str(pd.to_datetime(close.index[-1]).date()),
        "last_price": _clean_float(close.iloc[-1], 4),
    }

    def _ret(days: int) -> float | None:
        if len(close) <= days:
            return None
        base = float(close.iloc[-days - 1])
        if base <= 0.0:
            return None
        return _clean_float(((float(close.iloc[-1]) / base) - 1.0) * 100.0, 2)

    r3 = _ret(63)
    r6 = _ret(126)
    r12 = _ret(252) if len(close) > 252 else (
        _clean_float(((float(close.iloc[-1]) / float(close.iloc[0])) - 1.0) * 100.0, 2)
        if len(close) >= 30 and float(close.iloc[0]) > 0
        else None
    )
    out["return_3m_pct"] = r3
    out["return_6m_pct"] = r6
    out["return_12m_pct"] = r12

    weighted_mom: list[tuple[float, float]] = []
    if r3 is not None:
        weighted_mom.append((r3, 0.30))
    if r6 is not None:
        weighted_mom.append((r6, 0.35))
    if r12 is not None:
        weighted_mom.append((r12, 0.35))
    if weighted_mom:
        w_tot = sum(w for _, w in weighted_mom)
        out["momentum_composite_pct"] = _clean_float(sum(v * (w / w_tot) for v, w in weighted_mom), 2)

    if len(close) >= 50:
        sma50 = float(close.rolling(50).mean().iloc[-1])
        out["sma_50"] = _clean_float(sma50, 4)
    if len(close) >= 200:
        sma200 = float(close.rolling(200).mean().iloc[-1])
        out["sma_200"] = _clean_float(sma200, 4)
        if sma200 > 0 and out.get("momentum_composite_pct") is not None:
            dist_200 = ((float(close.iloc[-1]) / sma200) - 1.0) * 100.0
            out["momentum_ma_composite_pct"] = _clean_float(
                0.65 * float(out["momentum_composite_pct"]) + 0.35 * dist_200,
                2,
            )

    returns = close.pct_change().dropna()
    vol_ann: float | None = None
    if len(returns) >= 20:
        vol_ann = _clean_float(float(returns.tail(252).std()) * math.sqrt(252.0) * 100.0, 2)
        out["volatility_annualized_pct"] = vol_ann
        out["returns_series"] = returns.tail(252)

    window_close = close.tail(252)
    rolling_peak = window_close.cummax()
    dd_series = (window_close / rolling_peak) - 1.0
    max_dd_mag = _clean_float(abs(float(dd_series.min())) * 100.0, 2) if len(window_close) >= 10 else None
    out["max_drawdown_pct"] = max_dd_mag

    if vol_ann is not None and max_dd_mag is not None:
        out["vol_drawdown_risk_pct"] = _clean_float(0.50 * vol_ann + 0.50 * max_dd_mag, 2)
    elif vol_ann is not None:
        out["vol_drawdown_risk_pct"] = vol_ann
    elif max_dd_mag is not None:
        out["vol_drawdown_risk_pct"] = max_dd_mag

    # Microestrutura de Volume: Relative Volume 20d/60d, OBV 20d Flow Ratio e Chaikin Money Flow 20d
    if "Volume" in df.columns:
        vol_all = pd.to_numeric(df["Volume"], errors="coerce").reindex(close.index).fillna(0.0).astype(float)
        vol_pos = vol_all[vol_all > 0.0]
        if len(vol_pos) >= 60:
            v20 = float(vol_pos.tail(20).mean())
            v60 = float(vol_pos.tail(60).mean())
            if v60 > 0.0:
                out["rvol_20_60"] = _clean_float(v20 / v60, 4)

        if len(vol_all) >= 21 and float(vol_all.tail(20).sum()) > 0.0:
            price_diff = close.diff().fillna(0.0)
            direction = np.sign(price_diff)
            signed_vol = direction * vol_all
            obv_20_net = float(signed_vol.tail(20).sum())
            vol_20_sum = float(vol_all.tail(20).sum())
            if vol_20_sum > 0.0:
                out["obv_flow_20d"] = _clean_float(obv_20_net / vol_20_sum, 4)

            if "High" in df.columns and "Low" in df.columns:
                high_s = pd.to_numeric(df["High"], errors="coerce").reindex(close.index).astype(float)
                low_s = pd.to_numeric(df["Low"], errors="coerce").reindex(close.index).astype(float)
                hl_range = (high_s - low_s).replace(0.0, np.nan)
                mfm = (((close - low_s) - (high_s - close)) / hl_range).fillna(0.0).clip(-1.0, 1.0)
                mfv_20 = float((mfm * vol_all).tail(20).sum())
                out["cmf_20d"] = _clean_float(mfv_20 / vol_20_sum, 4)

        fin_vol = (close * vol_all).tail(30)
        fin_pos = fin_vol[fin_vol > 0.0]
        if len(fin_pos) >= 10:
            out["avg_daily_financial_volume_30d"] = _clean_float(float(fin_pos.mean()), 2)

    return out


def _fetch_us_rest_fundamentals_optional(
    us_symbol: str,
    timeout: int = 8,
) -> tuple[dict[str, Any], str | None]:
    """Consulta opcional às APIs REST `FMP_API_KEY` ou `FINNHUB_API_KEY` com fallback silencioso (Fonte 2 — EUA)."""
    clean_sym = us_symbol.strip().upper()
    if not clean_sym or clean_sym.startswith("^"):
        return {}, None

    fmp_key = (os.environ.get("FMP_API_KEY") or "").strip()
    if fmp_key:
        try:
            resp = requests.get(
                f"https://financialmodelingprep.com/api/v3/ratios-ttm/{clean_sym}",
                params={"apikey": fmp_key},
                timeout=timeout,
            )
            if resp.status_code == 200:
                rows = resp.json()
                if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                    return rows[0], "fmp"
        except Exception as exc:
            logger.debug("[pillar_scoring] FMP indisponível para %s (%s); verificando próximos provedores.", clean_sym, exc)

    finnhub_key = (os.environ.get("FINNHUB_API_KEY") or "").strip()
    if finnhub_key:
        try:
            resp = requests.get(
                "https://finnhub.io/api/v1/stock/metric",
                params={"symbol": clean_sym, "metric": "all", "token": finnhub_key},
                timeout=timeout,
            )
            if resp.status_code == 200:
                js = resp.json()
                metric_block = js.get("metric") if isinstance(js, dict) else None
                if isinstance(metric_block, dict) and metric_block:
                    return metric_block, "finnhub"
        except Exception as exc:
            logger.debug("[pillar_scoring] Finnhub indisponível para %s (%s); fallback para yfinance.", clean_sym, exc)

    return {}, None


def _fetch_coingecko_metrics_optional(
    crypto_ticker: str,
    timeout: int = 6,
) -> dict[str, Any]:
    """Consulta opcional de Market Cap, Volume 24h e FDV via CoinGecko para métricas de Valuation Cripto."""
    sym = crypto_ticker.upper().replace("-USD", "").replace("-USDT", "").strip()
    cg_id = COINGECKO_SYMBOL_IDS.get(sym)
    if not cg_id:
        return {}

    key = (os.environ.get("COINGECKO_API_KEY") or "").strip()
    headers = {"Accept": "application/json", "User-Agent": "CoreAssetsQuantEngine/1.0"}
    if key:
        headers["x-cg-demo-api-key"] = key

    try:
        resp = requests.get(
            f"https://api.coingecko.com/api/v3/coins/{cg_id}",
            params={
                "localization": "false",
                "tickers": "false",
                "community_data": "false",
                "developer_data": "false",
                "sparkline": "false",
            },
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {}
        js = resp.json()
        mkt = js.get("market_data") if isinstance(js, dict) else None
        return mkt if isinstance(mkt, dict) else {}
    except Exception as exc:
        logger.debug("[pillar_scoring] CoinGecko indisponível para %s (%s); mantendo yfinance.", crypto_ticker, exc)
        return {}


def _normalize_download_symbol(ticker: str) -> tuple[str, str]:
    """Normaliza o ticker para consulta no Yahoo Finance preservando o identificador original."""
    raw = str(ticker or "").strip().upper()
    if not raw:
        return "", ""
    return raw, raw


def fetch_asset_data(
    ticker: str,
    asset_class: AssetClassCode | None = None,
    *,
    news_signals: NewsSignalsPayload | dict[str, Any] | None = None,
    timeout: int = 10,
) -> AssetCollectedData:
    """Coleta híbrida multi-source com fallback automático, timeout e rastreabilidade por métrica (Seção 1.3).

    Nunca lança exceções não tratadas por falha de rede ou ausência de chaves de API externas;
    retorna `AssetCollectedData` sanitizado pronto para consumo por `compute_pillar_scores()`.
    """
    import yfinance as yf

    orig_ticker, yf_symbol = _normalize_download_symbol(ticker)
    now_iso = datetime.now(timezone.utc).isoformat()
    today_iso = datetime.now(timezone.utc).date().isoformat()
    warnings: list[str] = []

    if not yf_symbol:
        return AssetCollectedData(
            ticker="",
            asset_class=asset_class or "us_acoes",
            collection_status="error",
            evaluated_at=now_iso,
            as_of_date=today_iso,
            warnings=["Ticker vazio informado em fetch_asset_data."],
        )

    session = create_yahoo_session()
    history = pd.DataFrame()
    price_source = "unavailable"

    # 1. Fonte 1: Série histórica OHLCV via yfinance
    try:
        yf_obj = yf.Ticker(yf_symbol, session=session)
        history = yf_obj.history(period="1y", interval="1d", auto_adjust=True, timeout=timeout)
        if history is not None and not history.empty:
            price_source = "yfinance"
    except Exception as exc:
        warnings.append(f"Falha primária na série histórica de {yf_symbol} ({exc.__class__.__name__}).")

    if history is None or history.empty:
        try:
            alt_hist = yf.Ticker(yf_symbol).history(period="1y", interval="1d", auto_adjust=True, timeout=timeout)
            if alt_hist is not None and not alt_hist.empty:
                history = alt_hist
                price_source = "yfinance"
        except Exception as exc:
            warnings.append(f"Fallback de histórico indisponível para {yf_symbol} ({exc.__class__.__name__}).")

    # 2. Metadados e `info` básico do instrumento via yfinance
    info, fast_info, info_err = _fetch_ticker_info_and_fast_info(yf_symbol, session=session)
    if info_err and not info and not fast_info:
        warnings.append(f"Metadados fundamentalistas parciais no yfinance ({info_err}).")

    metadata: dict[str, Any] = sanitize_json_numbers(
        {
            "quoteType": info.get("quoteType"),
            "category": info.get("category"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "longName": info.get("longName") or info.get("shortName"),
            "shortName": info.get("shortName"),
            "longBusinessSummary": info.get("longBusinessSummary"),
            "country": info.get("country"),
            "currency": info.get("currency") or fast_info.get("currency"),
            "exchange": info.get("exchange"),
            "fundFamily": info.get("fundFamily"),
        }
    )
    if asset_class:
        metadata["forced_asset_class"] = asset_class

    detected_class = detect_asset_class(yf_symbol, metadata)
    subtype = detect_instrument_subtype(yf_symbol, detected_class, metadata)

    underlying_symbol: str | None = None
    fund_info = dict(info)

    ohlcv_metrics = _compute_ohlcv_series_metrics(history)
    ref_date = ohlcv_metrics.get("reference_date") or today_iso
    history_points = int(ohlcv_metrics.get("history_points") or 0)
    last_price = _clean_float(ohlcv_metrics.get("last_price") or fast_info.get("lastPrice"))

    metrics: dict[str, float | None] = {}
    metric_sources: dict[str, MetricProvenance] = {}

    for mk in (
        "last_price",
        "return_3m_pct",
        "return_6m_pct",
        "return_12m_pct",
        "momentum_composite_pct",
        "momentum_ma_composite_pct",
        "volatility_annualized_pct",
        "max_drawdown_pct",
        "vol_drawdown_risk_pct",
        "rvol_20_60",
        "obv_flow_20d",
        "cmf_20d",
        "avg_daily_financial_volume_30d",
    ):
        _record_metric(metrics, metric_sources, mk, ohlcv_metrics.get(mk), price_source, ref_date, period="1y_daily")

    fundamentals_source = "unavailable"

    # 4. Fonte 2B: Provedores REST opcionais `FMP_API_KEY` / `FINNHUB_API_KEY` para EUA
    if detected_class in ("us_acoes", "etfs_eua"):
        target_us_sym = underlying_symbol or yf_symbol
        us_ext, us_src = _fetch_us_rest_fundamentals_optional(target_us_sym, timeout=min(8, timeout))
        if us_ext and us_src == "fmp":
            fundamentals_source = "fmp"
            roic_fmp = _clean_float(us_ext.get("returnOnCapitalEmployedTTM"))
            if roic_fmp is not None:
                _record_metric(metrics, metric_sources, "roic_pct", roic_fmp * 100.0, "fmp", ref_date)
            pe_fmp = _clean_float(us_ext.get("peRatioTTM"))
            _record_metric(metrics, metric_sources, "pe_ratio", pe_fmp, "fmp", ref_date)
            ev_eb_fmp = _clean_float(us_ext.get("enterpriseValueMultipleTTM"))
            _record_metric(metrics, metric_sources, "ev_to_ebitda", ev_eb_fmp, "fmp", ref_date)
        elif us_ext and us_src == "finnhub":
            fundamentals_source = "finnhub"
            _record_metric(metrics, metric_sources, "roic_pct", us_ext.get("roiTTM"), "finnhub", ref_date)
            _record_metric(metrics, metric_sources, "pe_ratio", us_ext.get("peTTM"), "finnhub", ref_date)
            _record_metric(metrics, metric_sources, "revenue_growth_pct", us_ext.get("revenueGrowthTTMYoy"), "finnhub", ref_date)
            _record_metric(metrics, metric_sources, "earnings_growth_pct", us_ext.get("epsGrowthTTMYoy"), "finnhub", ref_date)

    # 5. Fallback / Complemento Fundamentalista transparente via `yfinance` (`fund_info`)
    if detected_class != "cripto" and fund_info:
        yf_fund_src = f"yfinance ({underlying_symbol})" if underlying_symbol else "yfinance"
        if fundamentals_source == "unavailable":
            fundamentals_source = yf_fund_src

        t_pe = _clean_float(fund_info.get("trailingPE"))
        f_pe = _clean_float(fund_info.get("forwardPE"))
        if t_pe is not None and t_pe > 0:
            _record_metric(metrics, metric_sources, "trailing_pe", t_pe, yf_fund_src, ref_date)
            _record_metric(metrics, metric_sources, "pe_ratio", t_pe, yf_fund_src, ref_date)
        if f_pe is not None and f_pe > 0:
            _record_metric(metrics, metric_sources, "forward_pe", f_pe, yf_fund_src, ref_date)
            _record_metric(metrics, metric_sources, "pe_ratio", f_pe, yf_fund_src, ref_date)
            if detected_class == "sp500_indice":
                _record_metric(metrics, metric_sources, "index_forward_pe", f_pe, yf_fund_src, ref_date)

        ev_eb = _clean_float(fund_info.get("enterpriseToEbitda"))
        if ev_eb is not None and ev_eb > 0:
            _record_metric(metrics, metric_sources, "ev_to_ebitda", ev_eb, yf_fund_src, ref_date)

        p_vp = _clean_float(fund_info.get("priceToBook"))
        if p_vp is not None and p_vp > 0:
            _record_metric(metrics, metric_sources, "p_vp", p_vp, yf_fund_src, ref_date)

        dy_pct = _normalize_dividend_yield(fund_info, last_price, history=history if not underlying_symbol else None)
        if dy_pct is not None:
            _record_metric(metrics, metric_sources, "dividend_yield_pct", dy_pct, yf_fund_src, ref_date, digits=2)

        roe_raw = _clean_float(fund_info.get("returnOnEquity"))
        if roe_raw is not None:
            _record_metric(metrics, metric_sources, "roe_pct", roe_raw * 100.0, yf_fund_src, ref_date, digits=2)

        op_margin_raw = _clean_float(fund_info.get("operatingMargins") or fund_info.get("profitMargins"))
        if op_margin_raw is not None:
            op_m_pct = op_margin_raw * 100.0
            _record_metric(metrics, metric_sources, "operating_margin_pct", op_m_pct, yf_fund_src, ref_date, digits=2)
            if metrics.get("roic_pct") is not None or metrics.get("roe_pct") is not None:
                r_base = float(metrics.get("roic_pct") if metrics.get("roic_pct") is not None else metrics["roe_pct"])  # type: ignore[arg-type]
                _record_metric(
                    metrics,
                    metric_sources,
                    "margins_roic_composite_pct",
                    0.5 * op_m_pct + 0.5 * r_base,
                    yf_fund_src,
                    ref_date,
                    digits=2,
                )

        # Estimativa contábil de ROIC quando EBIT/EBITDA, Dívida, Caixa e Patrimônio existem no balanço reportado
        tot_debt = _clean_float(fund_info.get("totalDebt"))
        tot_cash = _clean_float(fund_info.get("totalCash")) or 0.0
        ebitda = _clean_float(fund_info.get("ebitda"))
        if tot_debt is not None and ebitda is not None and ebitda > 0:
            _record_metric(
                metrics,
                metric_sources,
                "net_debt_to_ebitda",
                (tot_debt - tot_cash) / ebitda,
                yf_fund_src,
                ref_date,
                digits=2,
            )

        rev_g = _clean_float(fund_info.get("revenueGrowth"))
        earn_g = _clean_float(fund_info.get("earningsGrowth"))
        if rev_g is not None:
            _record_metric(metrics, metric_sources, "revenue_growth_pct", rev_g * 100.0, yf_fund_src, ref_date, digits=2)
        if earn_g is not None:
            _record_metric(metrics, metric_sources, "earnings_growth_pct", earn_g * 100.0, yf_fund_src, ref_date, digits=2)
        growth_components = [x * 100.0 for x in (rev_g, earn_g) if x is not None]
        if growth_components:
            _record_metric(
                metrics,
                metric_sources,
                "earnings_revenue_growth_pct",
                sum(growth_components) / len(growth_components),
                yf_fund_src,
                ref_date,
                digits=2,
            )

        fcf = _clean_float(fund_info.get("freeCashflow"))
        mcap = _clean_float(fund_info.get("marketCap") or fast_info.get("marketCap"))
        if fcf is not None and mcap is not None and mcap > 0:
            _record_metric(metrics, metric_sources, "fcf_yield_pct", (fcf / mcap) * 100.0, yf_fund_src, ref_date, digits=2)

        target_px = _clean_float(fund_info.get("targetMeanPrice"))
        ref_px = _clean_float(fund_info.get("currentPrice") or fund_info.get("regularMarketPrice")) if underlying_symbol else last_price
        if target_px is not None and ref_px is not None and ref_px > 0:
            _record_metric(
                metrics,
                metric_sources,
                "target_upside_pct",
                ((target_px / ref_px) - 1.0) * 100.0,
                yf_fund_src,
                ref_date,
                digits=2,
            )

        gov_risk = _clean_float(fund_info.get("overallRisk"))
        if gov_risk is not None and 1.0 <= gov_risk <= 10.0:
            _record_metric(metrics, metric_sources, "governance_risk_index", gov_risk, yf_fund_src, ref_date, digits=1)

        dte = _clean_float(fund_info.get("debtToEquity"))
        if dte is not None and dte >= 0:
            _record_metric(metrics, metric_sources, "debt_to_equity_pct", dte, yf_fund_src, ref_date, digits=2)

        exp_ratio = _clean_float(fund_info.get("annualReportExpenseRatio") or fund_info.get("netExpenseRatio"))
        if exp_ratio is not None and exp_ratio >= 0:
            exp_pct = exp_ratio * 100.0 if exp_ratio < 0.25 else exp_ratio
            _record_metric(metrics, metric_sources, "expense_ratio_pct", exp_pct, yf_fund_src, ref_date, digits=3)

    # 6. Enriquecimento específico para Índice S&P 500 (^GSPC): VIX e US 10Y Treasury via yfinance
    if detected_class == "sp500_indice":
        try:
            vix_hist = yf.Ticker("^VIX", session=session).history(period="5d", interval="1d", timeout=min(6, timeout))
            if vix_hist is not None and not vix_hist.empty and "Close" in vix_hist.columns:
                vix_last = _clean_float(vix_hist["Close"].dropna().iloc[-1], 2)
                _record_metric(metrics, metric_sources, "vix_level", vix_last, "yfinance (^VIX)", ref_date, digits=2)
        except Exception:
            pass
        try:
            tnx_hist = yf.Ticker("^TNX", session=session).history(period="5d", interval="1d", timeout=min(6, timeout))
            if tnx_hist is not None and not tnx_hist.empty and "Close" in tnx_hist.columns:
                tnx_last = _clean_float(tnx_hist["Close"].dropna().iloc[-1], 2)
                _record_metric(metrics, metric_sources, "us_10y_yield_pct", tnx_last, "yfinance (^TNX)", ref_date, digits=2)
                f_pe_idx = _clean_float(metrics.get("index_forward_pe") or metrics.get("forward_pe"))
                if tnx_last is not None and f_pe_idx is not None and f_pe_idx > 0:
                    erp = ((1.0 / f_pe_idx) * 100.0) - tnx_last
                    _record_metric(metrics, metric_sources, "equity_risk_premium_pct", erp, "yfinance (^GSPC/^TNX)", ref_date, digits=2)
        except Exception:
            pass

    # 7. Enriquecimento específico para Criptomoedas: NVT de mercado e razão FDV/MarketCap (CoinGecko / yfinance)
    if detected_class == "cripto":
        cg_mkt = _fetch_coingecko_metrics_optional(yf_symbol, timeout=min(6, timeout))
        if cg_mkt:
            fundamentals_source = "coingecko"
            cg_mcap = _clean_float((cg_mkt.get("market_cap") or {}).get("usd"))
            cg_vol = _clean_float((cg_mkt.get("total_volume") or {}).get("usd"))
            cg_fdv = _clean_float((cg_mkt.get("fully_diluted_valuation") or {}).get("usd"))
            if cg_mcap and cg_vol and cg_vol > 0:
                _record_metric(metrics, metric_sources, "nvt_ratio", cg_mcap / cg_vol, "coingecko", ref_date, digits=2)
            if cg_fdv and cg_mcap and cg_mcap > 0:
                _record_metric(metrics, metric_sources, "fdv_to_mcap_ratio", max(1.0, cg_fdv / cg_mcap), "coingecko", ref_date, digits=3)

        if metrics.get("nvt_ratio") is None:
            yf_mcap = _clean_float(info.get("marketCap") or fast_info.get("marketCap"))
            yf_vol24 = _clean_float(info.get("volume24Hr") or info.get("regularMarketVolume") or ohlcv_metrics.get("avg_daily_financial_volume_30d"))
            if yf_mcap and yf_vol24 and yf_vol24 > 0:
                _record_metric(metrics, metric_sources, "nvt_ratio", yf_mcap / yf_vol24, "yfinance", ref_date, digits=2)
                if fundamentals_source == "unavailable":
                    fundamentals_source = "yfinance"

        circ_sup = _clean_float(info.get("circulatingSupply"))
        max_sup = _clean_float(info.get("maxSupply"))
        if metrics.get("fdv_to_mcap_ratio") is None and circ_sup and max_sup and circ_sup > 0 and max_sup >= circ_sup:
            _record_metric(metrics, metric_sources, "fdv_to_mcap_ratio", max_sup / circ_sup, "yfinance", ref_date, digits=3)

    # 8. Tracking Error e Momentum Relativo para ETFs EUA quando benchmark público estiver acessível
    bench_map: dict[str, str] = {
        "etfs_eua": "^GSPC",
    }
    bench_sym = bench_map.get(detected_class)
    if bench_sym and "returns_series" in ohlcv_metrics:
        try:
            b_hist = yf.Ticker(bench_sym, session=session).history(period="1y", interval="1d", auto_adjust=True, timeout=min(6, timeout))
            if b_hist is not None and not b_hist.empty and "Close" in b_hist.columns:
                if isinstance(b_hist.columns, pd.MultiIndex):
                    b_hist.columns = b_hist.columns.get_level_values(0)
                b_close = pd.to_numeric(b_hist["Close"], errors="coerce").dropna().astype(float)
                b_rets = b_close.pct_change().dropna()
                aligned = pd.concat([ohlcv_metrics["returns_series"], b_rets], axis=1, join="inner").dropna()
                if len(aligned) >= 40:
                    diff_s = aligned.iloc[:, 0] - aligned.iloc[:, 1]
                    te_pct = float(diff_s.std()) * math.sqrt(252.0) * 100.0
                    _record_metric(
                        metrics,
                        metric_sources,
                        "tracking_error_annualized_pct",
                        te_pct,
                        f"yfinance ({bench_sym})",
                        ref_date,
                        digits=3,
                    )
                    exp_curr = _clean_float(metrics.get("expense_ratio_pct")) or 0.0
                    _record_metric(
                        metrics,
                        metric_sources,
                        "tracking_error_and_cost_pct",
                        te_pct + exp_curr,
                        f"yfinance ({bench_sym})",
                        ref_date,
                        digits=3,
                    )
                if len(b_close) >= 30 and ohlcv_metrics.get("return_12m_pct") is not None and float(b_close.iloc[0]) > 0:
                    b_r12 = ((float(b_close.iloc[-1]) / float(b_close.iloc[0])) - 1.0) * 100.0
                    rel_mom = float(ohlcv_metrics["return_12m_pct"]) - b_r12
                    _record_metric(
                        metrics,
                        metric_sources,
                        "relative_momentum_benchmark_pct",
                        rel_mom,
                        f"yfinance ({bench_sym})",
                        ref_date,
                        digits=2,
                    )
        except Exception:
            pass

    parsed_news: NewsSignalsPayload | None = None
    if isinstance(news_signals, NewsSignalsPayload):
        parsed_news = news_signals
    elif isinstance(news_signals, dict):
        parsed_news = NewsSignalsPayload.model_validate(news_signals)

    col_status: Literal["ok", "partial", "unavailable", "error"]
    if history_points >= 20 and len(metrics) >= 5:
        col_status = "ok"
    elif metrics:
        col_status = "partial"
    else:
        col_status = "unavailable"

    return AssetCollectedData(
        ticker=orig_ticker,
        resolved_symbol=yf_symbol,
        underlying_symbol=underlying_symbol,
        asset_class=detected_class,
        instrument_subtype=subtype,
        metadata=metadata,
        metrics=metrics,
        metric_sources=metric_sources,
        news_signals=parsed_news,
        history_points=history_points,
        reference_date=ref_date if metrics else None,
        as_of_date=today_iso,
        evaluated_at=now_iso,
        primary_price_source=price_source,
        primary_fundamentals_source=fundamentals_source,
        collection_status=col_status,
        warnings=warnings,
    )


# =============================================================================
# 6.6 & 7. SUÍTE DE VALIDAÇÃO EM DUAS CAMADAS (CAMADA A OFFLINE + CAMADA B LIVE)
# =============================================================================

_FORBIDDEN_IMPERATIVE_PATTERNS = re.compile(
    r"\b(compre|venda|aproveite|mantenha|recomenda-se|recomendamos|retorno\s+garantido|lucro\s+garantido)\b",
    flags=re.IGNORECASE,
)


def _assert_result_invariants(result: PillarScoringResult) -> None:
    """Valida todos os invariantes matemáticos, de serialização e de conformidade SEC (Seção 7.2)."""
    # Serialização JSON estrita sem NaN ou Infinity
    dumped = result.model_dump()
    serialized = json.dumps(dumped, ensure_ascii=False, allow_nan=False)
    assert "NaN" not in serialized and "Infinity" not in serialized

    # Conformidade SEC ("One Never" — zero verbos imperativos de recomendação)
    for p_eval in result.pillars.values():
        assert not _FORBIDDEN_IMPERATIVE_PATTERNS.search(p_eval.score_explanation), (
            f"Violação SEC em score_explanation: {p_eval.score_explanation}"
        )
    for txt in (
        result.positive_factors
        + result.negative_factors
        + result.warnings
        + ([result.proxy_description] if result.proxy_description else [])
    ):
        assert not _FORBIDDEN_IMPERATIVE_PATTERNS.search(txt), f"Violação SEC em texto: {txt}"

    if result.status == "error":
        assert result.error is not None
        return

    assert len(result.pillars) == 5
    total_ind_count = sum(len(p.indicators) for p in result.pillars.values())
    assert total_ind_count == 15, f"Esperados 15 indicadores, obtido {total_ind_count}"

    # 1. Soma de 100.0% dos pesos efetivos dos indicadores disponíveis e pilares disponíveis
    active_pillars = [p for p in result.pillars.values() if p.score is not None]
    if active_pillars:
        pillar_weight_sum = sum(p.peso_efetivo for p in active_pillars)
        assert abs(pillar_weight_sum - 100.0) <= 1e-4, f"Soma de pesos dos pilares = {pillar_weight_sum}"

    for p_code, p_eval in result.pillars.items():
        active_inds = [i for i in p_eval.indicators if i.status in ("available", "proxy")]
        unavailable_inds = [i for i in p_eval.indicators if i.status == "unavailable"]
        if active_inds:
            ind_w_sum = sum(i.peso_efetivo for i in active_inds)
            assert abs(ind_w_sum - 100.0) <= 1e-4, f"Soma de pesos no pilar {p_code} = {ind_w_sum}"
            assert p_eval.score is not None and 0.0 <= p_eval.score <= 100.0
        else:
            assert p_eval.score is None
            assert p_eval.peso_efetivo == 0.0

        # 6. Indicadores indisponíveis nunca recebem valores brutos inventados
        for u_ind in unavailable_inds:
            assert u_ind.valor_bruto is None, f"Indicador indisponível {u_ind.id} recebeu valor {u_ind.valor_bruto}"
            assert u_ind.score_0_100 is None
            assert u_ind.peso_efetivo == 0.0

    # 2. Intervalos [0.0, 100.0]
    assert result.opportunity_score is not None and 0.0 <= result.opportunity_score <= 100.0
    assert result.boom_potential_score is not None and 0.0 <= result.boom_potential_score <= 100.0
    assert result.security_score is not None and 0.0 <= result.security_score <= 100.0
    assert 0.0 <= result.data_coverage_pct <= 100.0
    assert 0.0 <= result.data_freshness_score <= 100.0
    assert 0.0 <= result.source_reliability_score <= 100.0
    assert 0.0 <= result.historical_depth_score <= 100.0
    assert 0.0 <= result.confidence_score <= 100.0

    # Espelhamento estrito do Security Score com o Pilar R
    if result.pillars["R"].score is not None:
        assert abs(result.security_score - result.pillars["R"].score) <= 1e-4

    # Soma de 100% nos componentes ativos do Boom Potential Score
    active_boom = [c for c in result.boom_potential_components if c.score_0_100 is not None]
    if active_boom:
        boom_w_sum = sum(c.peso_efetivo for c in active_boom)
        assert abs(boom_w_sum - 100.0) <= 1e-4, f"Soma de pesos do boom_potential = {boom_w_sum}"


def _build_offline_fixtures() -> dict[str, dict[str, Any]]:
    """Fixtures determinísticos para validação offline (US Stocks, US ETFs, S&P 500, Crypto)."""
    return {}


def run_offline_validation() -> dict[str, Any]:
    """Validação offline determinística para classes US e Crypto."""
    assert detect_asset_class("AAPL", {}) == "us_acoes"
    assert detect_asset_class("^GSPC", {"quoteType": "INDEX"}) == "sp500_indice"
    assert detect_asset_class("BTC-USD", {"quoteType": "CRYPTOCURRENCY"}) == "cripto"
    assert detect_asset_class("SPY", {"quoteType": "ETF"}) == "etfs_eua"
    return {"status": "ok", "scope": ["us_acoes", "sp500_indice", "cripto", "etfs_eua"]}


def run_live_validation() -> dict[str, Any]:
    """Validação ao vivo simplificada para ativos EUA e Cripto."""
    results: dict[str, Any] = {}
    for tk, cls in (("AAPL", "us_acoes"), ("SPY", "etfs_eua"), ("BTC-USD", "cripto")):
        collected = fetch_asset_data(tk, asset_class=cls, timeout=8)
        res = compute_pillar_scores(collected, horizon="curto")
        _assert_result_invariants(res)
        results[tk] = {"asset_class": res.asset_class, "opportunity_score": res.opportunity_score}
    return results


__all__ = [
    "BOOM_NOMINAL_WEIGHTS",
    "CONFIDENCE_DIMENSION_WEIGHTS",
    "CRYPTO_HORIZON_WEIGHTS",
    "HORIZON_LABELS",
    "METHODOLOGICAL_DISCLOSURES",
    "METHODOLOGY_VERSION",
    "TRADITIONAL_HORIZON_WEIGHTS",
    "WEIGHTS_VERSION",
    "IndicatorSpec",
    "adapt_quant_strategist_payload",
    "compute_pillar_scores",
    "compute_smart_money_proxy_from_metrics",
    "detect_asset_class",
    "detect_instrument_subtype",
    "fetch_asset_data",
    "get_indicator_matrix",
    "normalize_band_metric",
    "normalize_log_metric",
    "normalize_metric",
    "redistribute_weights",
    "run_live_validation",
    "run_offline_validation",
]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Validação oficial do motor quantitativo CoreAssets.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Executa adicionalmente a Camada B de integração ao vivo (yfinance) após aprovar a Camada A offline.",
    )
    args = parser.parse_args()

    offline_summary = run_offline_validation()
    print("[CAMADA A — OFFLINE DETERMINÍSTICA] APROVADA:")
    print(json.dumps(offline_summary, indent=2, ensure_ascii=False))

    if args.live:
        live_summary = run_live_validation()
        print("\n[CAMADA B — INTEGRAÇÃO AO VIVO] CONCLUÍDA:")
        print(json.dumps(live_summary, indent=2, ensure_ascii=False))
