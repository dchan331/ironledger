"""Tests for daily checklist, no-silent-skips enforcement, streaks, and Reality Check banner."""

from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import InitializeSetupRequest, initialize_database, seed_demo_data


def _init_basic(db_path: str) -> None:
    initialize_database(
        db_path,
        InitializeSetupRequest(
            display_name="Sam",
            sex="male",
            age=28,
            height_cm=178.0,
            start_weight_lbs=175.0,
            split_preset="upper_lower_4day",
        ),
    )


def test_silent_skip_is_rejected_with_422(tmp_path: Path) -> None:
    db_file = str(tmp_path / "acc.db")
    _init_basic(db_file)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        # Missing reason on checklist skip
        res = client.post(
            "/api/checklist/update",
            json={"item_key": "morning_workout", "status": "skipped"},
        )
        assert res.status_code == 422

        # Too-short reason (<5 chars)
        res_short = client.post(
            "/api/checklist/update",
            json={
                "item_key": "morning_workout",
                "status": "skipped",
                "reason_category": "Forgot",
                "reason_text": "nah",
            },
        )
        assert res_short.status_code == 422

        # Direct /api/skip with whitespace-only reason
        res_direct = client.post(
            "/api/skip",
            json={
                "item_type": "workout",
                "item_name": "Upper A",
                "reason_category": "Tired / Poor Sleep",
                "reason_text": "    ",
            },
        )
        assert res_direct.status_code == 422


def test_valid_checklist_done_skip_and_banner_trigger(tmp_path: Path) -> None:
    db_file = str(tmp_path / "acc.db")
    _init_basic(db_file)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))
    today = date.today()
    yesterday = (today - timedelta(days=1)).isoformat()
    today_iso = today.isoformat()

    with TestClient(app) as client:
        # Mark one done
        r1 = client.post(
            "/api/checklist/update",
            json={"item_key": "wake_water", "status": "done", "date": today_iso},
        )
        assert r1.status_code == 200

        # Skip same item back-to-back days -> triggers Reality Check banner!
        for d in (yesterday, today_iso):
            r_skip = client.post(
                "/api/checklist/update",
                json={
                    "item_key": "morning_workout",
                    "status": "skipped",
                    "date": d,
                    "reason_category": "Tired / Poor Sleep",
                    "reason_text": "Stayed up late finishing slides",
                },
            )
            assert r_skip.status_code == 200

        today_res = client.get("/api/today").json()
        assert today_res["completion"]["done"] == 1
        assert today_res["completion"]["skipped"] == 1
        assert today_res["accountability_banner"]["active"] is True
        assert "Morning Workout" in today_res["accountability_banner"]["message"]

        acc = client.get("/api/accountability?days=30").json()
        assert acc["skips_7d"] == 2
        assert acc["top_excuse"] == "Tired / Poor Sleep"


def test_demo_seed_triggers_accountability_banner_and_pwa_loads(tmp_path: Path) -> None:
    db_file = str(tmp_path / "demo.db")
    seed_demo_data(db_file)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "IronLedger" in home.text

        manifest = client.get("/manifest.json")
        assert manifest.status_code == 200
        assert manifest.json()["display"] == "standalone"

        acc = client.get("/api/accountability?days=30").json()
        assert acc["skips_7d"] >= 3
        assert acc["banner"]["active"] is True
