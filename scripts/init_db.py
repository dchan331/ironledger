#!/usr/bin/env python3
"""CLI initializer for IronLedger (interactive, --config, --demo, --reset)."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import shutil
import sys
import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.config import get_settings
from backend.db import init_schema
from backend.nutrition_math import TargetCalculationRequest, calculate_targets
from backend.setup_service import (
    BaselineLiftInput,
    DailyTargetsInput,
    InitializeSetupRequest,
    initialize_database,
    seed_demo_data,
)


def _prompt(label: str, default: str) -> str:
    raw = input(f"{label} [{default}]: ").strip()
    return raw if raw else default


def run_interactive(db_path: str) -> None:
    print("\n=== IronLedger Interactive Setup ===\n")
    display_name = _prompt("Display name", "Athlete")
    sex = _prompt("Sex (male / female / unspecified)", "unspecified")
    age = int(_prompt("Age (years)", "30"))
    unit_system = _prompt("Units (imperial / metric)", "imperial")
    height_cm = float(_prompt("Height in cm (e.g. 175.26 for 5'9\")", "175.26"))
    weight_lbs = float(_prompt("Current weight in lbs", "172"))
    goal_raw = _prompt("Goal weight in lbs (blank for none)", "")
    goal_weight_lbs = float(goal_raw) if goal_raw else None
    activity_level = _prompt(
        "Activity (sedentary / lightly_active / moderately_active / very_active)",
        "moderately_active",
    )
    goal_type = _prompt("Goal (cut / maintain / lean_bulk / custom)", "cut")
    training_timing = _prompt("Training timing (morning_fasted / fed_later)", "morning_fasted")
    split_preset = _prompt(
        "Split preset (upper_lower_4day / ppl_6day / full_body_3day / blank)",
        "upper_lower_4day",
    )

    calc = calculate_targets(
        TargetCalculationRequest(
            sex=sex,  # type: ignore[arg-type]
            age=age,
            height_cm=height_cm,
            weight_lbs=weight_lbs,
            activity_level=activity_level,  # type: ignore[arg-type]
            goal_type=goal_type,  # type: ignore[arg-type]
        )
    )
    print(
        f"\nSuggested (BMR {calc.bmr} / TDEE {calc.tdee}): "
        f"{calc.calories} kcal | {calc.protein_g}g P | {calc.carbs_g}g C | {calc.fat_g}g F"
    )
    calories = int(_prompt("Daily calories", str(calc.calories)))
    protein_g = int(_prompt("Daily protein (g)", str(calc.protein_g)))
    carbs_g = int(_prompt("Daily carbs (g)", str(calc.carbs_g)))
    fat_g = int(_prompt("Daily fat (g)", str(calc.fat_g)))

    lifts: list[BaselineLiftInput] = []
    if _prompt("Add optional baseline working weights? (y/n)", "n").lower().startswith("y"):
        for ex in ("Incline DB/BB Bench", "Barbell / Goblet Squat", "Deadlift", "Flat BB/DB Bench"):
            w = input(f"  {ex} weight in lbs (blank to skip): ").strip()
            if w:
                lifts.append(BaselineLiftInput(exercise_name=ex, working_weight_lbs=float(w)))

    req = InitializeSetupRequest(
        display_name=display_name,
        sex=sex,  # type: ignore[arg-type]
        age=age,
        height_cm=height_cm,
        start_weight_lbs=weight_lbs,
        goal_weight_lbs=goal_weight_lbs,
        activity_level=activity_level,  # type: ignore[arg-type]
        unit_system=unit_system,  # type: ignore[arg-type]
        goal_type=goal_type,  # type: ignore[arg-type]
        training_timing=training_timing,  # type: ignore[arg-type]
        split_preset=split_preset,
        targets=DailyTargetsInput(
            calories=calories,
            protein_g=protein_g,
            carbs_g=carbs_g,
            fat_g=fat_g,
            caffeine_cap_mg=calc.caffeine_cap_mg,
            water_target_oz=calc.water_target_oz,
        ),
        baseline_lifts=lifts,
    )
    initialize_database(db_path, req)
    print(f"\nInitialized IronLedger at {db_path}")


def run_config(db_path: str, config_path: Path) -> None:
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    req = InitializeSetupRequest(**raw)
    result = initialize_database(db_path, req)
    print(f"Initialized IronLedger from {config_path}: {result}")


def run_reset(db_path: str, assume_yes: bool = False) -> None:
    path = Path(db_path)
    if not assume_yes:
        confirm = input(f"Back up and wipe {path}? Type 'yes' to confirm: ").strip().lower()
        if confirm != "yes":
            print("Aborted.")
            return
    if path.exists():
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = path.with_name(f"{path.name}.bak.{ts}")
        shutil.copy2(path, backup)
        print(f"Backup written to {backup}")
        for suffix in ("", "-wal", "-shm"):
            target = Path(f"{path}{suffix}")
            if target.exists():
                target.unlink()
    init_schema(db_path)
    print(f"Reset complete. Fresh uninitialized database ready at {db_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Initialize or reset the IronLedger SQLite DB.")
    parser.add_argument("--db-path", default=None, help="Override DB_PATH from .env")
    parser.add_argument("--config", type=Path, help="Seed non-interactively from a YAML config")
    parser.add_argument("--demo", action="store_true", help="Seed 14 days of realistic demo data")
    parser.add_argument("--reset", action="store_true", help="Back up and wipe the SQLite DB")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt for --reset")
    args = parser.parse_args(argv)

    db_path = args.db_path or get_settings().db_path

    if args.reset:
        run_reset(db_path, assume_yes=args.yes)
    elif args.demo:
        result = seed_demo_data(db_path)
        print(f"Seeded demo dataset at {db_path}: {result}")
    elif args.config:
        run_config(db_path, args.config)
    else:
        run_interactive(db_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
