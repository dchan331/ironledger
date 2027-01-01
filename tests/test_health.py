"""Tests for environment profile configuration and /api/health."""

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings, get_settings
from backend.main import create_app


def test_profile_defaults_local_vs_server() -> None:
    local = Settings(_env_file=None, app_profile="local")
    assert local.ollama_model == "qwen3.5:3b"
    assert local.ollama_keep_alive == "2m"

    server = Settings(_env_file=None, app_profile="server")
    assert server.ollama_model == "qwen3.5:9b"
    assert server.ollama_keep_alive == "30m"

    macmini = Settings(_env_file=None, app_profile="macmini")
    assert macmini.ollama_model == "qwen3.5:9b"
    assert macmini.ollama_keep_alive == "30m"

    overridden = Settings(
        _env_file=None,
        app_profile="server",
        ollama_model="gemma4:12b",
        ollama_keep_alive="10m",
    )
    assert overridden.ollama_model == "gemma4:12b"
    assert overridden.ollama_keep_alive == "10m"


def test_health_endpoint_uninitialized_mock_ollama(tmp_path: Path) -> None:
    db_file = tmp_path / "fitness.db"
    test_settings = Settings(
        _env_file=None,
        app_profile="local",
        db_path=str(db_file),
        mock_ollama=True,
    )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app_profile": "local",
        "ollama_model": "qwen3.5:3b",
        "ollama_keep_alive": "2m",
        "ollama_reachable": False,
        "mock_ollama": True,
        "telegram_configured": False,
        "db_path": str(db_file),
        "initialized": False,
    }


def test_health_endpoint_detects_initialized_db(tmp_path: Path) -> None:
    db_file = tmp_path / "fitness.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO app_meta (key, value) VALUES ('initialized', '1')")
        conn.commit()

    test_settings = Settings(
        _env_file=None,
        app_profile="macmini",
        db_path=str(db_file),
        mock_ollama=True,
    )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: test_settings
    client = TestClient(app)

    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["initialized"] is True
    assert payload["app_profile"] == "macmini"
    assert payload["ollama_model"] == "qwen3.5:9b"
