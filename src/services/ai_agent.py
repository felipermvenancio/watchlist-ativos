"""Agente Estruturado de Integração de IA — `src/services/ai_agent.py`.

Conecta o motor quantitativo (`src/engine/predictive_model.py`) à camada web
garantindo zero alucinações estruturais ou numéricas via validação rigorosa
Pydantic (`PredictiveResponse`) e aderência absoluta à governança SEC
(Regra de Ouro 'One Never').
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import requests
from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from src.risk_manager import ALLOWED_SEC_STATUSES, sanitize_sec_text

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

logger = logging.getLogger(__name__)

# ============================================================================
# REGRA DE OURO (SEC 'ONE NEVER') — PROMPT DE SISTEMA & GUARDRAILS
# ============================================================================
PREDICTIVE_AGENT_SYSTEM_PROMPT: str = (
    "Você é um Agente Quantitativo de Integração institucional subordinado às diretrizes "
    "da SEC (Regra de Ouro 'One Never').\n"
    "Sua tarefa é traduzir os dados numéricos do motor preditivo num pequeno parágrafo descritivo "
    "de 3 linhas para o campo `ai_summary`, apresentando os indicadores de forma clara ao utilizador.\n\n"
    "REGRA DE OURO (SEC 'ONE NEVER' — PROIBIÇÃO EXPLÍCITA):\n"
    "- É ESTRITAMENTE PROIBIDO utilizar verbos imperativos ou expressões de recomendação/indução, "
    "incluindo explicitamente: 'compre', 'comprar', 'venda', 'vender', 'invista', 'investir', "
    "'aporte', 'aportar', 'fuja', 'fugir', 'recomendamos', 'recomenda-se', 'fique de fora' ou 'a favor'.\n"
    "- O resumo deve ser puramente analítico, neutro, impessoal e estatístico.\n"
    "- Zero Alucinação: utilize estritamente os valores fornecidos pelo modelo "
    "(`expected_return_pct`, `confidence_score`, `timeframe`, `driving_factor` e `compliance_status`), "
    "sem inventar preços-alvo, múltiplos ou garantias de rentabilidade.\n"
    "- Devolva exclusivamente um objeto JSON válido no formato `{\"ai_summary\": \"...\"}`, "
    "onde `ai_summary` contém exatamente 3 frases/linhas analíticas concisas."
)

# Padrões proibidos pela Regra de Ouro SEC ('One Never')
FORBIDDEN_IMPERATIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("compre", re.compile(r"\bcompre\b", re.IGNORECASE)),
    ("comprar", re.compile(r"\bcomprar\b", re.IGNORECASE)),
    ("venda", re.compile(r"\bvenda\b", re.IGNORECASE)),
    ("vender", re.compile(r"\bvender\b", re.IGNORECASE)),
    ("invista", re.compile(r"\binvista\b", re.IGNORECASE)),
    ("investir", re.compile(r"\binvestir\b", re.IGNORECASE)),
    ("aporte", re.compile(r"\baporte\b", re.IGNORECASE)),
    ("aportar", re.compile(r"\baportar\b", re.IGNORECASE)),
    ("fuja", re.compile(r"\bfuja\b", re.IGNORECASE)),
    ("fugir", re.compile(r"\bfugir\b", re.IGNORECASE)),
    ("recomendamos", re.compile(r"\brecomendamos\b", re.IGNORECASE)),
    ("recomenda-se", re.compile(r"\brecomenda-se\b", re.IGNORECASE)),
    ("recomendação de compra", re.compile(r"\brecomenda[çc][aã]o\s+de\s+compra\b", re.IGNORECASE)),
    ("recomendação de venda", re.compile(r"\brecomenda[çc][aã]o\s+de\s+venda\b", re.IGNORECASE)),
    ("fique de fora", re.compile(r"\bfique\s+de\s+fora\b", re.IGNORECASE)),
    ("a favor", re.compile(r"\ba\s+favor\b", re.IGNORECASE)),
    ("janela de aporte", re.compile(r"\bjanela\s+de\s+aporte\b", re.IGNORECASE)),
)

_ONE_NEVER_NEUTRAL_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brecomenda[çc][aã]o\s+de\s+compra\b", re.IGNORECASE), "leitura estatística construtiva"),
    (re.compile(r"\brecomenda[çc][aã]o\s+de\s+venda\b", re.IGNORECASE), "leitura estatística cautelosa"),
    (re.compile(r"\bjanela\s+de\s+aporte\b", re.IGNORECASE), "alinhamento técnico"),
    (re.compile(r"\bfique\s+de\s+fora\b", re.IGNORECASE), "cautela técnica"),
    (re.compile(r"\ba\s+favor\b", re.IGNORECASE), "evidências técnicas"),
    (re.compile(r"\brecomendamos\b", re.IGNORECASE), "observa-se estatisticamente"),
    (re.compile(r"\brecomenda-se\b", re.IGNORECASE), "verifica-se nos indicadores"),
    (re.compile(r"\bcompre\b", re.IGNORECASE), "avalie tecnicamente"),
    (re.compile(r"\bcomprar\b", re.IGNORECASE), "acumular em estudo teórico"),
    (re.compile(r"\bvenda\b", re.IGNORECASE), "desaceleração técnica"),
    (re.compile(r"\bvender\b", re.IGNORECASE), "reduzir exposição teórica"),
    (re.compile(r"\binvista\b", re.IGNORECASE), "analise estatisticamente"),
    (re.compile(r"\binvestir\b", re.IGNORECASE), "alocar em simulação teórica"),
    (re.compile(r"\baporte\b", re.IGNORECASE), "alocação em estudo"),
    (re.compile(r"\baportar\b", re.IGNORECASE), "alocar em estudo"),
    (re.compile(r"\bfuja\b", re.IGNORECASE), "observe cautela estatística"),
    (re.compile(r"\bfugir\b", re.IGNORECASE), "adotar postura de observação"),
)

_EXPECTED_RETURN_RE = re.compile(r"^[+-]?\d+\.\d{2}%$")
_CONFIDENCE_SCORE_RE = re.compile(r"^\d{1,3}%$")


def _sanitize_one_never_text(text: str) -> str:
    """Neutraliza determinísticamente qualquer verbo imperativo vedado pela SEC ('One Never')."""
    cleaned = sanitize_sec_text(str(text or ""))
    for pattern, replacement in _ONE_NEVER_NEUTRAL_REPLACEMENTS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned.strip()


def _find_one_never_violations(text: str) -> list[str]:
    """Retorna lista de termos proibidos detectados no texto."""
    found: list[str] = []
    for label, pattern in FORBIDDEN_IMPERATIVE_PATTERNS:
        if pattern.search(text):
            found.append(label)
    return found


# ============================================================================
# SCHEMAS PYDANTIC ESTRITOS (ZERO ALUCINAÇÃO NO JSON)
# ============================================================================
class _AISummaryOnlySchema(BaseModel):
    """Schema interno estrito para extração estruturada do LLM."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ai_summary: StrictStr = Field(
        ...,
        min_length=20,
        description="Pequeno parágrafo analítico, neutro e estatístico de 3 linhas.",
    )


