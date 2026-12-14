"""Motor de Score de Venda / Realização de Lucros (Take Profit) — `src/scoring.py`.

Calcula uma nota transparente de 0 a 100 indicando o nível de esgotamento /
esticamento de um ativo (quanto maior a nota, mais próximo de um pico tático):

Variáveis (total 100 pts):
1. Proximidade/Superação do Alvo Institucional `targetMeanPrice` (peso máximo: 40 pts)
2. RSI (14) em região de sobrecompra > 70 (peso alto: 30 pts)
3. Esticamento da cotação acima da SMA 20 (20 pts)
4. Consenso institucional + proximidade da máxima de 52 semanas (10 pts)

Aviso Educativo Obrigatório:
"O mercado pode se manter irracional por mais tempo do que prevemos.
Utilize essas zonas para saídas parciais."
"""

from __future__ import annotations

import math
import re
from typing import Any

# Dicionário curado de grandes investidores/figuras do mercado -> slug Wikipédia (pt)
FAMOUS_INVESTORS_WIKI: dict[str, str] = {
    "Ray Dalio": "Ray_Dalio",
    "Warren Buffett": "Warren_Buffett",
    "Charlie Munger": "Charlie_Munger",
    "Stanley Druckenmiller": "Stanley_Druckenmiller",
    "Bill Ackman": "Bill_Ackman",
    "Howard Marks": "Howard_Marks",
    "Michael Burry": "Michael_Burry",
    "George Soros": "George_Soros",
    "Peter Lynch": "Peter_Lynch",
    "Benjamin Graham": "Benjamin_Graham",
    "Luiz Barsi Filho": "Luiz_Barsi_Filho",
    "Luiz Barsi": "Luiz_Barsi_Filho",
    "Cathie Wood": "Cathie_Wood",
    "Carl Icahn": "Carl_Icahn",
    "Jim Simons": "Jim_Simons",
    "Ken Griffin": "Kenneth_C._Griffin",
    "Nancy Pelosi": "Nancy_Pelosi",
    "Elon Musk": "Elon_Musk",
    "Jensen Huang": "Jensen_Huang",
    "Tim Cook": "Tim_Cook",
    "Satya Nadella": "Satya_Nadella",
    "Satoshi Nakamoto": "Satoshi_Nakamoto",
    "Vitalik Buterin": "Vitalik_Buterin",
}

_INVESTOR_LOOKUP_LOWER: dict[str, str] = {k.lower(): v for k, v in FAMOUS_INVESTORS_WIKI.items()}
_INVESTOR_PATTERN = re.compile(
    r"(?<!\w)("
    + "|".join(re.escape(name) for name in sorted(FAMOUS_INVESTORS_WIKI.keys(), key=len, reverse=True))
    + r")(?!\w)",
    flags=re.IGNORECASE,
)
_EXISTING_ANCHOR_SPLIT = re.compile(r"(<a\b[^>]*>.*?</a>)", flags=re.IGNORECASE | re.DOTALL)


def linkify_famous_investors(text: str | None) -> str:
    """Substitui nomes de grandes investidores por links discretos para a Wikipédia (pt) sem duplicar âncoras."""
    if not text or not isinstance(text, str):
        return "" if text is None else str(text)

    def _replace_match(m: re.Match[str]) -> str:
        matched = m.group(1)
        slug = _INVESTOR_LOOKUP_LOWER.get(matched.lower())
        if not slug:
            return matched
        return (
            f'<a href="https://pt.wikipedia.org/wiki/{slug}" '
            f'target="_blank" rel="noopener noreferrer" class="investor-link">{matched}</a>'
        )

    # Preserva tags <a> já existentes e aplica substituição apenas fora de links
    parts = _EXISTING_ANCHOR_SPLIT.split(text)
    for idx in range(0, len(parts), 2):
        if parts[idx]:
            parts[idx] = _INVESTOR_PATTERN.sub(_replace_match, parts[idx])
    return "".join(parts)

TAKE_PROFIT_WARNING = (
    "O mercado pode se manter irracional por mais tempo do que prevemos. "
    "Utilize essas zonas para saídas parciais."
)

TAKE_PROFIT_FORMULA = (
    "Score_Venda_TakeProfit (0-100) = "
    "Alvo_Institucional_targetMeanPrice (0-40) "
    "+ RSI_Sobrecompra (0-30) "
    "+ Esticamento_Acima_SMA20 (0-20) "
    "+ Consenso_e_Topo_52s (0-10)."
)


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def compute_sell_score(quant_data: dict[str, Any]) -> dict[str, Any]:
    """Calcula o Score de Venda (Take Profit / Esgotamento) de 0 a 100."""
    q = _as_dict(quant_data)
    price = _as_dict(q.get("price"))
    ind = _as_dict(q.get("indicators"))
    inst = _as_dict(q.get("institutional"))

    last_price = _to_float(price.get("last"))
    sma_20 = _to_float(ind.get("sma_20"))
    rsi_14 = _to_float(ind.get("rsi_14"))
    dist_high_52w = _to_float(price.get("distance_from_high_52w_pct"))

    target_mean = _to_float(inst.get("target_mean_price"))
    target_high = _to_float(inst.get("target_high_price"))
    inst_upside = _to_float(inst.get("institutional_upside_pct"))
    rec_key = str(inst.get("recommendation_key") or "").strip().lower()

    components: list[dict[str, Any]] = []
    signals: list[str] = []

    def _add(name: str, pts: int, max_pts: int, obs: Any, reason: str) -> None:
        components.append(
            {
                "component": name,
                "points": int(pts),
                "max_points": int(max_pts),
                "observed_value": obs,
                "reason": reason,
            }
        )

    # 1. Alvo Institucional (targetMeanPrice) — PESO MÁXIMO: 40 pts
    try:
        if target_mean is not None and inst_upside is not None:
            if inst_upside <= -5.0:
                pts = 40
                reason = f"Cotação ({last_price}) já superou em {abs(inst_upside):.1f}% o Alvo Institucional ({target_mean})."
                signals.append(reason)
            elif inst_upside <= 0.0:
                pts = 36
                reason = f"Cotação ({last_price}) atingiu/ultrapassou o Alvo Institucional médio ({target_mean}; upside {inst_upside:+.1f}%)."
                signals.append(reason)
            elif inst_upside <= 5.0:
                pts = 30
                reason = f"Cotação muito próxima do Alvo Institucional ({target_mean}; apenas {inst_upside:+.1f}% restante)."
                signals.append(reason)
            elif inst_upside <= 12.0:
                pts = 20
                reason = f"Upside institucional moderado/reduzido ({inst_upside:+.1f}% até {target_mean})."
            elif inst_upside <= 22.0:
                pts = 10
                reason = f"Ainda há margem institucional relevante ({inst_upside:+.1f}% até {target_mean})."
            else:
                pts = 3
                reason = f"Distante do Alvo Institucional ({inst_upside:+.1f}% de upside até {target_mean})."
            _add("Alvo Institucional (targetMeanPrice)", pts, 40, f"{inst_upside:+.1f}%", reason)
        else:
            # Fallback sem targetMeanPrice: usa proximidade do topo de 52 semanas (teto conservador 28/40)
            if dist_high_52w is not None:
                if dist_high_52w >= -2.0:
                    pts = 28
                    reason = f"Sem consenso institucional disponível; cotação colada na máxima de 52s ({dist_high_52w:+.1f}%)."
                    signals.append("Ativo negociando na máxima de 52 semanas.")
                elif dist_high_52w >= -6.0:
                    pts = 18
                    reason = f"Sem consenso institucional; cotação próxima do topo de 52s ({dist_high_52w:+.1f}%)."
                elif dist_high_52w >= -15.0:
                    pts = 8
                    reason = f"Sem consenso institucional; cotação a {dist_high_52w:+.1f}% do topo de 52s."
                else:
                    pts = 2
                    reason = f"Sem consenso institucional; distante do topo de 52s ({dist_high_52w:+.1f}%)."
                _add("Alvo Institucional (fallback Topo 52s)", pts, 40, f"52s {dist_high_52w:+.1f}%", reason)
            else:
                _add("Alvo Institucional (targetMeanPrice)", 0, 40, None, "Preço alvo institucional indisponível.")
    except Exception as exc:
        _add("Alvo Institucional (targetMeanPrice)", 0, 40, "erro", f"Fallback seguro ({exc.__class__.__name__}).")

    # 2. RSI (14) Sobrecompra (> 70) — PESO ALTO: 30 pts
    try:
        if rsi_14 is None:
            _add("RSI (14) Sobrecompra", 0, 30, None, "RSI(14) indisponível.")
        elif rsi_14 >= 78.0:
            _add("RSI (14) Sobrecompra", 30, 30, round(rsi_14, 1), f"RSI(14) em {rsi_14:.1f} (exaustão extrema >= 78).")
            signals.append(f"RSI(14) em exaustão extrema ({rsi_14:.1f}).")
        elif rsi_14 >= 70.0:
            _add("RSI (14) Sobrecompra", 26, 30, round(rsi_14, 1), f"RSI(14) em {rsi_14:.1f} (sobrecompra clássica > 70).")
            signals.append(f"RSI(14) em região de sobrecompra ({rsi_14:.1f} > 70).")
        elif rsi_14 >= 64.0:
            _add("RSI (14) Sobrecompra", 18, 30, round(rsi_14, 1), f"RSI(14) em {rsi_14:.1f} (aquecendo perto de sobrecompra).")
        elif rsi_14 >= 55.0:
            _add("RSI (14) Sobrecompra", 10, 30, round(rsi_14, 1), f"RSI(14) em {rsi_14:.1f} (força moderada).")
        elif rsi_14 >= 45.0:
            _add("RSI (14) Sobrecompra", 4, 30, round(rsi_14, 1), f"RSI(14) neutro em {rsi_14:.1f}.")
        else:
            _add("RSI (14) Sobrecompra", 0, 30, round(rsi_14, 1), f"RSI(14) em {rsi_14:.1f} (sem sinal de sobrecompra).")
    except Exception as exc:
        _add("RSI (14) Sobrecompra", 0, 30, "erro", f"Fallback seguro ({exc.__class__.__name__}).")

    # 3. Esticamento da Cotação acima da SMA 20 — 20 pts
    stretch_sma20_pct = None
    try:
        if last_price is not None and sma_20 is not None and sma_20 > 0:
            stretch_sma20_pct = round(((last_price / sma_20) - 1.0) * 100.0, 2)
            if stretch_sma20_pct >= 10.0:
                s_pts = 20
                s_reason = f"Muito esticado: cotação {stretch_sma20_pct:+.1f}% acima da SMA 20 ({sma_20:.2f})."
                signals.append(s_reason)
            elif stretch_sma20_pct >= 6.0:
                s_pts = 16
                s_reason = f"Esticado: cotação {stretch_sma20_pct:+.1f}% acima da SMA 20 ({sma_20:.2f})."
                signals.append(s_reason)
            elif stretch_sma20_pct >= 3.0:
                s_pts = 11
                s_reason = f"Acima da média curta ({stretch_sma20_pct:+.1f}% vs SMA 20)."
            elif stretch_sma20_pct >= 1.0:
                s_pts = 6
                s_reason = f"Levemente acima da SMA 20 ({stretch_sma20_pct:+.1f}%)."
            else:
                s_pts = 0
                s_reason = f"Sem esticamento acima da SMA 20 ({stretch_sma20_pct:+.1f}%)."
            _add("Esticamento acima da SMA 20", s_pts, 20, f"{stretch_sma20_pct:+.1f}%", s_reason)
        else:
            _add("Esticamento acima da SMA 20", 0, 20, None, "SMA 20 indisponível.")
    except Exception as exc:
        _add("Esticamento acima da SMA 20", 0, 20, "erro", f"Fallback seguro ({exc.__class__.__name__}).")

    # 4. Complemento: Consenso dos Analistas + Proximidade Máxima 52s — 10 pts
    try:
        comp_pts = 0
        notes: list[str] = []
        if rec_key in ("sell", "strong_sell", "underperform"):
            comp_pts += 5
            notes.append(f"consenso cauteloso ({rec_key})")
            signals.append(f"Consenso institucional em '{rec_key}'.")
        elif rec_key == "hold":
            comp_pts += 3
            notes.append("consenso neutro (hold)")
        elif rec_key:
            notes.append(f"consenso construtivo ({rec_key})")

        if dist_high_52w is not None:
            if dist_high_52w >= -3.0:
                comp_pts += 5
                notes.append(f"colado na máxima 52s ({dist_high_52w:+.1f}%)")
            elif dist_high_52w >= -7.0:
                comp_pts += 3
                notes.append(f"perto da máxima 52s ({dist_high_52w:+.1f}%)")

        _add(
            "Consenso Institucional & Topo 52s",
            min(10, comp_pts),
            10,
            f"{rec_key or 'N/A'} | 52s {dist_high_52w if dist_high_52w is not None else 'N/A'}%",
            "; ".join(notes) if notes else "Sem sinais adicionais de exaustão.",
        )
    except Exception as exc:
        _add("Consenso Institucional & Topo 52s", 0, 10, "erro", f"Fallback seguro ({exc.__class__.__name__}).")

    raw_total = sum(int(c["points"]) for c in components)
    sell_score = max(0, min(100, raw_total))

    if sell_score >= 75:
        status_code = "zona_realizacao"
        status_label = "Zona de Realização (Pico)"
    elif sell_score >= 55:
        status_code = "atencao_saida"
        status_label = "Atenção — Esticando"
    elif sell_score >= 35:
        status_code = "neutro_saida"
        status_label = "Neutro para Saída"
    else:
        status_code = "sem_esgotamento"
        status_label = "Sem Esgotamento"

    return {
        "sell_score": sell_score,
        "exhaustion_pct": sell_score,
        "status_code": status_code,
        "status_label": status_label,
        "stretch_vs_sma20_pct": stretch_sma20_pct,
        "target_mean_price": target_mean,
        "target_high_price": target_high,
        "institutional_upside_pct": inst_upside,
        "recommendation_key": rec_key or None,
        "signals": signals or ["Sem sinais críticos de exaustão técnica ou superação de alvo."],
        "formula": TAKE_PROFIT_FORMULA,
        "breakdown": {
            "raw_total": raw_total,
            "final_score": sell_score,
            "components": components,
        },
        "warning": TAKE_PROFIT_WARNING,
    }


