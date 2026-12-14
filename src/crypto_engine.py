"""Motor Isolado de Avaliação de Criptomoedas (`src/crypto_engine.py` — Hard Fork Cripto).

Pipeline 100% independente das regras de finanças tradicionais:
- NUNCA utiliza P/L, P/VP, ROE, Dividend Yield, Margem Líquida ou Smart Money corporativo.
- NUNCA compara ativos cripto contra S&P 500 ou Ibovespa.
- Blindagem total com `try/except` e `.get()` + proteção contra divisão por zero em supply.

Calibragem Fina (Alta Dispersão — separa projetos premium de tokens inflacionários/especulativos):
1. Longo Prazo (Tokenomics, Dominância & On-Chain):
   - Punição severa por inflação: compara `circulating_supply / max_supply` (ou `total_supply`).
     Proporção < 50% sofre penalidade direta e multiplicativa agressiva.
   - Prêmio de Dominância/Sobrevivência para Bitcoin (`BTC-USD`, +16 pts) e Ethereum (`ETH-USD`, +12 pts),
     descolando os ativos-âncora das altcoins menores.
   - Capitalização, Adoção (TVL/Liquidez) e Ciclo (Drawdown ATH + SMA 200).
   - Alerta explícito sobre bear markets (quedas de 70%+) e recomendação de DCA (Dollar-Cost Averaging).
   - Orienta validação manual de Cronograma de Vesting, TVL em DeFi e Atividade de Devs quando dados
     on-chain profundos não vierem da API gratuita.
2. Curto Prazo (Fluxo, Liquidez & Confluência Rigorosa):
   - Exige confluência forte para notas > 70/100 (> 7.0): Preço > EMA 9 E EMA 9 > EMA 21 E RSI(14) entre 55 e 75.
   - RSI neutro (45–55) ou sobrecompra extrema (> 75) sem volume forte achata a nota para baixo.
   - Diagnóstico menciona Funding Rate, Open Interest, Liquidações e Sentimento.
   - Risco destaca Stop-Loss obrigatório, cautela com alavancagem e exposição máxima de 1% a 2% do capital.
"""

from __future__ import annotations

import math
from typing import Any

from src.scoring import (
    VERDICT_DISCLAIMER,
    compute_sell_score,
    is_crypto,
    is_crypto_asset,
    linkify_famous_investors,
)

CRYPTO_METHODOLOGY_BANNER = (
    "Aviso Metodológico: As criptomoedas possuem critérios de avaliação próprios "
    "(Tokenomics, On-Chain e Fluxo Técnico), independentes dos ativos tradicionais. "
    "Este modelo é especializado principalmente em ações EUA, ETFs EUA e ativos financeiros tradicionais; "
    "utilize a análise cripto como apoio complementar."
)

CRYPTO_LONG_RISK_WARNING = (
    "Risco de Ciclo (Bear Markets): criptoativos historicamente sofrem quedas de 70%+ em ciclos "
    "de baixa. Adote estratégia disciplinada de DCA (Dollar-Cost Averaging) e nunca concentre "
    "capital de curto prazo."
)

CRYPTO_SHORT_RISK_WARNING = (
    "Gestão de Risco Tático (Curto Prazo): utilize Stop-Loss obrigatório, tenha cautela extrema "
    "com alavancagem e limite a exposição máxima de 1% a 2% do capital por operação."
)

CRYPTO_ONCHAIN_MANUAL_CHECK = (
    "Validação manual recomendada (dados on-chain profundos indisponíveis na API gratuita): "
    "confira Cronograma de Vesting (desbloqueios futuros), TVL em DeFi e Atividade de Devs."
)

CRYPTO_FLOW_CHECK = (
    "Pontos críticos do fluxo para validar antes da entrada: Funding Rate, Open Interest, "
    "Liquidações recentes e Sentimento de mercado (Fear & Greed)."
)

CRYPTO_CROSS_PLATFORM_GUIDANCE = (
    "Para operar cripto com critério, cruze dados entre estas plataformas especializadas "
    "(On-Chain, Derivativos, DeFi/TVL e Pesquisa Institucional), deixando para trás ferramentas de bolsa tradicional."
)

CRYPTO_USD_LIQUIDITY_WARNING = (
    "Attention: For charting and technical analysis, always use global USD/USDT spot pairs "
    "as the primary liquidity reference."
)

CRYPTO_ENGINE_FORMULAS: dict[str, str] = {
    "curto_prazo": (
        "Score_Curto_Cripto (0-100) = Price_Action_20d (0-30) + EMAs_9_21 (0-35) + RSI14_Direcional_e_Volume (0-35). "
        "Nota > 70 exige confluência total (Preço > EMA 9 > EMA 21 + RSI 55-75). "
        "RSI neutro (45-55) ou sobrecompra > 75 sem volume achata a nota."
    ),
    "medio_prazo": (
        "N/A — Médio Prazo desativado no Motor Cripto Isolado "
        "(foco exclusivo em Curto Prazo de Fluxo Técnico e Longo Prazo de Tokenomics/Dominância)."
    ),
    "longo_prazo": (
        "Score_Longo_Cripto (0-100) = Tokenomics_Supply (0-30, punição severa se < 50% circ.) + "
        "Capitalização_Adoção (0-30) + Ciclo_ATH_SMA200 (0-24) + Prêmio_Dominância_BTC_ETH (+16/+12). "
        "Zero P/L, P/VP, ROE ou Dividendos."
    ),
}

# Categorias especializadas da seção "Onde Acompanhar" (100% exclusivas para Criptoativos)
CRYPTO_RESEARCH_CATEGORIES: list[dict[str, Any]] = [
    {
        "id": "onchain",
        "title": "Comportamento On-Chain (Ciclos e Fluxo)",
        "horizon": "longo_prazo",
        "tools": [
            {"label": "Glassnode", "site": "Glassnode", "source": "Glassnode", "url": "https://studio.glassnode.com/"},
            {"label": "CryptoQuant", "site": "CryptoQuant", "source": "CryptoQuant", "url": "https://cryptoquant.com/"},
            {"label": "Dune Analytics", "site": "Dune Analytics", "source": "Dune Analytics", "url": "https://dune.com/"},
            {"label": "Arkham Intelligence", "site": "Arkham Intelligence", "source": "Arkham Intelligence", "url": "https://platform.arkhamintelligence.com/"},
            {"label": "Nansen", "site": "Nansen", "source": "Nansen", "url": "https://www.nansen.ai/"},
        ],
    },
    {
        "id": "derivativos",
        "title": "Alavancagem e Derivativos (Curto Prazo)",
        "horizon": "curto_prazo",
        "tools": [
            {"label": "CoinGlass", "site": "CoinGlass", "source": "CoinGlass", "url": "https://www.coinglass.com/"},
        ],
    },
    {
        "id": "defi_tvl",
        "title": "Fundamentos e TVL (DeFi)",
        "horizon": "longo_prazo",
        "tools": [
            {"label": "DeFiLlama", "site": "DeFiLlama", "source": "DeFiLlama", "url": "https://defillama.com/"},
            {"label": "Token Terminal", "site": "Token Terminal", "source": "Token Terminal", "url": "https://tokenterminal.com/"},
        ],
    },
    {
        "id": "macro_institucional",
        "title": "Macro e Institucional",
        "horizon": "longo_prazo",
        "tools": [
            {"label": "Messari", "site": "Messari", "source": "Messari", "url": "https://messari.io/"},
            {"label": "The Block Research", "site": "The Block Research", "source": "The Block Research", "url": "https://www.theblock.co/research"},
            {"label": "Delphi Digital", "site": "Delphi Digital", "source": "Delphi Digital", "url": "https://members.delphidigital.io/"},
        ],
    },
]

