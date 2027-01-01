"""FastAPI entrypoint and health diagnostics for IronLedger."""

from contextlib import asynccontextmanager
import sqlite3
from pathlib import Path
from typing import AsyncIterator

import httpx
from fastapi import Depends, FastAPI

from backend.config import Settings, get_settings
from backend.db import init_schema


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
        yield

    app = FastAPI(
        title="IronLedger",
        description="Self-hosted personal fitness, nutrition, and accountability tracker.",
        version="0.1.0",
        lifespan=lifespan,
    )
    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings_override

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
            "db_path": settings.db_path,
            "initialized": is_db_initialized(settings.db_path),
        }

    return app


app = create_app()
