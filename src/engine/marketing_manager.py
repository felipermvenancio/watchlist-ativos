"""Módulo de Comunicações Executivas com IA e Controle Severo Anti-Spam (`src/engine/marketing_manager.py`).

Responsabilidades:
1. `generate_update_email(raw_notes)`: Aciona LLM (Gemini ou Claude via variáveis de ambiente, com redator
   institucional determinístico de contingência) usando estritamente o System Prompt de Head de Produto CoreAssets,
   garantindo texto elegante, sem clickbait e limitado a no máximo 3 parágrafos curtos.
2. Controle Anti-Spam no SQLite (`users.accepts_marketing` e `users.last_marketing_email`):
   - Respeita opt-out imediato (`accepts_marketing = 0`) e impõe **Cooldown rígido de 15 dias** entre envios.
3. Montagem Híbrida Imutável:
   - Concatena `BLOCO 1 (Texto da IA)` + `BLOCO 2 (Rodapé Legal Hardcoded com [LINK_DESCADASTRO])` e dispara via `notifier.py`.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

from src.database import get_db_connection, init_db
from src.utils.notifier import check_smtp_env_status, send_email_alert

logger = logging.getLogger(__name__)

MARKETING_COOLDOWN_DAYS = 15

EXECUTIVE_UPDATE_SYSTEM_PROMPT = (
    "Você é o Head de Produto da plataforma quantitativa CoreAssets. O administrador vai fornecer notas brutas "
    "sobre novas atualizações ou promoções. Sua tarefa é transformar isso num e-mail de no máximo 3 parágrafos curtos.\n"
    "REGRAS:\n"
    "- Explique o básico das principais mudanças de forma objetiva, elegante e profissional.\n"
    "- Proibido usar linguagem de vendedor agressivo, clickbait ou excesso de pontuação. Seja um comunicador institucional.\n"
    "- Vá direto ao ponto, destacando o valor funcional da atualização."
)


def _sanitize_and_cap_paragraphs(text: str, max_paragraphs: int = 3) -> str:
    """Garante no máximo 3 parágrafos curtos e remove excessos de pontuação agressiva (`!!!`, `???`)."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    cleaned = re.sub(r"!{2,}", ".", cleaned)
    cleaned = re.sub(r"\?{2,}", "?", cleaned)
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    if len(paragraphs) > max_paragraphs:
        paragraphs = paragraphs[:max_paragraphs]
    return "\n\n".join(paragraphs)


def _call_gemini_llm(raw_notes: str, api_key: str) -> str | None:
    """Consulta a API oficial do Google Gemini aplicando `EXECUTIVE_UPDATE_SYSTEM_PROMPT`."""
    model = (os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": EXECUTIVE_UPDATE_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": raw_notes}]}],
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 480},
    }
    resp = requests.post(url, params={"key": api_key}, json=payload, timeout=18)
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        return None
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    text = "".join(str(p.get("text") or "") for p in parts).strip()
    return text or None


def _call_claude_llm(raw_notes: str, api_key: str) -> str | None:
    """Consulta a API oficial da Anthropic (Claude) aplicando `EXECUTIVE_UPDATE_SYSTEM_PROMPT`."""
    model = (os.environ.get("CLAUDE_MODEL") or "claude-3-5-sonnet-latest").strip()
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 480,
        "temperature": 0.35,
        "system": EXECUTIVE_UPDATE_SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": raw_notes}],
    }
    resp = requests.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload, timeout=18)
    resp.raise_for_status()
    data = resp.json()
    blocks = data.get("content") or []
    text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)).strip()
    return text or None


def _fallback_institutional_writer(raw_notes: str) -> str:
    """Redator institucional determinístico caso chaves de LLM (`GEMINI_API_KEY`/`ANTHROPIC_API_KEY`) não estejam ativas."""
    lines = [
        re.sub(r"^[\s•\-\*\d\.\)]+", "", ln).strip().rstrip(".")
        for ln in str(raw_notes or "").splitlines()
        if ln.strip()
    ]
    if not lines:
        lines = ["aprimoramentos estruturais nos motores de análise e estabilidade da plataforma"]

    if len(lines) == 1:
        changes_summary = f"implementamos {lines[0]}"
    else:
        joined = "; ".join(lines[:4])
        changes_summary = f"consolidamos as seguintes evoluções na plataforma: {joined}"

    p1 = (
        "Prezado investidor, concluímos um novo ciclo de evolução técnica na plataforma CoreAssets "
        "com foco em precisão analítica e clareza na tomada de decisão."
    )
    p2 = f"Nesta atualização, {changes_summary}."
    p3 = (
        "Os recursos já estão disponíveis diretamente no seu terminal para apoiar o acompanhamento "
        "objetivo da sua carteira e dos indicadores de mercado."
    )
    return f"{p1}\n\n{p2}\n\n{p3}"