# Listas derivadas para compatibilidade com cards por horizonte (`longo_prazo` e `curto_prazo`)
CRYPTO_RESEARCH_TOOLS_LONG: list[dict[str, str]] = [
    {**t, "category": cat["id"], "category_title": cat["title"]}
    for cat in CRYPTO_RESEARCH_CATEGORIES
    if cat["id"] in ("onchain", "defi_tvl", "macro_institucional")
    for t in cat["tools"]
]

CRYPTO_RESEARCH_TOOLS_SHORT: list[dict[str, str]] = [
    {**t, "category": cat["id"], "category_title": cat["title"]}
    for cat in CRYPTO_RESEARCH_CATEGORIES
    if cat["id"] in ("derivativos", "onchain")
    for t in cat["tools"]
]


def build_crypto_research_links(ticker: str | None = None) -> dict[str, Any]:
    """Retorna os links cripto categorizados por finalidade (zero ferramentas de bolsa tradicional)."""
    clean = str(ticker or "").strip().upper().replace("-USD", "")
    categories_out: list[dict[str, Any]] = []
    all_tools: list[dict[str, str]] = []
    longo: list[dict[str, str]] = []
    curto: list[dict[str, str]] = []

    for cat in CRYPTO_RESEARCH_CATEGORIES:
        cat_tools: list[dict[str, str]] = []
        for tool in cat["tools"]:
            item = {
                "label": tool["label"],
                "site": tool["site"],
                "source": tool["source"],
                "url": tool["url"],
                "category": cat["id"],
                "category_title": cat["title"],
            }
            if clean and item["label"] == "Messari":
                item["url"] = f"https://messari.io/asset/{clean.lower()}"
            cat_tools.append(item)
            all_tools.append(item)

        categories_out.append(
            {
                "id": cat["id"],
                "title": cat["title"],
                "horizon": cat["horizon"],
                "tools": cat_tools,
            }
        )
        if cat["id"] in ("onchain", "defi_tvl", "macro_institucional"):
            longo.extend(cat_tools)
        if cat["id"] in ("derivativos", "onchain"):
            curto.extend(cat_tools)

    return {
        "guidance": CRYPTO_CROSS_PLATFORM_GUIDANCE,
        "categories": categories_out,
        "longo_prazo": longo,
        "curto_prazo": curto,
        "all": all_tools,
    }


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        return None if (math.isnan(num) or math.isinf(num)) else num
    except (TypeError, ValueError):
        return None


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "—"
    if abs(val) >= 1e9:
        return f"US$ {val / 1e9:.2f} bi".replace(".", ",")
    if abs(val) >= 1e6:
        return f"US$ {val / 1e6:.1f} mi".replace(".", ",")
    digits = 4 if 0 < abs(val) < 1 else 2
    s = f"{val:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"US$ {s}"


def _status_from_score(score: int, data_ok: bool) -> tuple[str, str]:
    if not data_ok:
        return "cautela", "Cautela"
    if score > 80:
        return "janela_aporte", "Janela de Aporte"
    if score >= 65:
        return "foco_estudo", "Foco de Estudo"
    if score >= 45:
        return "monitorar", "Monitorar"
    return "cautela", "Cautela"


def _strip_traditional_fundamentals(quant_data: dict[str, Any]) -> dict[str, Any]:
    """Garante que nenhum múltiplo tradicional (P/L, P/VP, ROE, DY) vaze para o payload cripto."""
    q = dict(_as_dict(quant_data))
    fund = dict(_as_dict(q.get("fundamentals")))
    for forbidden in ("p_l", "trailing_pe", "forward_pe", "p_vp", "roe_pct", "div_yield_pct", "net_margin_pct"):
        fund[forbidden] = None
    q["fundamentals"] = fund
    return q


def _detect_dominance_tier(ticker: str) -> tuple[str, int, str]:
    """Identifica ativos-âncora do ecossistema cripto (BTC e ETH) para Prêmio de Dominância/Sobrevivência."""
    clean = str(ticker or "").strip().upper()
    base = clean.split("-")[0] if "-" in clean else clean
    if base in ("BTC", "XBT") or clean in ("BTC-USD", "BTCUSDT"):
        return (
            "btc_anchor",
            16,
            "Prêmio de Dominância/Sobrevivência Bitcoin (+16 pts): reserva de valor digital líder, escassez programada e máxima liquidez institucional.",
        )
    if base == "ETH" or clean in ("ETH-USD", "ETHUSDT"):
        return (
            "eth_anchor",
            12,
            "Prêmio de Dominância/Sobrevivência Ethereum (+12 pts): infraestrutura principal de smart contracts, liquidez DeFi e adoção institucional consolidada.",
        )
    return ("altcoin", 0, "Altcoin sem prêmio de dominância (sujeita a maior risco de diluição e sobrevivência frente a BTC/ETH).")


def _compute_supply_ratio_safe(
    circulating_supply: float | None,
    max_supply: float | None,
    total_supply: float | None,
) -> tuple[float | None, str]:
    """Calcula a proporção `circulating_supply / max_supply` (ou `total_supply`) sem nunca dividir por zero."""
    try:
        circ = _to_float(circulating_supply)
        cap_max = _to_float(max_supply)
        cap_tot = _to_float(total_supply)

        if cap_max is not None and cap_max > 0:
            denom = cap_max
            ref_label = "Max Supply"
        elif cap_tot is not None and cap_tot > 0:
            denom = cap_tot
            ref_label = "Total Supply"
        else:
            return None, "indisponível"

        if circ is None or circ <= 0:
            return None, ref_label

        safe_denom = denom if denom > 0 else 1.0
        ratio_pct = round(max(0.0, min(100.0, (circ / safe_denom) * 100.0)), 1)
        return ratio_pct, ref_label
    except Exception:
        return None, "erro"


