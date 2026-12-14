"""Vigia de 15 Minutos com Proteção Anti-Ban (`src/engine/scheduler.py`).

Executa via APScheduler (`BackgroundScheduler`) uma varredura leve a cada 15 minutos:
1. Consulta no SQLite apenas os tickers ÚNICOS com alertas ativos em `user_alerts`
   cujo `ultimo_disparo_em` NÃO corresponda à data de hoje (UTC).
2. Busca estritamente o preço básico atual do ativo (via `yfinance` `fast_info` /
   `history(period="2d")`), sem carregar dados macroeconômicos, SEC ou fundamentos.
3. Aplica `time.sleep(2)` entre chamadas consecutivas para evitar bloqueio/rate-limit.
4. Aciona `check_and_fire_alerts_for_subscribers` para avaliar e disparar notificações,
   atualizando `ultimo_disparo_em` no SQLite.
"""

from __future__ import annotations

import atexit
import logging
import math
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yfinance as yf
from apscheduler.schedulers.background import BackgroundScheduler

from src.database import get_db_connection, init_db
from src.engine.alert_manager import check_and_fire_alerts_for_subscribers

logger = logging.getLogger(__name__)

ALERT_WATCHER_INTERVAL_MINUTES = 15
ANTI_BAN_SLEEP_SECONDS = 2.0
SCHEDULER_JOB_ID = "coreassets_15m_alert_watcher"

_BR_TICKER_RE = re.compile(r"^[A-Z]{4}\d{1,2}[A-Z]?$")
_CRYPTO_BASES = {
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "AVAX", "DOGE",
    "LINK", "DOT", "MATIC", "LTC", "BCH", "UNI", "ATOM",
}

alert_scheduler = BackgroundScheduler(daemon=True)


def normalize_ticker_for_price(raw_ticker: str) -> str:
    """Normaliza um ticker de `user_alerts` para consulta básica no Yahoo Finance."""
    tk = str(raw_ticker or "").strip().upper().replace(" ", "")
    if not tk:
        return ""
    if tk.endswith("-USD"):
        return tk
    if tk in _CRYPTO_BASES:
        return f"{tk}-USD"
    return tk


def fetch_basic_asset_price(raw_ticker: str) -> float | None:
    """Busca APENAS o preço básico mais recente do ativo (sem macro, SEC ou fundamentos)."""
    yf_ticker = normalize_ticker_for_price(raw_ticker)
    if not yf_ticker:
        return None

    try:
        tk_obj = yf.Ticker(yf_ticker)

        # 1. Via ultraleve `fast_info`
        try:
            fast = tk_obj.fast_info
            if fast is not None:
                for key in ("lastPrice", "last_price", "regularMarketPrice", "previousClose"):
                    val = fast.get(key) if isinstance(fast, dict) else getattr(fast, key, None)
                    if val is not None:
                        fval = float(val)
                        if math.isfinite(fval) and fval > 0:
                            return round(fval, 6)
        except Exception:
            pass

        # 2. Fallback leve: últimos 2 pregões apenas (Close)
        hist = tk_obj.history(period="2d", interval="1d", auto_adjust=False)
        if hist is not None and not hist.empty and "Close" in hist.columns:
            closes = hist["Close"].dropna()
            if not closes.empty:
                fval = float(closes.iloc[-1])
                if math.isfinite(fval) and fval > 0:
                    return round(fval, 6)
    except Exception as exc:
        logger.warning("[SCHEDULER] Falha ao obter preço básico de %s (%s): %s", raw_ticker, yf_ticker, exc)

    return None


def get_pending_unique_alert_tickers(
    *,
    today_iso: str | None = None,
    db_path: Path | None = None,
) -> list[str]:
    """Retorna tickers ÚNICOS com alertas ativos (`ativo = 1`) não disparados hoje.

    Ignora qualquer regra cujo `ultimo_disparo_em` comece com a data de hoje (YYYY-MM-DD UTC).
    """
    today_str = today_iso or datetime.now(timezone.utc).date().isoformat()
    init_db(db_path)

    with get_db_connection(db_path) as conn:
        # 1. Tickers específicos com alerta ativo e sem disparo na data de hoje
        rows = conn.execute(
            """
            SELECT DISTINCT UPPER(TRIM(ticker)) AS tk
            FROM user_alerts
            WHERE ativo = 1
              AND TRIM(COALESCE(ticker, '')) != ''
              AND UPPER(TRIM(ticker)) NOT IN ('WATCHLIST', 'RANKING')
              AND (
                  ultimo_disparo_em IS NULL
                  OR TRIM(ultimo_disparo_em) = ''
                  OR SUBSTR(TRIM(ultimo_disparo_em), 1, 10) != ?
              )
            ORDER BY tk ASC
            """,
            (today_str,),
        ).fetchall()

        unique_tickers: list[str] = []
        seen: set[str] = set()
        for r in rows:
            tk = str(r["tk"]).strip().upper()
            if tk and tk not in seen:
                seen.add(tk)
                unique_tickers.append(tk)

        # 2. Caso existam alertas de escopo 'WATCHLIST' ativos e não disparados hoje,
        # inclui os tickers únicos das watchlists desses usuários (sem duplicar)
        wl_rows = conn.execute(
            """
            SELECT DISTINCT UPPER(TRIM(w.ticker)) AS tk
            FROM user_watchlist w
            INNER JOIN user_alerts a ON a.user_id = w.user_id
            WHERE a.ativo = 1
              AND UPPER(TRIM(a.ticker)) = 'WATCHLIST'
              AND (
                  a.ultimo_disparo_em IS NULL
                  OR TRIM(a.ultimo_disparo_em) = ''
                  OR SUBSTR(TRIM(a.ultimo_disparo_em), 1, 10) != ?
              )
              AND TRIM(COALESCE(w.ticker, '')) != ''
            ORDER BY tk ASC
            """,
            (today_str,),
        ).fetchall()

        for r in wl_rows:
            tk = str(r["tk"]).strip().upper()
            if tk and tk not in seen:
                seen.add(tk)
                unique_tickers.append(tk)

    return unique_tickers


