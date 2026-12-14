"""Motor Preditivo de Séries Temporais (`statsmodels` ARIMA / `prophet`) — Fase 3.

Recebe o histórico de preços de qualquer ativo (DataFrame OHLCV, Series ou payload do oráculo
`global_oracles`), treina um modelo de séries temporais e projeta a tendência
estatística para os próximos 7 dias com intervalo de confiança de 95%.

Governança ("One Never"):
- Projeção estritamente estatística/educacional; nunca constitui promessa de rentabilidade ou recomendação.
"""

from __future__ import annotations

import logging
import math
import warnings
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

FORECAST_DISCLAIMER = (
    "Projeção estatística de séries temporais com finalidade exclusivamente educacional. "
    "Modelos matemáticos extrapolam padrões passados e não garantem retornos futuros."
)


def _clean_float(val: Any, decimals: int = 4) -> float | None:
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, decimals)
    except Exception:
        return None


def extract_close_series(price_history: Any) -> pd.Series:
    """Converte flexivelmente DataFrame, Series, lista de candles ou dict de oráculo em `pd.Series` temporal."""
    if price_history is None:
        return pd.Series(dtype=float)

    if isinstance(price_history, dict):
        records = price_history.get("price_history") or price_history.get("ohlcv")
        if records is not None:
            return extract_close_series(records)
        return pd.Series(dtype=float)

    if isinstance(price_history, pd.Series):
        s = pd.to_numeric(price_history, errors="coerce").dropna()
        s.index = pd.to_datetime(s.index, errors="coerce").tz_localize(None)
        s = s[~s.index.isna()]
        return s[s > 0].sort_index()

    if isinstance(price_history, list):
        if not price_history:
            return pd.Series(dtype=float)
        df_from_list = pd.DataFrame(price_history)
        return extract_close_series(df_from_list)

    if isinstance(price_history, pd.DataFrame):
        if price_history.empty:
            return pd.Series(dtype=float)
        work = price_history.copy()
        date_col = next((c for c in ("date", "Date", "datetime", "Datetime", "ds") if c in work.columns), None)
        if date_col is not None:
            work.index = pd.to_datetime(work[date_col], errors="coerce")
        else:
            work.index = pd.to_datetime(work.index, errors="coerce")
        if getattr(work.index, "tz", None) is not None:
            work.index = work.index.tz_localize(None)
        work = work[~work.index.isna()]

        close_col = next(
            (c for c in ("adjusted_close", "Adjusted_Close", "Adj Close", "Close", "close", "y") if c in work.columns),
            None,
        )
        if close_col is None:
            raise KeyError("Histórico não contém coluna de preço ('Close', 'close' ou 'adjusted_close').")

        s = pd.to_numeric(work[close_col], errors="coerce").dropna()
        s = s[s > 0]
        s = s[~s.index.duplicated(keep="last")].sort_index()
        return s

    raise TypeError("Formato de `price_history` não suportado. Envie DataFrame, Series, list[dict] ou dict de oráculo.")


CAP_MAX_UPSIDE_PCT = 0.15      # teto = preço atual + 15% (ou máxima recente, o que for menor)
CAP_MIN_HEADROOM_PCT = 0.02    # garante folga mínima acima do preço atual (evita cap == preço)
FLOOR_LOOKBACK_SESSIONS = 126  # ~6 meses de pregões para o suporte
RECENT_HIGH_SESSIONS = 252     # máxima recente = últimos ~12 meses


def compute_logistic_bounds(series: pd.Series) -> tuple[float, float]:
    """Calcula `(cap, floor)` conservadores para o crescimento logístico do Prophet.

    - `cap`  = min(preço atual × 1.15, máxima dos últimos ~12 meses), com folga mínima de +2% sobre o preço atual.
    - `floor`= suporte dos últimos 6 meses (mínima de fechamento), no máximo −2% abaixo do preço atual.
    """
    last = float(series.iloc[-1])
    recent_high = float(series.tail(RECENT_HIGH_SESSIONS).max())
    cap = min(last * (1.0 + CAP_MAX_UPSIDE_PCT), recent_high)
    cap = max(cap, last * (1.0 + CAP_MIN_HEADROOM_PCT))

    support = float(series.tail(FLOOR_LOOKBACK_SESSIONS).min())
    floor = min(support, last * (1.0 - CAP_MIN_HEADROOM_PCT))
    floor = max(floor, last * 0.05, 1e-6)
    if floor >= cap:
        floor = cap * 0.9
    return cap, floor


