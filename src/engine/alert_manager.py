"""Motor de Verificação e Disparo de Alertas Customizados (`src/engine/alert_manager.py`).

Consulta no SQLite as regras configuradas pelo utilizador (`user_alerts`), avalia condições de preço
e scores (ex.: queda abaixo de R$ 5,00, alvo de preço atingido, nota de convicção ou Score de Esgotamento > 80),
dispara o e-mail via `send_email_alert` (`src/utils/notifier.py`) e regista a notificação no portal.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.database import get_db_connection, init_db
from src.models import create_in_app_notification
from src.utils.notifier import send_email_alert

logger = logging.getLogger(__name__)

DEFAULT_RULE_COOLDOWN_SECONDS = 3600  # 1h de proteção anti-spam por regra disparada


def _normalize_ticker_variants(ticker: str) -> set[str]:
    """Normaliza código de ticker para casar regras de alerta."""
    raw = str(ticker or "").strip().upper()
    if not raw:
        return set()
    return {raw}


def _format_money(val: float, ticker: str) -> str:
    formatted = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"US$ {formatted}"


def _extract_scores_dict(
    current_score: float | int | dict[str, Any] | None,
    sell_score: float | int | None = None,
) -> dict[str, float | None]:
    """Extrai notas por horizonte (`curto`, `medio`, `longo`) e `esgotamento` (`take_profit`/`sell_score`)."""
    out: dict[str, float | None] = {"curto": None, "medio": None, "longo": None, "esgotamento": None}
    if isinstance(current_score, dict):
        def _f(v: Any) -> float | None:
            try:
                return float(v) if v is not None else None
            except (TypeError, ValueError):
                return None

        out["curto"] = _f(current_score.get("curto_prazo") if "curto_prazo" in current_score else current_score.get("curto"))
        out["medio"] = _f(current_score.get("medio_prazo") if "medio_prazo" in current_score else current_score.get("medio"))
        out["longo"] = _f(current_score.get("longo_prazo") if "longo_prazo" in current_score else current_score.get("longo"))
        out["esgotamento"] = _f(
            current_score.get("take_profit")
            if "take_profit" in current_score
            else current_score.get("sell_score", current_score.get("esgotamento"))
        )
    elif current_score is not None:
        try:
            sc_val = float(current_score)
            out["curto"] = sc_val
            out["medio"] = sc_val
            out["longo"] = sc_val
        except (TypeError, ValueError):
            pass

    if sell_score is not None:
        try:
            out["esgotamento"] = float(sell_score)
        except (TypeError, ValueError):
            pass

    return out


def _in_cooldown(ultimo_disparo_em: str | None, cooldown_seconds: int) -> bool:
    if not ultimo_disparo_em or cooldown_seconds <= 0:
        return False
    try:
        txt = str(ultimo_disparo_em).strip().replace("Z", "+00:00")
        last_dt = datetime.fromisoformat(txt)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return elapsed < cooldown_seconds
    except Exception:
        return False


def _was_fired_today(ultimo_disparo_em: str | None) -> bool:
    if not ultimo_disparo_em:
        return False
    try:
        today_iso = datetime.now(timezone.utc).date().isoformat()
        return str(ultimo_disparo_em).strip()[:10] == today_iso
    except Exception:
        return False


def _evaluate_single_rule(
    rule: dict[str, Any],
    ticker: str,
    price: float | None,
    scores: dict[str, float | None],
) -> tuple[bool, str, str]:
    """Avalia se uma regra de `user_alerts` foi atingida pelos valores atuais de preço/score."""
    tipo = str(rule.get("tipo_gatilho") or "").strip().upper()
    horizonte = str(rule.get("horizonte") or "curto").strip().lower()
    try:
        target = float(rule["valor_parametro"])
    except (KeyError, TypeError, ValueError):
        return False, "", ""

    # 1. Regras de Preço Alvo (ex.: "Avisar se MGLU3 cair de R$ 5,00")
    if tipo in ("PRECO_ALVO_ABAIXO", "PRICE_BELOW", "PRECO_ABAIXO"):
        if price is not None and price <= target:
            title = f"{ticker}: Preço atingiu/caiu abaixo de {_format_money(target, ticker)}"
            msg = (
                f"O ativo {ticker} está cotado a {_format_money(price, ticker)}, "
                f"atingindo o seu gatilho de alerta abaixo de {_format_money(target, ticker)}."
            )
            return True, title, msg

    elif tipo in ("PRECO_ALVO_ACIMA", "PRICE_ABOVE", "PRECO_ACIMA"):
        if price is not None and price >= target:
            title = f"{ticker}: Preço atingiu/superou {_format_money(target, ticker)}"
            msg = (
                f"O ativo {ticker} está cotado a {_format_money(price, ticker)}, "
                f"superando o seu alvo configurado de {_format_money(target, ticker)}."
            )
            return True, title, msg

    # 2. Regra de Score de Esgotamento / Saída (ex.: "Avisar se Score de Esgotamento > 80")
    elif tipo in ("ESGOTAMENTO_ACIMA", "SELL_SCORE_ABOVE", "SCORE_ESGOTAMENTO"):
        esg = scores.get("esgotamento")
        if esg is None:
            esg = scores.get("curto")
        if esg is not None and esg > target:
            title = f"{ticker}: Score de Esgotamento em {esg:.0f}/100 (> {target:.0f})"
            msg = (
                f"Alerta de realização/cautela: o Score de Esgotamento de {ticker} atingiu {esg:.0f}/100 "
                f"(acima do limite configurado de {target:.0f} pontos)."
            )
            return True, title, msg

    # 3. Regras de Nota de Convicção (ex.: Nota atingiu >= 80 ou caiu <= patamar)
    elif tipo in ("NOTA_SUBIU", "SCORE_ABOVE"):
        sc = scores.get(horizonte) if horizonte in ("curto", "medio", "longo") else scores.get("curto")
        # Quando `valor_parametro >= 40`, interpreta como patamar absoluto de nota (ex.: cruzar 80 pts)
        if sc is not None and target >= 40.0 and sc >= target:
            title = f"{ticker}: Nota ({horizonte.capitalize()} Prazo) atingiu {sc:.0f}/100"
            msg = (
                f"A nota de {horizonte} prazo de {ticker} alcançou {sc:.0f}/100 "
                f"(patamar configurado: ≥ {target:.0f} pontos)."
            )
            return True, title, msg

    elif tipo in ("NOTA_CAIU", "SCORE_BELOW"):
        sc = scores.get(horizonte) if horizonte in ("curto", "medio", "longo") else scores.get("curto")
        if sc is not None and target >= 20.0 and sc <= target:
            title = f"{ticker}: Nota ({horizonte.capitalize()} Prazo) recuou para {sc:.0f}/100"
            msg = (
                f"A nota de {horizonte} prazo de {ticker} está em {sc:.0f}/100 "
                f"(abaixo/igual ao patamar de alerta de {target:.0f} pontos)."
            )
            return True, title, msg

    return False, "", ""


def check_and_fire_alerts(
    user_id: int,
    ticker: str,
    current_price: float | None,
    current_score: float | int | dict[str, Any] | None,
    *,
    sell_score: float | int | None = None,
    cooldown_seconds: int = DEFAULT_RULE_COOLDOWN_SECONDS,
    skip_if_fired_today: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Verifica as regras ativas de `user_id` para `ticker` no SQLite e dispara `send_email_alert` se atingidas.

    Protegida integralmente com `try/except` para nunca interromper a atualização de preços no terminal.
    """
    summary: dict[str, Any] = {
        "user_id": user_id,
        "ticker": str(ticker or "").strip().upper(),
        "rules_checked": 0,
        "alerts_fired": 0,
        "emails_sent": 0,
        "fired_alert_ids": [],
    }

    try:
        clean_tk = summary["ticker"]
        if not user_id or not clean_tk:
            return summary

        variants = _normalize_ticker_variants(clean_tk)
        price_val = float(current_price) if current_price is not None else None
        scores_map = _extract_scores_dict(current_score, sell_score=sell_score)

        init_db(db_path)
        with get_db_connection(db_path) as conn:
            user_row = conn.execute(
                "SELECT id, email, notification_email, email_alerts_enabled FROM users WHERE id = ?",
                (int(user_id),),
            ).fetchone()
            if not user_row:
                return summary

            wl_rows = conn.execute(
                "SELECT UPPER(ticker) AS tk FROM user_watchlist WHERE user_id = ?",
                (int(user_id),),
            ).fetchall()
            wl_set = {str(r["tk"]).strip().upper() for r in wl_rows if r and r["tk"]}
            is_in_user_watchlist = bool(variants & wl_set)

            rule_rows = conn.execute(
                """
                SELECT id, user_id, ticker, tipo_gatilho, horizonte, valor_parametro, ultimo_disparo_em
                FROM user_alerts
                WHERE user_id = ? AND ativo = 1
                """,
                (int(user_id),),
            ).fetchall()

        target_email = str(user_row["notification_email"] or user_row["email"] or "").strip().lower()
        email_enabled = bool(user_row["email_alerts_enabled"])
        now_iso = datetime.now(timezone.utc).isoformat()

        for row in rule_rows:
            rule = dict(row)
            rule_tk = str(rule.get("ticker") or "").strip().upper()

            applies = (rule_tk in variants) or (rule_tk == "WATCHLIST" and is_in_user_watchlist)
            if not applies:
                continue

            summary["rules_checked"] += 1
            if skip_if_fired_today and _was_fired_today(rule.get("ultimo_disparo_em")):
                continue
            if _in_cooldown(rule.get("ultimo_disparo_em"), cooldown_seconds):
                continue

            triggered, title, message = _evaluate_single_rule(rule, clean_tk, price_val, scores_map)
            if not triggered:
                continue

            email_sent = False
            if email_enabled and target_email:
                try:
                    subject = f"[CoreAssets] {title}"
                    body_text = (
                        f"{title}\n\n"
                        f"{message}\n\n"
                        f"Ativo monitorado: {clean_tk}\n"
                        f"Horário UTC: {now_iso[:19].replace('T', ' ')}\n"
                    )
                    mail_res = send_email_alert(
                        to_email=target_email,
                        subject=subject,
                        body_text=body_text,
                        ticker=clean_tk,
                    )
                    email_sent = bool(mail_res.get("sent"))
                    if email_sent:
                        summary["emails_sent"] += 1
                except Exception as exc_mail:
                    logger.error("[alert_manager] Erro isolado ao enviar e-mail para user_id=%s: %s", user_id, exc_mail)

            try:
                create_in_app_notification(
                    user_id=int(user_id),
                    alert_id=int(rule["id"]),
                    ticker=clean_tk,
                    tipo_gatilho=str(rule["tipo_gatilho"]),
                    titulo=title,
                    mensagem=message,
                    email_enviado=email_sent,
                    db_path=db_path,
                )
                with get_db_connection(db_path) as conn:
                    conn.execute(
                        "UPDATE user_alerts SET ultimo_disparo_em = ? WHERE id = ?",
                        (now_iso, int(rule["id"])),
                    )
            except Exception as exc_db:
                logger.error("[alert_manager] Erro ao gravar histórico do alerta id=%s: %s", rule["id"], exc_db)

            summary["alerts_fired"] += 1
            summary["fired_alert_ids"].append(int(rule["id"]))

    except Exception as exc:
        logger.error("[alert_manager] Erro defensivo em check_and_fire_alerts(user=%s, ticker=%s): %s", user_id, ticker, exc)

    return summary