VERDICT_DISCLAIMER = (
    "Síntese automatizada para estudo e organização de decisão — não constitui recomendação financeira oficial."
)

CRYPTO_STRUCTURAL_RISK_NOTE = (
    "Ativo digital descentralizado de alta volatilidade. Sem balanços corporativos (P/L, ROE ou Dividendos): "
    "a análise de longo prazo reflete ciclo de drawdown frente ao topo e tendência macro na SMA 200."
)

TECHNICAL_LONG_TERM_FORMULA = (
    "Score_Longo_Tecnico (0-100) = Cruzamento_de_Ouro [SMA 50 > SMA 200] (+40) + "
    "Posicao_Tendencia [Preco Atual > SMA 200] (+30) + "
    "Resiliencia_Historica [Drawdown 12m melhor que -20%] (+30)."
)

CRYPTO_HORIZON_FORMULAS: dict[str, str] = {
    "curto_prazo": (
        "Score_Curto_Cripto (0-100) = RSI(14) + Posicao_SMA20 [Nota > 75 apenas se RSI 50-65 E Preco > SMA 20; "
        "RSI > 75 => 30-45; Preco < SMA 20 => teto maximo 50]."
    ),
    "medio_prazo": (
        "N/A — Análise de Médio Prazo desativada para Criptomoedas "
        "(foco exclusivo em Curto Prazo Tático e Longo Prazo de Ciclo)."
    ),
    "longo_prazo": (
        "Score_Longo_Cripto (0-100) = Desconto_ATH_CoinGecko + Filtro_de_Qualidade_SMA200 "
        "[Abaixo da SMA 200 sofre penalidade de -30 pts; 80+ exige desconto do ATH E Preco > SMA 200]."
    ),
}


def is_crypto(ticker: str | None) -> bool:
    """Retorna True se o ticker representar uma Criptomoeda (contiver '-USD', ex: BTC-USD, ETH-USD)."""
    return "-USD" in str(ticker or "").strip().upper()


def is_crypto_asset(
    ticker: str | None = None,
    sector: str | None = None,
    asset_class: str | None = None,
    market: str | None = None,
) -> bool:
    """Identifica se o ativo pertence à classe de Criptoativos (contém '-USD' ou setor/classe Cripto)."""
    s = str(sector or "").strip().lower()
    ac = str(asset_class or "").strip().lower()
    m = str(market or "").strip().upper()
    return is_crypto(ticker) or "cripto" in s or "cripto" in ac or m == "CRYPTO"


def should_use_technical_long_term(
    ticker: str | None = None,
    sector: str | None = None,
    asset_class: str | None = None,
    market: str | None = None,
    ativo_info: dict[str, Any] | None = None,
) -> bool:
    """Define se o ativo deve usar a via Técnica de Longo Prazo em vez de múltiplos corporativos.

    Aplica a via técnica APENAS SE:
    - O ativo for Cripto (termina em '-USD' ou classe/setor Criptomoedas), OU
    - O ativo for ETF / Commodity (quoteType ETF ou classe ETF/Commodity), OU
    - Não possuir `forwardPE` nem `trailingPE` (nem `p_l`) via yfinance (ETFs, Commodities, ADRs sem múltiplos).
    """
    if is_crypto_asset(ticker=ticker, sector=sector, asset_class=asset_class, market=market):
        return True

    info = ativo_info if isinstance(ativo_info, dict) else {}
    fund = info.get("fundamentals") if isinstance(info.get("fundamentals"), dict) else {}

    ac = str(asset_class or info.get("asset_class") or "").strip().lower()
    sec = str(sector or info.get("sector") or "").strip().lower()
    qtype = str(info.get("quote_type") or info.get("quoteType") or "").strip().upper()

    if qtype in ("ETF", "CRYPTOCURRENCY", "MUTUALFUND"):
        return True
    if "etf" in ac or "commodity" in ac or "commodities" in sec:
        return True

    trailing_pe = _to_float(fund.get("trailing_pe") if "trailing_pe" in fund else info.get("trailingPE"))
    forward_pe = _to_float(fund.get("forward_pe") if "forward_pe" in fund else info.get("forwardPE"))
    p_l = _to_float(fund.get("p_l"))

    if trailing_pe is None and forward_pe is None and p_l is None:
        return True
    return False


def calculate_crypto_long_term_score(
    ativo_info: dict[str, Any] | None = None,
    historico: Any = None,
) -> dict[str, Any]:
    """Score de Longo Prazo exclusivo para Criptoativos (ignora P/L, VPA, ROE e Dividendos).

    Bifurcação de Inteligência Cripto (0 a 100):
    1. Distância do Topo Histórico / Drawdown (0-60 pts): quanto maior a correção frente ao topo
       (inverno cripto), maior a assimetria para acumulação de ciclo no longo prazo.
    2. Posição em relação à SMA 200 (0-40 pts): identifica a tendência macro do ciclo.
    """
    info = ativo_info if isinstance(ativo_info, dict) else {}
    ind = info.get("indicators") if isinstance(info.get("indicators"), dict) else {}
    price = info.get("price") if isinstance(info.get("price"), dict) else {}
    cg = info.get("coingecko") if isinstance(info.get("coingecko"), dict) else {}

    last_price = _to_float(cg.get("current_price") or (price.get("last") if price else info.get("last_price")))
    sma_50 = _to_float(ind.get("sma_50") if ind else info.get("sma_50"))
    sma_200 = _to_float(ind.get("sma_200") if ind else info.get("sma_200"))
    cg_ath = _to_float(cg.get("ath") or price.get("ath"))
    cg_ath_chg = _to_float(cg.get("ath_change_percentage") or price.get("ath_change_percentage"))
    dist_high_pct = _to_float(price.get("distance_from_high_52w_pct") if price else info.get("distance_from_high_52w_pct"))
    max_dd_12m = _to_float(ind.get("max_drawdown_12m_pct") if ind else info.get("max_drawdown_12m_pct"))
    ret_12m = _to_float(price.get("return_12m_pct") if price else info.get("return_12m_pct"))

    if historico is not None and hasattr(historico, "empty") and not historico.empty:
        try:
            df_h = historico.copy()
            if hasattr(df_h.columns, "nlevels") and df_h.columns.nlevels > 1:
                df_h.columns = [c[0] if isinstance(c, tuple) else c for c in df_h.columns]
            close = df_h["Close"].astype(float).dropna() if "Close" in df_h.columns else df_h.iloc[:, 0].astype(float).dropna()
            if len(close) >= 1 and last_price is None:
                last_price = round(float(close.iloc[-1]), 2)
            if len(close) >= 50 and sma_50 is None:
                sma_50 = round(float(close.rolling(50).mean().iloc[-1]), 2)
            if len(close) >= 200 and sma_200 is None:
                sma_200 = round(float(close.rolling(200).mean().iloc[-1]), 2)
            if len(close) >= 2 and float(close.max()) > 0 and dist_high_pct is None:
                dist_high_pct = round(((float(close.iloc[-1]) / float(close.max())) - 1.0) * 100.0, 2)
            if len(close) >= 2 and max_dd_12m is None:
                rolling_peak = close.cummax()
                max_dd_12m = round(float(((close / rolling_peak) - 1.0).min() * 100.0), 2)
        except Exception:
            pass

    data_ok = info.get("status", "ok") == "ok" or last_price is not None
    # Prioriza a distância real do Topo Histórico (ATH) da CoinGecko quando disponível
    drawdown_from_peak = cg_ath_chg if cg_ath_chg is not None else (dist_high_pct if dist_high_pct is not None else max_dd_12m)
    dd_abs = abs(drawdown_from_peak) if drawdown_from_peak is not None else None
    ath_source_tag = f"CoinGecko ATH US$ {cg_ath:,.2f}" if cg_ath is not None else "topo de 52s"

    l_comps: list[dict[str, Any]] = []
    l_favor: list[str] = []
    l_riscos: list[str] = [CRYPTO_STRUCTURAL_RISK_NOTE]

    # 1. Nota Base pelo Desconto frente ao Topo Histórico / ATH (0-62 pts)
    if drawdown_from_peak is None:
        dd_pts = 25 if data_ok else 0
        dd_reason = "Distância do topo histórico indisponível; atribuído peso neutro."
    elif drawdown_from_peak <= -50.0:
        dd_pts = 62
        dd_reason = (
            f"Desconto profundo de {dd_abs:.1f}% frente ao {ath_source_tag}: "
            "potencial assimétrico sujeito ao filtro de qualidade da SMA 200."
        )
    elif drawdown_from_peak <= -35.0:
        dd_pts = 56
        dd_reason = f"Desconto forte de {dd_abs:.1f}% frente ao {ath_source_tag}."
    elif drawdown_from_peak <= -20.0:
        dd_pts = 48
        dd_reason = f"Correção relevante de {dd_abs:.1f}% frente ao {ath_source_tag}."
    elif drawdown_from_peak <= -10.0:
        dd_pts = 36
        dd_reason = f"Desconto moderado de {dd_abs:.1f}% frente ao {ath_source_tag}."
    else:
        dd_pts = 20
        dd_reason = f"Negociando muito próximo ao {ath_source_tag} ({drawdown_from_peak:+.1f}%): margem reduzida."
        l_riscos.append("Preço colado ao topo reduz margem de segurança para iniciar acumulação pesada.")

    # 2. Filtro de Qualidade (SMA 200) — impede premiar 'moedas mortas' em queda livre!
    #    - Preço > SMA 200: reversão de tendência confirmada (+20 a +30 pts -> único caminho para 80+)
    #    - Preço <= SMA 200: penalidade agressiva de -30 pts (fraqueza estrutural contínua)
    dist_sma200_pct = (
        round(((last_price - sma_200) / sma_200) * 100.0, 2)
        if last_price is not None and sma_200 is not None and sma_200 > 0
        else None
    )
    above_sma200 = bool(last_price is not None and sma_200 is not None and last_price > sma_200)
    below_sma200 = bool(last_price is not None and sma_200 is not None and last_price <= sma_200)

    if dist_sma200_pct is None:
        sma_pts = 0
        sma_reason = "SMA 200 indisponível: teto conservador aplicado (sem confirmação de tendência macro)."
        l_riscos.append(sma_reason)
    elif above_sma200:
        if dist_sma200_pct <= 25.0:
            sma_pts = 30
            sma_reason = (
                f"Filtro de Qualidade APROVADO: preço {dist_sma200_pct:+.1f}% acima da SMA 200 ({sma_200:.2f}), "
                "confirmando reversão real de tendência (+30 pts)."
            )
            l_favor.append(sma_reason)
            if drawdown_from_peak is not None and drawdown_from_peak <= -20.0:
                l_favor.append(f"Desconto de {dd_abs:.1f}% do ATH combinado com recuperação da SMA 200.")
        else:
            sma_pts = 18
            sma_reason = (
                f"Preço muito esticado ({dist_sma200_pct:+.1f}%) acima da SMA 200 ({sma_200:.2f}): "
                "tendência de alta confirmada, porém com risco de realização (+18 pts)."
            )
            l_favor.append("Ativo sustentado acima da média de 200 dias.")
            l_riscos.append("Esticamento > 25% acima da SMA 200 reduz assimetria imediata.")
    else:
        # Penalidade agressiva (-30 pts) por negociar ABAIXO da SMA 200
        sma_pts = -30
        sma_reason = (
            f"Filtro de Qualidade REPROVADO (-30 pts): preço {dist_sma200_pct:+.1f}% abaixo da SMA 200 ({sma_200:.2f}), "
            "indicando fraqueza estrutural contínua e alto risco de depreciação adicional."
        )
        l_riscos.insert(0, sma_reason)

    l_comps.append(
        {
            "component": "Desconto frente ao Topo Histórico (ATH)",
            "points": dd_pts,
            "max_points": 62,
            "weight_pct": 62,
            "observed_value": f"{drawdown_from_peak:.1f}%" if drawdown_from_peak is not None else None,
            "reason": dd_reason,
        }
    )
    l_comps.append(
        {
            "component": "Filtro de Qualidade (Posição vs SMA 200)",
            "points": sma_pts,
            "max_points": 30,
            "weight_pct": 38,
            "observed_value": f"{dist_sma200_pct:+.1f}%" if dist_sma200_pct is not None else None,
            "reason": sma_reason,
        }
    )

    raw_longo = dd_pts + sma_pts
    if not data_ok:
        longo_score = 0
    elif below_sma200:
        # Trava dura: abaixo da SMA 200 nunca atinge zona de acumulação (teto <= 45)
        longo_score = max(5, min(45, raw_longo))
    elif dist_sma200_pct is None:
        longo_score = max(10, min(50, raw_longo))
    else:
        longo_score = max(0, min(100, raw_longo))
    if not data_ok:
        l_st, l_lbl = "cautela", "Cautela"
    elif longo_score > 80:
        l_st, l_lbl = "janela_aporte", "Janela de Aporte"
    elif longo_score >= 65:
        l_st, l_lbl = "foco_estudo", "Foco de Estudo"
    elif longo_score >= 45:
        l_st, l_lbl = "monitorar", "Monitorar"
    else:
        l_st, l_lbl = "cautela", "Cautela"

    return {
        "horizon": "longo_prazo",
        "horizon_label": "Longo Prazo (Ciclo Cripto)",
        "scoring_mode": "crypto_cycle_math",
        "is_technical_long_term": True,
        "score": longo_score,
        "status_atencao": l_st,
        "status_label": l_lbl,
        "formula": CRYPTO_HORIZON_FORMULAS["longo_prazo"],
        "metrics": {
            "distance_from_high_52w_pct": dist_high_pct,
            "drawdown_from_peak_pct": drawdown_from_peak,
            "max_drawdown_12m_pct": max_dd_12m,
            "dist_sma200_pct": dist_sma200_pct,
            "return_12m_pct": ret_12m,
            "sma_50": sma_50,
            "sma_200": sma_200,
            "last_price": last_price,
        },
        "breakdown": {
            "raw_total": dd_pts + sma_pts,
            "final_score": longo_score,
            "threshold_janela_aporte": "> 80",
            "components": l_comps,
        },
        "resumo": (
            f"Longo Prazo Cripto (Ciclo & SMA 200): nota {longo_score}/100 — "
            f"Drawdown do Topo ({drawdown_from_peak if drawdown_from_peak is not None else 'N/A'}%) "
            f"e Posição vs SMA 200 ({dist_sma200_pct if dist_sma200_pct is not None else 'N/A'}%)."
        ),
        "a_favor": l_favor or ["Avaliação de ciclo cripto via Drawdown frente ao topo e tendência macro na SMA 200."],
        "riscos_premissas": l_riscos,
        "alertas": [],
        "disclaimer": "Motor Cripto puro (ignora P/L, VPA, ROE e Dividendos). Nenhuma nota garante lucro.",
    }


