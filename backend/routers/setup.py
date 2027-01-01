"""First-run onboarding, multi-user registration, and target calculation endpoints."""

from fastapi import APIRouter, Depends, Query, Request, Response

from backend.config import Settings, get_settings
from backend.db import db_session
from backend.nutrition_math import (
    TargetCalculationRequest,
    TargetCalculationResult,
    calculate_targets,
)
from backend.setup_service import (
    InitializeSetupRequest,
    initialize_database,
    load_presets,
)
from backend.users import (
    USER_COOKIE_NAME,
    ensure_default_user_migrated,
    get_active_settings,
    list_users,
    register_new_user,
    resolve_active_user,
    update_user_record,
)

router = APIRouter(prefix="/api/setup", tags=["setup"])

COOKIE_MAX_AGE = 60 * 60 * 24 * 365  # 1 year


@router.get("/status")
async def setup_status(
    request: Request,
    active_settings: Settings = Depends(get_active_settings),
    base_settings: Settings = Depends(get_settings),
) -> dict:
    from backend.main import check_ollama_reachable, is_db_initialized

    ensure_default_user_migrated(base_settings)
    active_user = resolve_active_user(request, base_settings)
    initialized = is_db_initialized(active_settings.db_path)
    profile = None
    if initialized:
        with db_session(active_settings.db_path) as conn:
            row = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
            if row:
                profile = dict(row)

    ollama_reachable = await check_ollama_reachable(active_settings)
    return {
        "initialized": initialized,
        "profile": profile,
        "active_user": (
            {"slug": active_user["slug"], "display_name": active_user["display_name"]}
            if active_user
            else None
        ),
        "user_count": len(list_users(base_settings.db_path)),
        "ollama_reachable": ollama_reachable,
        "mock_ollama": active_settings.mock_ollama,
        "ollama_model": active_settings.ollama_model,
    }


@router.get("/presets")
def setup_presets() -> dict:
    return load_presets()


@router.post("/calculate-targets", response_model=TargetCalculationResult)
def setup_calculate_targets(req: TargetCalculationRequest) -> TargetCalculationResult:
    return calculate_targets(req)


@router.post("/initialize")
def setup_initialize(
    req: InitializeSetupRequest,
    request: Request,
    response: Response,
    mode: str = Query("default"),
    base_settings: Settings = Depends(get_settings),
) -> dict:
    ensure_default_user_migrated(base_settings)
    existing_users = list_users(base_settings.db_path)
    active_user = resolve_active_user(request, base_settings)

    creating_new = mode == "new" or req.create_new_user or len(existing_users) == 0
    if creating_new:
        user_record = register_new_user(
            base_settings.db_path,
            display_name=req.display_name or "Athlete",
            telegram_chat_id=req.telegram_chat_id,
            use_primary_db_if_first=(len(existing_users) == 0),
        )
        target_db = user_record["db_path"]
    else:
        assert active_user is not None
        user_record = (
            update_user_record(
                base_settings.db_path,
                slug=active_user["slug"],
                display_name=req.display_name or active_user["display_name"],
                telegram_chat_id=req.telegram_chat_id,
                update_telegram=(req.telegram_chat_id is not None),
            )
            or active_user
        )
        target_db = user_record["db_path"]

    result = initialize_database(target_db, req)
    response.set_cookie(
        key=USER_COOKIE_NAME,
        value=user_record["slug"],
        max_age=COOKIE_MAX_AGE,
        samesite="lax",
        httponly=False,
    )
    result["user"] = {
        "slug": user_record["slug"],
        "display_name": user_record["display_name"],
    }
    return result
