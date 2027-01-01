"""First-run seeding, preset loading, and demo dataset generation."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from backend.db import db_session, init_schema
from backend.nutrition_math import (
    ActivityLevel,
    GoalType,
    SexType,
    TargetCalculationRequest,
    calculate_targets,
)

PRESETS_DIR = Path(__file__).resolve().parent.parent / "presets"

BLANK_SPLIT: dict[str, Any] = {
    "key": "blank",
    "name": "Start Blank / Custom",
    "description": "Empty 7-day schedule ready to customize from scratch.",
    "days": [
        {
            "day_of_week": i,
            "day_name": name,
            "workout_name": "Rest / Custom",
            "focus": "Custom",
            "workout_type": "rest",
            "est_duration_min": 0,
            "notes": "",
            "exercises": [],
        }
        for i, name in enumerate(
            ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        )
    ],
}


class BaselineLiftInput(BaseModel):
    exercise_name: str
    working_weight_lbs: Optional[float] = None
    working_reps: Optional[int] = 8
    is_bodyweight: bool = False


class ChecklistItemInput(BaseModel):
    item_key: str
    item_label: str
    sort_order: int = 0
    is_active: bool = True


class KnownFoodInput(BaseModel):
    name: str
    serving_desc: str = ""
    calories: int
    protein_g: float = 0
    carbs_g: float = 0
    fat_g: float = 0
    caffeine_mg: int = 0


class DailyTargetsInput(BaseModel):
    calories: int = Field(..., ge=1000, le=8000)
    protein_g: int = Field(..., ge=30, le=500)
    carbs_g: int = Field(..., ge=0, le=1000)
    fat_g: int = Field(..., ge=15, le=300)
    caffeine_cap_mg: int = Field(400, ge=0, le=1000)
    water_target_oz: int = Field(64, ge=16, le=300)


class BaselineCardioInput(BaseModel):
    zone2_speed: Optional[float] = None
    zone2_incline_pct: Optional[float] = None
    zone2_duration_min: Optional[float] = None
    sprint_speed: Optional[float] = None
    sprint_incline_pct: Optional[float] = None
    sprint_duration_min: Optional[float] = None


class InitializeSetupRequest(BaseModel):
    display_name: str = ""
    sex: SexType = "unspecified"
    age: int = Field(..., ge=13, le=100)
    height_cm: float = Field(..., ge=100.0, le=250.0)
    start_weight_lbs: float = Field(..., ge=60.0, le=600.0)
    goal_weight_lbs: Optional[float] = Field(None, ge=60.0, le=600.0)
    activity_level: ActivityLevel = "moderately_active"
    unit_system: Literal["imperial", "metric"] = "imperial"
    goal_type: GoalType = "cut"
    training_timing: Literal["morning_fasted", "fed_later"] = "morning_fasted"
    split_preset: str = "upper_lower_4day"
    weighin_day_of_week: int = Field(0, ge=0, le=6)
    targets: Optional[DailyTargetsInput] = None
    baseline_lifts: list[BaselineLiftInput] = Field(default_factory=list)
    baseline_cardio: Optional[BaselineCardioInput] = None
    checklist_items: Optional[list[ChecklistItemInput]] = None
    known_items: Optional[list[KnownFoodInput]] = None


def load_presets() -> dict[str, Any]:
    """Load split templates, starter foods, and starter checklist items from presets/."""
    splits: list[dict[str, Any]] = []
    for filename in ("upper_lower_4day.json", "ppl.json", "full_body.json"):
        path = PRESETS_DIR / filename
        if path.is_file():
            splits.append(json.loads(path.read_text(encoding="utf-8")))
    splits.append(BLANK_SPLIT)

    foods = json.loads((PRESETS_DIR / "default_foods.json").read_text(encoding="utf-8"))
    checklist = json.loads(
        (PRESETS_DIR / "default_checklist.json").read_text(encoding="utf-8")
    )
    return {"splits": splits, "foods": foods, "checklist": checklist}


def get_split_preset(preset_key: str) -> dict[str, Any]:
    presets = load_presets()
    for split in presets["splits"]:
        if split["key"] == preset_key:
            return split
    return presets["splits"][0]


def initialize_database(db_path: str, req: InitializeSetupRequest) -> dict[str, Any]:
    """Persist onboarding profile, targets, split, baseline lifts, checklist, and foods."""
    init_schema(db_path)
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    today_iso = date.today().isoformat()
    presets = load_presets()

    if req.targets is None:
        computed = calculate_targets(
            TargetCalculationRequest(
                sex=req.sex,
                age=req.age,
                height_cm=req.height_cm,
                weight_lbs=req.start_weight_lbs,
                activity_level=req.activity_level,
                goal_type=req.goal_type,
            )
        )
        targets = DailyTargetsInput(
            calories=computed.calories,
            protein_g=computed.protein_g,
            carbs_g=computed.carbs_g,
            fat_g=computed.fat_g,
            caffeine_cap_mg=computed.caffeine_cap_mg,
            water_target_oz=computed.water_target_oz,
        )
    else:
        targets = req.targets

    split = get_split_preset(req.split_preset)
    checklist_items = (
        req.checklist_items
        if req.checklist_items is not None
        else [ChecklistItemInput(**item) for item in presets["checklist"]]
    )
    known_items = (
        req.known_items
        if req.known_items is not None
        else [KnownFoodInput(**food) for food in presets["foods"]]
    )

    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO user_profile (
                id, display_name, sex, age, height_cm, start_weight_lbs, goal_weight_lbs,
                activity_level, unit_system, goal_type, training_timing, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req.display_name.strip(),
                req.sex,
                req.age,
                req.height_cm,
                req.start_weight_lbs,
                req.goal_weight_lbs,
                req.activity_level,
                req.unit_system,
                req.goal_type,
                req.training_timing,
                now_iso,
            ),
        )

        conn.execute(
            """
            INSERT OR REPLACE INTO daily_targets (
                id, calories, protein_g, carbs_g, fat_g, caffeine_cap_mg, water_target_oz
            ) VALUES (1, ?, ?, ?, ?, ?, ?)
            """,
            (
                targets.calories,
                targets.protein_g,
                targets.carbs_g,
                targets.fat_g,
                targets.caffeine_cap_mg,
                targets.water_target_oz,
            ),
        )

        meta_pairs = {
            "initialized": "1",
            "unit_system": req.unit_system,
            "goal_type": req.goal_type,
            "training_timing": req.training_timing,
            "display_name": req.display_name.strip(),
            "split_preset": split["key"],
            "weighin_day_of_week": str(req.weighin_day_of_week),
        }
        conn.executemany(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)",
            list(meta_pairs.items()),
        )

        # Seed initial weigh-in if none recorded yet
        existing_weighin = conn.execute("SELECT COUNT(*) FROM weigh_ins").fetchone()[0]
        if existing_weighin == 0:
            conn.execute(
                "INSERT INTO weigh_ins (date, weight_lbs, notes) VALUES (?, ?, ?)",
                (today_iso, req.start_weight_lbs, "Initial setup weigh-in"),
            )

        # Replace workout templates cleanly
        conn.execute("DELETE FROM workout_template_exercises")
        conn.execute("DELETE FROM workout_templates")
        bc = req.baseline_cardio
        for day in split["days"]:
            speed = day.get("default_speed")
            incline = day.get("default_incline_pct")
            duration = day.get("default_duration_min")
            c_type = day.get("cardio_session_type")
            if bc and c_type == "zone2":
                speed = bc.zone2_speed if bc.zone2_speed is not None else speed
                incline = bc.zone2_incline_pct if bc.zone2_incline_pct is not None else incline
                duration = bc.zone2_duration_min if bc.zone2_duration_min is not None else duration
            elif bc and c_type == "sprints":
                speed = bc.sprint_speed if bc.sprint_speed is not None else speed
                incline = bc.sprint_incline_pct if bc.sprint_incline_pct is not None else incline
                duration = bc.sprint_duration_min if bc.sprint_duration_min is not None else duration

            cur = conn.execute(
                """
                INSERT INTO workout_templates (
                    day_of_week, day_name, workout_name, focus, workout_type,
                    est_duration_min, cardio_session_type, default_speed,
                    default_incline_pct, default_duration_min, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    day["day_of_week"],
                    day["day_name"],
                    day["workout_name"],
                    day.get("focus", ""),
                    day.get("workout_type", "lift"),
                    day.get("est_duration_min", 45),
                    c_type,
                    speed,
                    incline,
                    duration,
                    day.get("notes", ""),
                ),
            )
            template_id = cur.lastrowid
            for idx, ex in enumerate(day.get("exercises", []), start=1):
                conn.execute(
                    """
                    INSERT INTO workout_template_exercises (
                        template_id, exercise_name, target_sets, target_reps,
                        rest_sec, is_bodyweight, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        template_id,
                        ex["exercise_name"],
                        ex.get("target_sets", 3),
                        str(ex.get("target_reps", "8-10")),
                        ex.get("rest_sec", 90),
                        1 if ex.get("is_bodyweight") else 0,
                        idx,
                    ),
                )

        # Baseline lifts
        conn.execute("DELETE FROM baseline_lifts")
        for lift in req.baseline_lifts:
            if not lift.exercise_name.strip():
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO baseline_lifts (
                    exercise_name, working_weight_lbs, working_reps, is_bodyweight, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    lift.exercise_name.strip(),
                    None if lift.is_bodyweight else lift.working_weight_lbs,
                    lift.working_reps,
                    1 if lift.is_bodyweight else 0,
                    now_iso,
                ),
            )

        # Checklist items
        conn.execute("DELETE FROM daily_checklist_items")
        for idx, item in enumerate(checklist_items, start=1):
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_checklist_items (
                    item_key, item_label, sort_order, is_active
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    item.item_key,
                    item.item_label,
                    item.sort_order or idx,
                    1 if item.is_active else 0,
                ),
            )

        # Known food staples
        conn.execute("DELETE FROM known_items")
        for food in known_items:
            conn.execute(
                """
                INSERT OR REPLACE INTO known_items (
                    name, serving_desc, calories, protein_g, carbs_g, fat_g, caffeine_mg
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    food.name.strip(),
                    food.serving_desc.strip(),
                    food.calories,
                    food.protein_g,
                    food.carbs_g,
                    food.fat_g,
                    food.caffeine_mg,
                ),
            )

    return {"ok": True, "initialized": True, "split_preset": split["key"]}