def _evaluate_crypto_longo_prazo(
    *,
    ticker: str,
    entity_label: str,
    q: dict[str, Any],
    cg: dict[str, Any],
) -> dict[str, Any]:
    """Motor Longo Prazo Cripto calibrado: Punição severa por inflação + Prêmio BTC/ETH + Capitalização + Ciclo."""
    ind = _as_dict(q.get("indicators"))
    price = _as_dict(q.get("price"))
    fund = _as_dict(q.get("fundamentals"))
    profile = _as_dict(q.get("company_profile"))
    onchain = _as_dict(q.get("onchain"))

    last_price = _to_float(cg.get("current_price") or price.get("last"))
    sma_200 = _to_float(ind.get("sma_200"))
    market_cap = _to_float(cg.get("market_cap") or fund.get("market_cap") or profile.get("market_cap"))
    total_volume = _to_float(cg.get("total_volume") or fund.get("total_volume_24h"))
    circulating_supply = _to_float(cg.get("circulating_supply") or onchain.get("circulating_supply"))
    total_supply = _to_float(cg.get("total_supply") or onchain.get("total_supply"))
    max_supply = _to_float(cg.get("max_supply") or onchain.get("max_supply"))
    fdv = _to_float(cg.get("fully_diluted_valuation") or onchain.get("fully_diluted_valuation"))
    tvl_usd = _to_float(onchain.get("tvl_usd"))
    active_wallets = _to_float(onchain.get("active_wallets_24h"))

    cg_ath = _to_float(cg.get("ath") or price.get("ath"))
    cg_ath_chg = _to_float(cg.get("ath_change_percentage") or price.get("ath_change_percentage"))
    dist_high_52w = _to_float(price.get("distance_from_high_52w_pct"))
    max_dd_12m = _to_float(ind.get("max_drawdown_12m_pct"))
    ret_12m = _to_float(price.get("return_12m_pct"))

    data_ok = q.get("status", "ok") == "ok" or last_price is not None
    drawdown_from_peak = cg_ath_chg if cg_ath_chg is not None else (dist_high_52w if dist_high_52w is not None else max_dd_12m)
    dd_abs = abs(drawdown_from_peak) if drawdown_from_peak is not None else None

    dom_tier, dom_bonus, dom_reason = _detect_dominance_tier(ticker)
    is_anchor = dom_tier in ("btc_anchor", "eth_anchor")

    components: list[dict[str, Any]] = []
    a_favor: list[str] = []
    riscos: list[str] = [CRYPTO_LONG_RISK_WARNING, CRYPTO_USD_LIQUIDITY_WARNING]
    deep_onchain_missing = tvl_usd is None or active_wallets is None

    # ---- PILAR 1: TOKENOMICS + PUNIÇÃO SEVERA POR INFLAÇÃO (0 a 30 pts + desconto agressivo) ----
    circ_ratio_pct, supply_ref_label = _compute_supply_ratio_safe(circulating_supply, max_supply, total_supply)
    fdv_mcap_ratio: float | None = None
    inflation_penalty_pts = 0
    inflation_multiplier = 1.0
    inflation_cap: int | None = None

    try:
        if fdv is not None and fdv > 0 and market_cap is not None and market_cap > 0:
            fdv_mcap_ratio = round(fdv / max(market_cap, 1.0), 2)

        if circ_ratio_pct is not None:
            if circ_ratio_pct >= 85.0:
                tok_pts = 30
                tok_reason = (
                    f"Tokenomics sólido: {circ_ratio_pct:.1f}% do {supply_ref_label} em circulação "
                    "(baixa inflação / escassez consolidada)."
                )
                a_favor.append(tok_reason)
            elif circ_ratio_pct >= 70.0:
                tok_pts = 24
                tok_reason = (
                    f"Tokenomics saudável: {circ_ratio_pct:.1f}% do {supply_ref_label} em circulação "
                    "(diluição remanescente controlada)."
                )
                a_favor.append(f"Oferta circulante madura ({circ_ratio_pct:.1f}% do {supply_ref_label}).")
            elif circ_ratio_pct >= 50.0:
                tok_pts = 16
                tok_reason = (
                    f"Tokenomics intermediário: {circ_ratio_pct:.1f}% do {supply_ref_label} em circulação "
                    "(acompanhar desbloqueios/emissão futura)."
                )
            elif circ_ratio_pct >= 40.0:
                tok_pts = 6
                inflation_penalty_pts = -12
                inflation_multiplier = 0.84
                inflation_cap = 58
                tok_reason = (
                    f"Punição por Inflação ({inflation_penalty_pts} pts · x{inflation_multiplier:.2f}): apenas "
                    f"{circ_ratio_pct:.1f}% do {supply_ref_label} em circulação — pressão vendedora relevante de unlocks."
                )
                riscos.insert(0, tok_reason)
            elif circ_ratio_pct >= 25.0:
                tok_pts = 2
                inflation_penalty_pts = -18
                inflation_multiplier = 0.72
                inflation_cap = 48
                tok_reason = (
                    f"Punição Severa por Inflação ({inflation_penalty_pts} pts · x{inflation_multiplier:.2f}): somente "
                    f"{circ_ratio_pct:.1f}% do {supply_ref_label} em circulação — alto risco de diluição (vesting)."
                )
                riscos.insert(0, tok_reason)
            else:
                tok_pts = 0
                inflation_penalty_pts = -24
                inflation_multiplier = 0.58
                inflation_cap = 38
                tok_reason = (
                    f"Punição Extrema por Hiperinflação ({inflation_penalty_pts} pts · x{inflation_multiplier:.2f}): "
                    f"apenas {circ_ratio_pct:.1f}% do {supply_ref_label} em circulação — diluição massiva pendente."
                )
                riscos.insert(0, tok_reason)

            if fdv_mcap_ratio is not None and fdv_mcap_ratio >= 2.0:
                fdv_pen = -8 if fdv_mcap_ratio >= 3.0 else -5
                inflation_penalty_pts += fdv_pen
                riscos.append(
                    f"Relação FDV/Market Cap elevada ({fdv_mcap_ratio:.2f}x): penalização adicional de {fdv_pen} pts por oferta futura."
                )
        else:
            # Fallback defensivo quando supply não vem na API gratuita (sem divisão por zero)
            if is_anchor:
                tok_pts = 24
                tok_reason = (
                    f"Supply completo ausente na API; para ativo-âncora ({ticker}), aplicada referência histórica "
                    "de emissão consolidada (validar detalhes on-chain)."
                )
            elif market_cap is not None and market_cap >= 15e9:
                tok_pts = 15
                tok_reason = (
                    "Supply completo indisponível na API gratuita; nota conservadora estimada por capitalização "
                    "(validar manualmente Cronograma de Vesting)."
                )
            else:
                tok_pts = 8 if data_ok else 0
                tok_reason = (
                    "Dados de Supply/Max Supply ausentes na API gratuita; teto conservador aplicado "
                    "(validar manualmente Cronograma de Vesting antes de aportar)."
                )
            deep_onchain_missing = True
    except Exception as exc:
        tok_pts = 8 if data_ok else 0
        tok_reason = f"Fallback seguro em Tokenomics ({exc.__class__.__name__})."
        deep_onchain_missing = True

    components.append(
        {
            "component": "Tokenomics (Circulating vs. Max/Total Supply & Inflação)",
            "points": tok_pts + inflation_penalty_pts,
            "max_points": 30,
            "weight_pct": 30,
            "observed_value": f"{circ_ratio_pct:.1f}% circ." if circ_ratio_pct is not None else "Validar Vesting",
            "reason": tok_reason,
        }
    )

    # ---- PILAR 2: CAPITALIZAÇÃO, ADOÇÃO (TVL / LIQUIDEZ) & SOBREVIVÊNCIA — 0 a 30 pts ----
    small_cap_penalty = 0
    try:
        cap_pts = 0
        cap_notes: list[str] = []
        if market_cap is not None and market_cap > 0:
            if market_cap >= 100e9:
                cap_pts += 22
                cap_notes.append(f"Mega Cap ({_fmt_usd(market_cap)}) com alta sobrevivência de ciclo")
                a_favor.append(f"Capitalização líder ({_fmt_usd(market_cap)}) reforça resiliência estrutural.")
            elif market_cap >= 20e9:
                cap_pts += 18
                cap_notes.append(f"Large Cap ({_fmt_usd(market_cap)}) com liquidez institucional")
                a_favor.append(f"Forte capitalização e liquidez global ({_fmt_usd(market_cap)}).")
            elif market_cap >= 5e9:
                cap_pts += 13
                cap_notes.append(f"Mid-Large Cap ({_fmt_usd(market_cap)})")
            elif market_cap >= 1e9:
                cap_pts += 8
                cap_notes.append(f"Mid Cap ({_fmt_usd(market_cap)})")
            else:
                cap_pts += 2
                small_cap_penalty = -6
                cap_notes.append(f"Small Cap ({_fmt_usd(market_cap)}) — alto risco de sobrevivência (-6 pts)")
                riscos.append("Capitalização reduzida (< US$ 1 bi) amplia risco de iliquidez e mortalidade em bear markets.")
        elif data_ok:
            cap_pts += 9
            cap_notes.append("Market Cap indisponível na API (peso conservador)")

        # Adoção On-Chain (TVL / Carteiras) ou proxy de liquidez 24h
        if tvl_usd is not None and tvl_usd > 0:
            cap_pts += 8 if tvl_usd >= 1e9 else (5 if tvl_usd >= 100e6 else 2)
            cap_notes.append(f"TVL on-chain em {_fmt_usd(tvl_usd)}")
        elif total_volume is not None and market_cap is not None and market_cap > 0:
            turnover_pct = (total_volume / max(market_cap, 1.0)) * 100.0
            if turnover_pct >= 3.0:
                cap_pts += 8
                cap_notes.append(f"Liquidez diária ativa ({turnover_pct:.1f}% do MCap)")
            elif turnover_pct >= 1.0:
                cap_pts += 5
                cap_notes.append(f"Liquidez moderada ({turnover_pct:.1f}% do MCap)")
            else:
                cap_pts += 2
                cap_notes.append(f"Liquidez baixa ({turnover_pct:.1f}% do MCap)")
        elif data_ok:
            cap_pts += 3
            cap_notes.append("TVL/Carteiras ativas ausentes na API gratuita (validar manualmente)")

        cap_pts = max(0, min(30, cap_pts))
        cap_reason = "; ".join(cap_notes) + "."
    except Exception as exc:
        cap_pts = 8 if data_ok else 0
        cap_reason = f"Fallback seguro em Capitalização/Adoção ({exc.__class__.__name__})."

    components.append(
        {
            "component": "Capitalização, Adoção (TVL/Liquidez) & Sobrevivência",
            "points": cap_pts + small_cap_penalty,
            "max_points": 30,
            "weight_pct": 30,
            "observed_value": _fmt_usd(market_cap) if market_cap is not None else "N/A",
            "reason": cap_reason,
        }
    )

    # ---- PILAR 3: CICLO DE DRAWDOWN (ATH) & TENDÊNCIA ESTRUTURAL (SMA 200) — 0 a 24 pts ----
    dist_sma200_pct = (
        round(((last_price - sma_200) / sma_200) * 100.0, 2)
        if last_price is not None and sma_200 is not None and sma_200 > 0
        else None
    )
    above_sma200 = bool(last_price is not None and sma_200 is not None and last_price > sma_200)
    below_sma200 = bool(last_price is not None and sma_200 is not None and last_price <= sma_200)

    try:
        if drawdown_from_peak is None:
            dd_sub = 6 if data_ok else 0
            dd_txt = "Drawdown frente ao ATH indisponível"
        elif drawdown_from_peak <= -50.0:
            dd_sub = 13 if is_anchor else 9
            dd_txt = f"Desconto profundo de {dd_abs:.1f}% frente ao ATH"
        elif drawdown_from_peak <= -30.0:
            dd_sub = 12
            dd_txt = f"Desconto relevante de {dd_abs:.1f}% frente ao ATH"
        elif drawdown_from_peak <= -15.0:
            dd_sub = 10
            dd_txt = f"Correção moderada de {dd_abs:.1f}% frente ao ATH"
        else:
            dd_sub = 6
            dd_txt = f"Próximo ao topo histórico ({drawdown_from_peak:+.1f}% vs ATH)"

        if dist_sma200_pct is None:
            sma_sub = 4 if data_ok else 0
            sma_txt = "SMA 200 indisponível"
        elif above_sma200:
            sma_sub = 11 if dist_sma200_pct <= 30.0 else 7
            sma_txt = f"preço {dist_sma200_pct:+.1f}% acima da SMA 200 (tendência estrutural confirmada)"
            a_favor.append(f"Tendência estrutural preservada acima da SMA 200 ({dist_sma200_pct:+.1f}%).")
        else:
            sma_sub = -6 if is_anchor else -11
            sma_txt = f"preço {dist_sma200_pct:+.1f}% abaixo da SMA 200 (pressão estrutural de bear market)"
            riscos.insert(0, f"Ativo abaixo da média de 200 dias ({dist_sma200_pct:+.1f}%): evitar aportes agressivos em queda livre.")

        cycle_pts = max(0, min(24, dd_sub + sma_sub))
        cycle_reason = f"{dd_txt}; {sma_txt}."
    except Exception as exc:
        cycle_pts = 6 if data_ok else 0
        cycle_reason = f"Fallback seguro no Ciclo ATH/SMA 200 ({exc.__class__.__name__})."

    components.append(
        {
            "component": "Ciclo de Drawdown (ATH) & Tendência Estrutural (SMA 200)",
            "points": cycle_pts,
            "max_points": 24,
            "weight_pct": 24,
            "observed_value": f"DD {drawdown_from_peak:.1f}% | SMA200 {dist_sma200_pct:+.1f}%"
            if (drawdown_from_peak is not None and dist_sma200_pct is not None)
            else (f"DD {drawdown_from_peak:.1f}%" if drawdown_from_peak is not None else "N/A"),
            "reason": cycle_reason,
        }
    )

    # ---- PILAR 4: PRÊMIO DE DOMINÂNCIA & SOBREVIVÊNCIA (BTC +16 / ETH +12 / ALTCOINS 0) ----
    if dom_bonus > 0:
        a_favor.insert(0, dom_reason)
    components.append(
        {
            "component": "Prêmio de Dominância & Sobrevivência (BTC / ETH)",
            "points": dom_bonus,
            "max_points": 16,
            "weight_pct": 16,
            "observed_value": f"+{dom_bonus} pts ({'BTC' if dom_tier == 'btc_anchor' else 'ETH'})" if dom_bonus > 0 else "Altcoin (+0 pts)",
            "reason": dom_reason,
        }
    )

    if deep_onchain_missing:
        riscos.append(CRYPTO_ONCHAIN_MANUAL_CHECK)

    raw_sum = tok_pts + cap_pts + cycle_pts + dom_bonus + inflation_penalty_pts + small_cap_penalty
    adjusted_score = int(round(max(0.0, raw_sum) * inflation_multiplier))

    if not data_ok:
        longo_score = 0
    else:
        longo_score = max(5, min(100, adjusted_score))
        if inflation_cap is not None:
            longo_score = min(longo_score, inflation_cap)
        if below_sma200:
            sma_cap = 62 if is_anchor else 46
            longo_score = min(longo_score, sma_cap)

    l_st, l_lbl = _status_from_score(longo_score, data_ok)
    supply_note = f"{circ_ratio_pct:.1f}% em circulação" if circ_ratio_pct is not None else "supply parcial (validar Vesting)"
    dom_tag = f" · Prêmio de Dominância +{dom_bonus} pts" if dom_bonus > 0 else ""
    resumo = (
        f"Longo Prazo Cripto (Tokenomics & Dominância): nota {longo_score}/100 — "
        f"Market Cap {_fmt_usd(market_cap)}, Tokenomics ({supply_note}){dom_tag} e "
        f"Drawdown vs ATH ({f'{drawdown_from_peak:.1f}%' if drawdown_from_peak is not None else 'N/A'}). "
        f"{CRYPTO_ONCHAIN_MANUAL_CHECK} {CRYPTO_LONG_RISK_WARNING}"
    )

    return {
        "horizon": "longo_prazo",
        "horizon_label": "Longo Prazo (Tokenomics & On-Chain)",
        "scoring_mode": "crypto_isolated_tokenomics_v2",
        "is_technical_long_term": True,
        "score": longo_score,
        "status_atencao": l_st,
        "status_label": l_lbl,
        "formula": CRYPTO_ENGINE_FORMULAS["longo_prazo"],
        "metrics": {
            "market_cap": market_cap,
            "circulating_supply": circulating_supply,
            "total_supply": total_supply,
            "max_supply": max_supply,
            "circulating_pct": circ_ratio_pct,
            "fdv_mcap_ratio": fdv_mcap_ratio,
            "inflation_penalty_pts": inflation_penalty_pts,
            "inflation_multiplier": inflation_multiplier,
            "dominance_tier": dom_tier,
            "dominance_bonus": dom_bonus,
            "drawdown_from_peak_pct": drawdown_from_peak,
            "distance_from_high_52w_pct": dist_high_52w,
            "max_drawdown_12m_pct": max_dd_12m,
            "dist_sma200_pct": dist_sma200_pct,
            "return_12m_pct": ret_12m,
            "sma_200": sma_200,
            "last_price": last_price,
            "ath": cg_ath,
        },
        "breakdown": {
            "raw_total": raw_sum,
            "inflation_multiplier": inflation_multiplier,
            "final_score": longo_score,
            "threshold_janela_aporte": "> 80",
            "components": components,
        },
        "resumo": resumo,
        "a_favor": a_favor or [f"Avaliação de longo prazo de {entity_label} baseada em Tokenomics, Capitalização e Ciclo."],
        "riscos_premissas": riscos,
        "alertas": [],
        "disclaimer": CRYPTO_METHODOLOGY_BANNER,
    }


