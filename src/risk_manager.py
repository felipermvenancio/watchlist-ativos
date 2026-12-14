"""Papel 3: Gestor de Risco & Motor Multi-Horizonte — Conformidade SEC ('One Never').

Gera 3 notas estritamente separadas (0 a 100) por ativo (Curto, Médio e Longo Prazo)
sob rígida governança regulatória SEC (Regra 'One Never'):

1. Status Finais Exclusivos:
   - 'Alinhamento Técnico'
   - 'Monitorar'
   - 'Cautela'
   (Eliminada integralmente a flag 'A Favor' e qualquer rótulo imperativo/sugestivo).

2. Guilhotina de Risco (Veto Absoluto):
   - Caso haja ausência de dados fundamentais essenciais ou baixíssima liquidez diária,
     aplica veto absoluto na nota (nota = 0) e classifica obrigatoriamente como 'Cautela'.

3. Regra 'One Never' (Segurança Jurídica):
   - Proibida qualquer linguagem imperativa ou de recomendação ('compre', 'venda',
     'comprar', 'vender', 'aporte', 'fique de fora', 'recomendamos').
   - Todas as saídas passam por filtro determinístico de conformidade textual SEC.
"""

from __future__ import annotations

import math
import re
from typing import Any

from src.crypto_engine import avaliar_cripto
from src.macro_analyst import (
    CONSTRUCTIVE_KEYWORDS,
    STRESS_KEYWORDS,
    get_class_sentiment,
    match_headlines_for_asset,
)
from src.scoring import (
    CRYPTO_STRUCTURAL_RISK_NOTE,
    apply_smart_money_boost,
    calculate_crypto_long_term_score,
    calculate_technical_long_term_score,
    compute_sell_score,
    generate_contextual_verdicts,
    is_crypto,
    is_crypto_asset,
    should_use_technical_long_term,
)

ALLOWED_SEC_STATUSES: tuple[str, str, str] = (
    "Alinhamento Técnico",
    "Monitorar",
    "Cautela",
)

STATUS_LABELS: dict[str, str] = {
    "alinhamento_tecnico": "Alinhamento Técnico",
    "monitorar": "Monitorar",
    "cautela": "Cautela",
}

HORIZON_FORMULAS: dict[str, str] = {
    "curto_prazo": (
        "Score_Curto_Prazo (0-100) = 80% [RSI_14 (0-30) + Sentimento_Noticias_Diarias (0-25) "
        "+ Volatilidade (0-25)] + 20% [Desconto_Estatistico_SMA20 (0-20)]. "
        "Nota >= 70 => Alinhamento Técnico."
    ),
    "medio_prazo": (
        "Score_Medio_Prazo (0-100) = 80% [Cruzamento_SMA50_SMA200 (0-45) "
        "+ Tendencia_Setorial_Fluxo_Institucional (0-35)] + 20% [Momentum_Drawdown_3m6m (0-20)]. "
        "Nota >= 70 => Alinhamento Técnico."
    ),
    "longo_prazo": (
        "Score_Longo_Prazo (0-100) = 80% [P/L (0-20) + P/VP (0-20) + ROE (0-20) "
        "+ Dividend_Yield (0-20)] + 20% [Margem_Liquida_e_Preco_Historico (0-20)]. "
        "Nota >= 70 => Alinhamento Técnico."
    ),
}

CONVICTION_DISCLAIMER = (
    "Material estritamente quantitativo e educacional sob conformidade SEC (Regra 'One Never'). "
    "Pontuações estatísticas não garantem rentabilidade futura nem constituem análise subjetiva de valores mobiliários."
)

# Regras determinísticas de substituição para blindagem SEC ('One Never')
_SEC_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcompra\s+t[aá]tica\b", re.IGNORECASE), "Alinhamento Técnico de Curto Prazo"),
    (re.compile(r"\bcompra\s+forte\b", re.IGNORECASE), "Forte Consenso Positivo"),
    (re.compile(r"\bvenda\s+forte\b", re.IGNORECASE), "Forte Consenso Cauteloso"),
    (re.compile(r"\bscore\s+de\s+venda\b", re.IGNORECASE), "Score de Exaustão Técnica"),
    (re.compile(r"\bjanela\s+de\s+aporte\b", re.IGNORECASE), "Alinhamento Técnico"),
    (re.compile(r"\bfoco\s+de\s+estudo\b", re.IGNORECASE), "Monitorar"),
    (re.compile(r"\ba\s+favor\b", re.IGNORECASE), "Evidências Técnicas"),
    (re.compile(r"\bfique\s+de\s+fora\b", re.IGNORECASE), "Cautela Técnica"),
    (re.compile(r"\baguarde\s*/\s*monitorar\b", re.IGNORECASE), "Monitorar"),
    (re.compile(r"\baguarde\b", re.IGNORECASE), "Observação técnica"),
    (re.compile(r"\bordens\s+de\s+compra\b", re.IGNORECASE), "operações aquisitivas"),
    (re.compile(r"\brecomenda[çc][aã]o\s+de\s+compra\b", re.IGNORECASE), "leitura institucional positiva"),
    (re.compile(r"\brecomenda[çc][aã]o\s+de\s+venda\b", re.IGNORECASE), "leitura institucional cautelosa"),
    (re.compile(r"\brecomendamos\b", re.IGNORECASE), "observa-se"),
    (re.compile(r"\brecomenda-se\b", re.IGNORECASE), "sugere-se conferência metodológica de"),
    (re.compile(r"\bcompre\b", re.IGNORECASE), "avalie tecnicamente"),
    (re.compile(r"\bcomprar\b", re.IGNORECASE), "acumular posição teórica"),
    (re.compile(r"\bcompras\b", re.IGNORECASE), "movimentações aquisitivas"),
    (re.compile(r"\bcompra\b", re.IGNORECASE), "fluxo comprador"),
    (re.compile(r"\bvenda\b", re.IGNORECASE), "exaustão técnica"),
    (re.compile(r"\bvender\b", re.IGNORECASE), "reduzir exposição teórica"),
    (re.compile(r"\bvendas\b", re.IGNORECASE), "movimentações de desinvestimento"),
    (re.compile(r"\baporte\b", re.IGNORECASE), "alocação em estudo"),
    (re.compile(r"\baportar\b", re.IGNORECASE), "alocar em simulação"),
)


def sanitize_sec_text(text: str | None) -> str:
    """Remove qualquer termo imperativo ou sugestivo vedado pela SEC ('One Never')."""
    if text is None:
        return ""
    out = str(text)
    for pattern, repl in _SEC_REPLACEMENTS:
        out = pattern.sub(repl, out)
    return out


def sanitize_sec_payload(payload: Any) -> Any:
    """Aplica sanitização SEC recursivamente e elimina chaves legadas 'a_favor'."""
    if isinstance(payload, str):
        return sanitize_sec_text(payload)
    if isinstance(payload, list):
        return [sanitize_sec_payload(item) for item in payload]
    if isinstance(payload, dict):
        cleaned: dict[str, Any] = {}
        for k, v in payload.items():
            key_str = str(k)
            if key_str.lower() in ("a_favor", "a favor"):
                target_key = "evidencias_tecnicas"
                cleaned[target_key] = sanitize_sec_payload(v)
                continue
            cleaned[key_str] = sanitize_sec_payload(v)
        return cleaned
    return payload