def generate_update_email(raw_notes: str) -> str:
    """Transforma notas brutas do administrador em um comunicado executivo de até 3 parágrafos curtos."""
    notes = str(raw_notes or "").strip()
    if not notes:
        raise ValueError("As notas brutas (`raw_notes`) não podem estar vazias.")

    gemini_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    claude_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()

    if gemini_key:
        try:
            out = _call_gemini_llm(notes, gemini_key)
            if out:
                return _sanitize_and_cap_paragraphs(out, max_paragraphs=3)
        except Exception as exc:
            logger.warning("[marketing_manager] Falha na chamada Gemini (%s); tentando próximo provedor.", exc)

    if claude_key:
        try:
            out = _call_claude_llm(notes, claude_key)
            if out:
                return _sanitize_and_cap_paragraphs(out, max_paragraphs=3)
        except Exception as exc:
            logger.warning("[marketing_manager] Falha na chamada Claude (%s); acionando redator institucional local.", exc)

    return _sanitize_and_cap_paragraphs(_fallback_institutional_writer(notes), max_paragraphs=3)


# ============================================================================
# ASSINATURA DE DESCADASTRO E CONTROLE DE COOLDOWN DE 15 DIAS
# ============================================================================
def _unsubscribe_secret() -> bytes:
    raw = (
        os.environ.get("UNSUBSCRIBE_SECRET")
        or os.environ.get("ADMIN_API_TOKEN")
        or os.environ.get("SMTP_PASSWORD")
        or "coreassets-institutional-unsubscribe-key"
    )
    return raw.encode("utf-8")


def sign_unsubscribe_token(user_id: int, email: str) -> str:
    msg = f"{int(user_id)}:{str(email).strip().lower()}".encode("utf-8")
    return hmac.new(_unsubscribe_secret(), msg, hashlib.sha256).hexdigest()[:32]


def verify_unsubscribe_token(user_id: int, email: str, token: str) -> bool:
    expected = sign_unsubscribe_token(user_id, email)
    return hmac.compare_digest(expected, str(token or "").strip())


def build_unsubscribe_link(user_id: int, email: str, base_url: str | None = None) -> str:
    root = (base_url or os.environ.get("PUBLIC_BASE_URL") or "http://127.0.0.1:5000").rstrip("/")
    sig = sign_unsubscribe_token(user_id, email)
    qs = urlencode({"uid": int(user_id), "email": str(email).strip().lower(), "sig": sig})
    return f"{root}/api/marketing/unsubscribe?{qs}"


def unsubscribe_user_marketing(user_id: int, email: str, sig: str, *, db_path: Path | None = None) -> bool:
    """Desativa `accepts_marketing` no SQLite após validar assinatura HMAC do link de descadastro."""
    clean_email = str(email or "").strip().lower()
    if not verify_unsubscribe_token(user_id, clean_email, sig):
        return False
    init_db(db_path)
    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            "UPDATE users SET accepts_marketing = 0 WHERE id = ? AND LOWER(email) = ?",
            (int(user_id), clean_email),
        )
        return int(cur.rowcount or 0) > 0


def is_within_marketing_cooldown(
    last_marketing_email: str | None,
    *,
    cooldown_days: int = MARKETING_COOLDOWN_DAYS,
    now_utc: datetime | None = None,
) -> bool:
    """Retorna `True` (bloqueia envio) se o utilizador recebeu e-mail de atualização nos últimos `cooldown_days` dias."""
    if not last_marketing_email or cooldown_days <= 0:
        return False
    try:
        raw = str(last_marketing_email).strip().replace("Z", "+00:00")
        last_dt = datetime.fromisoformat(raw)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        ref_now = now_utc or datetime.now(timezone.utc)
        return (ref_now - last_dt) < timedelta(days=cooldown_days)
    except Exception:
        return False


