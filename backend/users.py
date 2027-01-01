"""SQLite-per-user registry and request-scoped tenant resolution for IronLedger."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
from typing import Any, Optional

from fastapi import Depends, Request

from backend.config import Settings, get_settings
from backend.db import db_session

USER_COOKIE_NAME = "ironledger_user"

REGISTRY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    slug TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    db_path TEXT NOT NULL UNIQUE,
    telegram_chat_id TEXT UNIQUE,
    created_at TEXT NOT NULL
);
"""


def registry_db_path(base_db_path: str) -> str:
    """Place users_registry.db alongside the primary DB_PATH."""
    base = Path(base_db_path)
    return str(base.parent / "users_registry.db")


def init_registry(base_db_path: str) -> str:
    reg_path = registry_db_path(base_db_path)
    with db_session(reg_path) as conn:
        conn.executescript(REGISTRY_SCHEMA_SQL)
    return reg_path


def slugify_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return cleaned[:32] or "athlete"


def ensure_default_user_migrated(settings: Settings) -> None:
    """Auto-register an already-initialized single-user fitness.db into users_registry.db."""
    reg_path = init_registry(settings.db_path)
    with db_session(reg_path) as reg_conn:
        count = reg_conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count > 0:
            return

    primary = Path(settings.db_path)
    if not primary.is_file():
        return

    # Check if the existing single-user DB is initialized
    try:
        with sqlite3.connect(f"file:{primary}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            init_row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'initialized'"
            ).fetchone()
            if not init_row or str(init_row["value"]) != "1":
                return
            prof = conn.execute("SELECT display_name FROM user_profile WHERE id = 1").fetchone()
            display_name = (prof["display_name"] if prof and prof["display_name"] else "Primary User").strip()
    except sqlite3.Error:
        return

    slug = slugify_name(display_name)
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tg_chat = (settings.telegram_chat_id or "").strip() or None
    with db_session(reg_path) as reg_conn:
        reg_conn.execute(
            """
            INSERT OR IGNORE INTO users (slug, display_name, db_path, telegram_chat_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (slug, display_name, str(primary), tg_chat, now_iso),
        )


def list_users(base_db_path: str) -> list[dict[str, Any]]:
    reg_path = init_registry(base_db_path)
    with db_session(reg_path) as conn:
        rows = conn.execute(
            "SELECT slug, display_name, db_path, telegram_chat_id, created_at FROM users ORDER BY created_at ASC, slug ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_user_by_slug(base_db_path: str, slug: str) -> Optional[dict[str, Any]]:
    reg_path = init_registry(base_db_path)
    with db_session(reg_path) as conn:
        row = conn.execute(
            "SELECT slug, display_name, db_path, telegram_chat_id, created_at FROM users WHERE slug = ?",
            (slug.strip().lower(),),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_telegram_chat(base_db_path: str, chat_id: str) -> Optional[dict[str, Any]]:
    reg_path = init_registry(base_db_path)
    with db_session(reg_path) as conn:
        row = conn.execute(
            "SELECT slug, display_name, db_path, telegram_chat_id, created_at FROM users WHERE telegram_chat_id = ?",
            (str(chat_id).strip(),),
        ).fetchone()
    return dict(row) if row else None


def register_new_user(
    base_db_path: str,
    display_name: str,
    telegram_chat_id: Optional[str] = None,
    use_primary_db_if_first: bool = True,
) -> dict[str, Any]:
    """Allocate a unique slug and isolated SQLite DB path for a new user."""
    reg_path = init_registry(base_db_path)
    base_slug = slugify_name(display_name)
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tg_val = (telegram_chat_id or "").strip() or None

    with db_session(reg_path) as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        slug = base_slug
        suffix = 2
        while conn.execute("SELECT 1 FROM users WHERE slug = ?", (slug,)).fetchone():
            slug = f"{base_slug}-{suffix}"
            suffix += 1

        if use_primary_db_if_first and existing_count == 0:
            user_db_path = str(Path(base_db_path))
        else:
            users_dir = Path(base_db_path).parent / "users"
            users_dir.mkdir(parents=True, exist_ok=True)
            user_db_path = str(users_dir / f"{slug}.db")

        if tg_val:
            conn.execute(
                "UPDATE users SET telegram_chat_id = NULL WHERE telegram_chat_id = ?",
                (tg_val,),
            )

        conn.execute(
            """
            INSERT INTO users (slug, display_name, db_path, telegram_chat_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (slug, display_name.strip() or slug.title(), user_db_path, tg_val, now_iso),
        )
        row = conn.execute(
            "SELECT slug, display_name, db_path, telegram_chat_id, created_at FROM users WHERE slug = ?",
            (slug,),
        ).fetchone()
    return dict(row)


def update_user_record(
    base_db_path: str,
    slug: str,
    display_name: Optional[str] = None,
    telegram_chat_id: Optional[str] = None,
    update_telegram: bool = False,
) -> Optional[dict[str, Any]]:
    """Update a user's display name or linked Telegram chat ID."""
    reg_path = init_registry(base_db_path)
    with db_session(reg_path) as conn:
        existing = conn.execute(
            "SELECT * FROM users WHERE slug = ?", (slug,)
        ).fetchone()
        if not existing:
            return None

        new_name = (display_name.strip() if display_name else existing["display_name"])
        new_tg = existing["telegram_chat_id"]
        if update_telegram:
            new_tg = (telegram_chat_id or "").strip() or None
            if new_tg:
                conn.execute(
                    "UPDATE users SET telegram_chat_id = NULL WHERE telegram_chat_id = ? AND slug != ?",
                    (new_tg, slug),
                )

        conn.execute(
            "UPDATE users SET display_name = ?, telegram_chat_id = ? WHERE slug = ?",
            (new_name, new_tg, slug),
        )
        row = conn.execute(
            "SELECT slug, display_name, db_path, telegram_chat_id, created_at FROM users WHERE slug = ?",
            (slug,),
        ).fetchone()
    return dict(row) if row else None


def resolve_active_user(request: Request, settings: Settings) -> Optional[dict[str, Any]]:
    """Resolve the active user record from header, query param, cookie, or default user."""
    ensure_default_user_migrated(settings)
    requested_slug = (
        request.headers.get("X-IronLedger-User")
        or request.query_params.get("user")
        or request.cookies.get(USER_COOKIE_NAME)
        or ""
    ).strip().lower()

    if requested_slug:
        user = get_user_by_slug(settings.db_path, requested_slug)
        if user:
            return user

    users = list_users(settings.db_path)
    return users[0] if users else None


def get_active_settings(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Settings:
    """FastAPI dependency returning Settings scoped to the active user's isolated SQLite DB."""
    user = resolve_active_user(request, settings)
    if user and user["db_path"] != settings.db_path:
        return settings.model_copy(update={"db_path": user["db_path"]})
    return settings