def seed_demo_data(db_path: str) -> dict[str, Any]:
    """Seed a realistic 14-day demo dataset for evaluating charts, logs, and skips."""
    req = InitializeSetupRequest(
        display_name="Demo Athlete",
        sex="male",
        age=30,
        height_cm=175.26,
        start_weight_lbs=174.6,
        goal_weight_lbs=165.0,
        activity_level="moderately_active",
        unit_system="imperial",
        goal_type="cut",
        training_timing="morning_fasted",
        split_preset="upper_lower_4day",
        targets=DailyTargetsInput(
            calories=2050,
            protein_g=155,
            carbs_g=195,
            fat_g=65,
            caffeine_cap_mg=400,
            water_target_oz=80,
        ),
        baseline_lifts=[
            BaselineLiftInput(exercise_name="Incline DB/BB Bench", working_weight_lbs=135, working_reps=8),
            BaselineLiftInput(exercise_name="Pull-Ups / Lat Pulldown", is_bodyweight=True, working_reps=8),
            BaselineLiftInput(exercise_name="Barbell / Goblet Squat", working_weight_lbs=185, working_reps=8),
            BaselineLiftInput(exercise_name="Romanian Deadlift (RDL)", working_weight_lbs=165, working_reps=10),
            BaselineLiftInput(exercise_name="Flat BB/DB Bench", working_weight_lbs=155, working_reps=8),
            BaselineLiftInput(exercise_name="Deadlift", working_weight_lbs=245, working_reps=5),
        ],
        baseline_cardio=BaselineCardioInput(
            zone2_speed=5.6,
            zone2_incline_pct=1.5,
            zone2_duration_min=40,
            sprint_speed=9.5,
            sprint_incline_pct=1.0,
            sprint_duration_min=22,
        ),
    )
    initialize_database(db_path, req)

    today = date.today()
    # 14 realistic morning weigh-ins trending from 174.6 -> 171.8
    demo_weights = [
        174.6, 174.2, 174.5, 173.9, 173.6, 173.8, 173.2,
        173.0, 173.3, 172.7, 172.5, 172.4, 172.0, 171.8,
    ]
    presets = load_presets()
    checklist = presets["checklist"]

    with db_session(db_path) as conn:
        conn.execute("DELETE FROM weigh_ins")
        conn.execute("DELETE FROM nutrition_logs")
        conn.execute("DELETE FROM workout_logs")
        conn.execute("DELETE FROM exercise_sets")
        conn.execute("DELETE FROM cardio_logs")
        conn.execute("DELETE FROM daily_checklist_logs")
        conn.execute("DELETE FROM skip_logs")

        for offset_idx, wt in enumerate(demo_weights):
            d = today - timedelta(days=13 - offset_idx)
            d_iso = d.isoformat()
            ts = f"{d_iso}T07:15:00"
            conn.execute(
                "INSERT INTO weigh_ins (date, weight_lbs, notes) VALUES (?, ?, ?)",
                (d_iso, wt, "Morning fasted weigh-in"),
            )

            # Seed daily meals
            conn.execute(
                """
                INSERT INTO nutrition_logs (date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg)
                VALUES (?, 'pre_workout', 'AeroPress black coffee + Half banana', 55, 1, 13, 0, 95)
                """,
                (d_iso,),
            )
            conn.execute(
                """
                INSERT INTO nutrition_logs (date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg)
                VALUES (?, 'post_workout', 'Protein shake + 3 whole eggs + sourdough toast', 450, 47, 26, 17, 0)
                """,
                (d_iso,),
            )
            conn.execute(
                """
                INSERT INTO nutrition_logs (date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg)
                VALUES (?, 'lunch', 'Grilled chicken rice bowl & veggies', 760, 58, 88, 18, 0)
                """,
                (d_iso,),
            )
            conn.execute(
                """
                INSERT INTO nutrition_logs (date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg)
                VALUES (?, 'dinner', 'Salmon, roasted potatoes, Greek yogurt bowl', 770, 52, 65, 28, 0)
                """,
                (d_iso,),
            )

            # Seed workouts based on day of week
            dow = d.weekday()
            if dow in (0, 1, 3, 4):
                w_name = {0: "Upper A", 1: "Lower A", 3: "Upper B", 4: "Lower B"}[dow]
                cur = conn.execute(
                    "INSERT INTO workout_logs (date, workout_name, duration_min, status, notes) VALUES (?, ?, 48, 'completed', 'Solid session')",
                    (d_iso, w_name),
                )
                w_id = cur.lastrowid
                if dow == 0:
                    for s in range(1, 4):
                        conn.execute(
                            """
                            INSERT INTO exercise_sets (workout_log_id, exercise_name, set_number, reps, weight_lbs, is_bodyweight, status, logged_at)
                            VALUES (?, 'Incline DB/BB Bench', ?, 8, ?, 0, 'completed', ?)
                            """,
                            (w_id, s, 135 + (5 if offset_idx > 7 else 0), ts),
                        )
                elif dow == 1:
                    for s in range(1, 4):
                        conn.execute(
                            """
                            INSERT INTO exercise_sets (workout_log_id, exercise_name, set_number, reps, weight_lbs, is_bodyweight, status, logged_at)
                            VALUES (?, 'Barbell / Goblet Squat', ?, 8, ?, 0, 'completed', ?)
                            """,
                            (w_id, s, 185 + (10 if offset_idx > 7 else 0), ts),
                        )
            elif dow == 2:
                conn.execute(
                    """
                    INSERT INTO cardio_logs (
                        date, session_type, machine, duration_min, distance, distance_unit,
                        speed, speed_unit, incline_pct, avg_hr, notes, logged_at
                    ) VALUES (?, 'zone2', 'treadmill', 40, 3.7, 'mi', 5.6, 'mph', 1.5, 138, 'Easy conversational pace', ?)
                    """,
                    (d_iso, ts),
                )
            elif dow == 5:
                conn.execute(
                    """
                    INSERT INTO cardio_logs (
                        date, session_type, machine, duration_min, distance, distance_unit,
                        speed, speed_unit, incline_pct, avg_hr, rounds, sprint_speed,
                        recovery_speed, work_sec, rest_sec, notes, logged_at
                    ) VALUES (?, 'sprints', 'treadmill', 22, 2.1, 'mi', 9.5, 'mph', 1.0, 164, 7, 9.5, 3.5, 30, 90, '7 crisp sprint rounds', ?)
                    """,
                    (d_iso, ts),
                )

            # Checklist logs for past 13 days (leave today pending so Today tab is interactive!)
            if offset_idx < 13:
                for item in checklist:
                    status = "done"
                    if offset_idx in (8, 10, 11) and item["item_key"] == "morning_workout":
                        status = "skipped"
                    elif offset_idx == 9 and item["item_key"] == "within_calories":
                        status = "skipped"

                    conn.execute(
                        """
                        INSERT INTO daily_checklist_logs (date, item_key, item_label, status, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (d_iso, item["item_key"], item["item_label"], status, ts),
                    )
                    if status == "skipped":
                        cat = "Tired / Poor Sleep" if item["item_key"] == "morning_workout" else "Too Busy / Schedule"
                        reason = (
                            "Stayed up past midnight and slept through alarm"
                            if item["item_key"] == "morning_workout"
                            else "Late team dinner pushed calories 280 kcal over cap"
                        )
                        conn.execute(
                            """
                            INSERT INTO skip_logs (date, created_at, item_type, item_name, reason_category, reason_text)
                            VALUES (?, ?, 'checklist', ?, ?, ?)
                            """,
                            (d_iso, ts, item["item_label"], cat, reason),
                        )

    return {"ok": True, "demo": True, "days_seeded": 14}
