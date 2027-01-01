"""Tests for weigh-ins, 7-day rolling averages, plateau detection, known_items, and /api/ask."""

from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import InitializeSetupRequest, initialize_database, seed_demo_data


def test_rolling_7d_average_and_plateau_flag(tmp_path: Path) -> None:
    db_file = str(tmp_path / "trends.db")
    initialize_database(
        db_file,
        InitializeSetupRequest(
            display_name="Riley",
            sex="male",
            age=30,
            height_cm=175.0,
            start_weight_lbs=175.0,
            goal_weight_lbs=165.0,
            goal_type="cut",
        ),
    )
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))
    today = date.today()

    with TestClient(app) as client:
        # Log 10 flat weigh-ins around 175.0 -> should trigger cut plateau_flag!
        for i in range(10):
            d = (today - timedelta(days=9 - i)).isoformat()
            res = client.post(
                "/api/weighin",
                json={"date": d, "weight_lbs": 175.0 + (0.1 if i % 2 else -0.1)},
            )
            assert res.status_code == 200

        trends = client.get("/api/trends?days=30").json()
        assert len(trends["points"]) == 10
        assert trends["plateau_flag"] is True
        assert trends["latest_rolling_avg"] is not None


def test_known_items_crud_and_grounded_ask_coach(tmp_path: Path) -> None:
    db_file = str(tmp_path / "coach.db")
    seed_demo_data(db_file)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        # Upsert a custom staple food
        add = client.post(
            "/api/known-items",
            json={
                "name": "Fairlife Core Power",
                "serving_desc": "1 bottle (14 oz)",
                "calories": 170,
                "protein_g": 26,
                "carbs_g": 6,
                "fat_g": 4.5,
                "caffeine_mg": 0,
            },
        )
        assert add.status_code == 200
        assert add.json()["item"]["protein_g"] == 26.0

        items = client.get("/api/known-items").json()["items"]
        assert any(i["name"] == "Fairlife Core Power" for i in items)

        # Verify demo trends are downward (not plateaued)
        trends = client.get("/api/trends?days=30").json()
        assert len(trends["points"]) == 14
        assert trends["weekly_delta_lbs"] < 0
        assert trends["plateau_flag"] is False

        # Ask local coach grounded in last 21 days
        ask = client.post(
            "/api/ask",
            json={"question": "Why did I miss workouts this week and how is my cut trending?"},
        )
        assert ask.status_code == 200
        data = ask.json()
        assert data["context_window_days"] == 21
        assert "7-day skips" in data["answer"]