def check_and_fire_alerts_for_subscribers(
    ticker: str,
    current_price: float | None,
    current_score: float | int | dict[str, Any] | None,
    *,
    sell_score: float | int | None = None,
    skip_if_fired_today: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Localiza todos os utilizadores com `ticker` na Watchlist ou em `user_alerts` e executa `check_and_fire_alerts`."""
    agg = {"ticker": str(ticker or "").strip().upper(), "users_checked": 0, "alerts_fired": 0, "emails_sent": 0}
    try:
        variants = list(_normalize_ticker_variants(agg["ticker"]))
        if not variants:
            return agg
        placeholders = ",".join("?" for _ in variants)

        init_db(db_path)
        with get_db_connection(db_path) as conn:
            uid_rows = conn.execute(
                f"""
                SELECT DISTINCT user_id FROM user_alerts
                WHERE ativo = 1 AND (UPPER(ticker) IN ({placeholders}) OR UPPER(ticker) = 'WATCHLIST')
                UNION
                SELECT DISTINCT user_id FROM user_watchlist
                WHERE user_id IS NOT NULL AND UPPER(ticker) IN ({placeholders})
                """,
                tuple(variants) + tuple(variants),
            ).fetchall()

        user_ids = [int(r["user_id"]) for r in uid_rows if r and r["user_id"] is not None]
        for uid in user_ids:
            agg["users_checked"] += 1
            res = check_and_fire_alerts(
                user_id=uid,
                ticker=agg["ticker"],
                current_price=current_price,
                current_score=current_score,
                sell_score=sell_score,
                skip_if_fired_today=skip_if_fired_today,
                db_path=db_path,
            )
            agg["alerts_fired"] += int(res.get("alerts_fired", 0))
            agg["emails_sent"] += int(res.get("emails_sent", 0))
    except Exception as exc:
        logger.error("[alert_manager] Erro defensivo ao varrer assinantes de %s: %s", ticker, exc)
    return agg


__all__ = ["check_and_fire_alerts", "check_and_fire_alerts_for_subscribers"]