def calculate_technical_long_term_score(
    ativo_info: dict[str, Any] | None = None,
    historico: Any = None,
) -> dict[str, Any]:
    """Score Técnico de Longo Prazo (0 a 100) para Cripto, ETFs, Commodities e ADRs sem P/L.

    Bifurcação:
    - Se for Cripto (`is_crypto(ticker)`), delega diretamente para `calculate_crypto_long_term_score`
      (Distância do Topo / Inverno Cripto + Posição vs SMA 200).
    - Para ETFs/Commodities/ADRs sem P/L:
      * Cruzamento de Ouro: SMA 50 > SMA 200 (+40 pts)
      * Posição da Tendência: Preço Atual > SMA 200 (+30 pts)
      * Resiliência Histórica: Drawdown de 12m melhor que -20% (+30 pts)
    """
    info = ativo_info if isinstance(ativo_info, dict) else {}
    if is_crypto(info.get("ticker")):
        return calculate_crypto_long_term_score(ativo_info=info, historico=historico)
    ind = info.get("indicators") if isinstance(info.get("indicators"), dict) else {}
    price = info.get("price") if isinstance(info.get("price"), dict) else {}

    last_price = _to_float(price.get("last") if price else info.get("last_price"))
    sma_50 = _to_float(ind.get("sma_50") if ind else info.get("sma_50"))
    sma_200 = _to_float(ind.get("sma_200") if ind else info.get("sma_200"))
    max_dd_12m = _to_float(ind.get("max_drawdown_12m_pct") if ind else info.get("max_drawdown_12m_pct"))

    # Se um DataFrame histórico foi fornecido diretamente, calcula o que estiver faltando
    if historico is not None and hasattr(historico, "empty") and not historico.empty:
        try:
            close = historico["Close"].dropna() if "Close" in historico.columns else historico.iloc[:, 0].dropna()
            if len(close) >= 1 and last_price is None:
                last_price = round(float(close.iloc[-1]), 2)
            if len(close) >= 50 and sma_50 is None:
                sma_50 = round(float(close.rolling(50).mean().iloc[-1]), 2)
            if len(close) >= 200 and sma_200 is None:
                sma_200 = round(float(close.rolling(200).mean().iloc[-1]), 2)
            if len(close) >= 2 and max_dd_12m is None:
                rolling_peak = close.cummax()
                dd_series = (close / rolling_peak - 1.0) * 100.0
                max_dd_12m = round(float(dd_series.min()), 2)
        except Exception:
            pass

    components: list[dict[str, Any]] = []
    a_favor: list[str] = []
    riscos: list[str] = []
    alertas: list[dict[str, str]] = []

    def _add(name: str, pts: int, max_pts: int, obs: Any, reason: str) -> None:
        components.append(
            {
                "component": name,
                "points": int(pts),
                "max_points": int(max_pts),
                "weight_pct": int(max_pts),
                "observed_value": obs,
                "reason": reason,
            }
        )

    # 1. Cruzamento de Ouro: SMA 50 > SMA 200 (+40 pts)
    sma50_vs_200_pct = (
        round(((sma_50 - sma_200) / sma_200) * 100.0, 2)
        if sma_50 is not None and sma_200 is not None and sma_200 > 0
        else None
    )
    golden_cross = bool(sma_50 is not None and sma_200 is not None and sma_50 > sma_200)
    if sma_50 is not None and sma_200 is not None:
        if golden_cross:
            _add(
                "Cruzamento de Ouro (SMA 50 > SMA 200)",
                40,
                40,
                f"SMA50 {sma_50:.2f} > SMA200 {sma_200:.2f} ({sma50_vs_200_pct:+.1f}%)",
                "Golden Cross ativo: média de 50 dias acima da média de 200 dias confirma tendência estrutural de alta.",
            )
            a_favor.append(f"Cruzamento de Ouro ativo (SMA 50 {sma50_vs_200_pct:+.1f}% acima da SMA 200) (+40 pts).")
        else:
            _add(
                "Cruzamento de Ouro (SMA 50 > SMA 200)",
                0,
                40,
                f"SMA50 {sma_50:.2f} <= SMA200 {sma_200:.2f} ({sma50_vs_200_pct:+.1f}%)",
                "SMA 50 abaixo da SMA 200 (tendência macro lateral ou enfraquecida).",
            )
            riscos.append(f"SMA 50 abaixo da SMA 200 ({sma50_vs_200_pct:+.1f}%), sem Cruzamento de Ouro.")
    else:
        _add(
            "Cruzamento de Ouro (SMA 50 > SMA 200)",
            0,
            40,
            None,
            "Histórico insuficiente para calcular SMA 50 e SMA 200.",
        )
        riscos.append("Histórico insuficiente para confirmar cruzamento SMA 50 vs SMA 200.")

    # 2. Posição da Tendência: Preço Atual > SMA 200 (+30 pts)
    dist_sma200_pct = (
        round(((last_price - sma_200) / sma_200) * 100.0, 2)
        if last_price is not None and sma_200 is not None and sma_200 > 0
        else None
    )
    above_sma200 = bool(last_price is not None and sma_200 is not None and last_price > sma_200)
    if last_price is not None and sma_200 is not None:
        if above_sma200:
            _add(
                "Posição da Tendência (Preço > SMA 200)",
                30,
                30,
                f"{dist_sma200_pct:+.1f}% vs SMA200",
                f"Cotação ({last_price:.2f}) opera {dist_sma200_pct:+.1f}% acima da SMA 200 ({sma_200:.2f}).",
            )
            a_favor.append(f"Preço sustentado acima da média de 200 dias ({dist_sma200_pct:+.1f}%) (+30 pts).")
        else:
            _add(
                "Posição da Tendência (Preço > SMA 200)",
                0,
                30,
                f"{dist_sma200_pct:+.1f}% vs SMA200",
                f"Cotação ({last_price:.2f}) está abaixo da SMA 200 ({sma_200:.2f}).",
            )
            riscos.append(f"Preço atual abaixo da SMA 200 ({dist_sma200_pct:+.1f}%).")
    else:
        _add("Posição da Tendência (Preço > SMA 200)", 0, 30, None, "SMA 200 indisponível.")

    # 3. Resiliência Histórica: Drawdown 12m melhor que -20% (+30 pts)
    resilient_dd = bool(max_dd_12m is not None and max_dd_12m > -20.0)
    if max_dd_12m is not None:
        if resilient_dd:
            _add(
                "Resiliência Histórica (Drawdown 12m > -20%)",
                30,
                30,
                f"{max_dd_12m:.1f}%",
                f"Drawdown máximo de 12m em {max_dd_12m:.1f}% (melhor que -20%) demonstra alta resiliência.",
            )
            a_favor.append(f"Drawdown de 12m controlado em {max_dd_12m:.1f}% (melhor que -20%) (+30 pts).")
        else:
            _add(
                "Resiliência Histórica (Drawdown 12m > -20%)",
                0,
                30,
                f"{max_dd_12m:.1f}%",
                f"Drawdown de 12m em {max_dd_12m:.1f}% excedeu o limite de -20%.",
            )
            riscos.append(f"Drawdown de 12m profundo ({max_dd_12m:.1f}%), exigindo gestão de tamanho de posição.")
    else:
        _add("Resiliência Histórica (Drawdown 12m > -20%)", 0, 30, None, "Drawdown 12m indisponível.")

    raw_total = sum(int(c["points"]) for c in components)
    final_score = max(0, min(100, raw_total))
    data_ok = info.get("status", "ok") == "ok" or last_price is not None
    if not data_ok:
        final_score = 0

    if not data_ok:
        status_code, status_label = "cautela", "Cautela"
    elif final_score > 80:
        status_code, status_label = "janela_aporte", "Janela de Aporte"
    elif final_score >= 65:
        status_code, status_label = "foco_estudo", "Foco de Estudo"
    elif final_score >= 45:
        status_code, status_label = "monitorar", "Monitorar"
    else:
        status_code, status_label = "cautela", "Cautela"

    if status_code == "janela_aporte":
        resumo = (
            f"Longo Prazo (Via Técnica): nota {final_score}/100 (> 80 — Janela de Aporte). "
            "Forte tendência estrutural e resiliência histórica (nota 100 não garante lucro)."
        )
    elif status_code == "foco_estudo":
        resumo = f"Longo Prazo (Via Técnica): nota {final_score}/100 — tendência estrutural construtiva para estudo."
    elif status_code == "monitorar":
        resumo = f"Longo Prazo (Via Técnica): nota {final_score}/100 — sinais técnicos mistos no longo prazo."
    else:
        resumo = f"Longo Prazo (Via Técnica): nota {final_score}/100 — tendência macro lateral/enfraquecida ou drawdown elevado."

    return {
        "horizon": "longo_prazo",
        "horizon_label": "Longo Prazo (Via Técnica)",
        "scoring_mode": "technical",
        "is_technical_long_term": True,
        "score": final_score,
        "status_atencao": status_code,
        "status_label": status_label,
        "formula": TECHNICAL_LONG_TERM_FORMULA,
        "metrics": {
            "last_price": last_price,
            "sma_50": sma_50,
            "sma_200": sma_200,
            "sma50_vs_sma200_pct": sma50_vs_200_pct,
            "golden_cross": golden_cross,
            "dist_sma200_pct": dist_sma200_pct,
            "above_sma200": above_sma200,
            "max_drawdown_12m_pct": max_dd_12m,
            "resilient_dd": resilient_dd,
        },
        "breakdown": {
            "raw_total": raw_total,
            "final_score": final_score,
            "threshold_janela_aporte": "> 80",
            "components": components,
        },
        "resumo": resumo,
        "a_favor": a_favor or ["Avaliação estrutural conduzida pela via técnica (médias 50/200 e drawdown 12m)."],
        "riscos_premissas": riscos or ["Monitorar manutenção acima da SMA 200 e volatilidade histórica."],
        "alertas": alertas,
        "disclaimer": (
            "Nota 100 NÃO garante lucro nem constitui recomendação oficial. "
            "Via Técnica aplicada para ativos sem múltiplos corporativos (Cripto/ETF/Commodity/ADR)."
        ),
    }


