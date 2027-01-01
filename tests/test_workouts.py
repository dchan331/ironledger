"""Tests for workout templates, smart baseline/last-set pre-fill, and per-set logging."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import (
    BaselineLiftInput,
    InitializeSetupRequest,
    initialize_database,
)


def _setup_with_baseline(db_path: str) -> None:
    initialize_database(
        db_path,
        InitializeSetupRequest(
            display_name="Taylor",
            sex="male",
            age=29,
            height_cm=176.0,
            start_weight_lbs=174.0,
            split_preset="upper_lower_4day",
            baseline_lifts=[
                BaselineLiftInput(
                    exercise_name="Incline DB/BB Bench",
                    working_weight_lbs=135.0,
                    working_reps=8,
                ),
                BaselineLiftInput(
                    exercise_name="Pull-Ups / Lat Pulldown",
                    is_bodyweight=True,
                    working_reps=10,
                ),
            ],
        ),
    )


def test_workout_prefill_falls_back_to_baseline_then_updates_to_last_logged(tmp_path: Path) -> None:
    db_file = str(tmp_path / "workouts.db")
    _setup_with_baseline(db_file)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        # Monday = day_of_week 0 (Upper A)
        today = client.get("/api/workouts/today?day_of_week=0").json()
        exercises = today["workout"]["exercises"]
        bench = exercises[0]
        assert bench["exercise_name"] == "Incline DB/BB Bench"
        assert bench["last_weight_lbs"] == 135.0
        assert bench["last_reps"] == 8
        assert bench["source"] == "baseline"

        pullups = exercises[1]
        assert pullups["is_bodyweight"] is True
        assert pullups["last_reps"] == 10

        # Log a new heavier set (145 x 8)
        log_res = client.post(
            "/api/workouts/sets",
            json={
                "workout_name": "Upper A",
                "exercise_name": "Incline DB/BB Bench",
                "set_number": 1,
                "reps": 8,
                "weight_lbs": 145.0,
                "is_bodyweight": False,
            },
        )
        assert log_res.status_code == 200
        assert log_res.json()["weight_lbs"] == 145.0

        # Next fetch should pre-fill from last logged set (145), overriding baseline (135)
        refreshed = client.get("/api/workouts/today?day_of_week=0").json()
        bench_after = refreshed["workout"]["exercises"][0]
        assert bench_after["last_weight_lbs"] == 145.0
        assert bench_after["source"] == "last_logged"

        # History endpoint computes volume & est 1RM deterministically
        hist = client.get("/api/workouts/history", params={"exercise_name": "Incline DB/BB Bench"}).json()
        assert len(hist["history"]) == 1
        assert hist["history"][0]["set_volume"] == 1160.0
        assert hist["history"][0]["est_1rm"] == round(145.0 * (1 + 8 / 30), 1)


def test_workout_template_permanent_update(tmp_path: Path) -> None:
    db_file = str(tmp_path / "tpl.db")
    _setup_with_baseline(db_file)
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        tpls = client.get("/api/workouts/templates").json()["templates"]
        assert len(tpls) == 7
        mon_id = tpls[0]["id"]

        put_res = client.put(
            f"/api/workouts/templates/{mon_id}",
            json={
                "workout_name": "Upper A (Custom)",
                "focus": "Strength",
                "workout_type": "lift",
                "est_duration_min": 55,
                "notes": "Focus on paused reps",
                "exercises": [
                    {
                        "exercise_name": "Paused Bench Press",
                        "target_sets": 4,
                        "target_reps": "5",
                        "rest_sec": 180,
                        "is_bodyweight": False,
                    }
                ],
            },
        )
        assert put_res.status_code == 200
        assert put_res.json()["template"]["workout_name"] == "Upper A (Custom)"
        assert len(put_res.json()["template"]["exercises"]) == 1
