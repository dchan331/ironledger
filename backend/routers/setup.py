"""First-run onboarding and target calculation endpoints."""

from fastapi import APIRouter, Depends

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

router = APIRouter(prefix="/api/setup", tags=["setup"])


@router.get("/status")
async def setup_status(settings: Settings = Depends(get_settings)) -> dict:
    from backend.main import check_ollama_reachable, is_db_initialized

    initialized = is_db_initialized(settings.db_path)
    profile = None
    if initialized:
        with db_session(settings.db_path) as conn:
            row = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
            if row:
                profile = dict(row)

    ollama_reachable = await check_ollama_reachable(settings)
    return {
        "initialized": initialized,
        "profile": profile,
        "ollama_reachable": ollama_reachable,
        "mock_ollama": settings.mock_ollama,
        "ollama_model": settings.ollama_model,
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
    settings: Settings = Depends(get_settings),
) -> dict:
    return initialize_database(settings.db_path, req)