def calculate_crypto_all_scores(
    quant_data: dict[str, Any] | None = None,
    tactical_advice: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Motor 100% isolado e recalibrado para Criptoativos (`is_crypto`).

    Bifurcação Matemática Cripto (ignora P/L, ROE, VPA e Dividendos):
    - Curto Prazo: RSI(14) [40-60 neutro c/ espaço p/ alta = nota alta; > 75 = nota baixa] + variação recente.
    - Médio Prazo (Trend Following): Preço vs SMA 50 e SMA 20 vs SMA 50
      (Preço > SMA 50 e SMA 20 > SMA 50 => 75-95; perdeu SMA 50 => nota despenca).
    - Longo Prazo: EXCLUSIVAMENTE Drawdown frente ao Topo Histórico (ATH CoinGecko) + SMA 200.
    """
    q = quant_data if isinstance(quant_data, dict) else {}
    ta = tactical_advice if isinstance(tactical_advice, dict) else {}
    ind = q.get("indicators") if isinstance(q.get("indicators"), dict) else {}
    price = q.get("price") if isinstance(q.get("price"), dict) else {}
    cg = q.get("coingecko") if isinstance(q.get("coingecko"), dict) else {}

    data_ok = q.get("status", "ok") == "ok"
    last_price = _to_float(cg.get("current_price") or (price.get("last") if price else ta.get("last_price")))
    rsi_14 = _to_float(ind.get("rsi_14"))
    sma_20 = _to_float(ind.get("sma_20"))
    sma_50 = _to_float(ind.get("sma_50"))
    sma_200 = _to_float(ind.get("sma_200"))
    daily_chg = _to_float(cg.get("daily_change_pct") if cg.get("daily_change_pct") is not None else price.get("daily_change_pct"))
    ret_1m = _to_float(price.get("return_1m_pct"))

    def _status_for(score: int) -> tuple[str, str]:
        if not data_ok:
            return "cautela", "Cautela"
        if score > 80:
            return "janela_aporte", "Janela de Aporte"
        if score >= 65:
            return "foco_estudo", "Foco de Estudo"
        if score >= 45:
            return "monitorar", "Monitorar"
        return "cautela", "Cautela"

    # ==================== 1. CURTO PRAZO CRIPTO (DEFLAÇAO SEVERA: RSI 50-65 + TRAVA SMA 20) ====================
    c_comps: list[dict[str, Any]] = []
    c_favor: list[str] = []
    c_riscos: list[str] = [CRYPTO_STRUCTURAL_RISK_NOTE]

    above_sma20 = bool(last_price is not None and sma_20 is not None and last_price > sma_20)
    below_sma20 = bool(last_price is not None and sma_20 is not None and last_price <= sma_20)
    dist_sma20_pct = (
        round(((last_price - sma_20) / sma_20) * 100.0, 2)
        if last_price is not None and sma_20 is not None and sma_20 > 0
        else None
    )

    if rsi_14 is None:
        rsi_pts = 30 if data_ok else 0
        rsi_reason = "RSI (14) indisponível."
    elif 50.0 <= rsi_14 <= 65.0:
        # Faixa saudável de tração real (50 a 65) — único caminho para nota > 75 se Preço > SMA 20
        rsi_pts = 54
        rsi_reason = f"RSI(14) em {rsi_14:.1f} (faixa saudável 50-65): força compradora equilibrada."
        if above_sma20:
            c_favor.append(rsi_reason)
    elif 40.0 <= rsi_14 < 50.0:
        rsi_pts = 44
        rsi_reason = f"RSI(14) em {rsi_14:.1f} (40-50): zona neutra-baixa, ainda sem tração plena."
    elif 30.0 <= rsi_14 < 40.0:
        rsi_pts = 40
        rsi_reason = f"RSI(14) em {rsi_14:.1f} (30-40): região descontada, mas exigindo retomada da SMA 20."
    elif rsi_14 < 30.0:
        rsi_pts = 36
        rsi_reason = f"RSI(14) em {rsi_14:.1f} (< 30): sobrevenda extrema com pressão vendedora ativa."
        c_riscos.append("Sobrevenda forte sem confirmação de fundo (facas caindo).")
    elif 65.0 < rsi_14 <= 75.0:
        rsi_pts = 42
        rsi_reason = f"RSI(14) em {rsi_14:.1f} (65-75): momentum esticando próximo à zona de sobrecompra."
        c_riscos.append(rsi_reason)
    else:
        # RSI > 75 => sobrecomprado: rebaixado severamente para a faixa 30-45
        rsi_pts = 20
        rsi_reason = f"RSI(14) em {rsi_14:.1f} (> 75): sobrecomprado com alto risco de correção (faixa 30-45)."
        c_riscos.insert(0, rsi_reason)

    c_comps.append(
        {
            "component": "RSI (14) — Tração Saudável (50-65) vs Sobrecompra",
            "points": rsi_pts,
            "max_points": 55,
            "weight_pct": 55,
            "observed_value": round(rsi_14, 1) if rsi_14 is not None else None,
            "reason": rsi_reason,
        }
    )

    # Pilar 2: Posição frente à SMA 20 + variação recente (0-45 pts)
    recent_ref = daily_chg if daily_chg is not None else (ret_1m / 4.0 if ret_1m is not None else None)
    if sma_20 is None or last_price is None:
        sma20_pts = 15 if data_ok else 0
        sma20_reason = "SMA 20 indisponível."
    elif above_sma20:
        var_bonus = 10 if (recent_ref is not None and 0.0 <= recent_ref <= 7.0) else (6 if (recent_ref is not None and recent_ref > -2.0) else 2)
        sma20_pts = 26 + var_bonus  # 28..36 pts -> somado a RSI 50-65 (54) = 82..90!
        sma20_reason = f"Preço ({last_price:.2f}) ACIMA da SMA 20 ({sma_20:.2f}, {dist_sma20_pct:+.1f}%): tendência curta compradora."
        c_favor.append(sma20_reason)
    else:
        sma20_pts = 8
        sma20_reason = (
            f"Trava de Tendência Curta: preço ({last_price:.2f}) ABAIXO da SMA 20 ({sma_20:.2f}, {dist_sma20_pct:+.1f}%) "
            "— nota truncada no teto máximo de 50 independentemente do RSI."
        )
        c_riscos.insert(0, sma20_reason)

    c_comps.append(
        {
            "component": "Tração Curta (Preço vs SMA 20 & Fluxo 24h)",
            "points": sma20_pts,
            "max_points": 45,
            "weight_pct": 45,
            "observed_value": f"{dist_sma20_pct:+.1f}% vs SMA20" if dist_sma20_pct is not None else None,
            "reason": sma20_reason,
        }
    )

    curto_raw = rsi_pts + sma20_pts
    if not data_ok:
        curto_score = 0
    elif below_sma20:
        # REGRA DURA: Preço abaixo da SMA 20 => nota máxima truncada em 50, independentemente do RSI!
        curto_score = max(10, min(50, curto_raw))
    elif rsi_14 is not None and rsi_14 > 75.0:
        # REGRA DURA: RSI > 75 (Sobrecomprado) => rebaixado para a faixa 30-45!
        excess = min(15.0, rsi_14 - 75.0)
        curto_score = max(30, min(45, int(round(45 - excess))))
    elif rsi_14 is not None and 50.0 <= rsi_14 <= 65.0 and above_sma20:
        # REGRA DURA: Nota > 75 apenas se RSI 50-65 E Preço > SMA 20!
        curto_score = max(76, min(95, curto_raw))
    else:
        # Fora da zona saudável (50-65) ou sem SMA 20 confirmada => teto estrito em 74!
        curto_score = max(15, min(74, curto_raw))

    c_st, c_lbl = _status_for(curto_score)
    curto = {
        "horizon": "curto_prazo",
        "horizon_label": "Curto Prazo (Cripto)",
        "scoring_mode": "crypto_strict_quality",
        "is_technical_long_term": True,
        "score": curto_score,
        "status_atencao": c_st,
        "status_label": c_lbl,
        "formula": CRYPTO_HORIZON_FORMULAS["curto_prazo"],
        "metrics": {
            "rsi_14": rsi_14,
            "sma_20": sma_20,
            "dist_sma20_pct": dist_sma20_pct,
            "above_sma20": above_sma20,
            "daily_change_pct": daily_chg,
            "return_1m_pct": ret_1m,
        },
        "breakdown": {
            "raw_total": curto_raw,
            "final_score": curto_score,
            "threshold_janela_aporte": "> 80",
            "components": c_comps,
        },
        "resumo": (
            f"Curto Prazo Cripto (Qualidade RSI + SMA 20): nota {curto_score}/100 — "
            f"RSI(14)={rsi_14 if rsi_14 is not None else 'N/A'} e Preço vs SMA 20={dist_sma20_pct if dist_sma20_pct is not None else 'N/A'}%."
        ),
        "a_favor": c_favor or ["Filtro rígido: nota > 75 exige RSI 50-65 e preço acima da SMA 20."],
        "riscos_premissas": c_riscos,
        "alertas": [],
        "disclaimer": "Motor Cripto rígido (sem métricas corporativas). Nenhuma nota garante lucro.",
    }

    # ==================== 2. MÉDIO PRAZO CRIPTO (DESATIVADO — RETORNA None) ====================
    # Volatilidade e ciclos cripto operam melhor em Curto Prazo (tático) e Longo Prazo (ciclo ATH).
    medio = None

    # ==================== 3. LONGO PRAZO CRIPTO (EXCLUSIVAMENTE Drawdown ATH CoinGecko + SMA 200) ====================
    longo = calculate_crypto_long_term_score(ativo_info=q, historico=None)

    return {
        "curto_prazo": curto,
        "medio_prazo": medio,
        "longo_prazo": longo,
    }


def compute_smart_money_modifier(
    smart_money_data: dict[str, Any] | None,
    ticker: str | None = None,
) -> dict[str, Any]:
    """Calcula o modificador institucional de Smart Money (Insiders/Congresso) para Ações e ETFs.

    Regras:
    - Ignorado para Cripto (`is_crypto(ticker)`).
    - Compras (insiders ou políticos): bônus agressivo de +15 a +20 pontos.
    - Vendas predominantes (`sells > buys`): penalização de -10 a -15 pontos.
    """
    if is_crypto(ticker) or not isinstance(smart_money_data, dict):
        return {"delta": 0, "insider_buys": 0, "insider_sells": 0, "congress_buys": 0, "congress_sells": 0, "reason": ""}

    ins = smart_money_data.get("insider") if isinstance(smart_money_data.get("insider"), dict) else {}
    cong = smart_money_data.get("congress") if isinstance(smart_money_data.get("congress"), dict) else {}

    ins_buys = int(ins.get("buys") or 0)
    ins_sells = int(ins.get("sells") or 0)
    if cong:
        cong_buys = int(cong.get("buys") or 0)
        cong_sells = int(cong.get("sells") or 0)
    else:
        cong_buys = int(smart_money_data.get("recent_buys") or 0) if smart_money_data.get("available") else 0
        cong_sells = int(smart_money_data.get("recent_sells") or 0) if smart_money_data.get("available") else 0

    total_buys = ins_buys + cong_buys
    total_sells = ins_sells + cong_sells

    delta = 0
    reason = ""
    if total_buys > 0 and total_buys >= total_sells:
        if (ins_buys > 0 and cong_buys > 0) or total_buys >= 4:
            delta = 20
        elif total_buys >= 2:
            delta = 18
        else:
            delta = 15
        reason = (
            f"Bônus institucional Smart Money (+{delta} pts): {total_buys} compra(s) "
            f"(Insiders: {ins_buys}, Congresso EUA: {cong_buys}) vs {total_sells} venda(s)."
        )
    elif total_sells > total_buys and total_sells > 0:
        if (total_sells - total_buys) >= 4 or total_sells >= 5:
            delta = -15
        else:
            delta = -10
        reason = (
            f"Penalização institucional Smart Money ({delta} pts): fluxo vendedor predominante "
            f"({total_sells} venda(s) vs {total_buys} compra(s) entre Insiders/Congresso)."
        )

    return {
        "delta": delta,
        "insider_buys": ins_buys,
        "insider_sells": ins_sells,
        "congress_buys": cong_buys,
        "congress_sells": cong_sells,
        "total_buys": total_buys,
        "total_sells": total_sells,
        "reason": reason,
    }


def apply_smart_money_boost(
    horizon_obj: dict[str, Any],
    smart_money_data: dict[str, Any] | None,
    ticker: str | None = None,
) -> dict[str, Any]:
    """Aplica o modificador de Fluxo Institucional (+15..+20 ou -10..-15) com clamp estrito em [0, 100]."""
    if not isinstance(horizon_obj, dict):
        return horizon_obj

    mod = compute_smart_money_modifier(smart_money_data, ticker=ticker)
    delta = int(mod.get("delta") or 0)
    if delta == 0:
        return horizon_obj

    base_score = int(horizon_obj.get("score") or 0)
    new_score = max(0, min(100, base_score + delta))
    horizon_obj["score"] = new_score

    if new_score > 80:
        st, lbl = "janela_aporte", "Janela de Aporte"
    elif new_score >= 65:
        st, lbl = "foco_estudo", "Foco de Estudo"
    elif new_score >= 45:
        st, lbl = "monitorar", "Monitorar"
    else:
        st, lbl = "cautela", "Cautela"

    horizon_obj["status_atencao"] = st
    horizon_obj["status_label"] = lbl

    bd = horizon_obj.setdefault("breakdown", {})
    bd["base_score_before_smart_money"] = base_score
    bd["smart_money_modifier"] = delta
    bd["final_score"] = new_score
    comps = bd.setdefault("components", [])
    comps.append(
        {
            "component": "Fluxo Institucional (Smart Money — Insiders/Políticos)",
            "points": delta,
            "max_points": 20,
            "weight_pct": 20,
            "observed_value": f"{mod['total_buys']}C / {mod['total_sells']}V ({delta:+d} pts)",
            "reason": mod["reason"],
        }
    )

    if delta > 0:
        horizon_obj.setdefault("a_favor", []).insert(0, mod["reason"])
    else:
        horizon_obj.setdefault("riscos_premissas", []).insert(0, mod["reason"])

    return horizon_obj


def _adapt_universal_verdict_text(text: str) -> str:
    """Remove jargão corporativo de bolsa para ativos avaliados pela via técnica (Cripto/ETF/ADR)."""
    adapted = text
    adapted = adapted.replace("fundamentos fracos", "tendência macro lateral/enfraquecida")
    adapted = adapted.replace("casar com a ação", "fazer hold / acumular o ativo")
    adapted = adapted.replace("Ótima empresa, mas cara hoje.", "Ativo em tendência forte, mas esticado hoje.")
    return adapted


def _fmt_br_num(value: float | None, decimals: int = 2) -> str | None:
    if value is None:
        return None
    formatted = f"{value:,.{decimals}f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def _fmt_br_money(value: float | None, currency: str = "USD") -> str | None:
    num = _fmt_br_num(value, 2)
    if num is None:
        return None
    return f"US$ {num}"


def _fmt_br_signed_pct(value: float | None, decimals: int = 1) -> str | None:
    if value is None:
        return None
    sign = "+" if value > 0 else ""
    return f"{sign}{_fmt_br_num(value, decimals)}%"


def generate_contextual_verdicts(
    score_curto: float,
    score_medio: float,
    score_longo: float,
    score_venda: float | None = None,
    *,
    ticker: str | None = None,
    company_name: str | None = None,
    sector: str | None = None,
    asset_class: str | None = None,
    market: str | None = None,
    is_crypto: bool | None = None,
    use_technical_path: bool | None = None,
    quant_data: dict[str, Any] | None = None,
    tactical_advice: dict[str, Any] | None = None,
    sector_trend: dict[str, Any] | None = None,
    sell_signal: dict[str, Any] | None = None,
    congress_data: dict[str, Any] | None = None,
    smart_money_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gera 3 vereditos contextuais personalizados com o nome oficial da empresa e dados reais.

    Cada horizonte (`verdict_curto`, `verdict_medio`, `verdict_longo`) cita explicitamente
    `{nome_empresa} ({ticker})`, o setor e as métricas reais (P/L, DY, ROE, Preço, RSI,
    Bollinger, SMA 50/200, Drawdown 12m, Retorno 12m e Alvo Institucional).
    """
    crypto_mode = (
        bool(is_crypto)
        if is_crypto is not None
        else is_crypto_asset(ticker=ticker, sector=sector, asset_class=asset_class, market=market)
    )
    tech_mode = (
        bool(use_technical_path)
        if use_technical_path is not None
        else (
            crypto_mode
            or "etf" in str(asset_class or "").lower()
            or "commodity" in str(asset_class or "").lower()
            or str(market or "").upper() in ("CRYPTO", "US_ETFS")
        )
    )

    sc = _to_float(score_curto)
    sm = _to_float(score_medio)
    sl = _to_float(score_longo)
    sv = _to_float(score_venda)

    q = quant_data if isinstance(quant_data, dict) else {}
    profile = q.get("company_profile") if isinstance(q.get("company_profile"), dict) else {}
    p = q.get("price") if isinstance(q.get("price"), dict) else {}
    ind = q.get("indicators") if isinstance(q.get("indicators"), dict) else {}
    fund = q.get("fundamentals") if isinstance(q.get("fundamentals"), dict) else {}
    fair = q.get("fair_price") if isinstance(q.get("fair_price"), dict) else {}
    inst = q.get("institutional") if isinstance(q.get("institutional"), dict) else {}
    ta = tactical_advice if isinstance(tactical_advice, dict) else {}
    bb = ta.get("bollinger") if isinstance(ta.get("bollinger"), dict) else {}
    st = sector_trend if isinstance(sector_trend, dict) else {}
    ss = sell_signal if isinstance(sell_signal, dict) else {}

    t_code = str(ticker or q.get("ticker") or "ATIVO").strip().upper()
    raw_name = str(
        company_name
        or profile.get("long_name")
        or q.get("long_name")
        or q.get("name")
        or t_code
    ).strip()
    # Normaliza excesso de espaços no nome do ativo
    clean_name = " ".join(raw_name.split())
    entity_label = f"{clean_name} ({t_code})" if clean_name.upper() != t_code else t_code
    sector_label = str(sector or profile.get("sector") or q.get("sector") or "").strip()
    if sector_label.lower() in ("", "outros", "none", "não informado"):
        sector_label = "Criptoativos" if crypto_mode else ("ETFs / Índices" if tech_mode else "")

    curr = str(q.get("currency") or "USD").upper()

    last_price = _to_float(p.get("last") if p else ta.get("last_price"))
    rsi_14 = _to_float(ind.get("rsi_14"))
    sma_20 = _to_float(ind.get("sma_20"))
    sma_50 = _to_float(ind.get("sma_50"))
    sma_200 = _to_float(ind.get("sma_200"))
    max_dd = _to_float(ind.get("max_drawdown_12m_pct"))
    cg = q.get("coingecko") if isinstance(q.get("coingecko"), dict) else {}
    cg_ath = _to_float(cg.get("ath") or p.get("ath"))
    cg_ath_chg = _to_float(cg.get("ath_change_percentage") or p.get("ath_change_percentage"))
    dist_high_52w = _to_float(p.get("distance_from_high_52w_pct"))
    peak_dd = cg_ath_chg if (crypto_mode and cg_ath_chg is not None) else (dist_high_52w if dist_high_52w is not None else max_dd)
    dd_abs_val = _fmt_br_num(abs(peak_dd), 1) if peak_dd is not None else "-"
    ath_s = _fmt_br_money(cg_ath, curr) if cg_ath is not None else None
    ret_12m = _to_float(p.get("return_12m_pct"))
    ret_3m = _to_float(p.get("return_3m_pct"))
    p_l = _to_float(fund.get("p_l"))
    p_vp = _to_float(fund.get("p_vp"))
    roe = _to_float(fund.get("roe_pct"))
    dy = _to_float(fund.get("div_yield_pct"))
    fair_val = _to_float(fair.get("estimated_fair_price"))
    discount_pct = _to_float(fair.get("discount_pct"))
    target_mean = _to_float(inst.get("target_mean_price") or ss.get("target_mean_price"))
    inst_upside = _to_float(inst.get("institutional_upside_pct") or ss.get("institutional_upside_pct"))
    stretch_sma20 = _to_float(ss.get("stretch_vs_sma20_pct"))
    if stretch_sma20 is None and last_price is not None and sma_20 is not None and sma_20 > 0:
        stretch_sma20 = round(((last_price - sma_20) / sma_20) * 100.0, 2)
    bb_lower = _to_float(bb.get("lower"))

    price_s = _fmt_br_money(last_price, curr)
    sma20_s = _fmt_br_money(sma_20, curr)
    sma50_s = _fmt_br_money(sma_50, curr)
    sma200_s = _fmt_br_money(sma_200, curr)
    bb_low_s = _fmt_br_money(bb_lower, curr)
    fair_s = _fmt_br_money(fair_val, curr)
    tgt_s = _fmt_br_money(target_mean, curr)
    rsi_s = _fmt_br_num(rsi_14, 1)
    pl_s = _fmt_br_num(p_l, 1)
    pvp_s = _fmt_br_num(p_vp, 2)
    roe_s = _fmt_br_num(roe, 1)
    dy_s = _fmt_br_num(dy, 1)
    dd_s = _fmt_br_signed_pct(max_dd, 1)
    ret12_s = _fmt_br_signed_pct(ret_12m, 1)
    stretch_s = _fmt_br_signed_pct(stretch_sma20, 1)
    upside_s = _fmt_br_signed_pct(inst_upside, 1)

    price_val = price_s or "-"
    sma20_val = sma20_s or "-"
    sma50_val = sma50_s or "-"
    sma200_val = sma200_s or "-"
    bb_low_val = bb_low_s or "-"
    fair_val_s = fair_s or "-"
    tgt_val = tgt_s or "-"
    rsi_val = rsi_s or "-"
    pl_val = _fmt_br_num(p_l, 2) or "-"
    pvp_val = pvp_s or "-"
    roe_val = _fmt_br_num(roe, 2) or "-"
    dy_val = _fmt_br_num(dy, 2) or "-"
    dd_val = dd_s or "-"
    ret12_val = ret12_s or "-"
    stretch_val = stretch_s or "-"
    upside_val = upside_s or "-"
    sector_val = sector_label or "Mercado"

    # Fluxo de Smart Money Unificado (Insiders Diretoria + Congresso dos EUA) com explicitação do bônus/penalização
    sm_data = smart_money_data if isinstance(smart_money_data, dict) else (congress_data if isinstance(congress_data, dict) else None)
    smart_money_parts: list[str] = []

    if not crypto_mode and isinstance(sm_data, dict):
        sm_mod = compute_smart_money_modifier(sm_data, ticker=t_code)
        delta_sm = int(sm_mod.get("delta") or 0)
        ins_buys = int(sm_mod.get("insider_buys") or 0)
        ins_sells = int(sm_mod.get("insider_sells") or 0)
        cong_buys = int(sm_mod.get("congress_buys") or 0)
        cong_sells = int(sm_mod.get("congress_sells") or 0)

        ins_obj = sm_data.get("insider") if isinstance(sm_data.get("insider"), dict) else {}
        cong_obj = sm_data.get("congress") if isinstance(sm_data.get("congress"), dict) else {}
        ins_names = [str(x).strip() for x in (ins_obj.get("names") or []) if str(x).strip()]
        cong_names = [
            str(x).strip()
            for x in (cong_obj.get("names") if cong_obj else sm_data.get("top_politicians") or [])
            if str(x).strip()
        ]

        if delta_sm > 0:
            smart_money_parts.append(
                f"A configuração técnica favorável é impulsionada pela agressiva acumulação de Smart Money "
                f"(Insiders/Políticos), adicionando bônus institucional de +{delta_sm} pts."
            )
            if ins_buys > 0:
                ins_who = f" (como {', '.join(ins_names[:2])})" if ins_names else ""
                smart_money_parts.append(
                    f"Diretores da empresa{ins_who} realizaram {ins_buys} ordens de compra recentes, "
                    "indicando confiança interna nos fundamentos."
                )
            if cong_buys > 0:
                nomes_txt = ", ".join(cong_names[:3]) if cong_names else "legisladores americanos"
                smart_money_parts.append(
                    f"Além disso, legisladores dos EUA ({nomes_txt}) registraram {cong_buys} compras recentes, "
                    "o que historicamente antecipa pautas estratégicas, subsídios ou flexibilização regulatória."
                )
        elif delta_sm < 0:
            total_sells = ins_sells + cong_sells
            total_buys = ins_buys + cong_buys
            smart_money_parts.append(
                f"A pontuação sofreu penalização institucional de {delta_sm} pts devido ao fluxo vendedor de "
                f"Smart Money (Insiders/Políticos: {total_sells} vendas vs {total_buys} compras recentes), "
                "exigindo disciplina adicional."
            )

    smart_money_suffix = (" " + " ".join(smart_money_parts)) if smart_money_parts else ""

    def _pack(
        horizon_key: str,
        horizon_label: str,
        action: str,
        code: str,
        tone: str,
        verdict: str,
        score_ref: float | None,
    ) -> dict[str, Any]:
        raw_verdict = f"{verdict}{smart_money_suffix}" if smart_money_suffix else verdict
        final_verdict = linkify_famous_investors(raw_verdict)
        return {
            "horizon": horizon_key,
            "horizon_label": horizon_label,
            "action": action,
            "code": code,
            "tone": tone,
            "verdict": final_verdict,
            "score": int(round(score_ref)) if score_ref is not None else None,
            "is_crypto": crypto_mode,
            "use_technical_path": tech_mode,
            "disclaimer": VERDICT_DISCLAIMER,
        }

    # ==================== 1. VEREDITO CURTO PRAZO (RÍGIDO COM DADOS REAIS) ====================
    if crypto_mode:
        below_sma20_c = (
            last_price is not None
            and sma_20 is not None
            and sma_20 > 0
            and last_price <= sma_20
        )
        overbought_rsi_c = rsi_14 is not None and rsi_14 > 75.0
        if sc is None:
            verdict_curto = _pack(
                "curto_prazo",
                "Curto Prazo",
                "DADOS INCOMPLETOS",
                "dados_incompletos",
                "neutral",
                f"MONITORAR. {entity_label} ({price_val}) com RSI em {rsi_val} — dados insuficientes para curto prazo.",
                None,
            )
        elif overbought_rsi_c or (sv is not None and sv > 70.0):
            msg_c_ob = (
                f"ALERTA DE SOBRECOMPRA. {entity_label} negocia a {price_val} com RSI(14) esticado em {rsi_val} (> 75) "
                f"e distância de {stretch_val} frente à SMA 20 ({sma20_val}). "
                "Nota rebaixada (30–45) pelo risco elevado de realização rápida no curto prazo."
            )
            verdict_curto = _pack("curto_prazo", "Curto Prazo", "ALERTA DE TOPO", "alerta_topo", "red", msg_c_ob, sc)
        elif below_sma20_c:
            msg_c_b20 = (
                f"TENDÊNCIA DE BAIXA NO CURTO PRAZO. {entity_label} negocia a {price_val}, abaixo da média de 20 dias "
                f"({sma20_val}), com RSI(14) em {rsi_val}. Enquanto não recuperar a SMA 20, a pontuação permanece "
                "travada (máx. 50/100) devido à perda de tração compradora."
            )
            verdict_curto = _pack(
                "curto_prazo",
                "Curto Prazo",
                "FIQUE DE FORA" if sc < 40.0 else "CAUTELA / ABAIXO SMA 20",
                "abaixo_sma20_cripto",
                "red" if sc < 40.0 else "amber",
                msg_c_b20,
                sc,
            )
        elif sc > 75.0:
            msg_c_go = (
                f"TRAÇÃO CONFIRMADA. {entity_label} negocia a {price_val}, acima da média de 20 dias ({sma20_val}), "
                f"com RSI(14) saudável em {rsi_val} (zona ideal 50–65). "
                "Fluxo comprador limpo e com espaço técnico para continuidade no curto prazo."
            )
            verdict_curto = _pack("curto_prazo", "Curto Prazo", "COMPRA TÁTICA", "compra_tatica", "emerald", msg_c_go, sc)
        else:
            msg_c_wait = (
                f"MONITORAR. {entity_label} negocia a {price_val} acima da SMA 20 ({sma20_val}), com RSI(14) em {rsi_val}. "
                "Tendência curta preservada, mas fora da zona ideal de tração (RSI 50–65) — aguarde melhor assimetria."
            )
            verdict_curto = _pack("curto_prazo", "Curto Prazo", "AGUARDE / MONITORAR", "monitorar_curto", "amber", msg_c_wait, sc)
    elif sv is not None and sv > 70.0:
        msg_top = (
            f"ALERTA DE TOPO. {entity_label} negocia a {price_val} com RSI em {rsi_val}, "
            f"esticamento de {stretch_val} vs SMA 20 ({sma20_val}) e alvo institucional em {tgt_val} ({upside_val}). "
            "Risco extremo de correção no curto prazo."
        )
        verdict_curto = _pack("curto_prazo", "Curto Prazo", "ALERTA DE TOPO", "alerta_topo", "red", msg_top, sc)
    elif sc is None:
        verdict_curto = _pack(
            "curto_prazo",
            "Curto Prazo",
            "DADOS INCOMPLETOS",
            "dados_incompletos",
            "neutral",
            f"MONITORAR. {entity_label} ({price_val}) com RSI em {rsi_val} — dados insuficientes para curto prazo.",
            None,
        )
    elif sc > 70.0:
        verdict_curto = _pack(
            "curto_prazo",
            "Curto Prazo",
            "COMPRA TÁTICA",
            "compra_tatica",
            "emerald",
            (
                f"COMPRA TÁTICA. {entity_label} negocia a {price_val} com RSI descontado em {rsi_val}, "
                f"Banda Inferior de Bollinger em {bb_low_val} e distância de {stretch_val} vs SMA 20 ({sma20_val}). "
                "Assimetria favorável para repique técnico."
            ),
            sc,
        )
    elif sc < 40.0:
        verdict_curto = _pack(
            "curto_prazo",
            "Curto Prazo",
            "FIQUE DE FORA",
            "fique_de_fora",
            "red",
            (
                f"FIQUE DE FORA. {entity_label} a {price_val} marca RSI de {rsi_val} e distância de {stretch_val} "
                f"frente à SMA 20 ({sma20_val}). Sem assimetria ou momentum de alta no curto prazo."
            ),
            sc,
        )
    else:
        verdict_curto = _pack(
            "curto_prazo",
            "Curto Prazo",
            "AGUARDE / MONITORAR",
            "monitorar_curto",
            "amber",
            (
                f"MONITORAR. {entity_label} negocia a {price_val} com RSI em {rsi_val}, "
                f"SMA 20 em {sma20_val} e suporte de Bollinger em {bb_low_val}. Aguarde gatilho técnico mais descontado."
            ),
            sc,
        )

    # ==================== 2. VEREDITO MÉDIO PRAZO (APENAS AÇÕES/ETFs — None PARA CRIPTO) ====================
    if crypto_mode:
        verdict_medio = None
    elif sm is None:
        verdict_medio = _pack(
            "medio_prazo",
            "Médio Prazo",
            "DADOS INCOMPLETOS",
            "dados_incompletos",
            "neutral",
            f"MONITORAR. {entity_label} ({price_val}) — dados insuficientes para avaliar médias de médio prazo.",
            None,
        )
    elif sm > 70.0:
        if crypto_mode:
            msg_m_up = (
                f"TENDÊNCIA DE ALTA. A superação da média de 50 dias ({sma50_val}) com a SMA 20 ({sma20_val}) "
                f"alinhada acima confirma forte tração de médio prazo para {entity_label} (cotação em {price_val}, "
                f"SMA 200 em {sma200_val})."
            )
        else:
            sm_flow = f"fluxo setorial em {st['trend_label']}" if st.get("trend_label") else f"momentum estrutural em {sector_val}"
            msg_m_up = (
                f"TENDÊNCIA DE ALTA. {entity_label} a {price_val} opera acima da SMA 50 ({sma50_val}) e SMA 200 ({sma200_val}), "
                f"com Drawdown 12m de {dd_val} e {sm_flow}."
            )
        verdict_medio = _pack("medio_prazo", "Médio Prazo", "TENDÊNCIA DE ALTA", "tendencia_alta", "emerald", msg_m_up, sm)
    elif sm < 50.0:
        if crypto_mode:
            msg_m_dn = (
                f"TENDÊNCIA FRACA. {entity_label} perdeu a média de 50 dias ({sma50_val}), negociando a {price_val} "
                f"com a SMA 20 em {sma20_val}. Aguarde retomada sustentada acima da SMA 50 para restabelecer a tração de médio prazo."
            )
        else:
            msg_m_dn = (
                f"TENDÊNCIA FRACA. {entity_label} negocia a {price_val} frente à SMA 50 ({sma50_val}) e SMA 200 ({sma200_val}), "
                f"com Drawdown 12m de {dd_val}. Aguarde reversão do fluxo no setor de {sector_val}."
            )
        verdict_medio = _pack(
            "medio_prazo",
            "Médio Prazo",
            "TENDÊNCIA FRACA",
            "tendencia_fraca",
            "red" if sm < 35.0 else "amber",
            msg_m_dn,
            sm,
        )
    else:
        if crypto_mode:
            msg_m_tr = (
                f"TENDÊNCIA EM TRANSIÇÃO. {entity_label} ({price_val}) disputa a região da média de 50 dias ({sma50_val}) "
                f"com a SMA 20 em {sma20_val}. A consolidação acima da SMA 50 com cruzamento da SMA 20 confirma tração de médio prazo."
            )
        else:
            msg_m_tr = (
                f"TENDÊNCIA EM TRANSIÇÃO. {entity_label} a {price_val} oscila próximo à SMA 50 ({sma50_val}) e SMA 200 ({sma200_val}), "
                f"com Drawdown 12m de {dd_val}. Acompanhe confirmação de volume."
            )
        verdict_medio = _pack("medio_prazo", "Médio Prazo", "TENDÊNCIA EM TRANSIÇÃO", "transicao_medio", "sky", msg_m_tr, sm)

    # ==================== 3. VEREDITO LONGO PRAZO (BIFURCAÇÃO CRIPTO vs AÇÕES/ETFS) ====================
    if sl is None:
        verdict_longo = _pack(
            "longo_prazo",
            "Longo Prazo",
            "DADOS INCOMPLETOS",
            "dados_incompletos",
            "neutral",
            f"MONITORAR. {entity_label} ({price_val}) — dados insuficientes para longo prazo.",
            None,
        )
    elif crypto_mode:
        # Vocabulário 100% nativo do ecossistema cripto com Filtro de Qualidade (ATH CoinGecko + SMA 200)
        ath_ref = f" ({ath_s})" if ath_s else ""
        cg_tag = "Segundo os dados da rede (CoinGecko)" if (cg_ath is not None or cg_ath_chg is not None) else "Segundo os dados de ciclo da rede"
        below_sma200_c = (
            last_price is not None
            and sma_200 is not None
            and sma_200 > 0
            and last_price <= sma_200
        )
        if below_sma200_c:
            msg_c_weak = (
                f"FRAQUEZA ESTRUTURAL. Apesar do forte desconto histórico ({dd_abs_val}% frente ao Topo Histórico{ath_ref}), "
                f"o ativo {entity_label} ({price_val}) negocia abaixo da média de 200 dias ({sma200_val}), "
                "indicando fraqueza estrutural contínua e alto risco de depreciação adicional."
            )
            verdict_longo = _pack(
                "longo_prazo",
                "Longo Prazo",
                "FRAQUEZA ESTRUTURAL",
                "fraqueza_estrutural_cripto",
                "red",
                msg_c_weak,
                sl,
            )
        elif sma_200 is None:
            msg_c_nosma = (
                f"HISTÓRICO INSUFICIENTE (SMA 200). {entity_label} ({price_val}) está a {dd_abs_val}% do Topo Histórico{ath_ref}, "
                "mas ainda não possui 200 dias para validar a tendência estrutural; nota limitada por cautela."
            )
            verdict_longo = _pack(
                "longo_prazo",
                "Longo Prazo",
                "AGUARDE / CAUTELA",
                "historico_curto_cripto",
                "amber",
                msg_c_nosma,
                sl,
            )
        elif sl >= 80.0:
            msg_c_long = (
                f"OPORTUNIDADE DE CICLO CONFIRMADA. {entity_label} combina desconto relevante de {dd_abs_val}% "
                f"frente ao Topo Histórico{ath_ref} com retomada estrutural acima da média de 200 dias ({sma200_val}, "
                f"cotação atual em {price_val}). {cg_tag}, o filtro de qualidade confirma reversão de tendência para acumulação."
            )
            verdict_longo = _pack("longo_prazo", "Longo Prazo", "OPORTUNIDADE DE CICLO", "oportunidade_ciclo", "emerald", msg_c_long, sl)
        elif sl < 50.0:
            msg_c_low = (
                f"CICLO ESTICADO / CAUTELA. {entity_label} encontra-se a apenas {dd_abs_val}% do seu Topo Histórico{ath_ref}. "
                f"{cg_tag}, negociar a {price_val} (SMA 200 em {sma200_val}) reduz a margem para iniciar hold pesado; "
                "aguarde melhor correção de ciclo."
            )
            verdict_longo = _pack("longo_prazo", "Longo Prazo", "CICLO ESTICADO / CAUTELA", "ciclo_esticado", "red", msg_c_low, sl)
        else:
            msg_c_mid = (
                f"ACUMULAÇÃO GRADUAL (HOLD). {entity_label} negocia acima da média de 200 dias ({sma200_val}) a {price_val}, "
                f"com desconto de {dd_abs_val}% frente ao Topo Histórico{ath_ref}. {cg_tag}, o cenário permite DCA "
                "(preço médio) disciplinado visando longo prazo e adoção de rede."
            )
            verdict_longo = _pack("longo_prazo", "Longo Prazo", "ACUMULAÇÃO GRADUAL (HOLD)", "acumulacao_gradual_cripto", "sky", msg_c_mid, sl)
    elif sl > 80.0:
        if tech_mode:
            msg_l = (
                f"OPORTUNIDADE DE ACUMULAÇÃO. {entity_label} opera a {price_val} com SMA 50 ({sma50_val}) vs SMA 200 ({sma200_val}), "
                f"Drawdown 12m de {dd_val} e retorno anual de {ret12_val}. Forte resiliência para fazer hold / acumular o ativo."
            )
        else:
            msg_l = (
                f"OPORTUNIDADE DE ACUMULAÇÃO. {entity_label} negocia com P/L de {pl_val}x, DY de {dy_val}% e ROE de {roe_val}% "
                f"(RSI em {rsi_val}). Preço atual de {price_val} (justo histórico {fair_val_s}) oferece margem de segurança no setor de {sector_val}."
            )
        verdict_longo = _pack("longo_prazo", "Longo Prazo", "OPORTUNIDADE DE ACUMULAÇÃO", "oportunidade_acumulacao", "emerald", msg_l, sl)
    elif sl < 50.0:
        if tech_mode:
            msg_lb = (
                f"NÃO ACUMULAR. {entity_label} a {price_val} registra Drawdown 12m de {dd_val}, retorno anual de {ret12_val} "
                f"e SMA 200 em {sma200_val}. Tendência macro lateral/enfraquecida para fazer hold / acumular o ativo."
            )
        else:
            msg_lb = (
                f"NÃO ACUMULAR. {entity_label} negocia com P/L de {pl_val}x, P/VP de {pvp_val}x e DY de {dy_val}%. "
                f"Preço de {price_val} (justo histórico {fair_val_s}) indica múltiplos esticados ou perda estrutural no setor de {sector_val}."
            )
        verdict_longo = _pack("longo_prazo", "Longo Prazo", "NÃO ACUMULAR", "nao_acumular", "red", msg_lb, sl)
    else:
        if tech_mode:
            msg_lm = (
                f"ACUMULAÇÃO SELETIVA. {entity_label} a {price_val} apresenta Drawdown 12m de {dd_val}, retorno 12m de {ret12_val} "
                f"e SMA 200 em {sma200_val}. Avalie entradas graduais acompanhando a tendência."
            )
        else:
            msg_lm = (
                f"ACUMULAÇÃO SELETIVA. {entity_label} negocia com P/L de {pl_val}x, DY de {dy_val}% e ROE de {roe_val}%. "
                f"Preço de {price_val} tem assimetria equilibrada para aportes fracionados no setor de {sector_val}."
            )
        verdict_longo = _pack("longo_prazo", "Longo Prazo", "ACUMULAÇÃO SELETIVA", "acumulacao_seletiva", "sky", msg_lm, sl)

    return {
        "verdict_curto": verdict_curto,
        "verdict_medio": verdict_medio,
        "verdict_longo": verdict_longo,
    }


def generate_chart_forecast(
    historico_precos: Any,
    dias_analise: int,
    score_contextual: float | None = None,
    preco_atual: float | None = None,
    *,
    currency: str = "USD",
    ticker: str | None = None,
    score_venda: float | None = None,
    horizon_label: str | None = None,
    coingecko_data: dict[str, Any] | None = None,
    rsi_14: float | None = None,
    notas: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Lê o histórico fatiado via .tail(int(dias_analise)) e retorna Retrospectiva + Projeção.

    Seleção Dinâmica do Score por Horizonte (`horizon_days = dias_analise`):
    - horizon_days <= 30       -> score_ancora = notas['curto_prazo'], label_ancora = 'Curto Prazo'
    - 30 < horizon_days <= 180 -> score_ancora = notas['medio_prazo'], label_ancora = 'Médio Prazo'
    - horizon_days > 180       -> score_ancora = notas['longo_prazo'], label_ancora = 'Longo Prazo'
    """
    horizon_days = max(7, min(365, int(dias_analise or 90)))
    days = horizon_days
    days_label_map = {30: "30 dias", 90: "90 dias", 180: "6 meses (180 dias)", 365: "12 meses (365 dias)"}
    days_label = days_label_map.get(days, f"{days} dias")
    asset_ref = str(ticker or "o ativo").strip().upper()

    # 1. Seleção dinâmica da âncora de score baseada estritamente em `horizon_days`
    # Para Criptomoedas, Médio Prazo (31..180d) é desativado: gera leitura técnica crua do gráfico sem nota de risco!
    is_crypto_chart = is_crypto(asset_ref)
    is_crypto_mid_raw = is_crypto_chart and (30 < horizon_days <= 180)

    if is_crypto_mid_raw:
        anchor_horizon_key = "leitura_tecnica"
        score_ancora = None
        label_ancora = "Leitura Técnica (Gráfico Cru)"
    else:
        if horizon_days <= 30:
            anchor_horizon_key = "curto_prazo"
            default_label = "Curto Prazo"
        elif horizon_days <= 180:
            anchor_horizon_key = "medio_prazo"
            default_label = "Médio Prazo"
        else:
            anchor_horizon_key = "longo_prazo"
            default_label = "Longo Prazo"

        if isinstance(notas, dict) and notas:
            score_ancora = _to_float(notas.get(anchor_horizon_key))
            label_ancora = default_label
            if score_ancora is None and not is_crypto_chart:
                score_ancora = _to_float(score_contextual)
        else:
            score_ancora = _to_float(score_contextual)
            label_ancora = horizon_label or default_label

    h_tag = label_ancora
    sc = score_ancora
    sv = _to_float(score_venda) if anchor_horizon_key == "curto_prazo" else None
    curr_price = _to_float(preco_atual)

    sliced_close = None
    sliced_high = None
    sliced_low = None

    if historico_precos is not None and hasattr(historico_precos, "empty") and not historico_precos.empty:
        try:
            df = historico_precos.copy()
            # Achata MultiIndex caso o yfinance retorne colunas compostas (ex: ('Close', 'AAPL'))
            if hasattr(df.columns, "nlevels") and df.columns.nlevels > 1:
                df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]

            df_recorte = df.tail(int(days))
            cols_lower = {str(c).lower(): c for c in df_recorte.columns}

            close_col = cols_lower.get("close") or cols_lower.get("adj close")
            high_col = cols_lower.get("high") or close_col
            low_col = cols_lower.get("low") or close_col

            if close_col is not None:
                sliced_close = df_recorte[close_col].astype(float).dropna()
                sliced_high = df_recorte[high_col].astype(float).dropna() if high_col is not None else sliced_close
                sliced_low = df_recorte[low_col].astype(float).dropna() if low_col is not None else sliced_close
            elif df_recorte.shape[1] >= 1:
                sliced_close = df_recorte.iloc[:, 0].astype(float).dropna()
                sliced_high = sliced_close
                sliced_low = sliced_close
        except Exception:
            sliced_close = None

    if sliced_close is None or len(sliced_close) < 2:
        fallback_msg = "Não há dados suficientes para este recorte."
        return {
            "status": "insufficient_data",
            "days": days,
            "days_label": days_label,
            "bars_used": int(len(sliced_close)) if sliced_close is not None else 0,
            "ticker": asset_ref,
            "currency": currency,
            "score_contextual": int(round(sc)) if sc is not None else None,
            "horizon_label": h_tag,
            "bias": "neutral",
            "tone": "amber",
            "last_price": curr_price,
            "variacao_pct": None,
            "support_min": None,
            "resistance_max": None,
            "ma_slope_pct": None,
            "trend_label": "Indisponível",
            "upside_to_resistance_pct": None,
            "downside_to_support_pct": None,
            "retrospectiva": fallback_msg,
            "projecao": fallback_msg,
            "forecast_text": fallback_msg,
        }

    if curr_price is None or curr_price <= 0:
        curr_price = float(sliced_close.iloc[-1])

    first_close = float(sliced_close.iloc[0])
    last_close = float(sliced_close.iloc[-1])
    variacao_pct = round(((last_close / first_close) - 1.0) * 100.0, 2) if first_close > 0 else 0.0

    maxima = round(float(sliced_high.max()), 2)
    minima = round(float(sliced_low.min()), 2)
    curr_price_r = round(float(curr_price), 2)

    # Alvos intermediários (locais dos últimos 30 pregões/dias DENTRO do recorte) vs estruturais
    recent_bars = min(30, len(sliced_close))
    maxima_recente = round(float(sliced_high.tail(recent_bars).max()), 2)
    minima_recente = round(float(sliced_low.tail(recent_bars).min()), 2)

    has_local_res = (
        len(sliced_close) > 30
        and maxima > 0
        and maxima_recente < maxima
        and ((maxima - maxima_recente) / maxima) > 0.02
    )
    has_local_sup = (
        len(sliced_close) > 30
        and minima_recente > 0
        and minima_recente > minima
        and ((minima_recente - minima) / minima_recente) > 0.02
    )

    # Inclinação e direção da Média Móvel exclusivamente dentro do recorte
    ma_window = min(20, max(3, len(sliced_close) // 3))
    ma_series = sliced_close.rolling(window=ma_window, min_periods=max(2, ma_window // 2)).mean().dropna()
    if len(ma_series) >= 2 and float(ma_series.iloc[0]) > 0:
        ma_slope_pct = round(((float(ma_series.iloc[-1]) / float(ma_series.iloc[0])) - 1.0) * 100.0, 2)
    else:
        ma_slope_pct = variacao_pct

    if ma_slope_pct >= 2.0:
        trend_label = "Alta"
    elif ma_slope_pct <= -2.0:
        trend_label = "Baixa"
    else:
        trend_label = "Lateral"

    upside_to_max = round(((maxima - curr_price_r) / curr_price_r) * 100.0, 2) if curr_price_r > 0 else 0.0
    downside_to_min = round(((minima - curr_price_r) / curr_price_r) * 100.0, 2) if curr_price_r > 0 else 0.0
    upside_to_local_max = round(((maxima_recente - curr_price_r) / curr_price_r) * 100.0, 2) if curr_price_r > 0 else 0.0
    downside_to_local_min = round(((minima_recente - curr_price_r) / curr_price_r) * 100.0, 2) if curr_price_r > 0 else 0.0

    min_s = _fmt_br_money(minima, currency) or "-"
    max_s = _fmt_br_money(maxima, currency) or "-"
    min_rec_s = _fmt_br_money(minima_recente, currency) or "-"
    max_rec_s = _fmt_br_money(maxima_recente, currency) or "-"
    price_s = _fmt_br_money(curr_price_r, currency) or "-"
    slope_s = _fmt_br_signed_pct(ma_slope_pct, 1) or "-"
    up_s = _fmt_br_signed_pct(upside_to_max, 1) or "-"
    down_s = _fmt_br_signed_pct(downside_to_min, 1) or "-"
    up_rec_s = _fmt_br_signed_pct(upside_to_local_max, 1) or "-"
    down_rec_s = _fmt_br_signed_pct(downside_to_local_min, 1) or "-"
    var_abs_s = f"{abs(variacao_pct):.1f}%".replace(".", ",")
    var_verb = "subiu" if variacao_pct >= 0 else "caiu"
    score_int: int | None = int(round(sc)) if sc is not None else (None if is_crypto_mid_raw else 50)

    # Bloco 1: Retrospectiva (com bifurcação exclusiva Cripto + CoinGecko ATH)
    cg_info = coingecko_data if isinstance(coingecko_data, dict) else {}
    cg_ath_val = _to_float(cg_info.get("ath"))
    cg_ath_chg_val = _to_float(cg_info.get("ath_change_percentage"))
    crypto_ath_note = ""
    if is_crypto(asset_ref) and cg_ath_chg_val is not None:
        ath_drop_s = _fmt_br_num(abs(cg_ath_chg_val), 1) or "-"
        ath_money_s = _fmt_br_money(cg_ath_val, currency) if cg_ath_val is not None else None
        ath_extra = f" ({ath_money_s})" if ath_money_s else ""
        crypto_ath_note = (
            f" O ativo encontra-se a {ath_drop_s}% do seu Topo Histórico{ath_extra}. "
            "Segundo os dados da rede (CoinGecko), "
        )

    local_ctx = ""
    if has_local_res or has_local_sup:
        bar_unit = "dias" if is_crypto(asset_ref) else "pregões"
        local_ctx = f" Nos últimos 30 {bar_unit}, o ativo oscilou na faixa local entre {min_rec_s} e {max_rec_s}."

    if is_crypto(asset_ref) and crypto_ath_note:
        retrospectiva = (
            f"{crypto_ath_note.strip()} nos últimos {days_label}, {asset_ref} {var_verb} {var_abs_s}, "
            f"marcando máxima estrutural de {max_s} e fundo em {min_s}.{local_ctx} "
            f"A média móvel do recorte apresenta inclinação de {slope_s} (tendência de {trend_label}), com cotação atual em {price_s}."
        )
    else:
        retrospectiva = (
            f"Nos últimos {days_label}, {asset_ref} {var_verb} {var_abs_s}, marcando uma máxima estrutural de {max_s} "
            f"e encontrando fundo em {min_s}.{local_ctx} A média móvel do recorte apresenta inclinação de {slope_s} "
            f"(tendência de {trend_label}), com cotação atual em {price_s}."
        )

    is_top_alert = sv is not None and sv > 70.0
    is_bullish = (score_ancora is not None and score_ancora > 70.0) and not is_top_alert
    is_bearish = (score_ancora is not None and score_ancora < 40.0) or (score_ancora is not None and score_ancora < 50.0) or is_top_alert
    rsi_val_f = _to_float(rsi_14)
    is_overbought = (rsi_val_f is not None and rsi_val_f >= 72.0) or is_top_alert
    is_long_horizon = horizon_days > 180 or "longo" in label_ancora.lower()

    # Ancoragem matemática estrita do Alvo (target) à direção de `score_ancora`:
    # - Nota de compra/alta (> 70): alvo = resistência/máxima
    # - Nota de cautela/baixa (< 50 ou < 40 ou alerta de topo): alvo = suporte/mínima (NUNCA aponta para o topo!)
    if is_bullish:
        target_kind = "resistencia"
        target_price = maxima
        target_pct = upside_to_max
    elif is_bearish:
        target_kind = "suporte"
        target_price = minima_recente if has_local_sup else minima
        target_pct = downside_to_local_min if has_local_sup else downside_to_min
    else:
        target_kind = "faixa"
        target_price = maxima_recente if ma_slope_pct >= 0 else minima_recente
        target_pct = upside_to_local_max if ma_slope_pct >= 0 else downside_to_local_min

    target_s = _fmt_br_money(target_price, currency) or "-"
    target_pct_s = _fmt_br_signed_pct(target_pct, 1) or "-"

    # Bloco 2: Projeção e Alvos ancorada em `score_ancora` e `label_ancora` (dinâmico por `horizon_days`)
    if is_crypto(asset_ref):
        if is_crypto_mid_raw:
            # --- CRIPTO JANELA INTERMEDIÁRIA (31..180d, ex: 90 Dias / 6 Meses) ---
            # Sem nota de risco de Médio Prazo: exibe apenas leitura técnica crua do gráfico
            bias = "neutral"
            tone = "sky" if ma_slope_pct >= 0 else "amber"
            local_trigger = (
                f" O rompimento da faixa local em {max_rec_s} ({up_rec_s}) sinaliza retomada rumo à resistência de {max_s} ({up_s}), "
                f"enquanto a perda do piso imediato em {min_rec_s} ({down_rec_s}) expõe o suporte de {min_s} ({down_s})."
                if (has_local_res or has_local_sup)
                else (
                    f" O rompimento de {max_s} ({up_s}) libera tração compradora, "
                    f"enquanto a perda de {min_s} ({down_s}) amplia pressão vendedora."
                )
            )
            projecao = (
                f"Leitura técnica pura do gráfico ({days_label} — janelas intermediárias em cripto não utilizam nota de risco): "
                f"{asset_ref} negocia a {price_s} dentro do canal entre suporte em {min_s} e resistência em {max_s}, "
                f"com média móvel em {slope_s} (tendência {trend_label}).{local_trigger}"
            )
        elif horizon_days > 180 or is_long_horizon:
            # --- CRIPTO LONGO PRAZO (horizon_days > 180, ex: 1 Ano) ---
            if is_bullish:
                bias = "bullish"
                tone = "emerald"
                dd_num = abs(cg_ath_chg_val) if cg_ath_chg_val is not None else (
                    abs(((curr_price_r - maxima) / maxima) * 100.0) if maxima > 0 else 0.0
                )
                ath_detail = f" — {_fmt_br_num(dd_num, 1)}% abaixo do ATH" if dd_num > 0 else ""
                projecao = (
                    f"A nota de excelência ({score_int}/100 em {label_ancora}) reflete uma janela clássica de "
                    f"acumulação de ciclo (elevado desconto frente ao Topo Histórico{ath_detail}). "
                    f"A projeção aponta para uma recuperação estrutural em direção ao alvo de {max_s} "
                    f"({up_s} na janela de {days_label}), independentemente do ruído de curto prazo."
                )
            elif is_bearish:
                bias = "bearish"
                tone = "red"
                projecao = (
                    f"A nota baixa ({score_int}/100 em {label_ancora}) alerta que o ciclo está esticado em {price_s} "
                    f"com margem reduzida. A projeção descarta alvos de topo e alerta para risco de recuo "
                    f"até o suporte em {target_s} ({target_pct_s}) antes de oferecer melhor assimetria."
                )
            else:
                bias = "neutral"
                tone = "sky" if ma_slope_pct >= 0 else "amber"
                projecao = (
                    f"Com nota intermediária ({score_int}/100 em {label_ancora}) em {price_s}, o ciclo cripto favorece "
                    f"entradas graduais (DCA): a superação da resistência em {max_s} ({up_s}) confirma retomada "
                    f"estrutural, enquanto o suporte em {min_s} ({down_s}) delimita a zona defensiva."
                )
        else:
            # --- CRIPTO CURTO (<= 30d) & MÉDIO PRAZO (31..180d) ---
            if is_bearish or score_int < 40:
                bias = "bearish"
                tone = "red"
                if is_overbought:
                    rsi_hint = f" (RSI em {_fmt_br_num(rsi_val_f, 1)})" if rsi_val_f is not None else ""
                    projecao = (
                        f"Apesar do forte impulso recente, a nota de risco ({score_int}/100 em {label_ancora}) alerta para "
                        f"exaustão técnica por sobrecompra{rsi_hint}. A projeção descarta alvos de topo e indica "
                        f"alta probabilidade de correção a partir de {price_s} para testar o suporte em {target_s} ({target_pct_s})."
                    )
                else:
                    projecao = (
                        f"A nota baixa ({score_int}/100 em {label_ancora}) alerta para fraqueza técnica no período. "
                        f"A projeção descarta alvos de topo e sinaliza risco de teste no suporte em {target_s} "
                        f"({target_pct_s} frente a {price_s}) antes de qualquer retomada."
                    )
            elif is_bullish:
                bias = "bullish"
                tone = "emerald"
                if has_local_res:
                    projecao = (
                        f"A nota de excelência ({score_int}/100 em {label_ancora}) reflete uma forte janela de oportunidade. "
                        f"A projeção aponta para o rompimento da resistência imediata em {max_rec_s} ({up_rec_s} vs {price_s}) "
                        f"rumo ao alvo estrutural em {max_s} ({up_s}) na janela de {days_label}."
                    )
                else:
                    projecao = (
                        f"A nota de excelência ({score_int}/100 em {label_ancora}) reflete uma forte janela de oportunidade. "
                        f"A projeção aponta para o alvo de resistência em {max_s} ({up_s} frente a {price_s}) na janela de {days_label}."
                    )
            else:
                bias = "neutral"
                tone = "sky" if ma_slope_pct >= 0 else "amber"
                projecao = (
                    f"Com nota intermediária ({score_int}/100 em {label_ancora}) em {price_s}, o gráfico aguarda definição: "
                    f"o rompimento de {max_rec_s} ({up_rec_s}) libera teste em {max_s} ({up_s}), enquanto a perda do "
                    f"suporte em {min_rec_s} ({down_rec_s}) aciona cautela até {min_s} ({down_s})."
                )
    elif is_bullish:
        bias = "bullish"
        tone = "emerald"
        if has_local_res:
            projecao = (
                f"A nota de excelência ({score_int}/100 em {label_ancora}) reflete uma forte janela de oportunidade. "
                f"A projeção aponta para o rompimento da resistência imediata (local) em {max_rec_s} ({up_rec_s}), "
                f"projetando o alvo estrutural de {days_label} no topo de {max_s} ({up_s}), com suporte de defesa em {min_rec_s}."
            )
        else:
            projecao = (
                f"A nota de excelência ({score_int}/100 em {label_ancora}) reflete uma forte janela de oportunidade. "
                f"A projeção aponta para o alvo de resistência em {max_s} ({up_s} frente ao preço atual de {price_s}) "
                f"na janela de {days_label}."
            )
    elif is_bearish:
        bias = "bearish"
        tone = "red"
        top_reason = "exaustão e risco de topo" if is_top_alert else "fraqueza técnica no período"
        if has_local_sup:
            projecao = (
                f"A nota baixa ({score_int}/100 em {label_ancora}) alerta para {top_reason}. "
                f"A projeção descarta alvos de topo e coloca o suporte imediato em {min_rec_s} ({down_rec_s} vs {price_s}) "
                f"sob pressão, com risco de recuo até o fundo estrutural de {min_s} ({down_s}) em {days_label}."
            )
        else:
            projecao = (
                f"A nota baixa ({score_int}/100 em {label_ancora}) alerta para {top_reason}. "
                f"A projeção descarta alvos de topo e alerta para possível recuo a partir de {price_s} até o suporte "
                f"em {min_s} ({down_s}) na janela de {days_label}."
            )
    else:
        bias = "neutral"
        tone = "sky" if ma_slope_pct >= 0 else "amber"
        if has_local_res or has_local_sup:
            projecao = (
                f"Com nota intermediária de {score_int}/100 ({label_ancora}) em {price_s}, a janela de {days_label} mostra "
                f"barreira imediata (local) em {max_rec_s} ({up_rec_s}) antes do alvo estrutural em {max_s} ({up_s}). "
                f"Pelo lado defensivo, a perda do suporte local em {min_rec_s} ({down_rec_s}) abre espaço até o piso de {min_s} ({down_s})."
            )
        else:
            projecao = (
                f"Com nota intermediária de {score_int}/100 ({label_ancora}), o preço em {price_s} segue em zona de definição "
                f"na janela de {days_label}: a superação da resistência em {max_s} ({up_s}) destrava força compradora, "
                f"enquanto a perda do suporte em {min_s} ({down_s}) aciona cautela."
            )

    forecast_text = f"{retrospectiva} {projecao}"

    return {
        "status": "ok",
        "days": days,
        "days_label": days_label,
        "bars_used": int(len(sliced_close)),
        "ticker": asset_ref,
        "currency": currency,
        "anchor_horizon": anchor_horizon_key,
        "score_ancora": score_int,
        "label_ancora": label_ancora,
        "score_contextual": score_int,
        "horizon_label": label_ancora,
        "bias": bias,
        "tone": tone,
        "target_kind": target_kind,
        "target_price": target_price,
        "target_pct": target_pct,
        "last_price": curr_price_r,
        "variacao_pct": variacao_pct,
        "support_min": minima,
        "resistance_max": maxima,
        "local_support_30d": minima_recente,
        "local_resistance_30d": maxima_recente,
        "has_local_support": has_local_sup,
        "has_local_resistance": has_local_res,
        "ma_slope_pct": ma_slope_pct,
        "trend_label": trend_label,
        "upside_to_resistance_pct": upside_to_max,
        "downside_to_support_pct": downside_to_min,
        "retrospectiva": linkify_famous_investors(retrospectiva),
        "projecao": linkify_famous_investors(projecao),
        "forecast_text": linkify_famous_investors(forecast_text),
    }


def detect_vip_technical_triggers(
    quant_data: dict[str, Any],
    *,
    history_df: Any | None = None,
    scores: dict[str, Any] | None = None,
    ticker: str | None = None,
) -> dict[str, Any]:
    """Avalia os 3 Gatilhos Técnicos VIP de forma autônoma para o Motor de Alertas 24/7.

    Gatilhos monitorados:
    1. Rompimento: preço atual rompendo máxima recente (20–30 pregões) acima da SMA 20/50.
    2. Curva Acentuada: aceleração expressiva (variação diária/5d ou inclinação forte da média + RSI).
    3. Desconto Histórico: desconto relevante frente ao Preço Justo/ATH respeitando o filtro de qualidade.
    """
    q = quant_data if isinstance(quant_data, dict) else {}
    p = q.get("price") if isinstance(q.get("price"), dict) else {}
    ind = q.get("indicators") if isinstance(q.get("indicators"), dict) else {}
    fair = q.get("fair_price") if isinstance(q.get("fair_price"), dict) else {}
    cg = q.get("coingecko") if isinstance(q.get("coingecko"), dict) else {}
    sc_map = scores if isinstance(scores, dict) else {}

    t_code = str(ticker or q.get("ticker") or "ATIVO").strip().upper()
    crypto_mode = is_crypto(t_code) or str(q.get("market") or "").upper() == "CRYPTO"
    curr = str(q.get("currency") or "USD").upper()

    last_price = _to_float(p.get("last"))
    daily_chg = _to_float(p.get("daily_change_pct"))
    rsi_14 = _to_float(ind.get("rsi_14"))
    sma_20 = _to_float(ind.get("sma_20"))
    sma_50 = _to_float(ind.get("sma_50"))
    sma_200 = _to_float(ind.get("sma_200"))
    max_dd = _to_float(ind.get("max_drawdown_12m_pct"))
    fair_disc = _to_float(fair.get("discount_pct"))
    ath_chg = _to_float(cg.get("ath_change_percentage") or p.get("ath_change_percentage"))
    dist_52w = _to_float(p.get("distance_from_high_52w_pct"))

    score_curto = _to_float(sc_map.get("curto_prazo"))
    score_medio = _to_float(sc_map.get("medio_prazo"))
    score_longo = _to_float(sc_map.get("longo_prazo"))

    # Extrai máxima recente (20 pregões anteriores) e retorno de 5 pregões se history_df estiver presente
    prev_20_high: float | None = None
    ret_5d_pct: float | None = None
    ma_slope_pct: float | None = None
    if history_df is not None and hasattr(history_df, "empty") and not history_df.empty:
        try:
            closes = history_df["Close"].dropna().astype(float)
            if last_price is None and len(closes) >= 1:
                last_price = float(closes.iloc[-1])
            if len(closes) >= 22:
                prev_window = closes.iloc[-22:-1]
                prev_20_high = float(prev_window.max())
            elif len(closes) >= 6:
                prev_20_high = float(closes.iloc[:-1].max())
            if len(closes) >= 6 and float(closes.iloc[-6]) > 0:
                ret_5d_pct = round(((float(closes.iloc[-1]) / float(closes.iloc[-6])) - 1.0) * 100.0, 2)
            if len(closes) >= 15:
                ma_short = closes.rolling(window=min(10, len(closes))).mean().dropna()
                if len(ma_short) >= 6 and float(ma_short.iloc[-6]) > 0:
                    ma_slope_pct = round(((float(ma_short.iloc[-1]) / float(ma_short.iloc[-6])) - 1.0) * 100.0, 2)
        except Exception:
            pass

    price_s = _fmt_br_money(last_price, curr) or "-"
    triggers: list[dict[str, Any]] = []

    # 1. GATILHO: ROMPIMENTO (Breakout de resistência recente com tração acima da SMA 20/50)
    if last_price is not None and prev_20_high is not None and prev_20_high > 0:
        above_sma20 = sma_20 is None or last_price > sma_20
        above_sma50 = sma_50 is None or last_price >= sma_50 * 0.99
        not_extreme_top = rsi_14 is None or rsi_14 <= 78.0
        if last_price >= prev_20_high * 0.995 and above_sma20 and above_sma50 and not_extreme_top:
            high_s = _fmt_br_money(prev_20_high, curr) or "-"
            triggers.append(
                {
                    "type": "Rompimento",
                    "label": "Rompimento de Resistência",
                    "details": (
                        f"{t_code} ({price_s}) rompeu a máxima recente de 20 pregões ({high_s}) "
                        f"com tração acima da SMA 20 (RSI: {_fmt_br_num(rsi_14, 1) or '-'})."
                    ),
                }
            )

    # 2. GATILHO: CURVA ACENTUADA (Impulso súbito ou aceleração forte de preço/média)
    daily_thr = 6.0 if crypto_mode else 4.0
    ret5_thr = 12.0 if crypto_mode else 8.0
    slope_thr = 5.0 if crypto_mode else 3.5
    sharp_reasons: list[str] = []
    if daily_chg is not None and abs(daily_chg) >= daily_thr:
        sharp_reasons.append(f"variação diária de {_fmt_br_signed_pct(daily_chg, 1)}")
    if ret_5d_pct is not None and abs(ret_5d_pct) >= ret5_thr:
        sharp_reasons.append(f"movimento de {_fmt_br_signed_pct(ret_5d_pct, 1)} em 5 pregões")
    if ma_slope_pct is not None and abs(ma_slope_pct) >= slope_thr:
        sharp_reasons.append(f"inclinação acentuada da média ({_fmt_br_signed_pct(ma_slope_pct, 1)})")

    if sharp_reasons:
        triggers.append(
            {
                "type": "Curva Acentuada",
                "label": "Curva Acentuada / Aceleração",
                "details": (
                    f"{t_code} ({price_s}) registrou {', '.join(sharp_reasons)} "
                    f"(RSI(14): {_fmt_br_num(rsi_14, 1) or '-'})."
                ),
            }
        )

    # 3. GATILHO: DESCONTO HISTÓRICO (Assimetria forte com filtro de qualidade)
    if crypto_mode:
        peak_dd = ath_chg if ath_chg is not None else (dist_52w if dist_52w is not None else max_dd)
        above_sma200 = last_price is not None and sma_200 is not None and last_price > sma_200
        if (peak_dd is not None and peak_dd <= -35.0 and above_sma200) or (score_longo is not None and score_longo >= 80.0):
            dd_s = _fmt_br_num(abs(peak_dd), 1) if peak_dd is not None else "-"
            triggers.append(
                {
                    "type": "Desconto Histórico",
                    "label": "Desconto Histórico (Ciclo Confirmado)",
                    "details": (
                        f"{t_code} ({price_s}) negocia {dd_s}% abaixo do Topo Histórico já acima da SMA 200 "
                        f"(Score Longo: {int(round(score_longo)) if score_longo is not None else '-'}/100)."
                    ),
                }
            )
    else:
        has_fair_discount = fair_disc is not None and fair_disc >= 15.0
        has_dd_oversold = (
            max_dd is not None
            and max_dd <= -25.0
            and rsi_14 is not None
            and rsi_14 <= 35.0
        )
        has_high_long_score = score_longo is not None and score_longo >= 80.0
        if has_fair_discount or has_dd_oversold or has_high_long_score:
            parts: list[str] = []
            if has_fair_discount:
                parts.append(f"desconto de {_fmt_br_num(fair_disc, 1)}% frente ao Preço Justo")
            if has_dd_oversold:
                parts.append(f"Drawdown 12m de {_fmt_br_signed_pct(max_dd, 1)} com RSI em {_fmt_br_num(rsi_14, 1)}")
            if has_high_long_score:
                parts.append(f"Nota Longo Prazo de {int(round(score_longo))}/100")
            triggers.append(
                {
                    "type": "Desconto Histórico",
                    "label": "Desconto Histórico / Assimetria",
                    "details": f"{t_code} ({price_s}) atingiu zona de desconto histórico ({'; '.join(parts)}).",
                }
            )

    trigger_names = [t["type"] for t in triggers]
    summary = (
        f"Gatilho(s) VIP acionado(s) em {t_code}: {', '.join(trigger_names)}. "
        + " ".join(t["details"] for t in triggers)
        if triggers
        else f"Nenhum gatilho VIP acionado para {t_code}."
    )

    return {
        "ticker": t_code,
        "triggered": bool(triggers),
        "triggers": triggers,
        "trigger_names": trigger_names,
        "summary": summary,
        "last_price": last_price,
        "currency": curr,
        "scores": {
            "curto_prazo": int(round(score_curto)) if score_curto is not None else None,
            "medio_prazo": int(round(score_medio)) if score_medio is not None else None,
            "longo_prazo": int(round(score_longo)) if score_longo is not None else None,
        },
    }