def _fit_prophet_7d(
    series: pd.Series,
    horizon_days: int,
    cap: float,
    floor: float,
) -> tuple[list[dict[str, Any]], str] | None:
    """Treina `Prophet` com `growth='logistic'` limitado por `cap` (teto) e `floor` (piso) dinâmicos."""
    try:
        from prophet import Prophet  # type: ignore[import-not-found]
    except ImportError:
        return None

    try:
        # Em cada linha histórica, cap/floor nunca ficam dentro do intervalo observado (exigência do ajuste logístico)
        hist_cap = max(cap, float(series.max()) * 1.001)
        hist_floor = min(floor, float(series.min()) * 0.999)
        df_p = pd.DataFrame(
            {
                "ds": series.index,
                "y": series.values.astype(float),
                "cap": hist_cap,
                "floor": hist_floor,
            }
        )
        model = Prophet(
            growth="logistic",
            daily_seasonality=False,
            weekly_seasonality=True,
            yearly_seasonality=len(df_p) >= 252,
            interval_width=0.95,
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model.fit(df_p)
            future = model.make_future_dataframe(periods=horizon_days, freq="B")
            # Datas futuras usam o teto/piso conservadores; histórico mantém os limites do ajuste
            is_future = future["ds"] > series.index[-1]
            future["cap"] = np.where(is_future, cap, hist_cap)
            future["floor"] = np.where(is_future, floor, hist_floor)
            fcst = model.predict(future).tail(horizon_days)

        points: list[dict[str, Any]] = []
        for _, row in fcst.iterrows():
            yhat = min(cap, max(floor, float(row["yhat"])))
            low = min(yhat, max(floor, float(row["yhat_lower"])))
            high = min(cap, max(yhat, float(row["yhat_upper"])))
            points.append(
                {
                    "date": pd.Timestamp(row["ds"]).strftime("%Y-%m-%d"),
                    "predicted_price": _clean_float(yhat, 4),
                    "lower_ci_95": _clean_float(low, 4),
                    "upper_ci_95": _clean_float(high, 4),
                }
            )
        return points, "Prophet (logistic)"
    except Exception as exc:
        logger.warning("[forecaster] Falha ao treinar Prophet (%s); alternando para statsmodels ARIMA.", exc)
        return None


def _fit_statsmodels_arima_7d(series: pd.Series, horizon_days: int) -> tuple[list[dict[str, Any]], str]:
    """Treina `ARIMA` (em log-preços) via `statsmodels` com fallback para suavização exponencial de Holt."""
    from statsmodels.tsa.arima.model import ARIMA
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    # Limita janela de treino aos últimos ~504 pregões (2 anos úteis) para capturar o regime recente com agilidade
    train_s = series.tail(504)
    log_prices = np.log(train_s.values.astype(float))
    future_dates = pd.bdate_range(start=train_s.index[-1] + pd.Timedelta(days=1), periods=horizon_days)

    for order in ((1, 1, 1), (1, 1, 0), (0, 1, 1)):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                res = ARIMA(
                    log_prices,
                    order=order,
                    trend="t",
                    enforce_stationarity=False,
                    enforce_invertibility=False,
                ).fit()
                fc = res.get_forecast(steps=horizon_days)
                mean_log = np.asarray(fc.predicted_mean, dtype=float)
                ci_log = np.asarray(fc.conf_int(alpha=0.05), dtype=float)

            if np.isnan(mean_log).any():
                continue

            points: list[dict[str, Any]] = []
            for idx_step, f_dt in enumerate(future_dates):
                pred_px = float(np.exp(mean_log[idx_step]))
                low_px = float(np.exp(ci_log[idx_step, 0]))
                high_px = float(np.exp(ci_log[idx_step, 1]))
                points.append(
                    {
                        "date": f_dt.strftime("%Y-%m-%d"),
                        "predicted_price": _clean_float(pred_px, 4),
                        "lower_ci_95": _clean_float(min(low_px, pred_px), 4),
                        "upper_ci_95": _clean_float(max(high_px, pred_px), 4),
                    }
                )
            return points, f"statsmodels ARIMA{order}"
        except Exception as exc_arima:
            logger.debug("[forecaster] Ordem ARIMA%s não convergiu: %s", order, exc_arima)

    # Fallback determinístico em statsmodels: Holt Linear Trend
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        holt = ExponentialSmoothing(train_s.values.astype(float), trend="add", initialization_method="estimated").fit()
        preds = np.asarray(holt.forecast(horizon_days), dtype=float)

    resid_std = float(np.nanstd(train_s.pct_change().dropna()) * float(train_s.iloc[-1]))
    points_holt: list[dict[str, Any]] = []
    for i, f_dt in enumerate(future_dates):
        band = 1.96 * resid_std * math.sqrt(i + 1)
        px = max(0.0, float(preds[i]))
        points_holt.append(
            {
                "date": f_dt.strftime("%Y-%m-%d"),
                "predicted_price": _clean_float(px, 4),
                "lower_ci_95": _clean_float(max(0.0, px - band), 4),
                "upper_ci_95": _clean_float(px + band, 4),
            }
        )
    return points_holt, "statsmodels HoltLinearTrend"


def forecast_price_horizon(
    price_history: Any,
    horizon_days: int = 7,
    engine: str = "auto",
) -> dict[str, Any]:
    """Treina modelo de séries temporais sobre o histórico de preços e projeta os próximos `horizon_days` (padrão: 7 dias).

    Args:
        price_history: Histórico de preços (`DataFrame`, `Series`, `list[dict]` ou retorno dos oráculos).
        horizon_days: Horizonte futuro em dias úteis/passos (padrão: 7).
        engine: `'auto'` (tenta `prophet` se instalado, senão `statsmodels` ARIMA), `'statsmodels'` ou `'prophet'`.

    Returns:
        Dicionário estruturado com `status`, `trend_direction`, `expected_change_pct`,
        `target_price_end`, `forecast` (lista diária com IC 95%) e `disclaimer`.
    """
    steps = max(1, min(30, int(horizon_days)))
    try:
        series = extract_close_series(price_history)
    except Exception as exc:
        logger.error("[forecaster] Erro ao ler histórico de preços: %s", exc)
        return {
            "status": "error",
            "message": f"Histórico de preços inválido ({exc}).",
            "horizon_days": steps,
            "forecast": [],
            "disclaimer": FORECAST_DISCLAIMER,
        }

    if len(series) < 30:
        logger.warning("[forecaster] Amostra insuficiente (%s observações; mínimo recomendado: 30).", len(series))
        return {
            "status": "insufficient_data",
            "message": f"Histórico insuficiente ({len(series)} pregões; necessário pelo menos 30).",
            "observations": len(series),
            "horizon_days": steps,
            "forecast": [],
            "disclaimer": FORECAST_DISCLAIMER,
        }

    try:
        chosen = str(engine or "auto").strip().lower()
        forecast_points: list[dict[str, Any]] | None = None
        model_used = ""

        cap_px, floor_px = compute_logistic_bounds(series)

        if chosen in ("auto", "prophet"):
            prop_res = _fit_prophet_7d(series, steps, cap_px, floor_px)
            if prop_res is not None:
                forecast_points, model_used = prop_res

        if forecast_points is None:
            forecast_points, model_used = _fit_statsmodels_arima_7d(series, steps)
            # Mesma blindagem conservadora do Prophet logístico: nunca projeta acima do teto nem abaixo do piso
            for pt in forecast_points:
                pred = min(cap_px, max(floor_px, float(pt["predicted_price"])))
                pt["predicted_price"] = _clean_float(pred, 4)
                pt["lower_ci_95"] = _clean_float(min(pred, max(floor_px, float(pt["lower_ci_95"]))), 4)
                pt["upper_ci_95"] = _clean_float(min(cap_px, max(pred, float(pt["upper_ci_95"]))), 4)

        last_price = float(series.iloc[-1])
        end_pred = float(forecast_points[-1]["predicted_price"])
        end_low = float(forecast_points[-1]["lower_ci_95"])
        expected_chg_pct = ((end_pred - last_price) / last_price) * 100.0 if last_price > 0 else 0.0
        conservative_chg_pct = ((end_low - last_price) / last_price) * 100.0 if last_price > 0 else 0.0

        # `yhat_lower` (cenário conservador) é o valor prioritário de exibição; `yhat` fica como referência central
        for pt in forecast_points:
            pt["conservative_price"] = pt["lower_ci_95"]
            pt["yhat_lower"] = pt["lower_ci_95"]
            pt["yhat"] = pt["predicted_price"]
            pt["yhat_upper"] = pt["upper_ci_95"]

        # Classificação objetiva da tendência projetada (mantém a média; o cenário conservador é exposto à parte)
        if expected_chg_pct >= 1.0:
            trend = "Tendência de Alta"
            trend_code = "alta"
        elif expected_chg_pct <= -1.0:
            trend = "Tendência de Baixa"
            trend_code = "baixa"
        else:
            trend = "Lateral / Neutro"
            trend_code = "neutro"

        return {
            "status": "ok",
            "model": model_used,
            "observations_used": int(min(len(series), 504)),
            "last_observed_date": series.index[-1].strftime("%Y-%m-%d"),
            "last_price": _clean_float(last_price, 4),
            "horizon_days": steps,
            "display_price_end": _clean_float(end_low, 4),
            "display_change_pct": _clean_float(conservative_chg_pct, 2),
            "display_scenario": "conservador (yhat_lower)",
            "conservative_target_price_end": _clean_float(end_low, 4),
            "conservative_change_pct": _clean_float(conservative_chg_pct, 2),
            "target_price_end": _clean_float(end_pred, 4),
            "lower_ci_95_end": forecast_points[-1]["lower_ci_95"],
            "upper_ci_95_end": forecast_points[-1]["upper_ci_95"],
            "expected_change_pct": _clean_float(expected_chg_pct, 2),
            "bounds": {
                "growth": "logistic",
                "cap": _clean_float(cap_px, 4),
                "floor": _clean_float(floor_px, 4),
                "cap_rule": "min(preço atual +15%, máxima de ~12 meses)",
                "floor_rule": "suporte (mínima de fechamento) dos últimos 6 meses",
            },
            "trend_direction": trend,
            "trend_code": trend_code,
            "forecast": forecast_points,
            "disclaimer": FORECAST_DISCLAIMER,
        }
    except Exception as exc:
        logger.exception("[forecaster] Erro ao projetar série temporal: %s", exc)
        return {
            "status": "error",
            "message": f"Falha ao executar projeção estatística ({exc.__class__.__name__}).",
            "horizon_days": steps,
            "forecast": [],
            "disclaimer": FORECAST_DISCLAIMER,
        }


def _norm_cdf(x: float) -> float:
    """Função distribuição acumulada da Normal Padrão N(0,1) via `math.erf`."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def forecast_asset_trend_probabilistic(
    ticker_or_history: str | Any,
    horizon_days: int = 10,
    lookback_years: int = 2,
    engine: str = "auto",
) -> dict[str, Any]:
    r"""Treina modelo `prophet` ou `statsmodels` ARIMA com os últimos 2 anos e projeta tendência de 7 a 15 dias.

    Calcula probabilidades direcionais calibradas (`Alta`, `Baixa`, `Lateral`) a partir da relação entre
    o retorno esperado no horizonte e a dispersão histórica escalada por $\sqrt{h}$, alimentando a seção
    `ML - Probabilístico` do modal de análise completa.
    """
    steps = max(7, min(15, int(horizon_days)))
    years = max(1, min(5, int(lookback_years)))
    ticker_label: str | None = None

    try:
        if isinstance(ticker_or_history, str):
            ticker_label = ticker_or_history.strip().upper()
            import yfinance as yf

            hist_df = yf.Ticker(ticker_label).history(period=f"{years}y", interval="1d", auto_adjust=True)
            if hist_df is None or hist_df.empty:
                return {
                    "status": "error",
                    "ticker": ticker_label,
                    "error": f"Sem histórico de preços nos últimos {years} anos para {ticker_label}.",
                    "disclaimer": FORECAST_DISCLAIMER,
                }
            if isinstance(hist_df.columns, pd.MultiIndex):
                hist_df.columns = hist_df.columns.get_level_values(0)
            series = extract_close_series(hist_df)
        else:
            series = extract_close_series(ticker_or_history)
    except Exception as exc:
        logger.error("[forecaster] Erro ao obter série de 2 anos para projeção probabilística: %s", exc)
        return {
            "status": "error",
            "ticker": ticker_label,
            "error": f"Falha ao carregar histórico de preços ({exc.__class__.__name__}).",
            "disclaimer": FORECAST_DISCLAIMER,
        }

    # Restringe aos últimos `years * 252` pregões (~2 anos)
    series_2y = series.tail(years * 252)
    base = forecast_price_horizon(series_2y, horizon_days=steps, engine=engine)
    if base.get("status") != "ok":
        return {
            "status": "error",
            "ticker": ticker_label,
            "error": base.get("message") or "Não foi possível treinar o modelo preditivo.",
            "disclaimer": FORECAST_DISCLAIMER,
        }

    # Probabilidades direcionais derivadas da distribuição de retornos em `steps` pregões
    log_rets = np.log(series_2y / series_2y.shift(1)).dropna()
    daily_vol = float(log_rets.std()) if len(log_rets) >= 20 else 0.018
    horizon_sigma = max(1e-4, daily_vol * math.sqrt(steps))

    last_px = float(base["last_price"])
    target_px = float(base["target_price_end"])
    mu_h = math.log(target_px / last_px) if (last_px > 0 and target_px > 0) else 0.0

    # Banda morta neutra: +/- 0.35 * sigma_horizonte (separa ruído lateral de movimento direcional)
    neutral_band = 0.35 * horizon_sigma
    p_up = 1.0 - _norm_cdf((neutral_band - mu_h) / horizon_sigma)
    p_down = _norm_cdf((-neutral_band - mu_h) / horizon_sigma)
    p_flat = max(0.0, 1.0 - p_up - p_down)

    probs_map = {
        "Alta": round(p_up * 100.0, 1),
        "Lateral": round(p_flat * 100.0, 1),
        "Baixa": round(p_down * 100.0, 1),
    }

    # Determina direção predominante garantindo coerência entre inclinação e probabilidade
    if probs_map["Alta"] >= probs_map["Baixa"] and probs_map["Alta"] >= probs_map["Lateral"]:
        direction = "Alta"
        main_prob = probs_map["Alta"]
    elif probs_map["Baixa"] > probs_map["Alta"] and probs_map["Baixa"] >= probs_map["Lateral"]:
        direction = "Baixa"
        main_prob = probs_map["Baixa"]
    else:
        direction = "Lateral"
        main_prob = probs_map["Lateral"]

    confidence_level = "Alta" if main_prob >= 60.0 else ("Moderada" if main_prob >= 45.0 else "Baixa")

    return {
        "status": "ok",
        "ticker": ticker_label,
        "model": base["model"],
        "training_window_years": years,
        "observations_used": int(len(series_2y)),
        "horizon_days": steps,
        "last_observed_date": base["last_observed_date"],
        "last_price": base["last_price"],
        "target_price_end": base["target_price_end"],
        "display_price_end": base["display_price_end"],
        "display_change_pct": base["display_change_pct"],
        "display_scenario": base["display_scenario"],
        "conservative_target_price_end": base["conservative_target_price_end"],
        "conservative_change_pct": base["conservative_change_pct"],
        "bounds": base["bounds"],
        "lower_ci_95_end": base["lower_ci_95_end"],
        "upper_ci_95_end": base["upper_ci_95_end"],
        "expected_change_pct": base["expected_change_pct"],
        "direction": direction,
        "trend_label": f"Tendência de {direction}" if direction != "Lateral" else "Tendência Lateral / Neutra",
        "probability_pct": main_prob,
        "confidence": confidence_level,
        "probabilities": {
            "alta_pct": probs_map["Alta"],
            "lateral_pct": probs_map["Lateral"],
            "baixa_pct": probs_map["Baixa"],
        },
        "forecast": base["forecast"],
        "disclaimer": FORECAST_DISCLAIMER,
    }


# ============================================================================
# MOTOR DE PREVISÃO MULTIVARIADA (TÉCNICO + MACRO FED + SENTIMENTO FINBERT)
# ============================================================================
_MACRO_SNAPSHOT_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def _get_cached_macro_for_forecast() -> dict[str, Any]:
    """Busca indicadores macro do FRED com cache em memória de 15 min para evitar latência repetida."""
    import time

    now = time.time()
    if _MACRO_SNAPSHOT_CACHE["data"] is not None and (now - _MACRO_SNAPSHOT_CACHE["ts"]) < 900:
        return _MACRO_SNAPSHOT_CACHE["data"]
    try:
        from src.ingestion.global_oracles import fetch_us_macro_liquidity

        data = fetch_us_macro_liquidity(years=2)
        if isinstance(data, dict) and data.get("status") in ("ok", "partial"):
            _MACRO_SNAPSHOT_CACHE["ts"] = now
            _MACRO_SNAPSHOT_CACHE["data"] = data
            return data
    except Exception as exc:
        logger.warning("[forecaster/multivariate] Macro FRED indisponível (%s); usando peso neutro.", exc)
    return {}


def synthesize_multivariate_forecast(
    ticker_or_history: str | Any,
    horizon_days: int = 10,
    lookback_years: int = 2,
    *,
    macro_data: dict[str, Any] | None = None,
    news_data: dict[str, Any] | None = None,
    engine: str = "auto",
) -> dict[str, Any]:
    """Motor de Previsão Multivariada: agrega Sinal Técnico (40%) + Sinal Macro FED (30%) + Sentimento FinBERT (30%).

    Sintetiza as 3 forças em um viés direcional calibrado e uma tese clara em português
    (ex.: 'Viés de Alta: Suportado por corte de juros e sentimento positivo nas notícias, superando a resistência técnica.').
    """
    steps = max(7, min(15, int(horizon_days)))
    ticker_str = ticker_or_history.strip().upper() if isinstance(ticker_or_history, str) else None

    # 1. SINAL TÉCNICO (Peso 40%): projeção conservadora + tendência + RSI(14)
    tech_score = 0.0
    tech_label = "Neutro"
    tech_detail = "Sem sinal técnico conclusivo."
    tech_rsi: float | None = None
    base_fc: dict[str, Any] = {}

    try:
        base_fc = forecast_asset_trend_probabilistic(
            ticker_or_history,
            horizon_days=steps,
            lookback_years=lookback_years,
            engine=engine,
        )
        if base_fc.get("status") == "ok":
            exp_chg = float(base_fc.get("expected_change_pct") or 0.0)
            cons_chg = float(base_fc.get("conservative_change_pct") or 0.0)
            # Normaliza retorno esperado de -8%..+8% para -1.0..+1.0 (dando peso ao cenário conservador)
            blended_chg = 0.45 * exp_chg + 0.55 * cons_chg
            tech_score = max(-1.0, min(1.0, blended_chg / 5.0))

            # Tenta enriquecer com RSI(14) para detectar resistência/sobrecompra
            try:
                if ticker_str:
                    import yfinance as yf
                    from src.features.technical_math import extract_latest_technical_snapshot

                    df_t = yf.Ticker(ticker_str).history(period="6mo", interval="1d", auto_adjust=True)
                    if df_t is not None and len(df_t) >= 20:
                        if isinstance(df_t.columns, pd.MultiIndex):
                            df_t.columns = df_t.columns.get_level_values(0)
                        snap = extract_latest_technical_snapshot(df_t)
                        tech_rsi = (snap.get("indicators") or {}).get("rsi_14")
                        if tech_rsi is not None and tech_rsi >= 70.0:
                            tech_score = min(tech_score, -0.25)
            except Exception:
                pass

            if tech_rsi is not None and tech_rsi >= 70.0:
                tech_label = "Resistência / Sobrecompra"
                tech_detail = f"RSI(14) esticado em {tech_rsi:.1f} indica resistência técnica de curto prazo."
            elif tech_score >= 0.20:
                tech_label = "Alta"
                tech_detail = f"Tendência técnica construtiva (cenário conservador {cons_chg:+.2f}%, central {exp_chg:+.2f}%)."
            elif tech_score <= -0.20:
                tech_label = "Baixa"
                tech_detail = f"Pressão técnica vendedora (cenário conservador {cons_chg:+.2f}%, central {exp_chg:+.2f}%)."
            else:
                tech_label = "Lateral"
                tech_detail = f"Movimento técnico em consolidação ({cons_chg:+.2f}% a {exp_chg:+.2f}%)."
        else:
            tech_detail = str(base_fc.get("error") or "Histórico técnico indisponível.")
    except Exception as exc:
        logger.warning("[forecaster/multivariate] Erro no sinal técnico (%s): %s", ticker_str, exc)

    # 2. SINAL MACRO — JUROS DO FED (Peso 30%)
    macro_score = 0.0
    macro_label = "Neutro"
    macro_phrase = "cenário macroeconômico estável"
    macro_detail = "Dados de juros do FED indisponíveis; peso neutro aplicado."
    fed_now: float | None = None

    try:
        mdata = macro_data if isinstance(macro_data, dict) else _get_cached_macro_for_forecast()
        fed_ind = (mdata or {}).get("indicators", {}).get("fed_funds_rate", {})
        fed_hist = fed_ind.get("history") or []
        fed_now = _clean_float(fed_ind.get("latest_value"), 2)

        if len(fed_hist) >= 4:
            lookback = fed_hist[-6:-1] if len(fed_hist) >= 6 else fed_hist[:-1]
            prev_avg = sum(float(p["value"]) for p in lookback if p.get("value") is not None) / max(1, len(lookback))
            curr_val = float(fed_now if fed_now is not None else fed_hist[-1]["value"])
            delta_bps = round((curr_val - prev_avg) * 100.0, 1)

            if delta_bps <= -15.0:
                macro_score = 0.90
                macro_label = "Risk-On (Corte de Juros)"
                macro_phrase = "corte de juros do FED"
                macro_detail = f"FED Funds em queda ({curr_val:.2f}%, {delta_bps:+.0f} bps) — expansão de liquidez."
            elif delta_bps <= 10.0:
                macro_score = 0.35
                macro_label = "Estável (Construtivo)"
                macro_phrase = "estabilidade dos juros do FED"
                macro_detail = f"FED Funds estável em {curr_val:.2f}% ({delta_bps:+.0f} bps)."
            elif delta_bps <= 40.0:
                macro_score = -0.55
                macro_label = "Aperto Moderado"
                macro_phrase = "elevação gradual dos juros do FED"
                macro_detail = f"FED Funds subindo ({curr_val:.2f}%, {delta_bps:+.0f} bps) — cautela em ativos de risco."
            else:
                macro_score = -1.0
                macro_label = "Risk-Off (Juros em Alta)"
                macro_phrase = "forte alta nos juros do FED"
                macro_detail = f"FED Funds em aperto severo ({curr_val:.2f}%, {delta_bps:+.0f} bps)."
    except Exception as exc:
        logger.warning("[forecaster/multivariate] Erro no sinal macro: %s", exc)

    # 3. SINAL DE SENTIMENTO — FINBERT (Peso 30%)
    sent_score = 0.0
    sent_label = "Neutro"
    sent_phrase = "noticiário neutro"
    sent_detail = "Sem manchetes recentes classificadas."

    try:
        if isinstance(news_data, dict):
            ndata = news_data
        elif ticker_str:
            from src.features.nlp_sentiment import fetch_and_score_asset_news

            ndata = fetch_and_score_asset_news(ticker_str, limit=5)
        else:
            ndata = {}

        summ = (ndata or {}).get("summary") or {}
        pos = int(summ.get("positive_count") or 0)
        neg = int(summ.get("negative_count") or 0)
        neu = int(summ.get("neutral_count") or 0)
        tot = pos + neg + neu

        if tot > 0:
            sent_score = max(-1.0, min(1.0, (pos - neg) / float(tot)))
            if sent_score >= 0.25:
                sent_label = "Positivo"
                sent_phrase = "sentimento positivo nas notícias"
                sent_detail = f"FinBERT: {pos} positiva(s), {neu} neutra(s) e {neg} negativa(s)."
            elif sent_score <= -0.25:
                sent_label = "Negativo"
                sent_phrase = "sentimento negativo nas notícias"
                sent_detail = f"FinBERT: {neg} negativa(s), {neu} neutra(s) e {pos} positiva(s)."
            else:
                sent_label = "Neutro"
                sent_phrase = "sentimento equilibrado nas notícias"
                sent_detail = f"FinBERT equilibrado ({pos} pos, {neu} neu, {neg} neg)."
    except Exception as exc:
        logger.warning("[forecaster/multivariate] Erro no sentimento FinBERT (%s): %s", ticker_str, exc)

    # 4. SÍNTESE MULTIVARIADA PONDERADA (Técnico 40% + Macro 30% + Sentimento 30%)
    composite = round(0.40 * tech_score + 0.30 * macro_score + 0.30 * sent_score, 4)

    # Converte score composto (-1..+1) em probabilidades calibradas de Alta / Lateral / Baixa
    p_up = _norm_cdf((composite - 0.15) / 0.45)
    p_down = _norm_cdf((-composite - 0.15) / 0.45)
    p_flat = max(0.05, 1.0 - p_up - p_down)
    norm_sum = p_up + p_down + p_flat
    alta_pct = round((p_up / norm_sum) * 100.0, 1)
    baixa_pct = round((p_down / norm_sum) * 100.0, 1)
    lateral_pct = round(max(0.0, 100.0 - alta_pct - baixa_pct), 1)

    if composite >= 0.18:
        direction = "Alta"
        bias = "Viés de Alta"
        main_prob = alta_pct
        if tech_score < 0:
            expected_behavior = (
                f"Viés de Alta: Suportado por {macro_phrase} e {sent_phrase}, "
                "superando a resistência técnica de curto prazo."
            )
        else:
            expected_behavior = (
                f"Viés de Alta: Alinhamento positivo entre tendência técnica, {macro_phrase} e {sent_phrase}."
            )
    elif composite <= -0.18:
        direction = "Baixa"
        bias = "Viés de Baixa"
        main_prob = baixa_pct
        if tech_score > 0:
            expected_behavior = (
                f"Viés de Baixa: Pressionado por {macro_phrase} e {sent_phrase}, "
                "limitando o fôlego da tendência técnica."
            )
        else:
            expected_behavior = (
                f"Viés de Baixa: Confluência desfavorável entre fraqueza técnica, {macro_phrase} e {sent_phrase}."
            )
    else:
        direction = "Lateral"
        bias = "Viés Lateral / Cautela"
        main_prob = lateral_pct
        expected_behavior = (
            f"Viés Lateral / Cautela: Forças divergentes entre sinal técnico ({tech_label}), "
            f"{macro_phrase} e {sent_phrase} sugerem consolidação."
        )

    confidence = "Alta" if main_prob >= 60.0 else ("Moderada" if main_prob >= 45.0 else "Baixa")
    has_price_model = base_fc.get("status") == "ok"

    return {
        "status": "ok",
        "ticker": ticker_str,
        "model": f"Multivariado ({base_fc.get('model', 'Técnico')} + FRED + FinBERT)",
        "horizon_days": steps,
        "bias": bias,
        "direction": direction,
        "trend_label": bias,
        "expected_behavior": expected_behavior,
        "composite_score": composite,
        "probability_pct": main_prob,
        "confidence": confidence,
        "probabilities": {
            "alta_pct": alta_pct,
            "lateral_pct": lateral_pct,
            "baixa_pct": baixa_pct,
        },
        "forces": {
            "tecnico": {
                "peso_pct": 40,
                "score": round(tech_score, 3),
                "sinal": tech_label,
                "rsi_14": tech_rsi,
                "detalhe": tech_detail,
            },
            "macro": {
                "peso_pct": 30,
                "score": round(macro_score, 3),
                "sinal": macro_label,
                "fed_funds_pct": fed_now,
                "detalhe": macro_detail,
            },
            "sentimento": {
                "peso_pct": 30,
                "score": round(sent_score, 3),
                "sinal": sent_label,
                "detalhe": sent_detail,
            },
        },
        "last_price": base_fc.get("last_price") if has_price_model else None,
        "display_price_end": base_fc.get("display_price_end") if has_price_model else None,
        "display_change_pct": base_fc.get("display_change_pct") if has_price_model else None,
        "display_scenario": base_fc.get("display_scenario", "conservador (yhat_lower)"),
        "target_price_end": base_fc.get("target_price_end") if has_price_model else None,
        "expected_change_pct": base_fc.get("expected_change_pct") if has_price_model else None,
        "bounds": base_fc.get("bounds") if has_price_model else None,
        "forecast": base_fc.get("forecast", []) if has_price_model else [],
        "data": base_fc.get("forecast", []) if has_price_model else [],
        "disclaimer": FORECAST_DISCLAIMER,
    }


__all__ = [
    "FORECAST_DISCLAIMER",
    "compute_logistic_bounds",
    "extract_close_series",
    "forecast_asset_trend_probabilistic",
    "forecast_price_horizon",
    "synthesize_multivariate_forecast",
]
