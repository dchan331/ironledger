"""Workout template management, smart pre-fill, and per-set lifting log endpoints."""

from __future__ import annotations

from datetime import date, datetime, timezone
import re
import sqlite3
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.config import Settings
from backend.db import db_session
from backend.users import get_active_settings

router = APIRouter(prefix="/api/workouts", tags=["workouts"])


class TemplateExerciseUpdate(BaseModel):
    exercise_name: str = Field(..., min_length=1)
    target_sets: int = Field(3, ge=1, le=12)
    target_reps: str = "8-10"
    rest_sec: int = Field(90, ge=15, le=600)
    is_bodyweight: bool = False


class WorkoutTemplateUpdate(BaseModel):
    workout_name: str = Field(..., min_length=1)
    focus: str = ""
    workout_type: Literal["lift", "cardio", "rest"] = "lift"
    est_duration_min: int = Field(45, ge=0, le=300)
    notes: str = ""
    exercises: list[TemplateExerciseUpdate] = Field(default_factory=list)


class LogSetRequest(BaseModel):
    workout_name: str = Field(..., min_length=1)
    exercise_name: str = Field(..., min_length=1)
    set_number: int = Field(..., ge=1, le=20)
    reps: int = Field(..., ge=0, le=200)
    weight_lbs: Optional[float] = Field(None, ge=0.0, le=1500.0)
    is_bodyweight: bool = False
    status: Literal["completed", "skipped"] = "completed"
    notes: str = ""
    date: Optional[str] = None


def _parse_default_reps(target_reps: str) -> int:
    match = re.search(r"\d+", target_reps or "")
    return int(match.group(0)) if match else 8


def _resolve_exercise_prefill(
    conn: sqlite3.Connection,
    exercise_name: str,
    default_reps: int,
    default_bw: bool,
) -> dict[str, Any]:
    """Pre-fill from the latest completed set, falling back to baseline_lifts."""
    last_set = conn.execute(
        """
        SELECT weight_lbs, reps, is_bodyweight, logged_at
        FROM exercise_sets
        WHERE exercise_name = ? AND status = 'completed'
        ORDER BY logged_at DESC, id DESC
        LIMIT 1
        """,
        (exercise_name,),
    ).fetchone()
    if last_set:
        return {
            "last_weight_lbs": last_set["weight_lbs"],
            "last_reps": last_set["reps"],
            "is_bodyweight": bool(last_set["is_bodyweight"]),
            "source": "last_logged",
        }

    baseline = conn.execute(
        """
        SELECT working_weight_lbs, working_reps, is_bodyweight
        FROM baseline_lifts
        WHERE exercise_name = ?
        """,
        (exercise_name,),
    ).fetchone()
    if baseline:
        return {
            "last_weight_lbs": baseline["working_weight_lbs"],
            "last_reps": baseline["working_reps"] or default_reps,
            "is_bodyweight": bool(baseline["is_bodyweight"]),
            "source": "baseline",
        }

    return {
        "last_weight_lbs": None,
        "last_reps": default_reps,
        "is_bodyweight": default_bw,
        "source": "template_default",
    }


def _load_template_with_exercises(
    conn: sqlite3.Connection,
    template_row: sqlite3.Row,
    include_prefill: bool = False,
    today_iso: Optional[str] = None,
) -> dict[str, Any]:
    tpl = dict(template_row)
    ex_rows = conn.execute(
        """
        SELECT id, exercise_name, target_sets, target_reps, rest_sec, is_bodyweight, sort_order
        FROM workout_template_exercises
        WHERE template_id = ?
        ORDER BY sort_order ASC, id ASC
        """,
        (tpl["id"],),
    ).fetchall()

    logged_today_map: dict[str, list[dict[str, Any]]] = {}
    if include_prefill and today_iso:
        today_sets = conn.execute(
            """
            SELECT es.id, es.exercise_name, es.set_number, es.reps, es.weight_lbs,
                   es.is_bodyweight, es.status, es.notes, es.logged_at
            FROM exercise_sets es
            JOIN workout_logs wl ON wl.id = es.workout_log_id
            WHERE wl.date = ?
            ORDER BY es.set_number ASC, es.id ASC
            """,
            (today_iso,),
        ).fetchall()
        for row in today_sets:
            logged_today_map.setdefault(row["exercise_name"], []).append(dict(row))

    exercises = []
    for ex in ex_rows:
        item = dict(ex)
        item["is_bodyweight"] = bool(item["is_bodyweight"])
        if include_prefill:
            prefill = _resolve_exercise_prefill(
                conn,
                item["exercise_name"],
                _parse_default_reps(item["target_reps"]),
                item["is_bodyweight"],
            )
            item.update(prefill)
            item["logged_today"] = logged_today_map.get(item["exercise_name"], [])
        exercises.append(item)

    tpl["exercises"] = exercises
    return tpl


@router.get("/templates")
def list_templates(settings: Settings = Depends(get_active_settings)) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM workout_templates ORDER BY day_of_week ASC"
        ).fetchall()
        templates = [_load_template_with_exercises(conn, r) for r in rows]
    return {"templates": templates}