def compose_hybrid_marketing_email(ai_text: str, unsubscribe_link: str) -> tuple[str, str]:
    """Monta o corpo híbrido imutável (BLOCO 1 da IA + BLOCO 2 Rodapé Legal Hardcoded) em texto puro e HTML."""
    clean_ai = str(ai_text or "").strip()
    legal_footer_plain = (
        f"Você está recebendo este e-mail porque é cliente CoreAssets. "
        f"Para não receber mais nossas atualizações, responda SAIR ou clique aqui {unsubscribe_link}."
    )
    # Montagem via f-string concatenando BLOCO 1 + BLOCO 2 conforme especificação estrita
    body_text = f"{clean_ai}\n\n{legal_footer_plain}"

    paragraphs_html = "".join(
        f"<p style='margin:0 0 14px;font-size:14px;line-height:1.65;color:#E2E8F0;'>{html.escape(p)}</p>"
        for p in clean_ai.split("\n\n")
        if p.strip()
    )
    safe_link = html.escape(unsubscribe_link, quote=True)
    body_html = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#0B1120;color:#F1F5F9;padding:24px;">
      <div style="max-width:580px;margin:0 auto;background:#0A192F;border:1px solid #1E293B;border-radius:6px;overflow:hidden;">
        <div style="background:#070E1C;border-bottom:1px solid #1E293B;padding:16px 22px;">
          <span style="display:inline-block;background:#1E293B;color:#38BDF8;font-size:11px;font-weight:700;padding:3px 9px;border-radius:4px;letter-spacing:.08em;">COREASSETS · COMUNICADO DE PRODUTO</span>
        </div>
        <div style="padding:22px;">
          {paragraphs_html}
          <div style="border-top:1px solid #1E293B;margin-top:20px;padding-top:14px;font-size:12px;line-height:1.55;color:#94A3B8;">
            Você está recebendo este e-mail porque é cliente CoreAssets. Para não receber mais nossas atualizações,
            responda SAIR ou clique aqui <a href="{safe_link}" style="color:#38BDF8;text-decoration:underline;">[LINK_DESCADASTRO]</a>.
          </div>
        </div>
      </div>
    </div>
    """.strip()

    return body_text, body_html


def execute_executive_broadcast(
    *,
    subject: str,
    raw_notes: str,
    base_url: str | None = None,
    cooldown_days: int = MARKETING_COOLDOWN_DAYS,
    dry_run: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Gera o texto executivo com IA, aplica filtro de opt-out e Cooldown de 15 dias e dispara via `notifier.py`."""
    clean_subject = str(subject or "").strip()
    if not clean_subject:
        raise ValueError("O assunto (`subject`) é obrigatório.")

    ai_text = generate_update_email(raw_notes)
    smtp_status = check_smtp_env_status()

    init_db(db_path)
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, email, notification_email, accepts_marketing, last_marketing_email
            FROM users
            ORDER BY id ASC
            """
        ).fetchall()

    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()

    stats: dict[str, Any] = {
        "status": "ok",
        "subject": clean_subject,
        "ai_body": ai_text,
        "smtp_active": bool(smtp_status["smtp_active"]),
        "dry_run": bool(dry_run),
        "cooldown_days": cooldown_days,
        "total_users": len(rows),
        "eligible_users": 0,
        "emails_sent": 0,
        "skipped_opted_out": 0,
        "skipped_cooldown_15d": 0,
        "failed_deliveries": 0,
    }

    for r in rows:
        uid = int(r["id"])
        account_email = str(r["email"] or "").strip().lower()
        target_email = str(r["notification_email"] or account_email).strip().lower()
        accepts = bool(r["accepts_marketing"]) if r["accepts_marketing"] is not None else True

        if not accepts:
            stats["skipped_opted_out"] += 1
            continue

        if is_within_marketing_cooldown(r["last_marketing_email"], cooldown_days=cooldown_days, now_utc=now_utc):
            stats["skipped_cooldown_15d"] += 1
            continue

        stats["eligible_users"] += 1
        if dry_run:
            continue

        unsub_link = build_unsubscribe_link(uid, account_email, base_url=base_url)
        body_text, body_html = compose_hybrid_marketing_email(ai_text, unsub_link)

        try:
            send_res = send_email_alert(
                to_email=target_email,
                subject=clean_subject,
                body_text=body_text,
                body_html=body_html,
                ticker="COREASSETS",
            )
            if send_res.get("sent"):
                stats["emails_sent"] += 1
                with get_db_connection(db_path) as conn:
                    conn.execute(
                        "UPDATE users SET last_marketing_email = ? WHERE id = ?",
                        (now_iso, uid),
                    )
            else:
                stats["failed_deliveries"] += 1
        except Exception as exc:
            stats["failed_deliveries"] += 1
            logger.error("[marketing_manager] Erro ao disparar broadcast para user_id=%s: %s", uid, exc)

    # Inclui também uma prévia completa (BLOCO 1 + BLOCO 2) com placeholder para auditoria do administrador
    preview_plain, _ = compose_hybrid_marketing_email(ai_text, "[LINK_DESCADASTRO]")
    stats["composed_preview"] = preview_plain
    return stats


__all__ = [
    "EXECUTIVE_UPDATE_SYSTEM_PROMPT",
    "MARKETING_COOLDOWN_DAYS",
    "build_unsubscribe_link",
    "compose_hybrid_marketing_email",
    "execute_executive_broadcast",
    "generate_update_email",
    "is_within_marketing_cooldown",
    "unsubscribe_user_marketing",
]
