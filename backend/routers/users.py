"""Multi-user listing, switching, and per-user Telegram linking endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.config import Settings, get_settings
from backend.users import (
    USER_COOKIE_NAME,
    ensure_default_user_migrated,
    get_user_by_slug,
    list_users,
    resolve_active_user,
    update_user_record,
)

router = APIRouter(prefix="/api/users", tags=["users"])

COOKIE_MAX_AGE = 60 * 60 * 24 * 365  # 1 year


class SelectUserRequest(BaseModel):
    slug: str = Field(..., min_length=1, max_length=64)


class LinkTelegramRequest(BaseModel):
    telegram_chat_id: Optional[str] = None


@router.get("")
def get_users(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ensure_default_user_migrated(settings)
    active = resolve_active_user(request, settings)
    users = [
        {
            "slug": u["slug"],
            "display_name": u["display_name"],
            "telegram_chat_id": u["telegram_chat_id"],
            "telegram_linked": bool(u["telegram_chat_id"]),
            "created_at": u["created_at"],
        }
        for u in list_users(settings.db_path)
    ]
    return {
        "users": users,
        "active_slug": active["slug"] if active else None,
        "active_user": (
            {
                "slug": active["slug"],
                "display_name": active["display_name"],
                "telegram_chat_id": active["telegram_chat_id"],
                "telegram_linked": bool(active["telegram_chat_id"]),
            }
            if active
            else None
        ),
    }


@router.post("/select")
def select_user(
    req: SelectUserRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ensure_default_user_migrated(settings)
    user = get_user_by_slug(settings.db_path, req.slug)
    if not user:
        raise HTTPException(status_code=404, detail=f"User '{req.slug}' not found.")

    response.set_cookie(
        key=USER_COOKIE_NAME,
        value=user["slug"],
        max_age=COOKIE_MAX_AGE,
        samesite="lax",
        httponly=False,
    )
    return {
        "ok": True,
        "active_slug": user["slug"],
        "display_name": user["display_name"],
    }


@router.put("/{slug}/telegram")
def link_user_telegram(
    slug: str,
    req: LinkTelegramRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ensure_default_user_migrated(settings)
    updated = update_user_record(
        settings.db_path,
        slug=slug,
        telegram_chat_id=req.telegram_chat_id,
        update_telegram=True,
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"User '{slug}' not found.")

    return {
        "ok": True,
        "slug": updated["slug"],
        "telegram_chat_id": updated["telegram_chat_id"],
        "telegram_linked": bool(updated["telegram_chat_id"]),
    }