def _evaluate_crypto_curto_prazo(
    *,
    ticker: str,
    entity_label: str,
    q: dict[str, Any],
    cg: dict[str, Any],
    ta: dict[str, Any],
) -> dict[str, Any]:
    """Motor Curto Prazo Cripto Rigoroso: exige confluência forte (Preço > EMA 9 > EMA 21 + RSI 55-75) para > 70."""
    ind = _as_dict(q.get("indicators"))
    price = _as_dict(q.get("price"))
    bb = _as_dict(ta.get("bollinger"))

    data_ok = q.get("status", "ok") == "ok" or _to_float(cg.get("current_price") or price.get("last")) is not None
    last_price = _to_float(cg.get("current_price") or price.get("last") or ta.get("last_price"))
    rsi_14 = _to_float(ind.get("rsi_14"))
    ema_9 = _to_float(ind.get("ema_9"))
    ema_21 = _to_float(ind.get("ema_21"))
    sma_20 = _to_float(ind.get("sma_20"))
    recent_high_20d = _to_float(ind.get("recent_high_20d"))
    recent_low_20d = _to_float(ind.get("recent_low_20d"))
    daily_chg = _to_float(cg.get("daily_change_pct") if cg.get("daily_change_pct") is not None else price.get("daily_change_pct"))
    vol_ratio = _to_float(ind.get("volume_ratio_20_60"))
    bb_lower = _to_float(bb.get("lower"))

    components: list[dict[str, Any]] = []
    a_favor: list[str] = []
    riscos: list[str] = [CRYPTO_SHORT_RISK_WARNING, CRYPTO_FLOW_CHECK, CRYPTO_USD_LIQUIDITY_WARNING]

    # ---- PILAR 1: PRICE ACTION (Topos/Fundos & Rompimentos 20d) — 0 a 30 pts ----
    range_pos_pct: float | None = None
    pa_label = "Neutro"
    try:
        if last_price is not None and recent_high_20d is not None and recent_low_20d is not None and recent_high_20d > recent_low_20d:
            range_pos_pct = round(((last_price - recent_low_20d) / max(recent_high_20d - recent_low_20d, 1e-9)) * 100.0, 1)
            if range_pos_pct >= 88.0:
                pa_pts = 30
                pa_label = "Rompimento de Topo 20d"
                pa_reason = f"Price Action forte: cotação ({_fmt_usd(last_price)}) rompendo/pressionando máxima de 20d ({_fmt_usd(recent_high_20d)})."
                a_favor.append(pa_reason)
            elif range_pos_pct >= 65.0:
                pa_pts = 23
                pa_label = "Estrutura Ascendente"
                pa_reason = f"Price Action construtivo ({range_pos_pct:.0f}% do canal 20d entre {_fmt_usd(recent_low_20d)} e {_fmt_usd(recent_high_20d)})."
                a_favor.append("Estrutura de topos e fundos ascendentes preservada no curto prazo.")
            elif range_pos_pct >= 40.0:
                pa_pts = 13
                pa_label = "Consolidação Lateral"
                pa_reason = f"Price Action lateral sem rompimento ({range_pos_pct:.0f}% do range 20d)."
            else:
                pa_pts = 6
                pa_label = "Pressão em Fundo 20d"
                pa_reason = f"Price Action pressionado próximo à mínima de 20d ({_fmt_usd(recent_low_20d)})."
                riscos.insert(0, pa_reason)
        elif last_price is not None and sma_20 is not None and sma_20 > 0:
            above20 = last_price > sma_20
            pa_pts = 18 if above20 else 7
            pa_label = "Acima SMA 20" if above20 else "Abaixo SMA 20"
            pa_reason = f"Referência de curto prazo vs SMA 20 ({_fmt_usd(sma_20)}): {pa_label}."
        else:
            pa_pts = 10 if data_ok else 0
            pa_reason = "Faixa de topos/fundos de 20d indisponível; peso conservador."
    except Exception as exc:
        pa_pts = 8 if data_ok else 0
        pa_reason = f"Fallback seguro em Price Action ({exc.__class__.__name__})."

    components.append(
        {
            "component": "Price Action (Topos/Fundos & Rompimento 20d)",
            "points": pa_pts,
            "max_points": 30,
            "weight_pct": 30,
            "observed_value": f"{pa_label} ({range_pos_pct:.0f}%)" if range_pos_pct is not None else pa_label,
            "reason": pa_reason,
        }
    )

    # ---- PILAR 2: MOMENTO — EMAs RÁPIDAS 9 E 21 — 0 a 35 pts ----
    price_above_ema9 = bool(last_price is not None and ema_9 is not None and last_price > ema_9)
    ema9_above_ema21 = bool(ema_9 is not None and ema_21 is not None and ema_9 > ema_21)
    full_ema_confluence = price_above_ema9 and ema9_above_ema21
    above_ema21 = bool(last_price is not None and ema_21 is not None and last_price > ema_21)
    below_ema21 = bool(last_price is not None and ema_21 is not None and last_price <= ema_21)
    ema_spread_pct = (
        round(((ema_9 - ema_21) / ema_21) * 100.0, 2)
        if ema_9 is not None and ema_21 is not None and ema_21 > 0
        else None
    )

    try:
        if last_price is not None and ema_9 is not None and ema_21 is not None:
            if full_ema_confluence:
                ema_pts = 35 if (ema_spread_pct is not None and ema_spread_pct >= 0.8) else 31
                ema_obs = f"Preço > EMA9 > EMA21 ({ema_spread_pct:+.2f}%)"
                ema_reason = f"Confluência compradora confirmada: Preço ({_fmt_usd(last_price)}) > EMA 9 ({_fmt_usd(ema_9)}) > EMA 21 ({_fmt_usd(ema_21)})."
                a_favor.append(ema_reason)
            elif ema9_above_ema21 and last_price >= ema_21:
                ema_pts = 20
                ema_obs = f"Pullback EMA9/21 ({ema_spread_pct:+.2f}%)"
                ema_reason = f"EMA 9 > EMA 21, mas preço ({_fmt_usd(last_price)}) abaixo da EMA 9 ({_fmt_usd(ema_9)}) — sem confluência completa."
            elif price_above_ema9 and not ema9_above_ema21:
                ema_pts = 14
                ema_obs = f"Sem Cruzamento ({ema_spread_pct:+.2f}%)"
                ema_reason = f"Preço acima da EMA 9, porém EMA 9 ({_fmt_usd(ema_9)}) ainda abaixo da EMA 21 ({_fmt_usd(ema_21)})."
            else:
                ema_pts = 5
                ema_obs = f"EMA9 < EMA21 ({ema_spread_pct:+.2f}%)"
                ema_reason = f"Estrutura baixista nas médias rápidas: Preço ({_fmt_usd(last_price)}) abaixo de EMA 9 ({_fmt_usd(ema_9)}) e EMA 21 ({_fmt_usd(ema_21)})."
                riscos.insert(0, ema_reason)
        elif last_price is not None and ema_21 is not None:
            ema_pts = 16 if above_ema21 else 6
            ema_obs = "Acima EMA21" if above_ema21 else "Abaixo EMA21"
            ema_reason = f"EMA 9 indisponível; impossível confirmar confluência total (EMA 21 em {_fmt_usd(ema_21)})."
        else:
            ema_pts = 10 if data_ok else 0
            ema_obs = "Indisponível"
            ema_reason = "EMAs rápidas (9 e 21) indisponíveis; nota limitada por cautela."
    except Exception as exc:
        ema_pts = 8 if data_ok else 0
        ema_obs = "Fallback"
        ema_reason = f"Fallback seguro em EMAs 9/21 ({exc.__class__.__name__})."

    components.append(
        {
            "component": "Momento — Confluência de EMAs Rápidas (EMA 9 vs. EMA 21)",
            "points": ema_pts,
            "max_points": 35,
            "weight_pct": 35,
            "observed_value": ema_obs,
            "reason": ema_reason,
        }
    )

    # ---- PILAR 3: CURVA SENSÍVEL DE RSI (14) & VOLUME — 0 a 35 pts ----
    has_strong_volume = bool(vol_ratio is not None and vol_ratio >= 1.25)
    rsi_directional_strong = bool(rsi_14 is not None and 55.0 <= rsi_14 <= 75.0)
    rsi_neutral_band = bool(rsi_14 is not None and 45.0 <= rsi_14 < 55.0)
    rsi_extreme_overbought = bool(rsi_14 is not None and rsi_14 > 75.0)

    try:
        if rsi_14 is None:
            rsi_pts = 10 if data_ok else 0
            rsi_txt = "RSI(14) indisponível"
        elif 58.0 <= rsi_14 <= 70.0:
            rsi_pts = 28
            rsi_txt = f"RSI(14) em {rsi_14:.1f} (força direcional clara na faixa ideal 58–70)"
            a_favor.append(f"Força direcional clara no RSI(14) em {rsi_14:.1f}.")
        elif 55.0 <= rsi_14 < 58.0 or 70.0 < rsi_14 <= 75.0:
            rsi_pts = 23
            rsi_txt = f"RSI(14) em {rsi_14:.1f} (força direcional ativa 55–75)"
            if rsi_14 > 70.0:
                riscos.append(f"RSI(14) em {rsi_14:.1f} próximo ao limite superior (75): atenção a liquidações.")
        elif rsi_neutral_band:
            rsi_pts = 8
            rsi_txt = f"RSI(14) neutro em {rsi_14:.1f} (faixa 45–55 sem força direcional clara — nota achatada)"
            riscos.append("RSI em zona neutra (45–55): sem momentum próprio para romper com convicção.")
        elif 35.0 <= rsi_14 < 45.0:
            rsi_pts = 10
            rsi_txt = f"RSI(14) enfraquecido em {rsi_14:.1f} (pressão vendedora predominante)"
        elif rsi_14 < 35.0:
            rsi_pts = 7
            rsi_txt = f"RSI(14) em sobrevenda severa ({rsi_14:.1f} — risco de queda contínua sem pivô)"
            riscos.insert(0, rsi_txt)
        else:
            # RSI > 75 (Sobrecompra extrema)
            if has_strong_volume:
                rsi_pts = 12
                rsi_txt = f"RSI(14) sobrecomprado em {rsi_14:.1f} (> 75) com volume elevado ({vol_ratio:.2f}x) — cautela com realização"
            else:
                rsi_pts = 3
                rsi_txt = f"RSI(14) em sobrecompra extrema ({rsi_14:.1f} > 75) SEM confirmação de volume — alto risco de reversão rápida"
            riscos.insert(0, rsi_txt)

        vol_bonus = 7 if (has_strong_volume and (daily_chg or 0.0) >= 0) else (3 if (vol_ratio is not None and vol_ratio >= 1.05 and (daily_chg or 0.0) > 0) else 0)
        mom_pts = max(0, min(35, rsi_pts + vol_bonus))
        vol_txt = f"volume {vol_ratio:.2f}x" if vol_ratio is not None else "volume sem confirmação"
        mom_reason = f"{rsi_txt}; {vol_txt}; fluxo 24h {f'{daily_chg:+.2f}%' if daily_chg is not None else 'N/A'}."
    except Exception as exc:
        mom_pts = 8 if data_ok else 0
        mom_reason = f"Fallback seguro em RSI/Fluxo ({exc.__class__.__name__})."

    components.append(
        {
            "component": "RSI (14) Direcional (55–75) & Confirmação de Volume",
            "points": mom_pts,
            "max_points": 35,
            "weight_pct": 35,
            "observed_value": f"RSI {rsi_14:.1f}" if rsi_14 is not None else "N/A",
            "reason": mom_reason,
        }
    )

    # ---- REGRA DE CONFLUÊNCIA RIGOROSA (SEPARA FORÇA REAL DE ALTA ARRASTADA PELO MERCADO) ----
    strong_confluence = full_ema_confluence and rsi_directional_strong
    curto_raw = pa_pts + ema_pts + mom_pts

    if not data_ok:
        curto_score = 0
    elif below_ema21 and not ema9_above_ema21:
        curto_score = max(10, min(42, curto_raw))
    elif rsi_extreme_overbought and not has_strong_volume:
        excess = min(15.0, (rsi_14 or 76.0) - 75.0)
        curto_score = max(22, min(42, int(round(42 - excess))))
    elif rsi_extreme_overbought and has_strong_volume:
        curto_score = max(35, min(58, curto_raw))
    elif rsi_neutral_band:
        # RSI 45-55 achata a nota para faixa mediana/baixa (nunca acima de 54)
        curto_score = max(18, min(54, curto_raw))
    elif not strong_confluence:
        # Sem confluência completa (Preço > EMA 9 > EMA 21 + RSI 55-75) NUNCA ultrapassa 68/100 (< 7.0)
        curto_score = max(15, min(68, curto_raw))
    else:
        # Confluência forte confirmada: libera notas > 70 (72 a 96)
        curto_score = max(72, min(96, curto_raw))

    c_st, c_lbl = _status_from_score(curto_score, data_ok)
    conf_tag = "Confluência forte confirmada" if strong_confluence else "Sem confluência plena (teto rigoroso)"
    resumo = (
        f"Curto Prazo Cripto (Confluência EMAs 9/21 + RSI 55–75): nota {curto_score}/100 ({conf_tag}) — "
        f"{pa_label}, RSI(14)={f'{rsi_14:.1f}' if rsi_14 is not None else 'N/A'}, "
        f"EMA 9={_fmt_usd(ema_9)} vs EMA 21={_fmt_usd(ema_21)}. "
        f"{CRYPTO_FLOW_CHECK} {CRYPTO_SHORT_RISK_WARNING}"
    )

    return {
        "horizon": "curto_prazo",
        "horizon_label": "Curto Prazo (Fluxo & Confluência)",
        "scoring_mode": "crypto_isolated_flow_v2",
        "is_technical_long_term": True,
        "score": curto_score,
        "status_atencao": c_st,
        "status_label": c_lbl,
        "formula": CRYPTO_ENGINE_FORMULAS["curto_prazo"],
        "metrics": {
            "rsi_14": rsi_14,
            "ema_9": ema_9,
            "ema_21": ema_21,
            "ema_spread_pct": ema_spread_pct,
            "strong_confluence": strong_confluence,
            "has_strong_volume": has_strong_volume,
            "sma_20": sma_20,
            "recent_high_20d": recent_high_20d,
            "recent_low_20d": recent_low_20d,
            "range_pos_20d_pct": range_pos_pct,
            "bb_lower": bb_lower,
            "daily_change_pct": daily_chg,
        },
        "breakdown": {
            "raw_total": curto_raw,
            "strong_confluence": strong_confluence,
            "final_score": curto_score,
            "threshold_janela_aporte": "> 80",
            "components": components,
        },
        "resumo": resumo,
        "a_favor": a_favor or [f"Monitoramento rigoroso de curto prazo de {entity_label} (EMAs 9/21 + RSI direcional 55–75)."],
        "riscos_premissas": riscos,
        "alertas": [],
        "disclaimer": CRYPTO_METHODOLOGY_BANNER,
    }


