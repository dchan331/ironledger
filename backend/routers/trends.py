"""Weigh-ins, 7-day rolling trends, food memory (known_items), and grounded AI coach."""

from __future__ import annotations

from datetime import date, timedelta
import sqlite3
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.config import Settings, get_settings
from backend.db import db_session
from backend.llm import ask_local_coach
from backend.routers.accountability import compute_accountability

router = APIRouter(prefix="/api", tags=["trends"])


class WeighInRequest(BaseModel):
    weight_lbs: float = Field(..., ge=50.0, le=600.0)
    date: Optional[str] = None
    notes: str = ""


class KnownItemRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    serving_desc: str = ""
    calories: int = Field(..., ge=0, le=5000)
    protein_g: float = Field(0.0, ge=0.0, le=300.0)
    carbs_g: float = Field(0.0, ge=0.0, le=500.0)
    fat_g: float = Field(0.0, ge=0.0, le=300.0)
    caffeine_mg: int = Field(0, ge=0, le=1000)


class AskCoachRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)


def compute_weight_trends(
    conn: sqlite3.Connection,
    days: int = 30,
    reference_date: Optional[date] = None,
) -> dict[str, Any]:
    """Deterministically compute daily weigh-ins, 7-day rolling averages, and plateau flag."""
    today = reference_date or date.today()
    # Fetch 7 extra trailing days so the earliest visible point has a full 7-day window
    fetch_start = (today - timedelta(days=days + 7)).isoformat()
    window_start = (today - timedelta(days=days - 1)).isoformat()
    today_iso = today.isoformat()

    rows = conn.execute(
        """
        SELECT date, weight_lbs, notes
        FROM weigh_ins
        WHERE date BETWEEN ? AND ?
        ORDER BY date ASC, id ASC
        """,
        (fetch_start, today_iso),
    ).fetchall()

    # Keep the latest entry for each calendar day
    daily_map: dict[str, dict[str, Any]] = {}
    for r in rows:
        daily_map[r["date"]] = {
            "date": r["date"],
            "weight_lbs": float(r["weight_lbs"]),
            "notes": r["notes"],
        }

    ordered_dates = sorted(daily_map.keys())
    parsed_dates = [(date.fromisoformat(d), daily_map[d]) for d in ordered_dates]

    points: list[dict[str, Any]] = []
    for idx, (cur_date, entry) in enumerate(parsed_dates):
        cutoff = cur_date - timedelta(days=6)
        window_vals = [
            e["weight_lbs"]
            for d_obj, e in parsed_dates[: idx + 1]
            if d_obj >= cutoff
        ]
        rolling_avg = round(sum(window_vals) / len(window_vals), 2)
        if entry["date"] >= window_start:
            points.append(
                {
                    "date": entry["date"],
                    "weight_lbs": entry["weight_lbs"],
                    "rolling_7d_avg": rolling_avg,
                    "notes": entry["notes"],
                }
            )

    profile_row = conn.execute(
        "SELECT goal_weight_lbs, goal_type FROM user_profile WHERE id = 1"
    ).fetchone()
    goal_weight = profile_row["goal_weight_lbs"] if profile_row else None
    goal_type = profile_row["goal_type"] if profile_row else "cut"

    latest_weight = points[-1]["weight_lbs"] if points else None
    latest_rolling = points[-1]["rolling_7d_avg"] if points else None

    weekly_delta: Optional[float] = None
    plateau_flag = False
    plateau_message: Optional[str] = None

    if len(points) >= 8:
        latest_date = date.fromisoformat(points[-1]["date"])
        week_ago_target = latest_date - timedelta(days=7)
        prior_candidates = [
            p for p in points if date.fromisoformat(p["date"]) <= week_ago_target
        ]
        if prior_candidates:
            prior_avg = prior_candidates[-1]["rolling_7d_avg"]
            weekly_delta = round(latest_rolling - prior_avg, 2)  # type: ignore[operator]
            if goal_type == "cut" and weekly_delta >= -0.2:
                plateau_flag = True
                plateau_message = (
                    f"Plateau watch: 7-day rolling average changed {weekly_delta:+.2f} lbs over the past week "
                    "(target cut pace: -0.5 to -1.2 lbs/wk). Check adherence & calorie tracking."
                )
            elif goal_type == "lean_bulk" and weekly_delta <= 0.15:
                plateau_flag = True
                plateau_message = (
                    f"Slow gain watch: 7-day rolling average changed {weekly_delta:+.2f} lbs over the past week."
                )

    return {
        "days": days,
        "goal_weight_lbs": goal_weight,
        "goal_type": goal_type,
        "latest_weight_lbs": latest_weight,
        "latest_rolling_avg": latest_rolling,
        "weekly_delta_lbs": weekly_delta,
        "plateau_flag": plateau_flag,
        "plateau_message": plateau_message,
        "points": points,
    }


