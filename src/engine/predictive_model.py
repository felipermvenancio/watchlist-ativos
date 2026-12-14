"""Motor Preditivo Ensemble Multivariável — `src/engine/predictive_model.py`.

Pondera 3 pilares quantitativos ortogonais para estimar a expectância preditiva
em horizonte tático (padrão: 15 dias corridos ~ 10,5 pregões), estritamente
subordinado à governança SEC (Regra 'One Never'):

1. Análise Técnica (Peso: 30%):
   - Alinhamento de médias móveis (EMA 9/21, SMA 20/50/200), RSI(14),
     histograma MACD(12, 26, 9) e posição nas Bandas de Bollinger(20, 2.0).
2. Fluxo / Pressão Compradora (Peso: 30%):
   - Variação percentual do Volume médio de 5 pregões contra a média de 30 pregões
     (`(Vol_5d - Vol_30d) / Vol_30d`), combinada à microestrutura direcional de candles.
3. Sentimento de Notícias (Peso: 40%):
   - Inferência NLP financeira (`FinBERT` / classificador léxico bilíngue de contingência)
     sobre manchetes recentes associadas ao ativo.

Integração de Risco:
- Submete todos os insumos à `Guilhotina de Risco` (`RiskManager.evaluate_risk_guillotine`).
- Em caso de ausência de fundamentos ou baixíssima liquidez, aplica veto absoluto
  (`expected_return_pct = '0.00%'`, `confidence_score = '0%'`, `compliance_status = 'Cautela'`).
- Status finais permitidos exclusivamente: `'Alinhamento Técnico'`, `'Monitorar'` ou `'Cautela'`.
"""

from __future__ import annotations

import json
import logging
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.features.nlp_sentiment import analyze_headline_sentiment, fetch_and_score_asset_news
from src.features.technical_math import compute_technical_features
from src.quant_strategist import QuantStrategist, create_yahoo_session
from src.risk_manager import (
    ALLOWED_SEC_STATUSES,
    CONVICTION_DISCLAIMER,
    RiskManager,
    sanitize_sec_payload,
    sanitize_sec_text,
)

logger = logging.getLogger(__name__)
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

WEIGHT_TECHNICAL: float = 0.30
WEIGHT_VOLUME_FLOW: float = 0.30
WEIGHT_NEWS_SENTIMENT: float = 0.40

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def normalize_ticker_symbol(ticker: str) -> str:
    """Normaliza tickers globais dos EUA e cripto (ex: 'AAPL', 'SPY', 'BTC-USD')."""
    raw = str(ticker or "").strip().upper()
    if not raw:
        raise ValueError("Ticker inválido ou vazio.")
    return raw


def _safe_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def _load_cached_asset_snapshot(symbol: str) -> dict[str, Any] | None:
    """Fallback local determinístico em `data/radar_*.json` caso a rede esteja indisponível."""
    data_dir = _PROJECT_ROOT / "data"
    if not data_dir.exists():
        return None

    radar_files = (
        "radar_us.json",
        "radar_us_etfs.json",
        "radar_crypto.json",
        "latest_radar.json",
    )
    sym_upper = symbol.upper()

    for fname in radar_files:
        fpath = data_dir / fname
        if not fpath.exists():
            continue
        try:
            payload = json.loads(fpath.read_text(encoding="utf-8"))
            assets = payload.get("assets") if isinstance(payload, dict) else None
            if not isinstance(assets, list):
                continue
            for entry in assets:
                if not isinstance(entry, dict):
                    continue
                tk = str(entry.get("ticker") or "").upper()
                if tk == sym_upper:
                    return entry
        except Exception:
            continue
    return None


def _fetch_ohlcv_history(symbol: str) -> pd.DataFrame:
    """Obtém série OHLCV recente via yfinance com sessão resiliente."""
    try:
        import yfinance as yf

        sess = create_yahoo_session()
        df = yf.Ticker(symbol, session=sess).history(period="1y", auto_adjust=True)
        if df is not None and not df.empty:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            return df
    except Exception as exc:
        logger.info("[predictive_model] Histórico online indisponível para %s (%s).", symbol, exc)
    return pd.DataFrame()