def _build_crypto_verdicts(
    *,
    entity_label: str,
    curto: dict[str, Any],
    longo: dict[str, Any],
    sell_signal: dict[str, Any],
) -> dict[str, Any]:
    """Gera vereditos contextuais 100% nativos para Cripto (Curto = Fluxo/Stop; Longo = Tokenomics/DCA)."""
    sc = int(curto.get("score") or 0)
    sl = int(longo.get("score") or 0)
    sv = int(sell_signal.get("sell_score") or 0)
    cm = _as_dict(curto.get("metrics"))
    lm = _as_dict(longo.get("metrics"))

    rsi_val = f"{cm['rsi_14']:.1f}" if cm.get("rsi_14") is not None else "N/A"
    ema9_s = _fmt_usd(cm.get("ema_9"))
    ema21_s = _fmt_usd(cm.get("ema_21"))
    price_s = _fmt_usd(lm.get("last_price"))

    # Curto Prazo
    if (cm.get("rsi_14") is not None and cm["rsi_14"] > 75.0) or sv > 72:
        c_action, c_code, c_tone = "ALERTA DE EXAUSTÃO", "alerta_exaustao_cripto", "red"
        c_msg = (
            f"ALERTA DE EXAUSTÃO. {entity_label} ({price_s}) registra RSI(14) sobrecomprado em {rsi_val} "
            f"com risco elevado de correção rápida e squeeze. Valide Funding Rate, Open Interest, Liquidações e Sentimento "
            f"na CoinGlass/CryptoQuant. Stop-Loss obrigatório, cautela com alavancagem e exposição máxima de 1% a 2% do capital."
        )
    elif sc > 70 and cm.get("strong_confluence"):
        c_action, c_code, c_tone = "CONFLUÊNCIA COMPRADORA", "fluxo_comprador_cripto", "emerald"
        c_msg = (
            f"CONFLUÊNCIA COMPRADORA. {entity_label} ({price_s}) cumpre todos os filtros: Preço > EMA 9 ({ema9_s}) > "
            f"EMA 21 ({ema21_s}) com RSI(14) direcional em {rsi_val} (55–75). Valide Funding Rate, Open Interest, "
            f"Liquidações e Sentimento. Use Stop-Loss obrigatório, cautela com alavancagem e exposição máxima de 1% a 2% do capital."
        )
    elif sc < 45:
        c_action, c_code, c_tone = "CAUTELA / FLUXO FRACO", "fluxo_fraco_cripto", "red"
        c_msg = (
            f"CAUTELA NO CURTO PRAZO. {entity_label} ({price_s}) opera sem tração ou abaixo das EMAs rápidas "
            f"(EMA 9 em {ema9_s} · EMA 21 em {ema21_s}) com RSI(14) em {rsi_val}. Monitore Funding Rate, Open Interest, "
            f"Liquidações e Sentimento antes de buscar reversão. Stop-Loss obrigatório, cautela com alavancagem e máximo de 1% a 2% do capital."
        )
    else:
        c_action, c_code, c_tone = "AGUARDAR CONFLUÊNCIA", "monitorar_fluxo_cripto", "amber"
        c_msg = (
            f"AGUARDAR CONFLUÊNCIA. {entity_label} ({price_s}) ainda não reúne força direcional completa "
            f"(EMA 9 em {ema9_s}, EMA 21 em {ema21_s}, RSI em {rsi_val}). Evite entrar apenas por arrasto do mercado; "
            f"cruze Funding Rate, Open Interest, Liquidações e Sentimento e respeite Stop-Loss obrigatório e 1% a 2% do capital."
        )

    # Longo Prazo
    mcap_s = _fmt_usd(lm.get("market_cap"))
    dd_val = f"{abs(lm['drawdown_from_peak_pct']):.1f}%" if lm.get("drawdown_from_peak_pct") is not None else "N/A"
    circ_s = f"{lm['circulating_pct']:.1f}% do supply em circulação" if lm.get("circulating_pct") is not None else "supply parcial"
    dom_b = int(lm.get("dominance_bonus") or 0)
    dom_note = f" Conta com Prêmio de Dominância (+{dom_b} pts) pela liderança estrutural no ecossistema." if dom_b > 0 else ""
    inf_pen = int(lm.get("inflation_penalty_pts") or 0)
    inf_note = f" Sofreu punição severa de inflação ({inf_pen} pts) pelo baixo percentual de moedas em circulação." if inf_pen < 0 else ""

    if sl >= 78:
        l_action, l_code, l_tone = "ACUMULAÇÃO ESTRUTURAL (DCA)", "acumulacao_cripto_dca", "emerald"
        l_msg = (
            f"ACUMULAÇÃO ESTRUTURAL (DCA). {entity_label} combina Capitalização ({mcap_s}), Tokenomics ({circ_s}) "
            f"e desconto de {dd_val} frente ao ATH acima da SMA 200.{dom_note} Valide manualmente Cronograma de Vesting, "
            f"TVL em DeFi e Atividade de Devs. Atenção a bear markets (quedas de 70%+): prefira aportes fracionados via DCA."
        )
    elif sl < 48:
        l_action, l_code, l_tone = "CAUTELA / RISCO DE DILUIÇÃO", "cautela_ciclo_cripto", "red"
        l_msg = (
            f"CAUTELA DE CICLO. {entity_label} ({mcap_s}, {circ_s}, drawdown de {dd_val} do ATH) mostra "
            f"fraqueza estrutural ou tokenomics inflacionário.{inf_note} Valide manualmente Cronograma de Vesting, "
            f"TVL em DeFi e Atividade de Devs. Em bear markets cripto quedas de 70%+ são comuns; "
            f"caso mantenha tese, restrinja-se a DCA disciplinado."
        )
    else:
        l_action, l_code, l_tone = "ESTUDO / DCA GRADUAL", "dca_gradual_cripto", "sky"
        l_msg = (
            f"ESTUDO / DCA GRADUAL. {entity_label} ({mcap_s}, {circ_s}) negocia a {dd_val} do topo histórico (ATH)."
            f"{dom_note}{inf_note} Valide manualmente Cronograma de Vesting, TVL em DeFi e Atividade de Devs. "
            f"Considerando o risco de bear markets com quedas de 70%+, utilize DCA (Dollar-Cost Averaging) com disciplina."
        )

    return {
        "verdict_curto": {
            "horizon": "curto_prazo",
            "horizon_label": "Curto Prazo",
            "action": c_action,
            "code": c_code,
            "tone": c_tone,
            "verdict": linkify_famous_investors(c_msg),
            "score": sc,
            "is_crypto": True,
            "use_technical_path": True,
            "disclaimer": VERDICT_DISCLAIMER,
        },
        "verdict_medio": None,
        "verdict_longo": {
            "horizon": "longo_prazo",
            "horizon_label": "Longo Prazo",
            "action": l_action,
            "code": l_code,
            "tone": l_tone,
            "verdict": linkify_famous_investors(l_msg),
            "score": sl,
            "is_crypto": True,
            "use_technical_path": True,
            "disclaimer": VERDICT_DISCLAIMER,
        },
    }