class PredictiveResponse(BaseModel):
    """Contrato rigoroso de saída preditiva para a API Web (Zero Alucinação)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    expected_return_pct: StrictStr = Field(
        ...,
        description="Expectância percentual estimada pelo modelo (ex: '+2.37%', '0.00%').",
    )
    confidence_score: StrictStr = Field(
        ...,
        description="Grau de confiança estatística do ensemble (ex: '79%', '0%').",
    )
    timeframe: StrictStr = Field(
        ...,
        min_length=1,
        description="Janela temporal da projeção (ex: '15 dias').",
    )
    driving_factor: StrictStr = Field(
        ...,
        min_length=1,
        description="Vetor quantitativo dominante na formação do sinal.",
    )
    compliance_status: StrictStr = Field(
        ...,
        description="Enquadramento estrito SEC ('Alinhamento Técnico', 'Monitorar' ou 'Cautela').",
    )
    ai_summary: StrictStr = Field(
        ...,
        min_length=20,
        description="Resumo descritivo de 3 linhas, puramente analítico, neutro e estatístico.",
    )

    @field_validator("expected_return_pct")
    @classmethod
    def _validate_expected_return_pct(cls, value: str) -> str:
        if not _EXPECTED_RETURN_RE.match(value):
            raise ValueError(
                f"Formato inválido para expected_return_pct ({value!r}); esperado padrão como '+2.35%' ou '0.00%'."
            )
        return value

    @field_validator("confidence_score")
    @classmethod
    def _validate_confidence_score(cls, value: str) -> str:
        if not _CONFIDENCE_SCORE_RE.match(value):
            raise ValueError(
                f"Formato inválido para confidence_score ({value!r}); esperado percentual inteiro como '72%'."
            )
        pct_val = int(value[:-1])
        if pct_val < 0 or pct_val > 100:
            raise ValueError(f"confidence_score fora do intervalo [0%, 100%]: {value!r}.")
        return value

    @field_validator("compliance_status")
    @classmethod
    def _validate_compliance_status(cls, value: str) -> str:
        if value not in ALLOWED_SEC_STATUSES:
            raise ValueError(
                f"compliance_status inválido ({value!r}); valores permitidos: {list(ALLOWED_SEC_STATUSES)}."
            )
        return value

    @field_validator("driving_factor", "ai_summary")
    @classmethod
    def _validate_sec_one_never(cls, value: str) -> str:
        violations = _find_one_never_violations(value)
        if violations:
            raise ValueError(
                f"Violação da Regra de Ouro SEC ('One Never'): termos imperativos proibidos detectados {violations}."
            )
        return value


# ============================================================================
# PROVEDORES LLM ESTRUTURADOS E TRADUTOR ESTATÍSTICO DETERMINÍSTICO
# ============================================================================
def _build_user_prompt(ticker: str, core_data: dict[str, str]) -> str:
    """Monta o payload factual enviado ao modelo de IA sem espaço para extrapolação."""
    return (
        f"Ativo analisado: {ticker}\n"
        f"Dados oficiais do motor preditivo (JSON imutável):\n"
        f"{json.dumps(core_data, ensure_ascii=False)}\n\n"
        "Gere o campo `ai_summary` com exatamente 3 linhas analíticas (separadas por quebra de linha `\\n`), "
        "formando um único parágrafo coeso que traduza fielmente `expected_return_pct`, `confidence_score`, "
        "`timeframe`, `driving_factor` e `compliance_status` para o utilizador, em português, com tom neutro e estatístico, "
        "sem qualquer verbo imperativo."
    )


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Extrai de forma segura um objeto JSON mesmo se envolto em cercas Markdown."""
    cleaned = str(raw_text or "").strip()
    if not cleaned:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _call_gemini_structured(user_prompt: str, api_key: str) -> str | None:
    """Consulta Google Gemini com `responseMimeType='application/json'` e `responseSchema` estrito."""
    model = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": PREDICTIVE_AGENT_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 320,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "ai_summary": {
                        "type": "STRING",
                        "description": "Resumo descritivo neutro e estatístico de 3 linhas.",
                    }
                },
                "required": ["ai_summary"],
            },
        },
    }
    resp = requests.post(url, params={"key": api_key}, json=payload, timeout=14)
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        return None
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    raw_text = "".join(str(p.get("text") or "") for p in parts).strip()
    parsed = _extract_json_object(raw_text)
    if not parsed:
        return None
    validated = _AISummaryOnlySchema.model_validate(parsed)
    return validated.ai_summary


