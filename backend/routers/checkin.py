"""Two-step natural-language check-in endpoints: /parse (draft) -> /commit (SQLite write)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.config import Settings, get_settings
from backend.db import db_session
from backend.llm import CheckInExtraction, parse_checkin_text

router = APIRouter(prefix="/api/checkin", tags=["checkin"])


class CheckInParseRequest(BaseModel):
    raw_text: str = Field(..., min_length=2, max_length=4000)
    date: Optional[str] = None


class CheckInCommitRequest(BaseModel):
    journal_entry_id: Optional[int] = None
    date: Optional[str] = None
    extraction: CheckInExtraction


@router.post("/parse")
async def parse_checkin(
    req: CheckInParseRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Save raw journal entry BEFORE calling Ollama, returning an uncommitted draft."""
    target_iso = req.date or date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # 1. Always persist raw text before any LLM call
    with db_session(settings.db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO journal_entries (date, created_at, raw_text, parsed_json)
            VALUES (?, ?, ?, NULL)
            """,
            (target_iso, now_iso, req.raw_text.strip()),
        )
        journal_entry_id = cur.lastrowid
        known_items = [
            dict(r)
            for r in conn.execute("SELECT * FROM known_items ORDER BY name ASC").fetchall()
        ]

    # 2. Extract structured draft via Ollama (or mock mode)
    try:
        draft = await parse_checkin_text(req.raw_text.strip(), known_items, settings)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Ollama unreachable at {settings.ollama_base_url}. Raw journal #{journal_entry_id} was saved safely. ({exc})",
        ) from exc

    # 3. Store draft JSON on journal_entries WITHOUT writing to child tables yet
    draft_json = draft.model_dump_json()
    with db_session(settings.db_path) as conn:
        conn.execute(
            "UPDATE journal_entries SET parsed_json = ? WHERE id = ?",
            (draft_json, journal_entry_id),
        )

    return {
        "journal_entry_id": journal_entry_id,
        "date": target_iso,
        "draft": draft.model_dump(),
        "mock_ollama": settings.mock_ollama,
    }


@router.post("/commit")
def commit_checkin(
    req: CheckInCommitRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Write user-confirmed/edited draft items atomically into child SQLite tables."""
    target_iso = req.date or date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ext = req.extraction

    for skipped in ext.skipped_items:
        if len(skipped.reason_text.strip()) < 5:
            raise HTTPException(
                status_code=422,
                detail=f"Skip reason for '{skipped.item_name}' must be at least 5 characters.",
            )

    counts = {
        "weigh_ins": 0,
        "meals": 0,
        "exercise_sets": 0,
        "cardio_logs": 0,
        "skip_logs": 0,
        "recovery_notes": 0,
    }

    with db_session(settings.db_path) as conn:
        if ext.weight_lbs is not None:
            conn.execute(
                "INSERT INTO weigh_ins (date, weight_lbs, notes) VALUES (?, ?, 'Check-in log')",
                (target_iso, ext.weight_lbs),
            )
            counts["weigh_ins"] += 1

        if ext.water_oz is not None and ext.water_oz > 0:
            conn.execute(
                "INSERT INTO recovery_notes (date, note, category) VALUES (?, ?, 'water')",
                (target_iso, str(ext.water_oz)),
            )
            counts["recovery_notes"] += 1

        for meal in ext.meals:
            conn.execute(
                """
                INSERT INTO nutrition_logs (
                    date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    target_iso,
                    meal.meal_type,
                    meal.description.strip(),
                    meal.est_calories,
                    meal.est_protein_g,
                    meal.est_carbs_g,
                    meal.est_fat_g,
                    meal.caffeine_mg,
                ),
            )
            counts["meals"] += 1

        if ext.exercises:
            w_name = ext.workout_name or "Check-In Workout"
            cur_w = conn.execute(
                "INSERT INTO workout_logs (date, workout_name, status, notes) VALUES (?, ?, 'completed', 'Logged via check-in')",
                (target_iso, w_name),
            )
            workout_log_id = cur_w.lastrowid
            for ex in ext.exercises:
                reps_list = ex.reps if ex.reps else [8] * max(1, ex.sets)
                is_bw = 1 if ex.weight_lbs is None else 0
                for idx, r_val in enumerate(reps_list, start=1):
                    conn.execute(
                        """
                        INSERT INTO exercise_sets (
                            workout_log_id, exercise_name, set_number, reps,
                            weight_lbs, is_bodyweight, status, notes, logged_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'completed', ?, ?)
                        """,
                        (
                            workout_log_id,
                            ex.name.strip(),
                            idx,
                            r_val,
                            ex.weight_lbs,
                            is_bw,
                            (ex.notes or "").strip(),
                            now_iso,
                        ),
                    )
                    counts["exercise_sets"] += 1

        for cardio in ext.cardio:
            conn.execute(
                """
                INSERT INTO cardio_logs (
                    date, session_type, machine, duration_min, distance, speed,
                    incline_pct, avg_hr, rounds, sprint_speed, recovery_speed,
                    work_sec, rest_sec, notes, logged_at
                ) VALUES (?, ?, 'treadmill', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    target_iso,
                    cardio.session_type,
                    cardio.duration_min,
                    cardio.distance,
                    cardio.speed,
                    cardio.incline_pct,
                    cardio.avg_hr,
                    cardio.rounds,
                    cardio.sprint_speed,
                    cardio.recovery_speed,
                    cardio.work_sec,
                    cardio.rest_sec,
                    (cardio.notes or "").strip(),
                    now_iso,
                ),
            )
            counts["cardio_logs"] += 1

        for skipped in ext.skipped_items:
            conn.execute(
                """
                INSERT INTO skip_logs (date, created_at, item_type, item_name, reason_category, reason_text)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    target_iso,
                    now_iso,
                    skipped.item_type,
                    skipped.item_name.strip(),
                    skipped.reason_category,
                    skipped.reason_text.strip(),
                ),
            )
            counts["skip_logs"] += 1

        for note in ext.recovery_notes:
            if note.strip():
                conn.execute(
                    "INSERT INTO recovery_notes (date, note, category) VALUES (?, ?, 'recovery')",
                    (target_iso, note.strip()),
                )
                counts["recovery_notes"] += 1

        if req.journal_entry_id is not None:
            conn.execute(
                "UPDATE journal_entries SET parsed_json = ? WHERE id = ?",
                (ext.model_dump_json(), req.journal_entry_id),
            )

    return {"ok": True, "date": target_iso, "committed": counts}
