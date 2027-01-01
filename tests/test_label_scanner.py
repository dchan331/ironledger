"""Tests for Nutrition Facts label photo scanning and serving-size scaling."""

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


def test_scan_nutrition_label_mock_and_servings_scaling(tmp_path: Path) -> None:
    db_file = str(tmp_path / "scan.db")
    settings = Settings(
        _env_file=None,
        db_path=db_file,
        ollama_vision_model="qwen2.5vl:7b",
        mock_ollama=True,
    )
    app = create_app(settings_override=settings)

    # Minimal valid base64 PNG header bytes wrapped as a browser data URI
    sample_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nFAKEIMAGEBYTES").decode("ascii")
    data_uri = f"data:image/png;base64,{sample_b64}"

    with TestClient(app) as client:
        res = client.post(
            "/api/nutrition/scan-label",
            json={"image_base64": data_uri, "servings": 1.5},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["vision_model"] == "qwen2.5vl:7b"
        assert body["label"]["calories"] == 200
        assert body["scaled"]["calories"] == 300
        assert body["scaled"]["protein_g"] == 31.5
        assert "1.5x" in body["scaled"]["description"]

        # Invalid base64 returns 400
        bad = client.post(
            "/api/nutrition/scan-label",
            json={"image_base64": "not-valid-base64!!!@@@", "servings": 1.0},
        )
        assert bad.status_code == 400