def _call_openai_structured(user_prompt: str, api_key: str) -> str | None:
    """Consulta OpenAI Chat Completions com Structured Outputs (`json_schema` strict)."""
    model = (os.environ.get("OPENAI_MODEL") or "gpt-4o-mini").strip()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 320,
        "messages": [
            {"role": "system", "content": PREDICTIVE_AGENT_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "predictive_ai_summary",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"ai_summary": {"type": "string"}},
                    "required": ["ai_summary"],
                    "additionalProperties": False,
                },
            },
        },
    }
    resp = requests.post("https://api.openai.com/v1/chat/completions", headers=headers, json=payload, timeout=14)
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        return None
    content = str(((choices[0].get("message") or {}).get("content")) or "").strip()
    parsed = _extract_json_object(content)
    if not parsed:
        return None
    validated = _AISummaryOnlySchema.model_validate(parsed)
    return validated.ai_summary


def _call_claude_structured(user_prompt: str, api_key: str) -> str | None:
    """Consulta Anthropic Claude exigindo saída JSON validada por `_AISummaryOnlySchema`."""
    model = (os.environ.get("CLAUDE_MODEL") or "claude-3-5-sonnet-latest").strip()
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": 320,
        "temperature": 0.2,
        "system": PREDICTIVE_AGENT_SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    resp = requests.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload, timeout=14)
    resp.raise_for_status()
    data = resp.json()
    blocks = data.get("content") or []
    raw_text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()
    parsed = _extract_json_object(raw_text)
    if not parsed:
        return None
    validated = _AISummaryOnlySchema.model_validate(parsed)
    return validated.ai_summary