def run_alert_watcher_cycle(
    *,
    price_fetcher: Callable[[str], float | None] | None = None,
    sleep_seconds: float = ANTI_BAN_SLEEP_SECONDS,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Ciclo do Vigia de 15 Minutos (Anti-Ban): consulta preços básicos e avalia alertas pendentes."""
    now_utc = datetime.now(timezone.utc)
    today_iso = now_utc.date().isoformat()
    stats: dict[str, Any] = {
        "checked_at": now_utc.isoformat(),
        "date_utc": today_iso,
        "unique_tickers": 0,
        "prices_fetched": 0,
        "alerts_fired": 0,
        "emails_sent": 0,
        "errors": 0,
        "tickers_checked": [],
    }

    fetcher = price_fetcher or fetch_basic_asset_price

    try:
        unique_tickers = get_pending_unique_alert_tickers(today_iso=today_iso, db_path=db_path)
        stats["unique_tickers"] = len(unique_tickers)

        if not unique_tickers:
            logger.info("[SCHEDULER 15m] Nenhum ticker ativo pendente de verificação para %s.", today_iso)
            return stats

        print(
            f"[SCHEDULER 15m] Iniciando vigia anti-ban de {len(unique_tickers)} ticker(s) único(s) "
            f"(sleep={sleep_seconds}s entre chamadas)..."
        )

        for idx, ticker in enumerate(unique_tickers):
            if idx > 0 and sleep_seconds > 0:
                time.sleep(sleep_seconds)

            try:
                price = fetcher(ticker)
                if price is None:
                    stats["errors"] += 1
                    continue

                stats["prices_fetched"] += 1
                stats["tickers_checked"].append(ticker)

                res = check_and_fire_alerts_for_subscribers(
                    ticker=ticker,
                    current_price=price,
                    current_score=None,
                    skip_if_fired_today=True,
                    db_path=db_path,
                )
                stats["alerts_fired"] += int(res.get("alerts_fired", 0))
                stats["emails_sent"] += int(res.get("emails_sent", 0))
            except Exception as exc_tk:
                stats["errors"] += 1
                logger.error("[SCHEDULER 15m] Erro isolado ao vigiar %s: %s", ticker, exc_tk)

        print(
            f"[SCHEDULER 15m] Ciclo concluído: {stats['prices_fetched']}/{stats['unique_tickers']} preço(s) consultado(s), "
            f"{stats['alerts_fired']} alerta(s) disparado(s), {stats['emails_sent']} e-mail(s) enviado(s)."
        )
    except Exception as exc:
        stats["errors"] += 1
        logger.error("[SCHEDULER 15m] Erro defensivo no ciclo principal: %s", exc)

    return stats


def start_alert_scheduler(interval_minutes: int = ALERT_WATCHER_INTERVAL_MINUTES) -> BackgroundScheduler:
    """Inicia o BackgroundScheduler com o Vigia de Alertas a cada 15 minutos."""
    try:
        if not alert_scheduler.running:
            alert_scheduler.add_job(
                run_alert_watcher_cycle,
                trigger="interval",
                minutes=max(1, int(interval_minutes)),
                id=SCHEDULER_JOB_ID,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            alert_scheduler.start()
            print(
                f"[SCHEDULER] Vigia CoreAssets ativo via BackgroundScheduler "
                f"(intervalo: {interval_minutes} min | anti-ban: sleep {int(ANTI_BAN_SLEEP_SECONDS)}s)."
            )
    except Exception as exc:
        logger.error("[SCHEDULER] Falha ao iniciar BackgroundScheduler: %s", exc)
    return alert_scheduler


def stop_alert_scheduler() -> None:
    """Encerra o BackgroundScheduler de forma segura no shutdown."""
    try:
        if alert_scheduler.running:
            alert_scheduler.shutdown(wait=False)
            print("[SCHEDULER] Vigia CoreAssets encerrado com segurança.")
    except Exception:
        pass


def get_scheduler_status() -> dict[str, Any]:
    """Retorna o estado atual do Vigia de 15 Minutos."""
    job = alert_scheduler.get_job(SCHEDULER_JOB_ID) if alert_scheduler.running else None
    next_run = job.next_run_time.isoformat() if (job and job.next_run_time) else None
    return {
        "running": bool(alert_scheduler.running),
        "interval_minutes": ALERT_WATCHER_INTERVAL_MINUTES,
        "anti_ban_sleep_seconds": ANTI_BAN_SLEEP_SECONDS,
        "job_id": SCHEDULER_JOB_ID,
        "next_run_time": next_run,
    }


atexit.register(stop_alert_scheduler)

__all__ = [
    "ALERT_WATCHER_INTERVAL_MINUTES",
    "ANTI_BAN_SLEEP_SECONDS",
    "SCHEDULER_JOB_ID",
    "alert_scheduler",
    "fetch_basic_asset_price",
    "get_pending_unique_alert_tickers",
    "get_scheduler_status",
    "normalize_ticker_for_price",
    "run_alert_watcher_cycle",
    "start_alert_scheduler",
    "stop_alert_scheduler",
]
