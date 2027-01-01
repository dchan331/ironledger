"""Tests for two-step natural-language check-in parsing (/parse -> /commit)."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.db import db_session
from backend.main import create_app
from backend.setup_service import InitializeSetupRequest, initialize_database


def test_parse_saves_raw_journal_without_committing_child_tables(tmp_path: Path) -> None:
    db_file = str(tmp_path / "checkin.db")
    initialize_database(
        db_file,
        InitializeSetupRequest(
            display_name="Casey",
            sex="male",
            age=29,
            height_cm=175.0,
            start_weight_lbs=173.0,
            split_preset="upper_lower_4day",
        ),
    )
    app = create_app(Settings(_env_file=None, db_path=db_file, mock_ollama=True))

    with TestClient(app) as client:
        raw = (
            "Weighed 171.8 lbs this morning, drank 20 oz water, had 1 Celsius and a protein shake "
            "plus 2 whole eggs. Ran 40 min at 5.6 mph 1.5% incline. Skipped leg curl because knee felt tight."
        )
        parse_res = client.post("/api/checkin/parse", json={"raw_text": raw})
        assert parse_res.status_code == 200
        body = parse_res.json()
        assert body["journal_entry_id"] >= 1
        draft = body["draft"]
        assert draft["weight_lbs"] == 171.8
        assert draft["water_oz"] == 20
        assert len(draft["meals"]) >= 3
        assert len(draft["cardio"]) == 1
        assert len(draft["skipped_items"]) == 1
        assert draft["skipped_items"][0]["reason_category"] == "Sore / Injured"

        # Verify child tables have NOT been written yet (still only 1 initial weigh-in, 0 meals, 0 skips)
        with db_session(db_file) as conn:
            assert conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM nutrition_logs").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM skip_logs").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM weigh_ins").fetchone()[0] == 1

        # User tweaks one meal on Confirm/Tweak card and taps Save -> /commit
        draft["meals"][0]["est_calories"] += 15
        commit_res = client.post(
            "/api/checkin/commit",
            json={"journal_entry_id": body["journal_entry_id"], "extraction": draft},
        )
        assert commit_res.status_code == 200
        committed = commit_res.json()["committed"]
        assert committed["weigh_ins"] == 1
        assert committed["meals"] == len(draft["meals"])
        assert committed["cardio_logs"] == 1
        assert committed["skip_logs"] == 1

        # Verify totals now show up on GET /api/today
        today = client.get("/api/today").json()
        assert today["totals"]["caffeine_mg"] == 200
        assert today["totals"]["protein_g"] >= 37
        assert today["totals"]["water_oz"] == 20
