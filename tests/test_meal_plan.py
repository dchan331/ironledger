"""Tests for Meal Plan CRUD, 1-tap logging, ad-hoc add-ons, and meal-planning reminder day."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import InitializeSetupRequest, initialize_database


def test_meal_plan_crud_logging_and_reminder_day(tmp_path: Path) -> None:
    db_file = str(tmp_path / "mealplan.db")
    initialize_database(
        db_file,
        InitializeSetupRequest(
            display_name="Dom",
            sex="male",
            age=33,
            height_cm=175.26,
            start_weight_lbs=172.0,
            meal_plan_day_of_week=6,  # Sunday
        ),
    )
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        initial = client.get("/api/meal-plan").json()
        assert initial["meal_plan_day_of_week"] == 6
        assert initial["meal_plan_day_name"] == "Sunday"
        assert initial["items"] == []

        # Replace meal plan with 2 meals
        put = client.put(
            "/api/meal-plan",
            json={
                "items": [
                    {
                        "slot": "post_workout",
                        "description": "Whey shake + 2 eggs + sourdough",
                        "calories": 540,
                        "protein_g": 45,
                        "carbs_g": 50,
                        "fat_g": 17,
                    },
                    {
                        "slot": "lunch",
                        "description": "Chicken breast & jasmine rice bowl",
                        "calories": 725,
                        "protein_g": 55,
                        "carbs_g": 85,
                        "fat_g": 17,
                    },
                ]
            },
        )
        assert put.status_code == 200
        assert put.json()["totals"]["calories"] == 1265
        assert put.json()["totals"]["protein_g"] == 100.0

        # Add a third item and then delete it
        added = client.post(
            "/api/meal-plan/items",
            json={
                "slot": "snack",
                "description": "Greek yogurt & berries",
                "calories": 190,
                "protein_g": 18,
                "carbs_g": 21,
                "fat_g": 4,
            },
        )
        assert added.status_code == 200
        snack_id = added.json()["item"]["id"]
        assert client.delete(f"/api/meal-plan/items/{snack_id}").status_code == 200

        # One-tap log full plan to Today + log an ad-hoc add-on
        log_all = client.post("/api/meal-plan/log", json={"log_all": True})
        assert log_all.status_code == 200
        assert log_all.json()["logged_count"] == 2

        addon = client.post(
            "/api/meal-plan/addon",
            json={
                "slot": "snack",
                "description": "Extra protein bar",
                "calories": 200,
                "protein_g": 20,
                "carbs_g": 22,
                "fat_g": 6,
            },
        )
        assert addon.status_code == 200

        today = client.get("/api/today").json()
        assert today["totals"]["calories"] == 1465
        assert today["totals"]["protein_g"] == 120.0

        # Change meal-planning reminder day to Saturday (5)
        day_upd = client.put("/api/meal-plan/reminder-day", json={"day_of_week": 5})
        assert day_upd.status_code == 200
        assert day_upd.json()["meal_plan_day_name"] == "Saturday"