def _build_statistical_fallback_summary(ticker: str, core_data: dict[str, str]) -> str:
    """Tradutor quantitativo determinístico de 3 linhas (contingência offline / sem chave de LLM)."""
    exp_ret = core_data["expected_return_pct"]
    conf = core_data["confidence_score"]
    timeframe = core_data["timeframe"]
    factor = core_data["driving_factor"]
    status = core_data["compliance_status"]

    if conf == "0%" and status == "Cautela":
        line_1 = (
            f"Na janela de {timeframe} para {ticker}, a projeção quantitativa permanece neutralizada em "
            f"{exp_ret} com índice de confiança estatística fixado em {conf}."
        )
        line_2 = (
            f"O enquadramento técnico registra status de {status}, condicionado diretamente pelo fator "
            f"de {factor.lower()}."
        )
        line_3 = (
            "A leitura preserva caráter estritamente descritivo e probabilístico sob governança SEC, "
            "sem configurar sugestão operacional."
        )
        return f"{line_1}\n{line_2}\n{line_3}"

    direction_desc = (
        "variação positiva estimada"
        if exp_ret.startswith("+")
        else ("variação negativa estimada" if exp_ret.startswith("-") else "estabilidade estatística")
    )
    line_1 = (
        f"Para {ticker} no horizonte de {timeframe}, o modelo multivariável aponta {direction_desc} "
        f"de {exp_ret}, acompanhada por grau de confiança de {conf}."
    )
    line_2 = (
        f"A decomposição quantitativa identifica {factor.lower()} como vetor predominante da amostra, "
        f"situando o ativo sob o status técnico de {status}."
    )
    line_3 = (
        "Os parâmetros refletem exclusivamente a dispersão histórica e o equilíbrio probabilístico dos "
        "indicadores, mantendo neutralidade analítica."
    )
    return f"{line_1}\n{line_2}\n{line_3}"


def _normalize_three_line_summary(raw_summary: str, ticker: str, core_data: dict[str, str]) -> str:
    """Normaliza o texto do agente num parágrafo limpo de exatamente 3 linhas e livre de termos vedados."""
    sanitized = _sanitize_one_never_text(raw_summary)
    if not sanitized:
        return _build_statistical_fallback_summary(ticker, core_data)

    # Remove marcadores de lista e colapsa múltiplas quebras de linha
    raw_lines = [
        re.sub(r"^[\s•\-\*\d\.\)]+", "", ln).strip()
        for ln in sanitized.splitlines()
        if ln.strip()
    ]

    if len(raw_lines) == 3:
        lines = raw_lines
    else:
        joined = re.sub(r"\s+", " ", " ".join(raw_lines)).strip()
        sentences = [s.strip() for s in re.split(r"(?<=[\.\!\?;])\s+", joined) if s.strip()]
        if len(sentences) >= 3:
            lines = [sentences[0], sentences[1], " ".join(sentences[2:])]
        else:
            return _build_statistical_fallback_summary(ticker, core_data)

    normalized = "\n".join(lines)
    if _find_one_never_violations(normalized):
        return _build_statistical_fallback_summary(ticker, core_data)
    return normalized


