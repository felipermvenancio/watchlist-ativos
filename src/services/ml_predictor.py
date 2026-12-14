"""Projeção Estatística de Tendência (curto prazo) — ARIMA (statsmodels) + Random Forest (scikit-learn).

Inspirado em FreqAI/freqtrade e CryptoPredictions: features técnicas -> probabilidade de alta em N dias.
AVISO: projeção probabilística educacional; NÃO é certeza nem recomendação.
"""

from __future__ import annotations

import warnings
from typing import Any

import numpy as np
import pandas as pd

from src.services import safe_float
from src.services.providers import get_price_history

DISCLAIMER = (
    "Projeção Estatística de Tendência: resultado probabilístico baseado em dados históricos "
    "(ARIMA + Random Forest). Não é previsão garantida nem recomendação de investimento."
)


def _features(close: pd.Series, volume: pd.Series | None) -> pd.DataFrame:
    df = pd.DataFrame({"close": close})
    r = close.pct_change()
    df["ret1"], df["ret5"], df["ret10"] = r, close.pct_change(5), close.pct_change(10)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    df["rsi"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    df["ema_gap"] = close.ewm(span=9, adjust=False).mean() / close.ewm(span=21, adjust=False).mean() - 1
    df["sma_gap"] = close / close.rolling(50, min_periods=20).mean() - 1
    df["vol20"] = r.rolling(20).std()
    if volume is not None and volume.notna().sum() > 30:
        df["vol_ratio"] = volume / volume.rolling(20, min_periods=5).mean()
    else:
        df["vol_ratio"] = 1.0
    return df.replace([np.inf, -np.inf], np.nan)


def _arima_prob(close: pd.Series, horizon: int) -> tuple[float | None, float | None]:
    """Retorna (probabilidade de alta, retorno esperado %) via ARIMA(1,1,1) em log-preço."""
    try:
        from statsmodels.tsa.arima.model import ARIMA

        y = np.log(close.tail(400).astype(float).values)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fit = ARIMA(y, order=(1, 1, 1)).fit()
            fc = fit.get_forecast(steps=horizon)
        mean, se = float(fc.predicted_mean[-1]), float(np.sqrt(fc.var_pred_mean[-1]))
        if se <= 0:
            return None, None
        from math import erf, sqrt

        z = (mean - y[-1]) / se
        prob = 0.5 * (1 + erf(z / sqrt(2)))
        return float(prob), float((np.exp(mean - y[-1]) - 1) * 100)
    except Exception:
        return None, None


def predict_trend(ticker: str, horizon_days: int = 5) -> dict[str, Any]:
    horizon = max(1, min(15, int(horizon_days)))
    df, source = get_price_history(ticker, years=4)
    base = {"ticker": ticker, "horizon_days": horizon, "source": source, "disclaimer": DISCLAIMER}
    if df is None or len(df) < 120:
        return {**base, "status": "insufficient_data", "message": "Histórico insuficiente para projeção estatística."}

    close = df["Close"].astype(float)
    feats = _features(close, df["Volume"] if "Volume" in df.columns else None)
    feats["target"] = (close.shift(-horizon) / close - 1 > 0).astype(float)
    feats.loc[feats.index[-horizon:], "target"] = np.nan
    cols = ["ret1", "ret5", "ret10", "rsi", "ema_gap", "sma_gap", "vol20", "vol_ratio"]
    train = feats.dropna(subset=cols + ["target"])
    last = feats[cols].iloc[[-1]]
    if len(train) < 100 or last.isna().any(axis=None):
        return {**base, "status": "insufficient_data", "message": "Features insuficientes."}

    rf_prob, rf_acc = None, None
    try:
        from sklearn.ensemble import RandomForestClassifier

        split = int(len(train) * 0.8)
        gap = horizon  # evita vazamento temporal
        Xtr, ytr = train[cols].iloc[: split - gap], train["target"].iloc[: split - gap]
        Xte, yte = train[cols].iloc[split:], train["target"].iloc[split:]
        clf = RandomForestClassifier(n_estimators=200, max_depth=5, min_samples_leaf=8, random_state=42, n_jobs=1)
        clf.fit(Xtr, ytr)
        rf_acc = float((clf.predict(Xte) == yte).mean()) if len(Xte) else None
        clf.fit(train[cols], train["target"])
        rf_prob = float(clf.predict_proba(last)[0][list(clf.classes_).index(1.0)])
    except Exception:
        pass

    ar_prob, ar_ret = _arima_prob(close, horizon)
    probs = [p for p in (rf_prob, ar_prob) if p is not None]
    if not probs:
        return {**base, "status": "model_unavailable", "message": "Modelos indisponíveis (instale scikit-learn/statsmodels)."}

    # RF pesa mais; ARIMA entra como confirmação
    prob_up = float(np.average(probs, weights=[0.65, 0.35][: len(probs)] if len(probs) == 2 else [1]))
    edge = abs(prob_up - 0.5)
    if prob_up >= 0.60:
        label = "Alta probabilidade de continuação de alta"
    elif prob_up <= 0.40:
        label = "Alta probabilidade de continuação de queda / reversão"
    else:
        label = "Sinal inconclusivo (sem vantagem estatística clara)"
    confidence = "alta" if edge >= 0.15 else ("moderada" if edge >= 0.08 else "baixa")
    reliability = "baixa" if (rf_acc is None or rf_acc < 0.53) else ("moderada" if rf_acc < 0.60 else "alta")

    return {
        **base,
        "status": "ok",
        "prob_up_pct": round(prob_up * 100, 1),
        "prob_down_pct": round((1 - prob_up) * 100, 1),
        "label": label,
        "confidence": confidence,
        "model_reliability": reliability,
        "rf_prob_up_pct": safe_float(rf_prob * 100, 1) if rf_prob is not None else None,
        "arima_prob_up_pct": safe_float(ar_prob * 100, 1) if ar_prob is not None else None,
        "arima_expected_return_pct": safe_float(ar_ret, 2),
        "backtest_accuracy_pct": safe_float(rf_acc * 100, 1) if rf_acc is not None else None,
        "samples": int(len(train)),
        "last_price": safe_float(close.iloc[-1], 4),
    }
