"""Tests for treadmill Zone 2 & HIIT sprint logging, pace math, and pre-fill."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import InitializeSetupRequest, initialize_database


def test_zone2_and_sprint_logging_with_prefill_and_pace(tmp_path: Path) -> None:
    db_file = str(tmp_path / "cardio.db")
    initialize_database(
        db_file,
        InitializeSetupRequest(
            display_name="Morgan",
            sex="female",
            age=31,
            height_cm=166.0,
            start_weight_lbs=138.0,
            split_preset="upper_lower_4day",
        ),
    )
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        # Log a Zone 2 treadmill run without distance -> distance & pace computed deterministically
        z2 = client.post(
            "/api/cardio/log",
            json={
                "session_type": "zone2",
                "duration_min": 40,
                "speed": 6.0,
                "incline_pct": 2.0,
                "avg_hr": 141,
                "notes": "Smooth nasal breathing",
            },
        )
        assert z2.status_code == 200
        z2_data = z2.json()
        assert z2_data["distance"] == 4.0
        assert z2_data["pace"] == "10:00/mi"

        # Wednesday (day_of_week=2) should pre-fill from the newly logged Zone 2 run!
        wed = client.get("/api/workouts/today?day_of_week=2").json()
        prefill = wed["workout"]["cardio_prefill"]
        assert prefill["speed"] == 6.0
        assert prefill["incline_pct"] == 2.0
        assert prefill["duration_min"] == 40.0

        # Log HIIT Sprint Intervals
        sp = client.post(
            "/api/cardio/log",
            json={
                "session_type": "sprints",
                "duration_min": 22,
                "rounds": 8,
                "work_sec": 30,
                "rest_sec": 90,
                "sprint_speed": 10.2,
                "recovery_speed": 3.5,
                "incline_pct": 1.0,
                "avg_hr": 168,
            },
        )
        assert sp.status_code == 200

        # Filter history by session_type
        sprint_hist = client.get("/api/cardio/history?session_type=sprints").json()
        assert len(sprint_hist["sessions"]) == 1
        assert sprint_hist["sessions"][0]["rounds"] == 8
        assert sprint_hist["sessions"][0]["sprint_speed"] == 10.2