@router.put("/templates/{template_id}")
def update_template(
    template_id: int,
    req: WorkoutTemplateUpdate,
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM workout_templates WHERE id = ?", (template_id,)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Workout template not found.")

        conn.execute(
            """
            UPDATE workout_templates
            SET workout_name = ?, focus = ?, workout_type = ?, est_duration_min = ?, notes = ?
            WHERE id = ?
            """,
            (
                req.workout_name.strip(),
                req.focus.strip(),
                req.workout_type,
                req.est_duration_min,
                req.notes.strip(),
                template_id,
            ),
        )
        conn.execute(
            "DELETE FROM workout_template_exercises WHERE template_id = ?",
            (template_id,),
        )
        for idx, ex in enumerate(req.exercises, start=1):
            conn.execute(
                """
                INSERT INTO workout_template_exercises (
                    template_id, exercise_name, target_sets, target_reps,
                    rest_sec, is_bodyweight, sort_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    template_id,
                    ex.exercise_name.strip(),
                    ex.target_sets,
                    ex.target_reps.strip(),
                    ex.rest_sec,
                    1 if ex.is_bodyweight else 0,
                    idx,
                ),
            )
        updated = conn.execute(
            "SELECT * FROM workout_templates WHERE id = ?", (template_id,)
        ).fetchone()
        return {"ok": True, "template": _load_template_with_exercises(conn, updated)}


@router.get("/today")
def get_today_workout(
    day_of_week: Optional[int] = Query(None, ge=0, le=6),
    target_date: Optional[str] = None,
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    ref = date.fromisoformat(target_date) if target_date else date.today()
    dow = day_of_week if day_of_week is not None else ref.weekday()

    with db_session(settings.db_path) as conn:
        tpl_row = conn.execute(
            "SELECT * FROM workout_templates WHERE day_of_week = ?", (dow,)
        ).fetchone()
        if not tpl_row:
            return {"date": ref.isoformat(), "workout": None, "unit_system": "imperial"}

        workout = _load_template_with_exercises(
            conn, tpl_row, include_prefill=True, today_iso=ref.isoformat()
        )
        meta_unit = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'unit_system'"
        ).fetchone()
        unit_system = meta_unit["value"] if meta_unit else "imperial"

        # Pre-fill cardio defaults from most recent matching cardio session
        if workout.get("workout_type") == "cardio":
            c_type = workout.get("cardio_session_type") or "zone2"
            last_cardio = conn.execute(
                """
                SELECT * FROM cardio_logs
                WHERE session_type = ?
                ORDER BY date DESC, id DESC
                LIMIT 1
                """,
                (c_type,),
            ).fetchone()
            workout["cardio_prefill"] = (
                dict(last_cardio)
                if last_cardio
                else {
                    "session_type": c_type,
                    "speed": workout.get("default_speed"),
                    "incline_pct": workout.get("default_incline_pct"),
                    "duration_min": workout.get("default_duration_min"),
                    "rounds": 7 if c_type == "sprints" else None,
                    "work_sec": 30 if c_type == "sprints" else None,
                    "rest_sec": 90 if c_type == "sprints" else None,
                    "sprint_speed": workout.get("default_speed") if c_type == "sprints" else None,
                    "recovery_speed": 3.5 if c_type == "sprints" else None,
                }
            )

    return {"date": ref.isoformat(), "workout": workout, "unit_system": unit_system}


@router.post("/sets")
def log_exercise_set(
    req: LogSetRequest,
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    target_iso = req.date or date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with db_session(settings.db_path) as conn:
        wl = conn.execute(
            """
            SELECT id FROM workout_logs
            WHERE date = ? AND workout_name = ?
            ORDER BY id DESC LIMIT 1
            """,
            (target_iso, req.workout_name.strip()),
        ).fetchone()

        if wl:
            workout_log_id = wl["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO workout_logs (date, workout_name, status, notes)
                VALUES (?, ?, 'completed', '')
                """,
                (target_iso, req.workout_name.strip()),
            )
            workout_log_id = cur.lastrowid

        weight_val = None if req.is_bodyweight else req.weight_lbs
        cur = conn.execute(
            """
            INSERT INTO exercise_sets (
                workout_log_id, exercise_name, set_number, reps, weight_lbs,
                is_bodyweight, status, notes, logged_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workout_log_id,
                req.exercise_name.strip(),
                req.set_number,
                req.reps,
                weight_val,
                1 if req.is_bodyweight else 0,
                req.status,
                req.notes.strip(),
                now_iso,
            ),
        )
        set_id = cur.lastrowid

    return {
        "ok": True,
        "set_id": set_id,
        "workout_log_id": workout_log_id,
        "exercise_name": req.exercise_name.strip(),
        "set_number": req.set_number,
        "reps": req.reps,
        "weight_lbs": weight_val,
        "is_bodyweight": req.is_bodyweight,
    }


@router.get("/history")
def get_exercise_history(
    exercise_name: str = Query(..., min_length=1),
    limit: int = Query(30, ge=1, le=200),
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        rows = conn.execute(
            """
            SELECT es.id, wl.date, es.exercise_name, es.set_number, es.reps,
                   es.weight_lbs, es.is_bodyweight, es.status, es.notes, es.logged_at
            FROM exercise_sets es
            LEFT JOIN workout_logs wl ON wl.id = es.workout_log_id
            WHERE es.exercise_name = ?
            ORDER BY es.logged_at DESC, es.id DESC
            LIMIT ?
            """,
            (exercise_name, limit),
        ).fetchall()

    history = []
    for r in rows:
        item = dict(r)
        w = item["weight_lbs"] or 0.0
        reps = item["reps"] or 0
        item["is_bodyweight"] = bool(item["is_bodyweight"])
        item["set_volume"] = round(w * reps, 1) if not item["is_bodyweight"] else 0.0
        item["est_1rm"] = (
            round(w * (1.0 + reps / 30.0), 1)
            if (not item["is_bodyweight"] and w > 0 and reps > 0)
            else None
        )
        history.append(item)

    return {"exercise_name": exercise_name, "history": history}
