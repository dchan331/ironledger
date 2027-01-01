"""Tests for implied checklist auto-completion and weekly weigh-in reminder day."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import DailyTargetsInput, InitializeSetupRequest, initialize_database


def _setup_user(db_path: str, weighin_day: int = 0) -> None:
    initialize_database(
        db_path,
        InitializeSetupRequest(
            display_name="Devon",
            sex="male",
            age=30,
            height_cm=175.0,
            start_weight_lbs=173.0,
            split_preset="upper_lower_4day",
            weighin_day_of_week=weighin_day,
            targets=DailyTargetsInput(
                calories=2050,
                protein_g=150,
                carbs_g=195,
                fat_g=65,
                caffeine_cap_mg=400,
                water_target_oz=80,
            ),
        ),
    )


def test_weighin_reminder_only_appears_on_configured_weekday(tmp_path: Path) -> None:
    db_file = str(tmp_path / "weekly.db")
    # Default weigh-in day = Monday (0)
    _setup_user(db_file, weighin_day=0)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        # 2027-01-04 is a Monday (weekday=0)
        mon = client.get("/api/today?target_date=2027-01-04").json()
        mon_keys = [c["item_key"] for c in mon["checklist"]]
        assert mon["is_weighin_day"] is True
        assert "morning_weighin" in mon_keys
        assert mon["completion"]["total"] == 6

        # 2027-01-05 is a Tuesday (weekday=1) -> weigh-in reminder hidden!
        tue = client.get("/api/today?target_date=2027-01-05").json()
        tue_keys = [c["item_key"] for c in tue["checklist"]]
        assert tue["is_weighin_day"] is False
        assert "morning_weighin" not in tue_keys
        assert tue["completion"]["total"] == 5

        # Switch weekly weigh-in day to Wednesday (2)
        upd = client.put("/api/checklist/weighin-day", json={"day_of_week": 2})
        assert upd.status_code == 200
        assert upd.json()["weighin_day_name"] == "Wednesday"

        wed = client.get("/api/today?target_date=2027-01-06").json()
        assert wed["is_weighin_day"] is True
        assert "morning_weighin" in [c["item_key"] for c in wed["checklist"]]


def test_workout_weighin_and_macros_auto_complete_checklist(tmp_path: Path) -> None:
    db_file = str(tmp_path / "implied.db")
    _setup_user(db_file, weighin_day=0)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))
    monday = "2027-01-04"

    with TestClient(app) as client:
        # Before logging anything on Monday, all 6 items are pending
        before = client.get(f"/api/today?target_date={monday}").json()
        assert before["completion"]["done"] == 0

        # 1. Log a workout set -> auto-completes morning_workout
        client.post(
            "/api/workouts/sets",
            json={
                "date": monday,
                "workout_name": "Upper A",
                "exercise_name": "Incline DB/BB Bench",
                "set_number": 1,
                "reps": 8,
                "weight_lbs": 140,
            },
        )

        # 2. Log a weigh-in -> auto-completes morning_weighin
        client.post("/api/weighin", json={"date": monday, "weight_lbs": 171.6})

        # 3. Commit check-in with 20 oz water, post-workout protein shake, and 155g total protein
        client.post(
            "/api/checkin/commit",
            json={
                "date": monday,
                "extraction": {
                    "water_oz": 20,
                    "meals": [
                        {
                            "description": "Protein shake",
                            "meal_type": "post_workout",
                            "est_calories": 120,
                            "est_protein_g": 25,
                            "est_carbs_g": 3,
                            "est_fat_g": 1,
                            "caffeine_mg": 0,
                        },
                        {
                            "description": "Chicken & steak bowls",
                            "meal_type": "dinner",
                            "est_calories": 1400,
                            "est_protein_g": 130,
                            "est_carbs_g": 140,
                            "est_fat_g": 35,
                            "caffeine_mg": 0,
                        },
                    ],
                },
            },
        )

        after = client.get(f"/api/today?target_date={monday}").json()
        by_key = {c["item_key"]: c for c in after["checklist"]}

        for auto_key in (
            "wake_water",
            "morning_workout",
            "post_workout_protein",
            "hit_protein",
            "morning_weighin",
        ):
            assert by_key[auto_key]["status"] == "done", f"{auto_key} should auto-complete"
            assert by_key[auto_key]["auto_completed"] is True

        # Stayed Within Calorie Target remains pending for deliberate Close Out Day confirmation
        assert by_key["within_calories"]["status"] == "pending"
        assert "on track" in by_key["within_calories"]["hint"]
        assert after["completion"]["done"] == 5
        assert after["completion"]["total"] == 6