def _to_float(value: Any) -> float | None:
    """Converte com segurança para float, retornando None para None/NaN/Inf/inválido."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _classify_score(score: int, force_caution: bool = False) -> tuple[str, str]:
    """Classifica estritamente nos 3 status permitidos: Alinhamento Técnico, Monitorar ou Cautela."""
    if force_caution or score < 45:
        return "cautela", STATUS_LABELS["cautela"]
    if score >= 70:
        return "alinhamento_tecnico", STATUS_LABELS["alinhamento_tecnico"]
    return "monitorar", STATUS_LABELS["monitorar"]


def normalize_sec_status(raw_status: str | None, score: int | None = None, force_caution: bool = False) -> tuple[str, str]:
    """Garante que qualquer status externo seja mapeado exclusivamente para os 3 status permitidos."""
    if force_caution:
        return "cautela", STATUS_LABELS["cautela"]
    if score is not None:
        return _classify_score(int(round(score)), force_caution=False)

    norm = str(raw_status or "").strip().lower()
    if norm in ("alinhamento técnico", "alinhamento_tecnico", "janela_aporte", "janela de aporte"):
        return "alinhamento_tecnico", STATUS_LABELS["alinhamento_tecnico"]
    if norm in ("monitorar", "foco_estudo", "foco de estudo"):
        return "monitorar", STATUS_LABELS["monitorar"]
    return "cautela", STATUS_LABELS["cautela"]


class RiskManager:
    """Gestor de Risco Quantitativo com Guilhotina de Risco e conformidade estrita SEC."""

    HIGH_VOLATILITY_CAUTION = 42.0
    SEVERE_DRAWDOWN_CAUTION = -28.0
    MIN_HISTORY_POINTS = 30
    MIN_DAILY_LIQUIDITY_USD = 500_000.0
    MIN_DAILY_SHARE_VOLUME = 10_000.0

    def evaluate_risk_guillotine(
        self,
        quant_data: dict[str, Any],
        asset_meta: dict[str, Any] | None = None,
        *,
        use_technical_long_term: bool = False,
        is_crypto_flag: bool = False,
    ) -> dict[str, Any]:
        """Implementa a 'Guilhotina de Risco': veto absoluto por falta de fundamentos ou baixíssima liquidez.

        Quando acionada (`triggered = True`), todas as notas do ativo sofrem veto absoluto (0/100)
        e o status final de conformidade é travado em 'Cautela'.
        """
        q = _as_dict(quant_data)
        meta = _as_dict(asset_meta)
        price = _as_dict(q.get("price"))
        ind = _as_dict(q.get("indicators"))
        fund = _as_dict(q.get("fundamentals"))

        ticker = str(meta.get("ticker") or q.get("ticker") or "").upper().strip()
        currency = str(meta.get("currency") or q.get("currency") or "USD").upper()
        asset_class = str(meta.get("asset_class") or q.get("asset_class") or "US Stock").lower()
        market = str(meta.get("market") or q.get("market") or "").upper()
        quote_type = str(q.get("quote_type") or meta.get("quote_type") or "").upper()
        known_etfs = {
            "SPY", "VOO", "QQQ", "IWM", "DIA", "VTI", "EWZ", "GLD", "SLV", "TLT",
        }
        is_etf = (
            "etf" in asset_class
            or quote_type in ("ETF", "INDEX", "MUTUALFUND")
            or ticker in known_etfs
        )

        reasons: list[str] = []
        codes: list[str] = []

        # 1. Checagem de integridade mínima de cotação/histórico
        status_ok = q.get("status", "ok") == "ok"
        last_price = _to_float(price.get("last"))
        hist_pts = _to_float(q.get("history_points"))
        if not status_ok or last_price is None or last_price <= 0:
            codes.append("MISSING_MARKET_PRICE_VETO")
            reasons.append("Guilhotina de Risco: cotação ou série histórica indisponível para aferição quantitativa.")
        elif hist_pts is not None and hist_pts < self.MIN_HISTORY_POINTS:
            codes.append("INSUFFICIENT_HISTORY_VETO")
            reasons.append(
                f"Guilhotina de Risco: histórico curto ({int(hist_pts)} pregões < mínimo de {self.MIN_HISTORY_POINTS})."
            )

        # 2. Checagem de falta de dados fundamentais (exceto ETFs puros / cripto isolado)
        p_l = _to_float(fund.get("p_l"))
        p_vp = _to_float(fund.get("p_vp"))
        roe = _to_float(fund.get("roe_pct"))
        dy = _to_float(fund.get("div_yield_pct"))
        net_margin = _to_float(fund.get("net_margin_pct"))
        mcap = _to_float(fund.get("market_cap"))

        fundamentals_present = sum(1 for v in (p_l, p_vp, roe, dy, net_margin) if v is not None)
        if not is_crypto_flag and not is_etf:
            if not fund:
                codes.append("MISSING_FUNDAMENTALS_VETO")
                reasons.append("Guilhotina de Risco: dicionário de fundamentos ausente na fonte primária.")
            else:
                core_equity_count = sum(1 for v in (p_l, p_vp, roe, dy) if v is not None)
                if core_equity_count < 2:
                    codes.append("MISSING_FUNDAMENTALS_VETO")
                    reasons.append(
                        f"Guilhotina de Risco: cobertura fundamentalista insuficiente "
                        f"({core_equity_count}/4 múltiplos centrais disponíveis)."
                    )

        # 3. Checagem de baixíssima liquidez financeira ou em quantidade negociada
        fin_vol_candidates = (
            _to_float(ind.get("avg_financial_volume_30d")),
            _to_float(q.get("avg_financial_volume_30d")),
            _to_float(meta.get("avg_daily_volume_usd")),
            _to_float(meta.get("avg_daily_financial_volume")),
        )
        avg_fin_vol = next((v for v in fin_vol_candidates if v is not None), None)
        avg_share_vol = _to_float(ind.get("avg_volume_30d")) or _to_float(ind.get("volume_30d_avg"))

        if avg_fin_vol is None and avg_share_vol is not None and last_price is not None and last_price > 0:
            avg_fin_vol = round(avg_share_vol * last_price, 2)

        min_fin_liq = self.MIN_DAILY_LIQUIDITY_USD
        curr_prefix = "US$"

        if avg_fin_vol is not None:
            if avg_fin_vol < min_fin_liq:
                codes.append("LOW_LIQUIDITY_VETO")
                reasons.append(
                    f"Guilhotina de Risco: baixíssima liquidez financeira diária "
                    f"({curr_prefix} {avg_fin_vol:,.2f} < piso institucional de {curr_prefix} {min_fin_liq:,.2f})."
                )
        elif avg_share_vol is not None:
            if avg_share_vol < self.MIN_DAILY_SHARE_VOLUME and not is_crypto_flag:
                codes.append("LOW_LIQUIDITY_VETO")
                reasons.append(
                    f"Guilhotina de Risco: volume médio diário de negócios insuficiente "
                    f"({avg_share_vol:,.0f} papéis < {self.MIN_DAILY_SHARE_VOLUME:,.0f})."
                )
        else:
            # Se nem volume financeiro, nem volume de ações, nem razão de volume existem (liquidez nula/desconhecida)
            vol_ratio_any = _to_float(ind.get("volume_ratio_20_60")) or _to_float(ind.get("volume_ratio_5_30"))
            if vol_ratio_any is None and (mcap is None or mcap <= 0):
                codes.append("LOW_LIQUIDITY_VETO")
                reasons.append(
                    "Guilhotina de Risco: ausência total de comprovação de liquidez negociada no período."
                )

        triggered = len(codes) > 0
        return {
            "triggered": triggered,
            "veto_applied": triggered,
            "codes": codes,
            "reasons": reasons,
            "currency": currency,
            "avg_daily_financial_volume": avg_fin_vol,
            "min_required_financial_volume": min_fin_liq,
            "fundamentals_present_count": fundamentals_present,
        }

    def _apply_guillotine_to_horizon(
        self,
        horizon_obj: dict[str, Any],
        guillotine: dict[str, Any],
    ) -> dict[str, Any]:
        """Aplica o veto absoluto da Guilhotina de Risco sobre um horizonte individual."""
        if not guillotine.get("triggered"):
            return self._normalize_horizon_contract(horizon_obj)

        h = dict(horizon_obj)
        pre_veto_score = int(h.get("score") or 0)
        h["score"] = 0
        h["status_atencao"] = "cautela"
        h["status_label"] = STATUS_LABELS["cautela"]
        h["compliance_status"] = STATUS_LABELS["cautela"]
        h.pop("a_favor", None)
        h["evidencias_tecnicas"] = [
            "Veto absoluto aplicado pela Guilhotina de Risco (ausência de fundamentos ou liquidez insuficiente)."
        ]

        bd = dict(_as_dict(h.get("breakdown")))
        bd["pre_guillotine_score"] = pre_veto_score
        bd["guillotine_veto"] = True
        bd["final_score"] = 0
        bd.pop("threshold_janela_aporte", None)
        bd["threshold_alinhamento_tecnico"] = ">= 70"
        h["breakdown"] = bd

        riscos = list(h.get("riscos_premissas") or [])
        for r_msg in reversed(guillotine.get("reasons") or []):
            if r_msg not in riscos:
                riscos.insert(0, r_msg)
        h["riscos_premissas"] = riscos

        alertas = list(h.get("alertas") or [])
        alertas.insert(
            0,
            {
                "code": "RISK_GUILLOTINE_VETO",
                "severity": "critica",
                "title": "Guilhotina de Risco acionada",
                "message": "; ".join(guillotine.get("reasons") or ["Veto absoluto de risco."]),
            },
        )
        h["alertas"] = alertas
        label = str(h.get("horizon_label") or h.get("horizon") or "Horizonte")
        h["resumo"] = (
            f"{label}: nota 0/100 (Cautela — Veto Absoluto pela Guilhotina de Risco). "
            f"{' '.join(guillotine.get('reasons') or [])}".strip()
        )
        return sanitize_sec_payload(h)

    def _normalize_horizon_contract(self, horizon_obj: dict[str, Any]) -> dict[str, Any]:
        """Normaliza qualquer dicionário de horizonte para o contrato SEC sem 'a_favor'."""
        h = dict(horizon_obj)
        legacy_favor = h.pop("a_favor", None)
        evidencias = list(h.get("evidencias_tecnicas") or [])
        if isinstance(legacy_favor, list):
            for item in legacy_favor:
                clean_item = sanitize_sec_text(str(item))
                if clean_item and clean_item not in evidencias:
                    evidencias.append(clean_item)
        h["evidencias_tecnicas"] = evidencias or [
            "Indicadores quantitativos dentro dos parâmetros regulares de observação."
        ]

        sc = int(round(float(h.get("score") or 0)))
        sc = max(0, min(100, sc))
        h["score"] = sc
        st_code, st_label = normalize_sec_status(h.get("status_label"), score=sc)
        h["status_atencao"] = st_code
        h["status_label"] = st_label
        h["compliance_status"] = st_label

        bd = dict(_as_dict(h.get("breakdown")))
        bd.pop("threshold_janela_aporte", None)
        bd["threshold_alinhamento_tecnico"] = ">= 70"
        bd["final_score"] = sc
        h["breakdown"] = bd
        h["disclaimer"] = CONVICTION_DISCLAIMER
        return sanitize_sec_payload(h)

    def _score_curto_prazo(
        self,
        quant_data: dict[str, Any],
        class_sentiment: dict[str, Any],
        matched_headlines: list[dict[str, Any]],
        asset_class: str,
    ) -> dict[str, Any]:
        """Score Curto Prazo: 80% RSI + Sentimento Diário + Volatilidade; 20% Desconto Curto."""
        components: list[dict[str, Any]] = []
        evidencias: list[str] = []
        riscos: list[str] = []
        alertas: list[dict[str, str]] = []

        def _add(name: str, pts: int, max_pts: int, weight_pct: int, obs: Any, reason: str) -> None:
            components.append(
                {
                    "component": name,
                    "points": int(pts),
                    "max_points": int(max_pts),
                    "weight_pct": int(weight_pct),
                    "observed_value": obs,
                    "reason": sanitize_sec_text(reason),
                }
            )

        q = _as_dict(quant_data)
        price = _as_dict(q.get("price"))
        ind = _as_dict(q.get("indicators"))
        data_ok = q.get("status") == "ok"

        last_price = _to_float(price.get("last"))
        sma_20 = _to_float(ind.get("sma_20"))
        rsi_14 = _to_float(ind.get("rsi_14"))
        vol_21 = _to_float(ind.get("volatility_21d_pct"))
        vol_ann = _to_float(ind.get("volatility_annualized_pct"))
        vol_ref = vol_21 if vol_21 is not None else vol_ann

        if not data_ok:
            alertas.append(
                {
                    "code": "PARTIAL_MARKET_DATA",
                    "severity": "alta",
                    "title": "Dados gráficos parciais/indisponíveis",
                    "message": "Série histórica ausente; pilares técnicos sem pontos extras.",
                }
            )
            riscos.append("Histórico de preços indisponível nesta execução; validar série manualmente.")

        # 1. RSI (14) — 30% do score
        try:
            if rsi_14 is None:
                _add("RSI (14)", 0 if not data_ok else 10, 30, 30, None, "RSI(14) indisponível; sem pontuação extra.")
            elif rsi_14 <= 30:
                _add("RSI (14)", 30, 30, 30, round(rsi_14, 2), f"RSI(14) em {rsi_14:.1f} (região estatística de sobrevenda).")
                evidencias.append(f"RSI(14) em {rsi_14:.1f} indica assimetria estatística de curto prazo.")
                alertas.append(
                    {
                        "code": "RSI_OVERSOLD",
                        "severity": "media",
                        "title": "RSI em sobrevenda estatística",
                        "message": f"RSI(14) em {rsi_14:.1f}: verificar se não há evento corporativo adverso.",
                    }
                )
            elif rsi_14 <= 40:
                _add("RSI (14)", 25, 30, 30, round(rsi_14, 2), f"RSI(14) em {rsi_14:.1f} (desconto técnico).")
                evidencias.append(f"RSI(14) descontado em {rsi_14:.1f} para leitura técnica.")
            elif rsi_14 <= 50:
                _add("RSI (14)", 20, 30, 30, round(rsi_14, 2), f"RSI(14) em {rsi_14:.1f} (neutro-baixo equilibrado).")
                evidencias.append(f"RSI(14) equilibrado em {rsi_14:.1f} sem euforia de curto prazo.")
            elif rsi_14 <= 62:
                _add("RSI (14)", 13, 30, 30, round(rsi_14, 2), f"RSI(14) em {rsi_14:.1f} (região neutra).")
            elif rsi_14 < 70:
                _add("RSI (14)", 6, 30, 30, round(rsi_14, 2), f"RSI(14) em {rsi_14:.1f} (esticamento gradual no curto prazo).")
                riscos.append(f"RSI(14) em {rsi_14:.1f} reduz margem estatística imediata.")
            else:
                _add("RSI (14)", 0, 30, 30, round(rsi_14, 2), f"RSI(14) em {rsi_14:.1f} (>= 70 sobrecomprado).")
                alertas.append(
                    {
                        "code": "RSI_OVERBOUGHT",
                        "severity": "media",
                        "title": "RSI em região de exaustão",
                        "message": f"RSI(14) em {rsi_14:.1f} aponta probabilidade maior de acomodação técnica.",
                    }
                )
                riscos.append(f"RSI(14) elevado ({rsi_14:.1f}) aponta esticamento de curto prazo.")
        except Exception as exc:
            _add("RSI (14)", 0, 30, 30, "erro", f"Fallback seguro no cálculo de RSI ({exc.__class__.__name__}).")

        # 2. Sentimento de Notícias Diárias — 25% do score
        try:
            sent_dict = _as_dict(class_sentiment)
            impact = str(sent_dict.get("impact") or "Neutro")
            if impact == "Positivo":
                sent_pts = 22
                sent_note = f"Sentimento diário Positivo para {asset_class}"
            elif impact == "Negativo":
                sent_pts = 4
                sent_note = f"Sentimento diário Negativo para {asset_class}"
            else:
                sent_pts = 13
                sent_note = f"Sentimento diário Neutro para {asset_class}"

            headlines_safe = matched_headlines if isinstance(matched_headlines, list) else []
            direct_stress = sum(
                1
                for h in headlines_safe
                if isinstance(h, dict) and any(kw in str(h.get("title") or "").lower() for kw in STRESS_KEYWORDS)
            )
            direct_pos = sum(
                1
                for h in headlines_safe
                if isinstance(h, dict) and any(kw in str(h.get("title") or "").lower() for kw in CONSTRUCTIVE_KEYWORDS)
            )
            if direct_pos > direct_stress:
                sent_pts = min(25, sent_pts + 3)
                sent_note += f" + {direct_pos} manchete(s) direta(s) construtiva(s)."
            elif direct_stress > direct_pos:
                sent_pts = max(0, sent_pts - 4)
                sent_note += f" - {direct_stress} manchete(s) direta(s) de pressão."
                riscos.append(f"Noticiário direto contém {direct_stress} manchete(s) com termos de cautela.")
            else:
                sent_note += "."

            _add("Sentimento de Notícias Diárias", sent_pts, 25, 25, impact, sent_note)
            if sent_pts >= 20:
                evidencias.append(f"Fluxo de notícias diárias construtivo ({impact}).")
            elif sent_pts <= 8:
                riscos.append(f"Fluxo de notícias diárias adverso ({impact}).")
        except Exception as exc:
            _add("Sentimento de Notícias Diárias", 0, 25, 25, "fallback", f"Fallback seguro no sentimento macro ({exc.__class__.__name__}).")

        # 3. Volatilidade — 25% do score
        try:
            if vol_ref is None:
                _add("Volatilidade (Curto Prazo)", 0 if not data_ok else 10, 25, 25, None, "Volatilidade indisponível.")
            elif vol_ref <= 22.0:
                _add("Volatilidade (Curto Prazo)", 25, 25, 25, f"{vol_ref:.1f}%", f"Volatilidade baixa ({vol_ref:.1f}% a.a.).")
                evidencias.append(f"Volatilidade controlada ({vol_ref:.1f}% a.a.) reduz dispersão estatística.")
            elif vol_ref <= 30.0:
                _add("Volatilidade (Curto Prazo)", 20, 25, 25, f"{vol_ref:.1f}%", f"Volatilidade moderada ({vol_ref:.1f}% a.a.).")
                evidencias.append(f"Oscilação histórica em faixa equilibrada ({vol_ref:.1f}% a.a.).")
            elif vol_ref <= 38.0:
                _add("Volatilidade (Curto Prazo)", 14, 25, 25, f"{vol_ref:.1f}%", f"Volatilidade moderada-alta ({vol_ref:.1f}% a.a.).")
                riscos.append(f"Volatilidade de {vol_ref:.1f}% demanda atenção a oscilações diárias.")
            elif vol_ref <= 48.0:
                _add("Volatilidade (Curto Prazo)", 7, 25, 25, f"{vol_ref:.1f}%", f"Alta volatilidade ({vol_ref:.1f}% a.a.).")
                alertas.append(
                    {
                        "code": "HIGH_VOLATILITY",
                        "severity": "alta",
                        "title": "Alta volatilidade",
                        "message": f"Volatilidade de {vol_ref:.1f}% a.a. amplia dispersão no curto prazo.",
                    }
                )
                riscos.append(f"Volatilidade elevada ({vol_ref:.1f}% a.a.).")
            else:
                _add("Volatilidade (Curto Prazo)", 2, 25, 25, f"{vol_ref:.1f}%", f"Volatilidade extrema ({vol_ref:.1f}% a.a.).")
                alertas.append(
                    {
                        "code": "EXTREME_VOLATILITY",
                        "severity": "alta",
                        "title": "Volatilidade extrema",
                        "message": f"Volatilidade em {vol_ref:.1f}% a.a. requer cautela redobrada.",
                    }
                )
                riscos.append(f"Volatilidade extrema ({vol_ref:.1f}% a.a.).")
        except Exception as exc:
            _add("Volatilidade (Curto Prazo)", 0, 25, 25, "erro", f"Fallback seguro na volatilidade ({exc.__class__.__name__}).")

        # 4. Complemento (20%): Desconto estatístico vs SMA 20
        try:
            if last_price is not None and sma_20 is not None and sma_20 > 0:
                dist_sma20 = ((sma_20 - last_price) / sma_20) * 100.0
                if dist_sma20 >= 4.0:
                    c_pts = 20
                    c_reason = f"Cotação {dist_sma20:.1f}% abaixo da SMA 20 ({sma_20:.2f}), desconto estatístico relevante."
                    evidencias.append(c_reason)
                elif dist_sma20 >= 1.0:
                    c_pts = 15
                    c_reason = f"Cotação {dist_sma20:.1f}% abaixo da SMA 20 ({sma_20:.2f})."
                elif dist_sma20 >= -2.5:
                    c_pts = 11
                    c_reason = f"Cotação próxima da SMA 20 ({sma_20:.2f})."
                elif dist_sma20 >= -6.0:
                    c_pts = 6
                    c_reason = f"Cotação {abs(dist_sma20):.1f}% acima da SMA 20 ({sma_20:.2f})."
                else:
                    c_pts = 2
                    c_reason = f"Cotação esticada {abs(dist_sma20):.1f}% acima da SMA 20 ({sma_20:.2f})."
                    riscos.append(c_reason)
                _add("Desconto Estatístico vs SMA 20 (Complemento)", c_pts, 20, 20, f"{dist_sma20:+.1f}%", c_reason)
            else:
                _add("Desconto Estatístico vs SMA 20 (Complemento)", 0 if not data_ok else 10, 20, 20, None, "SMA 20 indisponível.")
        except Exception as exc:
            _add("Desconto Estatístico vs SMA 20 (Complemento)", 0, 20, 20, "erro", f"Fallback seguro em SMA 20 ({exc.__class__.__name__}).")

        return self._pack_horizon(
            key="curto_prazo",
            label="Curto Prazo",
            components=components,
            evidencias_tecnicas=evidencias or ["Sem anomalias técnicas críticas no curto prazo."],
            riscos=riscos or ["Monitorar volatilidade intradiária e agenda macroeconômica."],
            alertas=alertas,
            force_caution=not data_ok,
        )

    def _score_medio_prazo(
        self,
        quant_data: dict[str, Any],
        sector_trend: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Score Médio Prazo: 80% Cruzamento SMA 50/200 + Tendência Setorial; 20% Momentum/DD."""
        components: list[dict[str, Any]] = []
        evidencias: list[str] = []
        riscos: list[str] = []
        alertas: list[dict[str, str]] = []

        def _add(name: str, pts: int, max_pts: int, weight_pct: int, obs: Any, reason: str) -> None:
            components.append(
                {
                    "component": name,
                    "points": int(pts),
                    "max_points": int(max_pts),
                    "weight_pct": int(weight_pct),
                    "observed_value": obs,
                    "reason": sanitize_sec_text(reason),
                }
            )

        q = _as_dict(quant_data)
        price = _as_dict(q.get("price"))
        ind = _as_dict(q.get("indicators"))
        data_ok = q.get("status") == "ok"

        last_price = _to_float(price.get("last"))
        sma_50 = _to_float(ind.get("sma_50"))
        sma_200 = _to_float(ind.get("sma_200"))
        ret_3m = _to_float(price.get("return_3m_pct"))
        ret_6m = _to_float(price.get("return_6m_pct"))
        max_dd = _to_float(ind.get("max_drawdown_12m_pct"))
        vol_ratio = _to_float(ind.get("volume_ratio_20_60"))

        # 1. Cruzamento de Médias (SMA 50 / SMA 200) — 45% do score
        try:
            if last_price is not None and sma_50 is not None and sma_200 is not None and sma_200 > 0:
                spread_50_200 = ((sma_50 / sma_200) - 1.0) * 100.0
                if last_price > sma_50 > sma_200:
                    ma_pts = 45 if spread_50_200 >= 2.0 else 41
                    ma_obs = f"Golden Cross ({spread_50_200:+.1f}%)"
                    ma_reason = f"Alinhamento estrutural: Preço ({last_price:.2f}) > SMA 50 ({sma_50:.2f}) > SMA 200 ({sma_200:.2f})."
                    evidencias.append(ma_reason)
                elif sma_50 > sma_200 and last_price >= sma_200:
                    ma_pts = 34
                    ma_obs = f"Pullback em Alta ({spread_50_200:+.1f}%)"
                    ma_reason = f"SMA 50 ({sma_50:.2f}) acima da SMA 200 ({sma_200:.2f}) com acomodação controlada."
                    evidencias.append(ma_reason)
                elif last_price > sma_50 and sma_50 <= sma_200:
                    ma_pts = 26
                    ma_obs = f"Inflexão ({spread_50_200:+.1f}%)"
                    ma_reason = f"Preço ({last_price:.2f}) superou a SMA 50 ({sma_50:.2f}), sinalizando inflexão técnica."
                    evidencias.append(ma_reason)
                elif last_price > sma_200:
                    ma_pts = 22
                    ma_obs = f"Acima SMA200 ({spread_50_200:+.1f}%)"
                    ma_reason = f"Cotação acima da SMA 200 ({sma_200:.2f}), porém abaixo da SMA 50 ({sma_50:.2f})."
                else:
                    ma_pts = 8
                    ma_obs = f"Death Cross ({spread_50_200:+.1f}%)"
                    ma_reason = f"Estrutura pressionada: Preço ({last_price:.2f}) abaixo da SMA 50 ({sma_50:.2f}) e SMA 200 ({sma_200:.2f})."
                    riscos.append(ma_reason)
                    alertas.append(
                        {
                            "code": "BELOW_MEDIUM_LONG_SMAS",
                            "severity": "media",
                            "title": "Abaixo da SMA 50 e SMA 200",
                            "message": "Tendência de médio prazo permanece abaixo das médias de referência.",
                        }
                    )
                _add("Cruzamento de Médias (SMA 50/200)", ma_pts, 45, 45, ma_obs, ma_reason)
            elif last_price is not None and sma_50 is not None:
                ma_pts = 24 if last_price >= sma_50 else 12
                _add(
                    "Cruzamento de Médias (SMA 50/200)",
                    ma_pts,
                    45,
                    45,
                    f"SMA50={sma_50:.2f}",
                    "SMA 200 indisponível (histórico parcial); aferido apenas frente à SMA 50.",
                )
            else:
                _add(
                    "Cruzamento de Médias (SMA 50/200)",
                    0 if not data_ok else 15,
                    45,
                    45,
                    "indisponível",
                    "Médias móveis de 50/200 pregões indisponíveis nesta execução.",
                )
                riscos.append("Histórico insuficiente para aferir cruzamento completo SMA 50/200.")
        except Exception as exc:
            _add("Cruzamento de Médias (SMA 50/200)", 0, 45, 45, "erro", f"Fallback seguro nas médias móveis ({exc.__class__.__name__}).")

        # 2. Tendência Setorial (Fluxo Institucional) — 35% do score
        try:
            st = _as_dict(sector_trend)
            breadth = _to_float(st.get("pct_above_sma50"))
            if st and breadth is not None:
                sec_ret3m = _to_float(st.get("avg_return_3m_pct"))
                sec_vol_ratio = _to_float(st.get("avg_volume_ratio_20_60")) or 1.0
                sec_name = str(st.get("sector") or "Setor")
                peers = int(st.get("peer_count") or 1)

                sm_pts = 0
                if breadth >= 70:
                    sm_pts += 15
                elif breadth >= 55:
                    sm_pts += 12
                elif breadth >= 40:
                    sm_pts += 8
                else:
                    sm_pts += 3

                if sec_ret3m is not None:
                    if sec_ret3m >= 8.0:
                        sm_pts += 12
                    elif sec_ret3m >= 2.0:
                        sm_pts += 9
                    elif sec_ret3m >= -2.0:
                        sm_pts += 6
                    else:
                        sm_pts += 2
                else:
                    sm_pts += 6

                eff_vol_ratio = (
                    (vol_ratio + sec_vol_ratio) / 2.0 if vol_ratio is not None else sec_vol_ratio
                )
                if eff_vol_ratio >= 1.12 and (ret_3m or 0.0) >= 0.0:
                    sm_pts += 8
                elif eff_vol_ratio >= 0.95:
                    sm_pts += 5
                else:
                    sm_pts += 2

                sm_pts = max(0, min(35, sm_pts))
                obs = (
                    f"{sec_name}: {breadth:.0f}% >SMA50 | 3m {sec_ret3m:+.1f}%"
                    if sec_ret3m is not None
                    else f"{sec_name}: {breadth:.0f}% >SMA50"
                )
                sm_reason = (
                    f"Setor {sec_name} ({peers} pares): {breadth:.0f}% acima da SMA 50, "
                    f"variação média 3m de {f'{sec_ret3m:+.1f}%' if sec_ret3m is not None else 'N/A'} e "
                    f"fluxo relativo de volume {eff_vol_ratio:.2f}x."
                )
                _add("Tendência Setorial (Smart Money)", sm_pts, 35, 35, obs, sm_reason)
                if sm_pts >= 25:
                    evidencias.append(f"Fluxo setorial construtivo observado em {sec_name}.")
                elif sm_pts <= 13:
                    riscos.append(f"Setor {sec_name} apresenta perda de tração frente às médias.")
            else:
                _add(
                    "Tendência Setorial (Smart Money)",
                    0,
                    35,
                    35,
                    "indisponível",
                    "Tendência setorial indisponível; 0 pts extras somados sem zerar os demais pilares.",
                )
                riscos.append("Dados de fluxo setorial ausentes; nota ancorada em médias móveis e momentum.")
        except Exception as exc:
            _add(
                "Tendência Setorial (Smart Money)",
                0,
                35,
                35,
                "fallback",
                f"Falha no fluxo setorial ({exc.__class__.__name__}); 0 pts extras sem zerar a nota.",
            )

        # 3. Complemento (20%): Momentum 6m + Controle de Drawdown 12m
        try:
            comp_pts = 0
            comp_notes: list[str] = []
            if ret_6m is not None:
                if ret_6m >= 12.0:
                    comp_pts += 11
                    comp_notes.append(f"6m consistente ({ret_6m:+.1f}%)")
                elif ret_6m >= 0.0:
                    comp_pts += 8
                    comp_notes.append(f"6m positivo ({ret_6m:+.1f}%)")
                else:
                    comp_pts += 3
                    comp_notes.append(f"6m negativo ({ret_6m:+.1f}%)")
            elif data_ok:
                comp_pts += 5

            if max_dd is not None:
                if max_dd >= -15.0:
                    comp_pts += 9
                    comp_notes.append(f"drawdown contido ({max_dd:.1f}%)")
                elif max_dd >= -28.0:
                    comp_pts += 6
                    comp_notes.append(f"drawdown moderado ({max_dd:.1f}%)")
                else:
                    comp_pts += 2
                    comp_notes.append(f"drawdown severo ({max_dd:.1f}%)")
                    riscos.append(f"Drawdown de 12m atingiu {max_dd:.1f}%.")
            elif data_ok:
                comp_pts += 4

            _add(
                "Momentum 6m & Controle de Drawdown (Complemento)",
                min(20, comp_pts),
                20,
                20,
                f"6m={ret_6m}%, DD={max_dd}%",
                "; ".join(comp_notes) if comp_notes else "Indicadores complementares indisponíveis.",
            )
        except Exception as exc:
            _add(
                "Momentum 6m & Controle de Drawdown (Complemento)",
                0,
                20,
                20,
                "erro",
                f"Fallback seguro em Momentum/DD ({exc.__class__.__name__}).",
            )

        return self._pack_horizon(
            key="medio_prazo",
            label="Médio Prazo",
            components=components,
            evidencias_tecnicas=evidencias or ["Estrutura de médio prazo em observação técnica."],
            riscos=riscos or ["Conferir manutenção de volume e dispersão setorial nas próximas semanas."],
            alertas=alertas,
            force_caution=not data_ok,
        )

    def _score_longo_prazo(self, quant_data: dict[str, Any], market: str = "BR") -> dict[str, Any]:
        """Score Longo Prazo: 80% Fundamentos (P/L, P/VP, ROE, Dividend Yield); 20% Margem & Preço Histórico."""
        components: list[dict[str, Any]] = []
        evidencias: list[str] = []
        riscos: list[str] = []
        alertas: list[dict[str, str]] = []

        currency_tag = "USD (US)"

        def _add(name: str, pts: int, max_pts: int, weight_pct: int, obs: Any, reason: str) -> None:
            components.append(
                {
                    "component": name,
                    "points": int(pts),
                    "max_points": int(max_pts),
                    "weight_pct": int(weight_pct),
                    "observed_value": obs,
                    "reason": sanitize_sec_text(reason),
                }
            )

        q = _as_dict(quant_data)
        ticker_ref = str(q.get("ticker") or "")
        if is_crypto(ticker_ref):
            return self._normalize_horizon_contract(
                calculate_crypto_long_term_score(ativo_info=q, historico=None)
            )

        fund = _as_dict(q.get("fundamentals"))
        fair = _as_dict(q.get("fair_price"))

        p_l = _to_float(fund.get("p_l"))
        p_vp = _to_float(fund.get("p_vp"))
        roe = _to_float(fund.get("roe_pct"))
        dy = _to_float(fund.get("div_yield_pct"))
        margin = _to_float(fund.get("net_margin_pct"))
        discount_pct = _to_float(fair.get("discount_pct"))

        missing_core = sum(1 for v in (p_l, p_vp, roe, dy) if v is None)
        if missing_core >= 3:
            alertas.append(
                {
                    "code": "MISSING_FUNDAMENTALS",
                    "severity": "alta",
                    "title": "Fundamentos incompletos",
                    "message": f"Múltiplos principais ({currency_tag}) ausentes na fonte pública.",
                }
            )
            riscos.append("Cobertura insuficiente de fundamentos públicos aciona trava de risco.")

        # 1. P/L — 20%
        try:
            pl_great, pl_good, pl_mid, pl_high = (20.0, 28.0, 38.0, 55.0) if is_us else (10.0, 15.0, 22.0, 35.0)
            if p_l is None:
                _add("P/L (Preço/Lucro)", 0, 20, 20, None, f"P/L ({currency_tag}) indisponível na fonte pública.")
            elif p_l <= 0:
                _add("P/L (Preço/Lucro)", 0, 20, 20, round(p_l, 2), f"P/L negativo ({p_l:.2f}) indica prejuízo contábil recente.")
                riscos.append(f"P/L negativo ({p_l:.2f}) demanda cautela fundamentalista.")
            elif p_l <= pl_great:
                _add("P/L (Preço/Lucro)", 20, 20, 20, round(p_l, 2), f"P/L descontado em {currency_tag} ({p_l:.2f}x <= {pl_great:.0f}x).")
                evidencias.append(f"Múltiplo P/L descontado em {currency_tag} ({p_l:.2f}x).")
            elif p_l <= pl_good:
                _add("P/L (Preço/Lucro)", 16, 20, 20, round(p_l, 2), f"P/L moderado em {currency_tag} ({p_l:.2f}x).")
                evidencias.append(f"P/L equilibrado em {currency_tag} ({p_l:.2f}x).")
            elif p_l <= pl_mid:
                _add("P/L (Preço/Lucro)", 11, 20, 20, round(p_l, 2), f"P/L intermediário em {currency_tag} ({p_l:.2f}x).")
            elif p_l <= pl_high:
                _add("P/L (Preço/Lucro)", 6, 20, 20, round(p_l, 2), f"P/L elevado em {currency_tag} ({p_l:.2f}x).")
                riscos.append(f"P/L esticado ({p_l:.2f}x em {currency_tag}) reduz margem estatística.")
            else:
                _add("P/L (Preço/Lucro)", 2, 20, 20, round(p_l, 2), f"P/L muito elevado em {currency_tag} ({p_l:.2f}x > {pl_high:.0f}x).")
                riscos.append(f"Múltiplo P/L elevado ({p_l:.2f}x).")
        except Exception as exc:
            _add("P/L (Preço/Lucro)", 0, 20, 20, "erro", f"Fallback seguro em P/L ({exc.__class__.__name__}).")

        # 2. P/VP — 20%
        try:
            pvp_great, pvp_good, pvp_mid, pvp_high = (3.0, 6.0, 12.0, 25.0) if is_us else (1.2, 2.0, 3.5, 6.0)
            if p_vp is None:
                _add("P/VP (Preço/Valor Patrimonial)", 0, 20, 20, None, f"P/VP ({currency_tag}) indisponível.")
            elif p_vp <= 0:
                _add("P/VP (Preço/Valor Patrimonial)", 0, 20, 20, round(p_vp, 2), f"Patrimônio líquido negativo (P/VP {p_vp:.2f}x).")
                riscos.append("Patrimônio líquido negativo requer verificação de balanço.")
            elif p_vp <= pvp_great:
                _add("P/VP (Preço/Valor Patrimonial)", 20, 20, 20, round(p_vp, 2), f"P/VP contido em {currency_tag} ({p_vp:.2f}x <= {pvp_great:.1f}x).")
                evidencias.append(f"Relação P/VP contida em {currency_tag} ({p_vp:.2f}x).")
            elif p_vp <= pvp_good:
                _add("P/VP (Preço/Valor Patrimonial)", 15, 20, 20, round(p_vp, 2), f"P/VP equilibrado em {currency_tag} ({p_vp:.2f}x).")
            elif p_vp <= pvp_mid:
                _add("P/VP (Preço/Valor Patrimonial)", 10, 20, 20, round(p_vp, 2), f"P/VP intermediário em {currency_tag} ({p_vp:.2f}x).")
            elif p_vp <= pvp_high:
                _add("P/VP (Preço/Valor Patrimonial)", 6, 20, 20, round(p_vp, 2), f"P/VP elevado em {currency_tag} ({p_vp:.2f}x).")
            else:
                _add("P/VP (Preço/Valor Patrimonial)", 3, 20, 20, round(p_vp, 2), f"P/VP muito elevado ({p_vp:.2f}x).")
                riscos.append(f"P/VP de {p_vp:.2f}x embute prêmio elevado sobre patrimônio.")
        except Exception as exc:
            _add("P/VP (Preço/Valor Patrimonial)", 0, 20, 20, "erro", f"Fallback seguro em P/VP ({exc.__class__.__name__}).")

        # 3. ROE — 20%
        try:
            if roe is None:
                _add("ROE (Retorno sobre Patrimônio)", 0, 20, 20, None, "ROE indisponível na fonte pública.")
            elif roe >= 20.0:
                _add("ROE (Retorno sobre Patrimônio)", 20, 20, 20, f"{roe:.1f}%", f"ROE elevado ({roe:.1f}% >= 20%).")
                evidencias.append(f"Rentabilidade histórica sobre capital próprio elevada (ROE {roe:.1f}%).")
            elif roe >= 15.0:
                _add("ROE (Retorno sobre Patrimônio)", 16, 20, 20, f"{roe:.1f}%", f"ROE sólido ({roe:.1f}%).")
                evidencias.append(f"ROE consistente ({roe:.1f}%).")
            elif roe >= 10.0:
                _add("ROE (Retorno sobre Patrimônio)", 12, 20, 20, f"{roe:.1f}%", f"ROE moderado ({roe:.1f}%).")
            elif roe >= 5.0:
                _add("ROE (Retorno sobre Patrimônio)", 6, 20, 20, f"{roe:.1f}%", f"ROE reduzido ({roe:.1f}%).")
                riscos.append(f"ROE modesto ({roe:.1f}%).")
            else:
                _add("ROE (Retorno sobre Patrimônio)", 1, 20, 20, f"{roe:.1f}%", f"ROE fraco ou negativo ({roe:.1f}%).")
                riscos.append(f"Rentabilidade pressionada (ROE {roe:.1f}%).")
        except Exception as exc:
            _add("ROE (Retorno sobre Patrimônio)", 0, 20, 20, "erro", f"Fallback seguro em ROE ({exc.__class__.__name__}).")

        # 4. Dividend Yield — 20%
        try:
            dy_great, dy_good, dy_mid, dy_low = (3.0, 2.0, 1.0, 0.4) if is_us else (8.0, 6.0, 4.0, 2.0)
            if dy is None:
                _add("Dividend Yield (12m)", 0, 20, 20, None, f"Dividend Yield ({currency_tag}) não distribuído/indisponível.")
            elif dy >= dy_great:
                _add("Dividend Yield (12m)", 20, 20, 20, f"{dy:.2f}%", f"Dividend Yield elevado em {currency_tag} ({dy:.2f}% >= {dy_great:.1f}%).")
                evidencias.append(f"Histórico relevante de proventos em {currency_tag} (DY {dy:.2f}%).")
            elif dy >= dy_good:
                _add("Dividend Yield (12m)", 16, 20, 20, f"{dy:.2f}%", f"Dividend Yield consistente em {currency_tag} ({dy:.2f}%).")
                evidencias.append(f"Dividend Yield consistente em {currency_tag} ({dy:.2f}%).")
            elif dy >= dy_mid:
                _add("Dividend Yield (12m)", 12, 20, 20, f"{dy:.2f}%", f"Dividend Yield moderado em {currency_tag} ({dy:.2f}%).")
            elif dy >= dy_low:
                _add("Dividend Yield (12m)", 8, 20, 20, f"{dy:.2f}%", f"Dividend Yield discreto em {currency_tag} ({dy:.2f}%).")
            else:
                _add("Dividend Yield (12m)", 5 if is_us else 3, 20, 20, f"{dy:.2f}%", f"Perfil de retenção de resultados (DY {dy:.2f}% em {currency_tag}).")
        except Exception as exc:
            _add("Dividend Yield (12m)", 0, 20, 20, "erro", f"Fallback seguro em DY ({exc.__class__.__name__}).")

        # 5. Complemento (20%): Margem Líquida + Preço Justo Histórico
        try:
            comp_pts = 0
            comp_notes: list[str] = []
            if margin is not None:
                if margin >= 18.0:
                    comp_pts += 10
                    comp_notes.append(f"margem líquida robusta ({margin:.1f}%)")
                elif margin >= 10.0:
                    comp_pts += 7
                    comp_notes.append(f"margem líquida saudável ({margin:.1f}%)")
                elif margin > 0:
                    comp_pts += 4
                    comp_notes.append(f"margem líquida estreita ({margin:.1f}%)")
                else:
                    comp_notes.append(f"margem líquida negativa ({margin:.1f}%)")
            else:
                comp_pts += 2

            if discount_pct is not None:
                if discount_pct >= 8.0:
                    comp_pts += 10
                    comp_notes.append(f"desconto de {discount_pct:.1f}% vs média histórica ponderada")
                    evidencias.append(f"Desconto estatístico de {discount_pct:.1f}% frente à média histórica.")
                elif discount_pct >= 0.0:
                    comp_pts += 7
                    comp_notes.append(f"preço próximo/abaixo da média histórica ({discount_pct:+.1f}%)")
                else:
                    comp_pts += 3
                    comp_notes.append(f"negociando {abs(discount_pct):.1f}% acima da média histórica")
            else:
                comp_pts += 2

            _add(
                "Margem Líquida & Preço Justo Histórico (Complemento)",
                min(20, comp_pts),
                20,
                20,
                f"Margem={margin}%, Desc={discount_pct}%",
                "; ".join(comp_notes) if comp_notes else "Indicadores complementares neutros.",
            )
        except Exception as exc:
            _add(
                "Margem Líquida & Preço Justo Histórico (Complemento)",
                0,
                20,
                20,
                "erro",
                f"Fallback seguro em Margem/Preço Histórico ({exc.__class__.__name__}).",
            )

        return self._pack_horizon(
            key="longo_prazo",
            label="Longo Prazo",
            components=components,
            evidencias_tecnicas=evidencias or ["Conferir consistência histórica de lucros, alavancagem e governança no RI."],
            riscos=riscos or ["Conferir sustentabilidade dos múltiplos e endividamento nas demonstrações oficiais."],
            alertas=alertas,
            force_caution=(missing_core >= 3),
        )

    def _pack_horizon(
        self,
        key: str,
        label: str,
        components: list[dict[str, Any]],
        evidencias_tecnicas: list[str],
        riscos: list[str],
        alertas: list[dict[str, str]],
        force_caution: bool = False,
        cap: int = 100,
    ) -> dict[str, Any]:
        raw_total = sum(int(c.get("points") or 0) for c in components)
        final_score = max(0, min(cap, raw_total))
        status_code, status_label = _classify_score(final_score, force_caution=force_caution)

        if status_code == "alinhamento_tecnico":
            resumo = (
                f"{label}: nota {final_score}/100 (Alinhamento Técnico). "
                "Convergência estatística nos indicadores avaliados neste horizonte (sem garantia de retorno)."
            )
        elif status_code == "monitorar":
            resumo = f"{label}: nota {final_score}/100 (Monitorar) — sinais quantitativos mistos neste horizonte."
        else:
            resumo = f"{label}: nota {final_score}/100 (Cautela) — assimetria desfavorável ou restrição de dados."

        packed = {
            "horizon": key,
            "horizon_label": label,
            "score": final_score,
            "status_atencao": status_code,
            "status_label": status_label,
            "compliance_status": status_label,
            "formula": HORIZON_FORMULAS[key],
            "breakdown": {
                "raw_total": raw_total,
                "final_score": final_score,
                "threshold_alinhamento_tecnico": ">= 70",
                "components": components,
            },
            "resumo": resumo,
            "evidencias_tecnicas": evidencias_tecnicas,
            "riscos_premissas": riscos,
            "alertas": alertas,
            "disclaimer": CONVICTION_DISCLAIMER,
        }
        return sanitize_sec_payload(packed)

    def evaluate_asset(
        self,
        asset_meta: dict[str, Any],
        quant_data: dict[str, Any],
        macro_report: dict[str, Any] | None = None,
        sector_trend: dict[str, Any] | None = None,
        debug: bool = True,
        tactical_advice: dict[str, Any] | None = None,
        smart_money_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Calcula as 3 notas de horizonte sob a Guilhotina de Risco e conformidade SEC."""
        meta = _as_dict(asset_meta)
        q = _as_dict(quant_data)
        ticker = str(meta.get("ticker") or q.get("ticker") or "N/A")
        name = str(meta.get("name") or q.get("name") or ticker)
        asset_class = str(meta.get("asset_class") or q.get("asset_class") or "US Stock")
        market = str(meta.get("market") or q.get("market") or "US").upper()
        sector = str(meta.get("sector") or q.get("sector") or "")

        crypto_flag = is_crypto(ticker) or is_crypto_asset(
            ticker=ticker, sector=sector, asset_class=asset_class, market=market
        )

        if crypto_flag:
            raw_crypto = avaliar_cripto(
                asset_meta={**meta, "ticker": ticker, "name": name, "market": "CRYPTO", "currency": "USD", "asset_class": "Cripto"},
                quant_data=q,
                coingecko_data=q.get("coingecko") if isinstance(q.get("coingecko"), dict) else None,
                tactical_advice=tactical_advice,
                debug=debug,
            )
            guillotine = self.evaluate_risk_guillotine(
                quant_data=q,
                asset_meta=meta,
                use_technical_long_term=True,
                is_crypto_flag=True,
            )
            horizons_c = _as_dict(raw_crypto.get("horizons"))
            for hk in ("curto_prazo", "medio_prazo", "longo_prazo"):
                if isinstance(horizons_c.get(hk), dict):
                    horizons_c[hk] = self._apply_guillotine_to_horizon(horizons_c[hk], guillotine)
            raw_crypto["horizons"] = horizons_c
            raw_crypto["risk_guillotine"] = guillotine
            avg_c = int(round((horizons_c.get("curto_prazo", {}).get("score", 0) + horizons_c.get("longo_prazo", {}).get("score", 0)) / 2.0))
            _, st_sec_crypto = _classify_score(0 if guillotine["triggered"] else avg_c, force_caution=guillotine["triggered"])
            raw_crypto["compliance_status"] = st_sec_crypto
            raw_crypto["disclaimer"] = CONVICTION_DISCLAIMER
            return sanitize_sec_payload(raw_crypto)

        try:
            class_sentiment = get_class_sentiment(macro_report, asset_class)
        except Exception:
            class_sentiment = {
                "asset_class_key": asset_class,
                "impact": "Neutro",
                "rationale": "Fallback seguro: erro ao ler sentimento macro; tratado como Neutro.",
            }

        try:
            matched_headlines = (
                match_headlines_for_asset(
                    macro_report,
                    ticker=ticker,
                    name=name,
                    keywords=meta.get("keywords"),
                    limit=4,
                )
                if isinstance(macro_report, dict)
                else []
            )
        except Exception:
            matched_headlines = []

        use_tech_long = should_use_technical_long_term(
            ticker=ticker,
            sector=sector,
            asset_class=asset_class,
            market=market,
            ativo_info={**q, **meta},
        )

        # Avaliação da Guilhotina de Risco (veto absoluto se faltar fundamento ou liquidez)
        guillotine = self.evaluate_risk_guillotine(
            quant_data=q,
            asset_meta=meta,
            use_technical_long_term=use_tech_long,
            is_crypto_flag=False,
        )

        curto = self._score_curto_prazo(
            quant_data=q,
            class_sentiment=class_sentiment,
            matched_headlines=matched_headlines,
            asset_class=asset_class,
        )
        medio = self._score_medio_prazo(
            quant_data=q,
            sector_trend=sector_trend,
        )
        if use_tech_long:
            longo_raw = calculate_technical_long_term_score(ativo_info={**q, **meta}, historico=None)
            longo = self._normalize_horizon_contract(longo_raw)
        else:
            longo = self._score_longo_prazo(quant_data=q, market=market)
            longo["scoring_mode"] = "fundamental"
            longo["is_technical_long_term"] = False

        if isinstance(smart_money_data, dict):
            curto = self._normalize_horizon_contract(apply_smart_money_boost(curto, smart_money_data, ticker=ticker))
            medio = self._normalize_horizon_contract(apply_smart_money_boost(medio, smart_money_data, ticker=ticker))

        # Aplica a Guilhotina de Risco de forma absoluta em todos os horizontes se acionada
        curto = self._apply_guillotine_to_horizon(curto, guillotine)
        medio = self._apply_guillotine_to_horizon(medio, guillotine)
        longo = self._apply_guillotine_to_horizon(longo, guillotine)

        composite_score = int(round((curto["score"] + medio["score"] + longo["score"]) / 3.0))
        if guillotine["triggered"]:
            composite_score = 0
        final_code, final_compliance_status = _classify_score(composite_score, force_caution=guillotine["triggered"])

        sell_signal = sanitize_sec_payload(compute_sell_score(quant_data=q))
        contextual_verdicts = sanitize_sec_payload(
            generate_contextual_verdicts(
                curto["score"],
                medio["score"],
                longo["score"],
                score_venda=sell_signal.get("sell_score"),
                ticker=ticker,
                company_name=name,
                sector=sector,
                asset_class=asset_class,
                market=market,
                is_crypto=False,
                use_technical_path=use_tech_long,
                quant_data=q,
                tactical_advice=tactical_advice,
                sector_trend=sector_trend,
                sell_signal=sell_signal,
                smart_money_data=smart_money_data,
            )
        )

        # Garante que actions nos vereditos contextuais sigam os 3 status permitidos SEC
        if isinstance(contextual_verdicts, dict):
            for vk in ("curto_prazo", "medio_prazo", "longo_prazo"):
                v_obj = contextual_verdicts.get(vk)
                if isinstance(v_obj, dict):
                    h_ref = {"curto_prazo": curto, "medio_prazo": medio, "longo_prazo": longo}[vk]
                    v_obj["action"] = h_ref["status_label"]
                    v_obj["compliance_status"] = h_ref["status_label"]

        if debug:
            print(
                f"  [RISK-SEC] {ticker:10s} -> "
                f"Curto: {curto['score']} ({curto['status_label']}) | "
                f"Médio: {medio['score']} ({medio['status_label']}) | "
                f"Longo: {longo['score']} ({longo['status_label']}) | "
                f"Guilhotina: {'VETO' if guillotine['triggered'] else 'OK'} | "
                f"Status Final: {final_compliance_status}"
            )

        result = {
            "compliance_status": final_compliance_status,
            "status_code": final_code,
            "composite_score": composite_score,
            "risk_guillotine": guillotine,
            "horizons": {
                "curto_prazo": curto,
                "medio_prazo": medio,
                "longo_prazo": longo,
            },
            "scores_summary": {
                "curto_prazo": curto["score"],
                "medio_prazo": medio["score"],
                "longo_prazo": longo["score"],
                "take_profit": sell_signal.get("sell_score", 0),
            },
            "use_technical_path": use_tech_long,
            "long_term_mode": "technical" if use_tech_long else "fundamental",
            "sell_signal": sell_signal,
            "contextual_verdicts": contextual_verdicts,
            "macro_class_sentiment": sanitize_sec_payload(class_sentiment),
            "macro_highlights": sanitize_sec_payload(matched_headlines),
            "disclaimer": CONVICTION_DISCLAIMER,
        }
        return sanitize_sec_payload(result)


def evaluate_asset_unified(
    *,
    asset_meta: dict[str, Any],
    quant_data: dict[str, Any],
    macro_report: dict[str, Any] | None = None,
    sector_trend: dict[str, Any] | None = None,
    tactical_advice: dict[str, Any] | None = None,
    smart_money_data: dict[str, Any] | None = None,
    coingecko_data: dict[str, Any] | None = None,
    risk_manager: RiskManager | None = None,
    debug: bool = False,
) -> dict[str, Any]:
    """Fonte única de verdade para avaliação de risco multi-horizonte sob conformidade SEC."""
    rm = risk_manager or RiskManager()
    meta = dict(_as_dict(asset_meta))
    q = dict(_as_dict(quant_data))

    ticker = str(meta.get("ticker") or q.get("ticker") or "").strip().upper()
    market = str(
        meta.get("market")
        or q.get("market")
        or ("CRYPTO" if is_crypto(ticker) else "US")
    ).upper()
    currency = str(meta.get("currency") or q.get("currency") or "USD").upper()
    asset_class = str(meta.get("asset_class") or q.get("asset_class") or ("Crypto" if market == "CRYPTO" else "US Stock"))
    sector = str(meta.get("sector") or q.get("sector") or ("Criptomoedas" if market == "CRYPTO" else "Outros"))

    if isinstance(coingecko_data, dict) and coingecko_data and (is_crypto(ticker) or market == "CRYPTO"):
        p_dict = dict(q.get("price") or {})
        if coingecko_data.get("current_price") is not None:
            p_dict["last"] = coingecko_data["current_price"]
        if coingecko_data.get("daily_change_pct") is not None:
            p_dict["daily_change_pct"] = coingecko_data["daily_change_pct"]
        if coingecko_data.get("ath") is not None:
            p_dict["ath"] = coingecko_data["ath"]
        if coingecko_data.get("ath_change_percentage") is not None:
            p_dict["ath_change_percentage"] = coingecko_data["ath_change_percentage"]
        q["price"] = p_dict
        q["coingecko"] = coingecko_data

    q["ticker"] = ticker or q.get("ticker")
    q["market"] = market
    q["currency"] = currency
    q["asset_class"] = asset_class
    q["sector"] = sector

    meta_norm = {
        **meta,
        "ticker": ticker or meta.get("ticker"),
        "market": market,
        "currency": currency,
        "asset_class": asset_class,
        "sector": sector,
    }

    risk_result = rm.evaluate_asset(
        asset_meta=meta_norm,
        quant_data=q,
        macro_report=macro_report,
        sector_trend=sector_trend,
        debug=debug,
        tactical_advice=tactical_advice,
        smart_money_data=smart_money_data,
    )

    horizons = risk_result.get("horizons") or {}
    canonical_scores: dict[str, int | None] = {}
    for hk in ("curto_prazo", "medio_prazo", "longo_prazo"):
        h_obj = horizons.get(hk)
        if isinstance(h_obj, dict) and h_obj.get("score") is not None:
            sc_int = int(round(float(h_obj["score"])))
            h_obj["score"] = sc_int
            canonical_scores[hk] = sc_int
        else:
            canonical_scores[hk] = None

    sell_sig = risk_result.get("sell_signal") or {}
    canonical_scores["take_profit"] = int(round(float(sell_sig.get("sell_score") or 0)))
    risk_result["scores_summary"] = canonical_scores
    return sanitize_sec_payload(risk_result)
