"""Módulo de Disparo de E-mails Transacionais de Alerta (`src/utils/notifier.py`).

Verifica as credenciais de ambiente (`SMTP_SERVER`, `SMTP_USER`, `SMTP_PASSWORD`) e realiza
o envio seguro de alertas formatados em HTML + texto puro via `smtplib` com proteção `try/except`.
"""

from __future__ import annotations

import html
import logging
import os
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_SUPPORT_EMAIL = "suporte@coreassets.com.br"
DEFAULT_ALERTS_FROM = "coreassets@coreassets.com.br"
DEFAULT_SMTP_SERVER = "smtppro.zoho.com"
DEFAULT_SMTP_PORT = 587
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def check_smtp_env_status() -> dict[str, Any]:
    """Verifica se `SMTP_SERVER` (ou `SMTP_HOST`), `SMTP_USER` e `SMTP_PASSWORD` (ou `SMTP_PASS`) estão carregados."""
    smtp_server = (
        os.environ.get("SMTP_SERVER")
        or os.environ.get("SMTP_HOST")
        or DEFAULT_SMTP_SERVER
    ).strip()
    smtp_user = (os.environ.get("SMTP_USER") or "").strip()
    smtp_password = (os.environ.get("SMTP_PASSWORD") or os.environ.get("SMTP_PASS") or "").strip()
    raw_port = (os.environ.get("SMTP_PORT") or str(DEFAULT_SMTP_PORT)).strip()
    try:
        smtp_port = int(raw_port) if raw_port else DEFAULT_SMTP_PORT
    except ValueError:
        smtp_port = DEFAULT_SMTP_PORT

    from_email = (
        os.environ.get("ALERTS_FROM_EMAIL")
        or os.environ.get("SMTP_FROM")
        or smtp_user
        or DEFAULT_ALERTS_FROM
    ).strip()
    support_email = (os.environ.get("SUPPORT_EMAIL") or DEFAULT_SUPPORT_EMAIL).strip()
    use_tls = (os.environ.get("SMTP_USE_TLS") or "1").strip() != "0"

    active = bool(smtp_server and smtp_user and smtp_password)
    return {
        "smtp_active": active,
        "message": "Portal e SMTP ativos" if active else "Portal ativo (SMTP pendente)",
        "smtp_server": smtp_server,
        "smtp_port": smtp_port,
        "smtp_user": smtp_user,
        "smtp_password": smtp_password,
        "from_email": from_email,
        "support_email": support_email,
        "use_tls": use_tls,
    }


def _format_alert_html(title: str, ticker: str, body_text: str, support_email: str) -> str:
    """Formata o alerta em HTML escuro responsivo estilo terminal institucional."""
    safe_title = html.escape(title)
    safe_tk = html.escape(ticker or "WATCHLIST")
    safe_body = html.escape(body_text).replace("\n", "<br/>")
    safe_sup = html.escape(support_email)
    return f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#0B1120;color:#F1F5F9;padding:24px;">
      <div style="max-width:580px;margin:0 auto;background:#0A192F;border:1px solid #1E293B;border-radius:6px;overflow:hidden;">
        <div style="background:#070E1C;border-bottom:1px solid #1E293B;padding:14px 20px;">
          <span style="display:inline-block;background:#2563EB;color:#FFF;font-size:11px;font-weight:700;padding:3px 8px;border-radius:4px;letter-spacing:.06em;">COREASSETS</span>
          <span style="display:inline-block;margin-left:8px;color:#06B6D4;font-size:12px;font-weight:700;">{safe_tk}</span>
        </div>
        <div style="padding:20px;">
          <h2 style="margin:0 0 10px;font-size:18px;color:#F1F5F9;">{safe_title}</h2>
          <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#CBD5E1;">{safe_body}</p>
          <div style="border-top:1px solid #1E293B;padding-top:12px;font-size:12px;color:#94A3B8;">
            Aviso Educacional: este alerta automático tem caráter informativo e não constitui recomendação de investimento.<br/>
            Suporte oficial: <a href="mailto:{safe_sup}" style="color:#06B6D4;text-decoration:none;">{safe_sup}</a>
          </div>
        </div>
      </div>
    </div>
    """.strip()


def send_email_alert(
    to_email: str,
    subject: str,
    body_text: str,
    *,
    body_html: str | None = None,
    ticker: str | None = None,
    timeout: int = 12,
) -> dict[str, Any]:
    """Envia um alerta formatado (HTML + texto claro) via SMTP para o e-mail do utilizador."""
    recipient = str(to_email or "").strip().lower()
    if not recipient or not _EMAIL_RE.match(recipient):
        logger.warning("[notifier] E-mail de destino inválido: %r", to_email)
        return {"sent": False, "smtp_active": False, "error": "E-mail de destino inválido."}

    cfg = check_smtp_env_status()
    if not cfg["smtp_active"]:
        logger.info("[notifier] SMTP pendente — alerta registado apenas no portal para %s (%s).", recipient, subject)
        return {
            "sent": False,
            "smtp_active": False,
            "mode": "portal_only",
            "recipient": recipient,
            "message": cfg["message"],
        }

    try:
        html_part = body_html or _format_alert_html(
            title=subject,
            ticker=ticker or "WATCHLIST",
            body_text=body_text,
            support_email=cfg["support_email"],
        )

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = cfg["from_email"]
        msg["To"] = recipient
        msg["Reply-To"] = cfg["support_email"]
        msg.attach(MIMEText(body_text, "plain", "utf-8"))
        msg.attach(MIMEText(html_part, "html", "utf-8"))

        port = int(cfg["smtp_port"])
        server_host = cfg["smtp_server"]

        if port == 465:
            with smtplib.SMTP_SSL(server_host, port, timeout=timeout) as server:
                server.login(cfg["smtp_user"], cfg["smtp_password"])
                server.sendmail(cfg["from_email"], [recipient], msg.as_string())
        else:
            with smtplib.SMTP(server_host, port, timeout=timeout) as server:
                server.ehlo()
                if cfg["use_tls"]:
                    server.starttls()
                    server.ehlo()
                server.login(cfg["smtp_user"], cfg["smtp_password"])
                server.sendmail(cfg["from_email"], [recipient], msg.as_string())

        logger.info("[notifier] E-mail de alerta enviado com sucesso para %s (%s).", recipient, ticker or "-")
        return {
            "sent": True,
            "smtp_active": True,
            "mode": "smtp",
            "recipient": recipient,
        }
    except Exception as exc:
        logger.error("[notifier] Falha ao enviar e-mail SMTP para %s (%s): %s", recipient, ticker or "-", exc)
        return {
            "sent": False,
            "smtp_active": True,
            "mode": "smtp_error",
            "recipient": recipient,
            "error": f"{exc.__class__.__name__}: {exc}",
        }


__all__ = ["check_smtp_env_status", "send_email_alert"]
