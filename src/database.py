"""Camada de persistência Multi-Tenant em SQLite (`src/database.py`).

Garante persistência definitiva de usuários, watchlist pessoal, regras customizadas de alerta,
notificações no portal (`notificacoes_portal`), snapshots de mercado e histórico anti-spam com:
- Resolução centralizada do caminho do banco via `DB_PATH` (ou `WATCHLIST_DB_PATH`),
  com detecção automática de Persistent Disk no Render (`/var/data/database.db`)
  e fallback seguro local (`<projeto>/database.db`).
- Criação automática do diretório pai e modo WAL (`PRAGMA journal_mode = WAL`)
  para durabilidade e concorrência segura entre FastAPI e APScheduler.
- Migrações estritamente não-destrutivas (`CREATE TABLE IF NOT EXISTS` / `ALTER TABLE`).
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RENDER_PERSISTENT_DIR = Path("/var/data")


def resolve_db_path() -> tuple[Path, str]:
    """Resolve o caminho definitivo e persistente do banco SQLite.

    Prioridade:
    1. Variável de ambiente `DB_PATH` (ex: `/var/data/database.db` no Render)
    2. Variável de ambiente `WATCHLIST_DB_PATH` (compatibilidade retroativa)
    3. Detecção automática de Persistent Disk do Render (`/var/data`) se existir e for gravável
    4. Fallback local estável na raiz do projeto (`<PROJECT_ROOT>/database.db`)
    """
    env_db = (os.environ.get("DB_PATH") or "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve(), "env:DB_PATH"

    env_legacy = (os.environ.get("WATCHLIST_DB_PATH") or "").strip()
    if env_legacy:
        return Path(env_legacy).expanduser().resolve(), "env:WATCHLIST_DB_PATH"

    try:
        if RENDER_PERSISTENT_DIR.exists() and RENDER_PERSISTENT_DIR.is_dir() and os.access(RENDER_PERSISTENT_DIR, os.W_OK):
            return (RENDER_PERSISTENT_DIR / "database.db").resolve(), "render_persistent_disk:/var/data"
    except Exception:
        pass

    return (PROJECT_ROOT / "database.db").resolve(), "local_fallback:PROJECT_ROOT"


DB_PATH, DB_PATH_SOURCE = resolve_db_path()


def get_effective_db_path(db_path: Path | None = None) -> Path:
    """Retorna o caminho efetivo do SQLite (respeita `DB_PATH` dinâmico se alterado em runtime)."""
    if db_path is not None:
        return Path(db_path).expanduser().resolve()
    env_override = (os.environ.get("DB_PATH") or os.environ.get("WATCHLIST_DB_PATH") or "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    return DB_PATH


@contextmanager
def get_db_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Abre conexão SQLite durável (WAL + foreign_keys + busy_timeout) garantindo diretório pai."""
    target = get_effective_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(target), timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _existing_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r["name"]) for r in rows}


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def init_db(db_path: Path | None = None) -> dict[str, Any]:
    """Inicializa o banco SQLite de forma 100% não-destrutiva e aplica migrações seguras."""
    target = get_effective_db_path(db_path)
    with get_db_connection(target) as conn:
        # 1. Tabela de usuários (Multi-Tenant + E-mail de alertas + Controle Anti-Spam Marketing CoreAssets)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                notification_email TEXT,
                email_alerts_enabled INTEGER NOT NULL DEFAULT 1,
                accepts_marketing INTEGER NOT NULL DEFAULT 1,
                last_marketing_email TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # Migração idempotente para bases `database.db` existentes (NUNCA apaga ou recria a tabela)
        user_cols = _existing_columns(conn, "users")
        if "notification_email" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN notification_email TEXT")
        if "email_alerts_enabled" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_alerts_enabled INTEGER NOT NULL DEFAULT 1")
        if "accepts_marketing" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN accepts_marketing INTEGER NOT NULL DEFAULT 1")
        if "last_marketing_email" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN last_marketing_email TEXT")

        # Preenche `notification_email` com o e-mail de cadastro por padrão para contas sem valor definido
        conn.execute(
            """
            UPDATE users
            SET notification_email = LOWER(TRIM(email))
            WHERE notification_email IS NULL OR TRIM(notification_email) = ''
            """
        )

        # Índice único case-insensitive para e-mail (protege contra duplicidades por caixa)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users (LOWER(email))")

        # 2. Tabela de Watchlist relacional por usuário (`user_id` + `ticker` + `data_adicao`, UNIQUE(user_id, ticker))
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                user_email TEXT NOT NULL,
                ticker TEXT NOT NULL,
                data_adicao TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, ticker),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        wl_cols = _existing_columns(conn, "user_watchlist")
        if "user_id" not in wl_cols:
            conn.execute("ALTER TABLE user_watchlist ADD COLUMN user_id INTEGER")
        if "data_adicao" not in wl_cols:
            conn.execute("ALTER TABLE user_watchlist ADD COLUMN data_adicao TEXT")
            conn.execute(
                "UPDATE user_watchlist SET data_adicao = COALESCE(created_at, ?) WHERE data_adicao IS NULL",
                (datetime.now(timezone.utc).isoformat(),),
            )

        # Sincroniza `user_id` retroativamente em registros legados
        conn.execute(
            """
            UPDATE user_watchlist
            SET user_id = (SELECT u.id FROM users u WHERE LOWER(u.email) = LOWER(user_watchlist.user_email))
            WHERE user_id IS NULL
            """
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_watchlist_uid_ticker ON user_watchlist (user_id, ticker)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_watchlist_email_ticker ON user_watchlist (LOWER(user_email), ticker)"
        )

        # 3. Tabela de Regras de Alerta Customizadas por Usuário (`user_alerts`)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                ticker TEXT NOT NULL,
                tipo_gatilho TEXT NOT NULL,
                horizonte TEXT,
                valor_parametro REAL NOT NULL,
                ativo INTEGER NOT NULL DEFAULT 1,
                ultimo_disparo_em TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        # Migração idempotente para garantir colunas de controle de disparo em bancos legados
        alert_cols = _existing_columns(conn, "user_alerts")
        if "ativo" not in alert_cols:
            conn.execute("ALTER TABLE user_alerts ADD COLUMN ativo INTEGER NOT NULL DEFAULT 1")
        if "ultimo_disparo_em" not in alert_cols:
            conn.execute("ALTER TABLE user_alerts ADD COLUMN ultimo_disparo_em TEXT")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_alerts_user_ativo ON user_alerts (user_id, ativo)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_alerts_ticker_ativo ON user_alerts (UPPER(ticker), ativo)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_alerts_ativo_disparo ON user_alerts (ativo, ultimo_disparo_em)"
        )

        # 4. Tabela de Notificações do Portal (`notificacoes_portal` — Sino e Central de Avisos)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notificacoes_portal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                alert_id INTEGER,
                ticker TEXT,
                tipo_gatilho TEXT,
                titulo TEXT,
                mensagem TEXT NOT NULL,
                lida INTEGER NOT NULL DEFAULT 0,
                email_enviado INTEGER NOT NULL DEFAULT 0,
                data TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (alert_id) REFERENCES user_alerts(id) ON DELETE SET NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_notificacoes_portal_user_lida_data "
            "ON notificacoes_portal (user_id, lida, data DESC)"
        )

        # Migração única não-destrutiva de eventuais registros legados da tabela `notificacoes`
        if _table_exists(conn, "notificacoes"):
            portal_cnt = int(conn.execute("SELECT COUNT(*) FROM notificacoes_portal").fetchone()[0])
            legacy_cnt = int(conn.execute("SELECT COUNT(*) FROM notificacoes").fetchone()[0])
            if portal_cnt == 0 and legacy_cnt > 0:
                conn.execute(
                    """
                    INSERT INTO notificacoes_portal (user_id, ticker, titulo, mensagem, lida, data)
                    SELECT n.user_id, n.ticker, n.titulo, n.mensagem, n.lida, n.data
                    FROM notificacoes n
                    INNER JOIN users u ON u.id = n.user_id
                    ORDER BY n.id ASC
                    """
                )

        # 5. Tabela de Snapshots Anteriores de Mercado (compara estado atual vs anterior sem spam)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS market_alert_snapshots (
                ticker TEXT PRIMARY KEY,
                market TEXT,
                last_price REAL,
                score_curto REAL,
                score_medio REAL,
                score_longo REAL,
                rank_curto INTEGER,
                rank_longo INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 6. Tabela de Histórico Anti-Spam (24h) do Motor de Alertas
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                trigger_type TEXT,
                sent_at REAL NOT NULL,
                recipients_count INTEGER DEFAULT 0,
                summary TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_alert_history_ticker_sent ON alert_history (ticker, sent_at)"
        )

        users_count = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        watchlist_count = int(conn.execute("SELECT COUNT(*) FROM user_watchlist").fetchone()[0])
        alerts_count = int(conn.execute("SELECT COUNT(*) FROM user_alerts").fetchone()[0])
        notifs_count = int(conn.execute("SELECT COUNT(*) FROM notificacoes_portal").fetchone()[0])
        journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])

    return {
        "db_path": str(target),
        "source": DB_PATH_SOURCE if db_path is None else "explicit_param",
        "exists": target.exists(),
        "journal_mode": journal_mode,
        "users_count": users_count,
        "watchlist_count": watchlist_count,
        "user_alerts_count": alerts_count,
        "notificacoes_count": notifs_count,
    }


def log_db_startup_status(db_path: Path | None = None) -> dict[str, Any]:
    """Emite log limpo no startup (sem senhas/tokens) com caminho real e status das tabelas."""
    stats = init_db(db_path)
    is_render = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    using_persistent_env = bool(os.environ.get("DB_PATH") or os.environ.get("WATCHLIST_DB_PATH"))
    path_str = stats["db_path"]

    print(
        f"[DB] SQLite pronto em: {path_str} "
        f"(origem={stats['source']} | journal={stats['journal_mode']} | "
        f"users={stats['users_count']} | user_watchlist={stats['watchlist_count']} | "
        f"user_alerts={stats['user_alerts_count']} | notificacoes_portal={stats['notificacoes_count']})"
    )
    if is_render and not using_persistent_env and not path_str.startswith("/var/data"):
        print(
            "[DB][AVISO RENDER] Executando no Render sem Persistent Disk configurado! "
            "Para evitar perda de dados em deploys/restarts, anexe um Disk em '/var/data' "
            "e defina a variável de ambiente DB_PATH=/var/data/database.db no painel do Render."
        )
    return stats
