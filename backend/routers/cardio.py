"""Treadmill & cardio session logging (Zone 2 steady-state & HIIT sprint intervals)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.config import Settings
from backend.db import db_session
from backend.users import get_active_settings

router = APIRouter(prefix="/api/cardio", tags=["cardio"])

SessionType = Literal["zone2", "sprints", "walk", "other"]


class CardioLogRequest(BaseModel):
    date: Optional[str] = None
    session_type: SessionType = "zone2"
    machine: str = "treadmill"
    duration_min: Optional[float] = Field(None, ge=0.5, le=600.0)
    distance: Optional[float] = Field(None, ge=0.0, le=200.0)
    distance_unit: Literal["mi", "km"] = "mi"
    speed: Optional[float] = Field(None, ge=0.5, le=30.0)
    speed_unit: Literal["mph", "km/h"] = "mph"
    incline_pct: Optional[float] = Field(None, ge=0.0, le=30.0)
    avg_hr: Optional[int] = Field(None, ge=40, le=230)
    rounds: Optional[int] = Field(None, ge=1, le=50)
    sprint_speed: Optional[float] = Field(None, ge=1.0, le=30.0)
    recovery_speed: Optional[float] = Field(None, ge=0.5, le=20.0)
    work_sec: Optional[int] = Field(None, ge=5, le=600)
    rest_sec: Optional[int] = Field(None, ge=5, le=600)
    notes: str = ""


def compute_cardio_metrics(
    duration_min: Optional[float],
    distance: Optional[float],
    speed: Optional[float],
    speed_unit: str = "mph",
) -> tuple[Optional[float], Optional[str]]:
    """Deterministically derive distance (if omitted) and min/unit pace."""
    resolved_distance = distance
    if resolved_distance is None and duration_min and speed and speed > 0:
        resolved_distance = round((duration_min / 60.0) * speed, 2)

    pace_str: Optional[str] = None
    if duration_min and resolved_distance and resolved_distance > 0:
        pace_min = duration_min / resolved_distance
        mins = int(pace_min)
        secs = int(round((pace_min - mins) * 60))
        if secs == 60:
            mins += 1
            secs = 0
        unit_label = "km" if speed_unit == "km/h" else "mi"
        pace_str = f"{mins}:{secs:02d}/{unit_label}"
    elif speed and speed > 0:
        pace_min = 60.0 / speed
        mins = int(pace_min)
        secs = int(round((pace_min - mins) * 60))
        unit_label = "km" if speed_unit == "km/h" else "mi"
        pace_str = f"{mins}:{secs:02d}/{unit_label}"

    return resolved_distance, pace_str


@router.post("/log")
def log_cardio(
    req: CardioLogRequest,
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    target_iso = req.date or date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    effective_speed = req.speed or req.sprint_speed
    resolved_distance, pace = compute_cardio_metrics(
        duration_min=req.duration_min,
        distance=req.distance,
        speed=effective_speed if req.session_type != "sprints" else req.speed,
        speed_unit=req.speed_unit,
    )

    workout_title = {
        "zone2": "Cardio: Zone 2 Run",
        "sprints": "Cardio: Sprint Intervals",
        "walk": "Cardio: Walk",
        "other": "Cardio Session",
    }[req.session_type]

    with db_session(settings.db_path) as conn:
        cur_w = conn.execute(
            """
            INSERT INTO workout_logs (date, workout_name, duration_min, status, notes)
            VALUES (?, ?, ?, 'completed', ?)
            """,
            (target_iso, workout_title, req.duration_min, req.notes.strip()),
        )
        workout_log_id = cur_w.lastrowid

        cur_c = conn.execute(
            """
            INSERT INTO cardio_logs (
                workout_log_id, date, session_type, machine, duration_min,
                distance, distance_unit, speed, speed_unit, incline_pct,
                avg_hr, rounds, sprint_speed, recovery_speed, work_sec,
                rest_sec, notes, logged_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workout_log_id,
                target_iso,
                req.session_type,
                req.machine.strip() or "treadmill",
                req.duration_min,
                resolved_distance,
                req.distance_unit,
                effective_speed,
                req.speed_unit,
                req.incline_pct,
                req.avg_hr,
                req.rounds,
                req.sprint_speed,
                req.recovery_speed,
                req.work_sec,
                req.rest_sec,
                req.notes.strip(),
                now_iso,
            ),
        )
        cardio_id = cur_c.lastrowid

    return {
        "ok": True,
        "cardio_id": cardio_id,
        "workout_log_id": workout_log_id,
        "date": target_iso,
        "distance": resolved_distance,
        "pace": pace,
    }


@router.get("/history")
def cardio_history(
    session_type: Optional[SessionType] = None,
    limit: int = Query(30, ge=1, le=200),
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        if session_type:
            rows = conn.execute(
                """
                SELECT * FROM cardio_logs
                WHERE session_type = ?
                ORDER BY date DESC, id DESC
                LIMIT ?
                """,
                (session_type, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM cardio_logs
                ORDER BY date DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    sessions = []
    for r in rows:
        item = dict(r)
        _, pace = compute_cardio_metrics(
            duration_min=item.get("duration_min"),
            distance=item.get("distance"),
            speed=item.get("speed"),
            speed_unit=item.get("speed_unit") or "mph",
        )
        item["pace"] = pace
        sessions.append(item)

    return {"session_type": session_type, "sessions": sessions}
