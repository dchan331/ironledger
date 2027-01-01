"""Tests for /api/setup/*, /setup auto-redirect, and scripts/init_db.py."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.db import db_session
from backend.main import create_app
from scripts.init_db import main as init_db_cli


def test_uninitialized_root_redirects_to_setup(tmp_path: Path) -> None:
    db_file = str(tmp_path / "fitness.db")
    settings = Settings(_env_file=None, db_path=db_file, mock_ollama=True)
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        res = client.get("/", follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["location"] == "/setup"

        wizard = client.get("/setup")
        assert wizard.status_code == 200
        assert "Personalize Your Ledger" in wizard.text


def test_setup_api_initialize_and_status(tmp_path: Path) -> None:
    db_file = str(tmp_path / "fitness.db")
    settings = Settings(_env_file=None, db_path=db_file, mock_ollama=True)
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        presets = client.get("/api/setup/presets").json()
        assert len(presets["splits"]) == 4

        calc = client.post(
            "/api/setup/calculate-targets",
            json={
                "sex": "male",
                "age": 30,
                "height_cm": 175.26,
                "weight_lbs": 172,
                "activity_level": "moderately_active",
                "goal_type": "cut",
            },
        )
        assert calc.status_code == 200
        assert calc.json()["protein_g"] == 155

        init_res = client.post(
            "/api/setup/initialize",
            json={
                "display_name": "Jordan",
                "sex": "male",
                "age": 30,
                "height_cm": 175.26,
                "start_weight_lbs": 172,
                "goal_weight_lbs": 165,
                "split_preset": "upper_lower_4day",
                "baseline_lifts": [
                    {
                        "exercise_name": "Deadlift",
                        "working_weight_lbs": 245,
                        "working_reps": 5,
                        "is_bodyweight": False,
                    }
                ],
            },
        )
        assert init_res.status_code == 200
        assert init_res.json()["initialized"] is True

        status = client.get("/api/setup/status").json()
        assert status["initialized"] is True
        assert status["profile"]["display_name"] == "Jordan"

        with db_session(db_file) as conn:
            lift = conn.execute(
                "SELECT working_weight_lbs FROM baseline_lifts WHERE exercise_name = 'Deadlift'"
            ).fetchone()
            assert lift["working_weight_lbs"] == 245.0


def test_cli_init_config_demo_and_reset(tmp_path: Path) -> None:
    db_file = str(tmp_path / "cli.db")
    example_cfg = Path(__file__).resolve().parent.parent / "config.example.yaml"

    assert init_db_cli(["--db-path", db_file, "--config", str(example_cfg)]) == 0
    with db_session(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM workout_templates").fetchone()[0] == 7
        assert conn.execute("SELECT COUNT(*) FROM daily_checklist_items").fetchone()[0] == 5

    assert init_db_cli(["--db-path", db_file, "--demo"]) == 0
    with db_session(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM weigh_ins").fetchone()[0] == 14
        assert conn.execute("SELECT COUNT(*) FROM skip_logs").fetchone()[0] >= 3

    assert init_db_cli(["--db-path", db_file, "--reset", "--yes"]) == 0
    with db_session(db_file) as conn:
        row = conn.execute("SELECT value FROM app_meta WHERE key = 'initialized'").fetchone()
        assert row["value"] == "0"
    backups = list(tmp_path.glob("cli.db.bak.*"))
    assert len(backups) == 1
