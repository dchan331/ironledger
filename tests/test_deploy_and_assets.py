"""Tests for deployment templates and PWA static assets."""

from pathlib import Path
import plistlib

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


def test_deploy_templates_and_pwa_icon(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parent.parent

    # Validate macOS launchd plist is well-formed XML
    plist_path = root / "deploy" / "com.fitness.tracker.plist"
    parsed_plist = plistlib.loads(plist_path.read_bytes())
    assert parsed_plist["Label"] == "com.fitness.tracker"
    assert parsed_plist["KeepAlive"] is True

    # Validate Linux systemd unit contains required sections
    unit_text = (root / "deploy" / "fitness-tracker.service").read_text(encoding="utf-8")
    assert "[Unit]" in unit_text
    assert "[Service]" in unit_text
    assert "backend.main:app" in unit_text

    # Verify /icon.svg is served by FastAPI
    app = create_app(Settings(_env_file=None, db_path=str(tmp_path / "p.db"), mock_ollama=True))
    with TestClient(app) as client:
        icon_res = client.get("/icon.svg")
        assert icon_res.status_code == 200
        assert "<svg" in icon_res.text