def _request_llm_summary(ticker: str, core_data: dict[str, str]) -> str:
    """Aciona o provedor de IA configurado com fallback determinístico resiliente."""
    user_prompt = _build_user_prompt(ticker, core_data)

    gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    openai_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    claude_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()

    providers: list[tuple[str, Any, str]] = [
        ("Gemini", _call_gemini_structured, gemini_key),
        ("OpenAI", _call_openai_structured, openai_key),
        ("Claude", _call_claude_structured, claude_key),
    ]

    for provider_name, fn, api_key in providers:
        if not api_key:
            continue
        try:
            llm_out = fn(user_prompt, api_key)
            if llm_out:
                return _normalize_three_line_summary(llm_out, ticker, core_data)
        except Exception as exc:
            logger.warning(
                "[ai_agent] Falha na inferência estruturada via %s para %s (%s); acionando próximo nível.",
                provider_name,
                ticker,
                exc,
            )

    return _build_statistical_fallback_summary(ticker, core_data)


# ============================================================================
# FUNÇÃO PRINCIPAL DE INTEGRAÇÃO DO AGENTE
# ============================================================================
def generate_ai_insight(ticker: str, model_data: dict[str, Any]) -> PredictiveResponse:
    """Gera o insight analítico de 3 linhas e devolve `PredictiveResponse` estritamente validado.

    Os 5 campos numéricos/categóricos do motor (`expected_return_pct`, `confidence_score`,
    `timeframe`, `driving_factor`, `compliance_status`) são preservados de forma determinística
    a partir de `model_data` (garantindo zero alucinação nos números), enquanto `ai_summary`
    traduz esses indicadores sob a Regra de Ouro SEC ('One Never').
    """
    clean_ticker = str(ticker or "").strip().upper()
    if not clean_ticker:
        raise ValueError("O parâmetro `ticker` não pode ser vazio.")
    if not isinstance(model_data, dict):
        raise ValueError("O parâmetro `model_data` deve ser um dicionário válido proveniente do predictive_model.")

    required_fields = (
        "expected_return_pct",
        "confidence_score",
        "timeframe",
        "driving_factor",
        "compliance_status",
    )
    missing = [field for field in required_fields if field not in model_data or model_data[field] is None]
    if missing:
        raise ValueError(f"Campos obrigatórios ausentes em `model_data`: {missing}")

    core_data: dict[str, str] = {
        "expected_return_pct": str(model_data["expected_return_pct"]).strip(),
        "confidence_score": str(model_data["confidence_score"]).strip(),
        "timeframe": str(model_data["timeframe"]).strip(),
        "driving_factor": _sanitize_one_never_text(str(model_data["driving_factor"])),
        "compliance_status": str(model_data["compliance_status"]).strip(),
    }

    ai_summary = _request_llm_summary(clean_ticker, core_data)

    return PredictiveResponse(
        expected_return_pct=core_data["expected_return_pct"],
        confidence_score=core_data["confidence_score"],
        timeframe=core_data["timeframe"],
        driving_factor=core_data["driving_factor"],
        compliance_status=core_data["compliance_status"],
        ai_summary=ai_summary,
    )


__all__ = [
    "FORBIDDEN_IMPERATIVE_PATTERNS",
    "PREDICTIVE_AGENT_SYSTEM_PROMPT",
    "PredictiveResponse",
    "generate_ai_insight",
]