@router.post("/weighin")
def log_weighin(
    req: WeighInRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    target_iso = req.date or date.today().isoformat()
    with db_session(settings.db_path) as conn:
        cur = conn.execute(
            "INSERT INTO weigh_ins (date, weight_lbs, notes) VALUES (?, ?, ?)",
            (target_iso, req.weight_lbs, req.notes.strip()),
        )
        weighin_id = cur.lastrowid
    return {"ok": True, "id": weighin_id, "date": target_iso, "weight_lbs": req.weight_lbs}


@router.get("/trends")
def get_trends(
    days: int = Query(30, ge=7, le=365),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        return compute_weight_trends(conn, days=days)


@router.get("/known-items")
def list_known_items(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        rows = conn.execute("SELECT * FROM known_items ORDER BY name ASC").fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/known-items")
def upsert_known_item(
    req: KnownItemRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        conn.execute(
            """
            INSERT INTO known_items (name, serving_desc, calories, protein_g, carbs_g, fat_g, caffeine_mg)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                serving_desc = excluded.serving_desc,
                calories = excluded.calories,
                protein_g = excluded.protein_g,
                carbs_g = excluded.carbs_g,
                fat_g = excluded.fat_g,
                caffeine_mg = excluded.caffeine_mg
            """,
            (
                req.name.strip(),
                req.serving_desc.strip(),
                req.calories,
                req.protein_g,
                req.carbs_g,
                req.fat_g,
                req.caffeine_mg,
            ),
        )
        saved = conn.execute(
            "SELECT * FROM known_items WHERE name = ?", (req.name.strip(),)
        ).fetchone()
    return {"ok": True, "item": dict(saved)}


@router.post("/ask")
async def ask_coach(
    req: AskCoachRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Ground Q&A coaching in user_profile, baseline_lifts, and the last 21 days of SQLite data."""
    today = date.today()
    start_21d = (today - timedelta(days=20)).isoformat()
    today_iso = today.isoformat()

    with db_session(settings.db_path) as conn:
        profile_row = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
        targets_row = conn.execute("SELECT * FROM daily_targets WHERE id = 1").fetchone()
        baselines = [
            dict(r)
            for r in conn.execute("SELECT * FROM baseline_lifts ORDER BY exercise_name ASC").fetchall()
        ]
        accountability = compute_accountability(conn, days=21, reference_date=today)
        weight_trend = compute_weight_trends(conn, days=21, reference_date=today)

        recent_sets = [
            dict(r)
            for r in conn.execute(
                """
                SELECT wl.date, es.exercise_name, es.set_number, es.reps, es.weight_lbs, es.is_bodyweight
                FROM exercise_sets es
                JOIN workout_logs wl ON wl.id = es.workout_log_id
                WHERE wl.date BETWEEN ? AND ? AND es.status = 'completed'
                ORDER BY wl.date DESC, es.id DESC
                LIMIT 60
                """,
                (start_21d, today_iso),
            ).fetchall()
        ]
        recent_cardio = [
            dict(r)
            for r in conn.execute(
                """
                SELECT date, session_type, duration_min, distance, speed, incline_pct, avg_hr, rounds, sprint_speed
                FROM cardio_logs
                WHERE date BETWEEN ? AND ?
                ORDER BY date DESC, id DESC
                LIMIT 20
                """,
                (start_21d, today_iso),
            ).fetchall()
        ]
        nutrition_days = [
            dict(r)
            for r in conn.execute(
                """
                SELECT date, SUM(calories) AS calories, ROUND(SUM(protein_g), 1) AS protein_g,
                       SUM(caffeine_mg) AS caffeine_mg
                FROM nutrition_logs
                WHERE date BETWEEN ? AND ?
                GROUP BY date
                ORDER BY date DESC
                """,
                (start_21d, today_iso),
            ).fetchall()
        ]

    context = {
        "user_profile": dict(profile_row) if profile_row else None,
        "daily_targets": dict(targets_row) if targets_row else None,
        "baseline_lifts": baselines,
        "accountability": {
            "streak_days": accountability["streak_days"],
            "completion_pct": accountability["completion_pct"],
            "skips_7d": accountability["skips_7d"],
            "skips_21d": accountability["skips_30d"],
            "top_excuse": accountability["top_excuse"],
            "by_category": accountability["by_category"],
            "recent_skips": accountability["recent_skips"][:10],
        },
        "weight_trend": {
            "latest_weight_lbs": weight_trend["latest_weight_lbs"],
            "latest_rolling_avg": weight_trend["latest_rolling_avg"],
            "weekly_delta_lbs": weight_trend["weekly_delta_lbs"],
            "plateau_flag": weight_trend["plateau_flag"],
        },
        "recent_sets": recent_sets,
        "recent_cardio": recent_cardio,
        "daily_nutrition_21d": nutrition_days,
    }

    try:
        answer = await ask_local_coach(req.question, context, settings)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Ollama unreachable at {settings.ollama_base_url}. ({exc})",
        ) from exc

    return {
        "answer": answer,
        "mock_ollama": settings.mock_ollama,
        "context_window_days": 21,
    }
