"""FastAPI entrypoint and health diagnostics for IronLedger."""

import asyncio
from contextlib import asynccontextmanager
import sqlite3
from pathlib import Path
from typing import AsyncIterator

import httpx
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from backend.config import Settings, get_settings
from backend.db import init_schema
from backend.routers.accountability import router as accountability_router
from backend.routers.cardio import router as cardio_router
from backend.routers.checkin import router as checkin_router
from backend.routers.meal_plan import nutrition_router, router as meal_plan_router
from backend.routers.setup import router as setup_router
from backend.routers.trends import router as trends_router
from backend.routers.users import router as users_router
from backend.routers.workouts import router as workouts_router
from backend.telegram_bot import TelegramBotRunner
from backend.users import ensure_default_user_migrated, get_active_settings

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def is_db_initialized(db_path: str) -> bool:
    """Check whether the SQLite database exists and has app_meta.initialized = '1'."""
    path = Path(db_path)
    if not path.is_file():
        return False
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'initialized'"
            ).fetchone()
            return bool(row and str(row[0]) == "1")
    except sqlite3.Error:
        return False


async def check_ollama_reachable(settings: Settings) -> bool:
    """Probe the configured Ollama server unless MOCK_OLLAMA mode is enabled."""
    if settings.mock_ollama:
        return False
    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            response = await client.get(url)
            return response.status_code == 200
    except httpx.HTTPError:
        return False


def create_app(settings_override: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        active = settings_override or get_settings()
        init_schema(active.db_path)
        ensure_default_user_migrated(active)
        bot_task: asyncio.Task[None] | None = None
        if active.telegram_bot_token and settings_override is None:
            runner = TelegramBotRunner(active)
            bot_task = asyncio.create_task(runner.run_forever())
        try:
            yield
        finally:
            if bot_task is not None:
                bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="IronLedger",
        description="Self-hosted personal fitness, nutrition, and accountability tracker.",
        version="0.1.0",
        lifespan=lifespan,
    )
    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings_override

    app.include_router(setup_router)
    app.include_router(users_router)
    app.include_router(accountability_router)
    app.include_router(workouts_router)
    app.include_router(cardio_router)
    app.include_router(checkin_router)
    app.include_router(meal_plan_router)
    app.include_router(nutrition_router)
    app.include_router(trends_router)

    @app.get("/manifest.json")
    async def manifest() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "manifest.json", media_type="application/manifest+json")

    @app.get("/icon.svg")
    async def icon_svg() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "icon.svg", media_type="image/svg+xml")

    @app.get("/", response_model=None)
    async def root(settings: Settings = Depends(get_active_settings)):
        if not is_db_initialized(settings.db_path):
            return RedirectResponse(url="/setup", status_code=302)
        index_file = FRONTEND_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return HTMLResponse("<h1>IronLedger Initialized</h1><p><a href='/setup'>Re-run Setup</a></p>")

    @app.get("/setup")
    async def setup_page() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "setup.html")

    @app.get("/users")
    async def users_page() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "users.html")

    @app.get("/api/health")
    async def health(settings: Settings = Depends(get_settings)) -> dict:
        ollama_reachable = await check_ollama_reachable(settings)
        return {
            "status": "ok",
            "app_profile": settings.app_profile,
            "ollama_model": settings.ollama_model,
            "ollama_keep_alive": settings.ollama_keep_alive,
            "ollama_reachable": ollama_reachable,
            "mock_ollama": settings.mock_ollama,
            "telegram_configured": bool(settings.telegram_bot_token),
            "db_path": settings.db_path,
            "initialized": is_db_initialized(settings.db_path),
        }

    return app


app = create_app()