def _compute_technical_pillar(
    quant_data: dict[str, Any],
    history_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Pilar 1 — Análise Técnica (Peso 30%): retorna sinal em [-1, +1] e score em [0, 100]."""
    price = quant_data.get("price") if isinstance(quant_data.get("price"), dict) else {}
    ind = quant_data.get("indicators") if isinstance(quant_data.get("indicators"), dict) else {}

    last_price = _safe_float(price.get("last"))
    sma_20 = _safe_float(ind.get("sma_20"))
    sma_50 = _safe_float(ind.get("sma_50"))
    sma_200 = _safe_float(ind.get("sma_200"))
    ema_9 = _safe_float(ind.get("ema_9"))
    ema_21 = _safe_float(ind.get("ema_21"))
    rsi_14 = _safe_float(ind.get("rsi_14"))
    macd_hist = _safe_float(ind.get("macd_hist"))
    bb_percent = _safe_float(ind.get("bb_percent"))

    if history_df is not None and not history_df.empty and "Close" in history_df.columns:
        try:
            enriched = compute_technical_features(history_df, inplace=False)
            last_row = enriched.iloc[-1]
            rsi_14 = rsi_14 if rsi_14 is not None else _safe_float(last_row.get("rsi_14"))
            ema_9 = ema_9 if ema_9 is not None else _safe_float(last_row.get("ema_9"))
            ema_21 = ema_21 if ema_21 is not None else _safe_float(last_row.get("ema_21"))
            macd_hist = macd_hist if macd_hist is not None else _safe_float(last_row.get("macd_hist"))
            bb_percent = bb_percent if bb_percent is not None else _safe_float(last_row.get("bb_percent"))
        except Exception:
            pass

    sub_signals: list[tuple[float, float]] = []

    # 1A. Alinhamento de Tendência Curta/Estrutural (peso interno 0.40)
    trend_sig = 0.0
    has_trend = False
    if ema_9 is not None and ema_21 is not None and ema_21 > 0:
        ema_spread = (ema_9 / ema_21) - 1.0
        trend_sig += 0.55 * math.tanh(ema_spread * 28.0)
        has_trend = True
    if last_price is not None and sma_50 is not None and sma_50 > 0:
        if sma_200 is not None and sma_200 > 0:
            if last_price > sma_50 > sma_200:
                trend_sig += 0.45
            elif last_price < sma_50 < sma_200:
                trend_sig -= 0.45
            elif last_price > sma_200:
                trend_sig += 0.18
            else:
                trend_sig -= 0.18
        else:
            trend_sig += 0.35 * math.tanh(((last_price / sma_50) - 1.0) * 12.0)
        has_trend = True
    if has_trend:
        sub_signals.append((max(-1.0, min(1.0, trend_sig)), 0.40))

    # 1B. Oscilador RSI(14) & Posição de Bollinger — Momento vs Assimetria (peso interno 0.35)
    if rsi_14 is not None:
        if 48.0 <= rsi_14 <= 64.0:
            rsi_sig = 0.50  # tração saudável sem sobrecompra
        elif 30.0 <= rsi_14 < 48.0:
            # Região de desconto técnico (assimetria de reversão à média)
            rsi_sig = 0.35 if (sma_200 is None or (last_price or 0) >= sma_200 * 0.90) else 0.15
        elif rsi_14 < 30.0:
            rsi_sig = 0.42  # sobrevenda estatística intensa
        elif 64.0 < rsi_14 < 72.0:
            rsi_sig = 0.05
        else:
            rsi_sig = -0.65  # exaustão estatística >= 72

        if bb_percent is not None:
            if bb_percent < 0.18 and rsi_14 < 42.0:
                rsi_sig = min(1.0, rsi_sig + 0.22)
            elif bb_percent > 0.92 and rsi_14 > 68.0:
                rsi_sig = max(-1.0, rsi_sig - 0.25)
        sub_signals.append((rsi_sig, 0.35))

    # 1C. Histograma MACD / Distância SMA 20 (peso interno 0.25)
    if macd_hist is not None and last_price is not None and last_price > 0:
        macd_norm = macd_hist / last_price
        sub_signals.append((math.tanh(macd_norm * 140.0), 0.25))
    elif last_price is not None and sma_20 is not None and sma_20 > 0:
        dist_20 = (last_price / sma_20) - 1.0
        sub_signals.append((math.tanh(dist_20 * 14.0), 0.25))

    if not sub_signals:
        return {
            "signal": 0.0,
            "score": 50.0,
            "available": False,
            "rsi_14": rsi_14,
            "summary": "Indicadores técnicos neutros por cobertura parcial.",
        }

    total_w = sum(w for _, w in sub_signals)
    signal = sum(val * (w / total_w) for val, w in sub_signals)
    signal = max(-1.0, min(1.0, signal))
    score = round(50.0 + 50.0 * signal, 2)

    return {
        "signal": round(signal, 4),
        "score": score,
        "available": True,
        "rsi_14": rsi_14,
        "ema_9": ema_9,
        "ema_21": ema_21,
        "sma_50": sma_50,
        "sma_200": sma_200,
    }


def _compute_volume_flow_pillar(
    quant_data: dict[str, Any],
    history_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Pilar 2 — Fluxo / Pressão Compradora (Peso 30%): Variação de Volume 5d vs média de 30d."""
    ind = quant_data.get("indicators") if isinstance(quant_data.get("indicators"), dict) else {}
    price = quant_data.get("price") if isinstance(quant_data.get("price"), dict) else {}

    vol_5d = _safe_float(ind.get("avg_volume_5d"))
    vol_30d = _safe_float(ind.get("avg_volume_30d"))
    vol_var_5d_30d_pct = _safe_float(ind.get("volume_change_5d_vs_30d_pct"))
    net_dir_5d: float | None = _safe_float(ind.get("net_order_flow_5d"))

    if history_df is not None and not history_df.empty and "Volume" in history_df.columns:
        vol_series = pd.to_numeric(history_df["Volume"], errors="coerce").dropna().astype(float)
        vol_series = vol_series[vol_series > 0]
        if len(vol_series) >= 5:
            vol_5d = float(vol_series.tail(5).mean())
            vol_30d = float(vol_series.tail(min(30, len(vol_series))).mean())
            if vol_30d > 0:
                vol_var_5d_30d_pct = ((vol_5d - vol_30d) / vol_30d) * 100.0

        if "Close" in history_df.columns and len(history_df) >= 6:
            tail6 = history_df.tail(6).copy()
            c_s = pd.to_numeric(tail6["Close"], errors="coerce").astype(float)
            v_s = pd.to_numeric(tail6["Volume"], errors="coerce").fillna(0.0).astype(float)
            rets = c_s.pct_change().dropna()
            vols5 = v_s.iloc[1:]

            if "High" in tail6.columns and "Low" in tail6.columns:
                h_s = pd.to_numeric(tail6["High"], errors="coerce").astype(float).iloc[1:]
                l_s = pd.to_numeric(tail6["Low"], errors="coerce").astype(float).iloc[1:]
                c5 = c_s.iloc[1:]
                hl_span = (h_s - l_s).replace(0.0, np.nan)
                clv = (((c5 - l_s) - (h_s - c5)) / hl_span).fillna(np.tanh(rets * 45.0))
                bar_dir = 0.55 * clv + 0.45 * np.tanh(rets * 45.0)
            else:
                bar_dir = np.tanh(rets * 45.0)

            tot_v = float(vols5.sum())
            if tot_v > 0:
                net_dir_5d = float((bar_dir * vols5).sum() / tot_v)
            elif not bar_dir.empty:
                net_dir_5d = float(bar_dir.mean())

    # Fallback quando apenas volume_ratio_20_60 e variação recente estão presentes no cache
    if vol_var_5d_30d_pct is None:
        vr_20_60 = _safe_float(ind.get("volume_ratio_20_60"))
        if vr_20_60 is not None:
            vol_var_5d_30d_pct = (vr_20_60 - 1.0) * 100.0

    if net_dir_5d is None:
        daily_chg = _safe_float(price.get("daily_change_pct")) or 0.0
        ret_1m = _safe_float(price.get("return_1m_pct")) or 0.0
        net_dir_5d = math.tanh((daily_chg * 0.65 + (ret_1m / 4.0) * 0.35) / 2.5)

    if vol_var_5d_30d_pct is None:
        return {
            "signal": 0.0,
            "score": 50.0,
            "available": False,
            "volume_5d_avg": vol_5d,
            "volume_30d_avg": vol_30d,
            "volume_change_5d_vs_30d_pct": None,
        }

    # Intensidade da variação de volume 5d vs 30d combinada ao saldo direcional do fluxo
    vol_expansion = math.tanh(vol_var_5d_30d_pct / 35.0)  # [-1, +1]
    dir_bias = max(-1.0, min(1.0, float(net_dir_5d)))

    if vol_var_5d_30d_pct >= 0:
        # Expansão de volume amplifica a direção predominante do fluxo (pressão compradora se dir_bias >= 0)
        direction_sign = 1.0 if dir_bias >= -0.05 else -1.0
        raw_flow = 0.55 * dir_bias + 0.45 * (abs(vol_expansion) * direction_sign)
        raw_flow *= 1.0 + 0.35 * abs(vol_expansion)
    else:
        # Contração de volume amortece a convicção direcional
        damping = max(0.35, 1.0 + 0.45 * vol_expansion)
        raw_flow = dir_bias * damping + 0.15 * vol_expansion

    signal = max(-1.0, min(1.0, raw_flow))
    score = round(50.0 + 50.0 * signal, 2)

    return {
        "signal": round(signal, 4),
        "score": score,
        "available": True,
        "volume_5d_avg": round(vol_5d, 2) if vol_5d is not None else None,
        "volume_30d_avg": round(vol_30d, 2) if vol_30d is not None else None,
        "volume_change_5d_vs_30d_pct": round(vol_var_5d_30d_pct, 2),
        "net_order_flow_5d": round(dir_bias, 4),
    }


def _compute_news_sentiment_pillar(
    symbol: str,
    news_data: dict[str, Any] | None = None,
    cached_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pilar 3 — Sentimento de Notícias (Peso 40%): FinBERT / NLP sobre manchetes recentes."""
    ndata = news_data
    if not isinstance(ndata, dict):
        try:
            ndata = fetch_and_score_asset_news(symbol, limit=5)
        except Exception as exc:
            logger.info("[predictive_model] Coleta de notícias indisponível para %s (%s).", symbol, exc)
            ndata = None

    headlines = (ndata or {}).get("headlines") if isinstance(ndata, dict) else None

    # Fallback para manchetes salvas no snapshot local caso offline
    if not headlines and isinstance(cached_snapshot, dict):
        risk_cached = cached_snapshot.get("risk") if isinstance(cached_snapshot.get("risk"), dict) else {}
        macro_hl = risk_cached.get("macro_highlights")
        if isinstance(macro_hl, list) and macro_hl:
            synthesized: list[dict[str, Any]] = []
            for item in macro_hl[:5]:
                title = str((item or {}).get("title") or "").strip()
                if not title:
                    continue
                res = analyze_headline_sentiment(title)
                synthesized.append(
                    {
                        "title": title,
                        "sentiment_code": str(res.get("sentiment") or "Neutro").lower(),
                        "confidence": res.get("confidence", 0.5),
                        "scores": res.get("scores", {}),
                    }
                )
            headlines = synthesized

    if not isinstance(headlines, list) or len(headlines) == 0:
        # Verifica se há sentimento macro setorial no snapshot local
        if isinstance(cached_snapshot, dict):
            macro_sent = (
                (cached_snapshot.get("risk") or {}).get("macro_class_sentiment")
                if isinstance(cached_snapshot.get("risk"), dict)
                else None
            )
            if isinstance(macro_sent, dict):
                imp = str(macro_sent.get("impact") or "Neutro")
                fb_sig = 0.28 if imp == "Positivo" else (-0.28 if imp == "Negativo" else 0.0)
                return {
                    "signal": fb_sig,
                    "score": round(50.0 + 50.0 * fb_sig, 2),
                    "available": imp != "Neutro",
                    "headline_count": 0,
                    "predominant_sentiment": imp,
                }
        return {
            "signal": 0.0,
            "score": 50.0,
            "available": False,
            "headline_count": 0,
            "predominant_sentiment": "Neutro",
        }

    polarities: list[float] = []
    for h in headlines:
        if not isinstance(h, dict):
            continue
        scores_map = h.get("scores") if isinstance(h.get("scores"), dict) else {}
        p_pos = _safe_float(scores_map.get("Positivo"))
        p_neg = _safe_float(scores_map.get("Negativo"))
        if p_pos is not None and p_neg is not None:
            polarities.append(p_pos - p_neg)
            continue

        code = str(h.get("sentiment_code") or h.get("sentiment") or "neutro").lower()
        conf = _safe_float(h.get("confidence"))
        if conf is None:
            pct = _safe_float(h.get("confidence_pct"))
            conf = (pct / 100.0) if pct is not None else 0.65
        conf = max(0.0, min(1.0, conf))

        if code.startswith("pos"):
            polarities.append(conf)
        elif code.startswith("neg"):
            polarities.append(-conf)
        else:
            polarities.append(0.0)

    if not polarities:
        return {
            "signal": 0.0,
            "score": 50.0,
            "available": False,
            "headline_count": 0,
            "predominant_sentiment": "Neutro",
        }

    coverage_factor = min(1.0, len(polarities) / 3.0)
    mean_pol = sum(polarities) / len(polarities)
    # Escala suave para refletir polaridade líquida das manchetes em [-1, +1]
    signal = max(-1.0, min(1.0, math.tanh(mean_pol * 1.65) * coverage_factor))
    score = round(50.0 + 50.0 * signal, 2)

    predominant = "Positivo" if signal > 0.12 else ("Negativo" if signal < -0.12 else "Neutro")
    return {
        "signal": round(signal, 4),
        "score": score,
        "available": True,
        "headline_count": len(polarities),
        "predominant_sentiment": predominant,
    }


def _select_driving_factor(
    tech_sig: float,
    flow_sig: float,
    news_sig: float,
    ensemble_sig: float,
) -> str:
    """Identifica o vetor dominante da projeção com terminologia estritamente neutra SEC."""
    contributions = {
        "tech": WEIGHT_TECHNICAL * tech_sig,
        "flow": WEIGHT_VOLUME_FLOW * flow_sig,
        "news": WEIGHT_NEWS_SENTIMENT * news_sig,
    }

    # Prioriza os pilares alinhados ao sinal líquido do ensemble; se nulo, usa maior magnitude absoluta
    if abs(ensemble_sig) >= 0.03:
        aligned = {
            k: abs(v)
            for k, v in contributions.items()
            if (v >= 0 and ensemble_sig >= 0) or (v < 0 and ensemble_sig < 0)
        }
        dominant_key = max(aligned, key=aligned.get) if aligned else max(contributions, key=lambda k: abs(contributions[k]))
    else:
        dominant_key = max(contributions, key=lambda k: abs(contributions[k]))

    if dominant_key == "flow":
        return "Pressão compradora" if flow_sig >= 0 else "Retração de fluxo financeiro"
    if dominant_key == "tech":
        return "Alinhamento de indicadores técnicos" if tech_sig >= 0 else "Desaceleração técnica"
    if dominant_key == "news":
        return "Sentimento positivo de notícias" if news_sig >= 0 else "Cautela no noticiário"
    return "Equilíbrio técnico e de fluxo"


def calculate_future_projection(
    ticker: str,
    *,
    timeframe_days: int = 15,
    quant_data: dict[str, Any] | None = None,
    news_data: dict[str, Any] | None = None,
    history_df: pd.DataFrame | None = None,
    asset_meta: dict[str, Any] | None = None,
    include_details: bool = False,
) -> dict[str, Any]:
    """Calcula a expectância preditiva multivariável de um ativo sob conformidade SEC.

    Ponderação oficial do Ensemble:
    - Análise Técnica: 30%
    - Fluxo / Pressão Compradora (Volume 5d vs média de 30d): 30%
    - Sentimento de Notícias: 40%

    Args:
        ticker: Código do ativo (ex: `'AAPL'`, `'NVDA'`, `'SPY'`, `'BTC-USD'`).
        timeframe_days: Janela preditiva em dias corridos (padrão: 15 dias).
        quant_data: Dicionário pré-calculado opcional do `QuantStrategist` (útil em simulações/testes).
        news_data: Dicionário opcional de sentimento de manchetes (`fetch_and_score_asset_news`).
        history_df: DataFrame OHLCV opcional para cálculo direto de indicadores e volume 5d vs 30d.
        asset_meta: Metadados complementares opcionais do ativo (ex: liquidez diária).
        include_details: Se `False` (padrão), retorna exatamente o dicionário preditivo enxuto;
            se `True`, anexa o bloco `details` com auditoria completa dos pilares e da Guilhotina de Risco.

    Returns:
        Dicionário preditivo no formato:
        `{'expected_return_pct': '+3.45%', 'confidence_score': '72%', 'timeframe': '15 dias',
          'driving_factor': 'Pressão compradora', 'compliance_status': 'Alinhamento Técnico'}`
    """
    horizon_days = max(1, int(timeframe_days))
    timeframe_str = f"{horizon_days} dias"
    symbol = normalize_ticker_symbol(ticker)

    cached_snapshot = _load_cached_asset_snapshot(symbol) if quant_data is None else None
    hist = history_df if (isinstance(history_df, pd.DataFrame) and not history_df.empty) else None

    if quant_data is None:
        online_available = True
        if hist is None:
            hist = _fetch_ohlcv_history(symbol)
            if hist.empty:
                online_available = False

        if not online_available and isinstance(cached_snapshot, dict) and isinstance(cached_snapshot.get("quant"), dict):
            q_resolved = dict(cached_snapshot["quant"])
        else:
            strategist = QuantStrategist(history_period="1y")
            q_live = strategist.analyze_asset(symbol, preloaded_history=hist if not hist.empty else None)
            if q_live.get("status") == "ok":
                q_resolved = q_live
            elif isinstance(cached_snapshot, dict) and isinstance(cached_snapshot.get("quant"), dict):
                q_resolved = dict(cached_snapshot["quant"])
            else:
                q_resolved = q_live
    else:
        online_available = True
        q_resolved = dict(quant_data)

    meta_resolved: dict[str, Any] = dict(asset_meta or {})
    if isinstance(cached_snapshot, dict):
        for mk in ("avg_daily_volume_usd", "market", "currency", "asset_class", "sector"):
            if meta_resolved.get(mk) is None and cached_snapshot.get(mk) is not None:
                meta_resolved[mk] = cached_snapshot[mk]
    meta_resolved.setdefault("ticker", symbol)

    risk_mgr = RiskManager()
    risk_eval = risk_mgr.evaluate_asset(
        asset_meta=meta_resolved,
        quant_data=q_resolved,
        debug=False,
    )
    guillotine = risk_eval.get("risk_guillotine") or {"triggered": False, "reasons": []}

    # Veto Absoluto da Guilhotina de Risco (falta de fundamentos ou baixíssima liquidez)
    if guillotine.get("triggered"):
        veto_output: dict[str, Any] = {
            "expected_return_pct": "0.00%",
            "confidence_score": "0%",
            "timeframe": timeframe_str,
            "driving_factor": sanitize_sec_text("Restrição de dados ou liquidez"),
            "compliance_status": "Cautela",
        }
        if include_details:
            veto_output["details"] = sanitize_sec_payload(
                {
                    "ticker_resolved": symbol,
                    "weights": {
                        "analise_tecnica": WEIGHT_TECHNICAL,
                        "fluxo_pressao_compradora": WEIGHT_VOLUME_FLOW,
                        "sentimento_noticias": WEIGHT_NEWS_SENTIMENT,
                    },
                    "risk_guillotine": guillotine,
                    "risk_evaluation": risk_eval,
                    "compliance_disclaimer": CONVICTION_DISCLAIMER,
                }
            )
        return veto_output

    # Cálculo dos 3 pilares do Ensemble (30% Técnica / 30% Fluxo 5d vs 30d / 40% Sentimento)
    effective_news = news_data
    if effective_news is None and not online_available:
        effective_news = {"status": "offline_cached", "headlines": []}
    tech_pillar = _compute_technical_pillar(q_resolved, history_df=hist)
    flow_pillar = _compute_volume_flow_pillar(q_resolved, history_df=hist)
    news_pillar = _compute_news_sentiment_pillar(symbol, news_data=effective_news, cached_snapshot=cached_snapshot)

    s_tech = float(tech_pillar["signal"])
    s_flow = float(flow_pillar["signal"])
    s_news = float(news_pillar["signal"])

    ensemble_signal = (
        WEIGHT_TECHNICAL * s_tech
        + WEIGHT_VOLUME_FLOW * s_flow
        + WEIGHT_NEWS_SENTIMENT * s_news
    )
    ensemble_signal = max(-1.0, min(1.0, ensemble_signal))
    ensemble_score = round(50.0 + 50.0 * ensemble_signal, 2)

    # Expectância percentual escalada pela volatilidade histórica do ativo na janela temporal
    ind = q_resolved.get("indicators") if isinstance(q_resolved.get("indicators"), dict) else {}
    vol_ann_pct = (
        _safe_float(ind.get("volatility_21d_pct"))
        or _safe_float(ind.get("volatility_annualized_pct"))
        or 28.0
    )
    vol_ann_clamped = max(10.0, min(85.0, vol_ann_pct))
    horizon_sigma_pct = vol_ann_clamped * math.sqrt(horizon_days / 365.0)
    expected_ret = max(-18.0, min(18.0, ensemble_signal * horizon_sigma_pct * 0.90))

    if abs(expected_ret) < 0.005:
        expected_ret_str = "0.00%"
    else:
        expected_ret_str = f"{expected_ret:+.2f}%"

    # Grau de confiança: convergência direcional entre os 3 pilares + intensidade + cobertura de dados
    signals_vec = np.array([s_tech, s_flow, s_news], dtype=float)
    dispersion = float(np.std(signals_vec))  # 0 = convergência perfeita; ~0.9 = divergência forte
    agreement = max(0.0, 1.0 - (dispersion / 0.95))
    availability_ratio = (
        (0.30 if tech_pillar["available"] else 0.0)
        + (0.30 if flow_pillar["available"] else 0.0)
        + (0.40 if news_pillar["available"] else 0.0)
    )
    vol_penalty = max(0.0, (vol_ann_clamped - 38.0) * 0.25)

    raw_confidence = (
        34.0
        + 26.0 * agreement
        + 22.0 * abs(ensemble_signal)
        + 14.0 * availability_ratio
        - vol_penalty
    )
    confidence_int = int(round(max(25.0, min(92.0, raw_confidence))))
    confidence_str = f"{confidence_int}%"

    driving_factor = sanitize_sec_text(
        _select_driving_factor(s_tech, s_flow, s_news, ensemble_signal)
    )

    # Determinação estrita do status de conformidade SEC ('Alinhamento Técnico', 'Monitorar' ou 'Cautela')
    risk_status_sec = str(risk_eval.get("compliance_status") or "Monitorar")
    if risk_status_sec == "Cautela" or ensemble_score < 45.0 or expected_ret <= -1.25:
        compliance_status = "Cautela"
    elif ensemble_score >= 62.0 and expected_ret >= 0.75:
        compliance_status = "Alinhamento Técnico"
    else:
        compliance_status = "Monitorar"

    if compliance_status not in ALLOWED_SEC_STATUSES:
        compliance_status = "Monitorar"

    output: dict[str, Any] = {
        "expected_return_pct": expected_ret_str,
        "confidence_score": confidence_str,
        "timeframe": timeframe_str,
        "driving_factor": driving_factor,
        "compliance_status": compliance_status,
    }

    if include_details:
        output["details"] = sanitize_sec_payload(
            {
                "ticker_resolved": symbol,
                "weights": {
                    "analise_tecnica": WEIGHT_TECHNICAL,
                    "fluxo_pressao_compradora": WEIGHT_VOLUME_FLOW,
                    "sentimento_noticias": WEIGHT_NEWS_SENTIMENT,
                },
                "pillars": {
                    "analise_tecnica": tech_pillar,
                    "fluxo_pressao_compradora": flow_pillar,
                    "sentimento_noticias": news_pillar,
                },
                "ensemble_signal": round(ensemble_signal, 4),
                "ensemble_score": ensemble_score,
                "horizon_volatility_pct": round(horizon_sigma_pct, 2),
                "risk_guillotine": guillotine,
                "risk_status_multi_horizon": risk_status_sec,
                "compliance_disclaimer": CONVICTION_DISCLAIMER,
            }
        )

    return output


__all__ = [
    "WEIGHT_NEWS_SENTIMENT",
    "WEIGHT_TECHNICAL",
    "WEIGHT_VOLUME_FLOW",
    "calculate_future_projection",
    "normalize_ticker_symbol",
]
