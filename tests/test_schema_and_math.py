"""Tests for SQLite 16-table schema, WAL mode, starter presets, and BMR/TDEE math."""

import json
import sqlite3
from pathlib import Path

import pytest

from backend.db import db_session, init_schema
from backend.nutrition_math import TargetCalculationRequest, calculate_targets

EXPECTED_TABLES = {
    "app_meta",
    "user_profile",
    "baseline_lifts",
    "daily_targets",
    "known_items",
    "journal_entries",
    "weigh_ins",
    "workout_templates",
    "workout_template_exercises",
    "workout_logs",
    "exercise_sets",
    "cardio_logs",
    "nutrition_logs",
    "recovery_notes",
    "daily_checklist_items",
    "daily_checklist_logs",
    "skip_logs",
}


def test_init_schema_creates_all_tables_in_wal_mode(tmp_path: Path) -> None:
    db_file = str(tmp_path / "fitness.db")
    init_schema(db_file)
    # Second call must be idempotent
    init_schema(db_file)

    with db_session(db_file) as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert mode.lower() == "wal"

        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        created = {row["name"] for row in rows}
        assert EXPECTED_TABLES.issubset(created)

        initialized = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'initialized'"
        ).fetchone()
        assert initialized["value"] == "0"


def test_skip_logs_enforces_minimum_reason_length(tmp_path: Path) -> None:
    db_file = str(tmp_path / "fitness.db")
    init_schema(db_file)

    with pytest.raises(sqlite3.IntegrityError):
        with db_session(db_file) as conn:
            conn.execute(
                """
                INSERT INTO skip_logs (date, created_at, item_type, item_name, reason_category, reason_text)
                VALUES ('2027-01-01', '2027-01-01T08:00:00', 'checklist', 'Morning Workout', 'Forgot', 'nope')
                """
            )


def test_mifflin_st_jeor_cut_targets_and_sex_midpoint() -> None:
    male_cut = calculate_targets(
        TargetCalculationRequest(
            sex="male",
            age=30,
            height_cm=175.26,  # 5'9"
            weight_lbs=172.0,
            activity_level="moderately_active",
            goal_type="cut",
        )
    )
    female_cut = calculate_targets(
        TargetCalculationRequest(
            sex="female",
            age=30,
            height_cm=175.26,
            weight_lbs=172.0,
            activity_level="moderately_active",
            goal_type="cut",
        )
    )
    unspecified_cut = calculate_targets(
        TargetCalculationRequest(
            sex="unspecified",
            age=30,
            height_cm=175.26,
            weight_lbs=172.0,
            activity_level="moderately_active",
            goal_type="cut",
        )
    )

    assert male_cut.bmr > unspecified_cut.bmr > female_cut.bmr
    assert abs(unspecified_cut.bmr - round((male_cut.bmr + female_cut.bmr) / 2)) <= 1
    assert 1950 <= male_cut.calories <= 2450
    assert male_cut.protein_g == 155
    assert male_cut.caffeine_cap_mg == 400
    assert male_cut.water_target_oz >= 64


def test_presets_files_are_valid_json() -> None:
    presets_dir = Path(__file__).resolve().parent.parent / "presets"
    for split_file in ("upper_lower_4day.json", "ppl.json", "full_body.json"):
        data = json.loads((presets_dir / split_file).read_text())
        assert len(data["days"]) == 7

    foods = json.loads((presets_dir / "default_foods.json").read_text())
    assert len(foods) == 8

    checklist = json.loads((presets_dir / "default_checklist.json").read_text())
    assert len(checklist) == 6