def avaliar_cripto(
    *,
    asset_meta: dict[str, Any] | None = None,
    quant_data: dict[str, Any] | None = None,
    coingecko_data: dict[str, Any] | None = None,
    tactical_advice: dict[str, Any] | None = None,
    debug: bool = False,
) -> dict[str, Any]:
    """Pipeline exclusivo e blindado de avaliação de Criptomoedas (Hard Fork Calibrado v2).

    Retorna estrutura compatível com `evaluate_asset_unified()` para garantir paridade 100% idêntica
    entre a listagem do radar (`daily_radar.py`) e a visualização detalhada no modal (`/api/analyze/{ticker}`).
    """
    meta = _as_dict(asset_meta)
    q_clean = _strip_traditional_fundamentals(_as_dict(quant_data))
    ta = _as_dict(tactical_advice)

    ticker = str(meta.get("ticker") or q_clean.get("ticker") or "CRYPTO-USD").strip().upper()
    name = str(meta.get("name") or q_clean.get("name") or ticker).strip()
    entity_label = f"{name} ({ticker})" if name.upper() != ticker else ticker

    # Mescla dados da CoinGecko com blindagem total
    cg = dict(_as_dict(coingecko_data or q_clean.get("coingecko")))
    if cg:
        p_dict = dict(_as_dict(q_clean.get("price")))
        if cg.get("current_price") is not None:
            p_dict["last"] = cg.get("current_price")
        if cg.get("daily_change_pct") is not None:
            p_dict["daily_change_pct"] = cg.get("daily_change_pct")
        if cg.get("ath") is not None:
            p_dict["ath"] = cg.get("ath")
        if cg.get("ath_change_percentage") is not None:
            p_dict["ath_change_percentage"] = cg.get("ath_change_percentage")
        q_clean["price"] = p_dict
        q_clean["coingecko"] = cg

    try:
        curto = _evaluate_crypto_curto_prazo(ticker=ticker, entity_label=entity_label, q=q_clean, cg=cg, ta=ta)
    except Exception as exc:
        curto = {
            "horizon": "curto_prazo",
            "horizon_label": "Curto Prazo (Fluxo & Confluência)",
            "scoring_mode": "crypto_isolated_flow_v2",
            "score": 0,
            "status_atencao": "cautela",
            "status_label": "Cautela",
            "formula": CRYPTO_ENGINE_FORMULAS["curto_prazo"],
            "metrics": {},
            "breakdown": {"raw_total": 0, "final_score": 0, "threshold_janela_aporte": "> 80", "components": []},
            "resumo": f"Fallback seguro no motor cripto de curto prazo ({exc.__class__.__name__}).",
            "a_favor": [],
            "riscos_premissas": [CRYPTO_SHORT_RISK_WARNING, CRYPTO_FLOW_CHECK, CRYPTO_USD_LIQUIDITY_WARNING],
            "alertas": [],
            "disclaimer": CRYPTO_METHODOLOGY_BANNER,
        }

    try:
        longo = _evaluate_crypto_longo_prazo(ticker=ticker, entity_label=entity_label, q=q_clean, cg=cg)
    except Exception as exc:
        longo = {
            "horizon": "longo_prazo",
            "horizon_label": "Longo Prazo (Tokenomics & On-Chain)",
            "scoring_mode": "crypto_isolated_tokenomics_v2",
            "score": 0,
            "status_atencao": "cautela",
            "status_label": "Cautela",
            "formula": CRYPTO_ENGINE_FORMULAS["longo_prazo"],
            "metrics": {},
            "breakdown": {"raw_total": 0, "final_score": 0, "threshold_janela_aporte": "> 80", "components": []},
            "resumo": f"Fallback seguro no motor cripto de longo prazo ({exc.__class__.__name__}).",
            "a_favor": [],
            "riscos_premissas": [CRYPTO_LONG_RISK_WARNING, CRYPTO_ONCHAIN_MANUAL_CHECK, CRYPTO_USD_LIQUIDITY_WARNING],
            "alertas": [],
            "disclaimer": CRYPTO_METHODOLOGY_BANNER,
        }

    try:
        sell_signal = compute_sell_score(quant_data=q_clean)
    except Exception:
        sell_signal = {"sell_score": 0, "status_code": "sem_esgotamento", "status_label": "Sem Esgotamento"}

    contextual_verdicts = _build_crypto_verdicts(
        entity_label=entity_label,
        curto=curto,
        longo=longo,
        sell_signal=sell_signal,
    )
    research_tools = build_crypto_research_links(ticker)

    curto_int = int(round(float(curto.get("score") or 0)))
    longo_int = int(round(float(longo.get("score") or 0)))
    sell_int = int(round(float(sell_signal.get("sell_score") or 0)))
    curto["score"] = curto_int
    longo["score"] = longo_int

    if debug:
        print(
            f"  [CRYPTO-FORK-V2] {ticker:10s} -> "
            f"Curto(Confl.EMA9/21+RSI55-75): {curto_int:3d} | Médio: N/A | "
            f"Longo(Infl+Dom+ATH): {longo_int:3d} | Saída: {sell_int:2d}/100"
        )

    return {
        "horizons": {
            "curto_prazo": curto,
            "medio_prazo": None,
            "longo_prazo": longo,
        },
        "scores_summary": {
            "curto_prazo": curto_int,
            "medio_prazo": None,
            "longo_prazo": longo_int,
            "take_profit": sell_int,
        },
        "is_crypto": True,
        "scoring_engine": "crypto_isolated_hard_fork_v2",
        "use_technical_path": True,
        "long_term_mode": "crypto_isolated_tokenomics_v2",
        "sell_signal": sell_signal,
        "contextual_verdicts": contextual_verdicts,
        "crypto_methodology_warning": CRYPTO_METHODOLOGY_BANNER,
        "crypto_usd_liquidity_warning": CRYPTO_USD_LIQUIDITY_WARNING,
        "crypto_research_links": research_tools,
        "macro_class_sentiment": {
            "asset_class_key": "Crypto",
            "impact": "Motor Cripto Isolado",
            "rationale": "Ativo digital avaliado por pipeline próprio (Tokenomics, Dominância BTC/ETH e Confluência Técnica), sem comparação com S&P 500.",
        },
        "macro_highlights": [],
        "disclaimer": CRYPTO_METHODOLOGY_BANNER,
    }


__all__ = [
    "CRYPTO_USD_LIQUIDITY_WARNING",
    "CRYPTO_CROSS_PLATFORM_GUIDANCE",
    "CRYPTO_ENGINE_FORMULAS",
    "CRYPTO_FLOW_CHECK",
    "CRYPTO_LONG_RISK_WARNING",
    "CRYPTO_METHODOLOGY_BANNER",
    "CRYPTO_ONCHAIN_MANUAL_CHECK",
    "CRYPTO_RESEARCH_CATEGORIES",
    "CRYPTO_RESEARCH_TOOLS_LONG",
    "CRYPTO_RESEARCH_TOOLS_SHORT",
    "CRYPTO_SHORT_RISK_WARNING",
    "avaliar_cripto",
    "build_crypto_research_links",
    "is_crypto",
    "is_crypto_asset",
]
