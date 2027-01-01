"""Meal Plan CRUD, 1-tap logging to Today, ad-hoc add-ons, and weekly reminder day."""

from __future__ import annotations

from datetime import date, datetime, timezone
import sqlite3
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.config import Settings, get_settings
from backend.db import db_session
from backend.routers.accountability import WEEKDAY_NAMES

router = APIRouter(prefix="/api/meal-plan", tags=["meal_plan"])

MealSlot = Literal[
    "pre_workout",
    "post_workout",
    "breakfast",
    "lunch",
    "dinner",
    "snack",
]


class MealPlanItemInput(BaseModel):
    slot: MealSlot = "lunch"
    description: str = Field(..., min_length=1, max_length=300)
    calories: int = Field(..., ge=0, le=5000)
    protein_g: float = Field(0.0, ge=0.0, le=300.0)
    carbs_g: float = Field(0.0, ge=0.0, le=500.0)
    fat_g: float = Field(0.0, ge=0.0, le=300.0)
    caffeine_mg: int = Field(0, ge=0, le=1000)
    sort_order: int = 0


class ReplaceMealPlanRequest(BaseModel):
    items: list[MealPlanItemInput] = Field(default_factory=list)


class LogMealPlanRequest(BaseModel):
    item_id: Optional[int] = None
    log_all: bool = False
    date: Optional[str] = None


class ReminderDayRequest(BaseModel):
    day_of_week: int = Field(..., ge=0, le=6)


def get_meal_plan_day_of_week(conn: sqlite3.Connection) -> int:
    """Return configured weekly meal-planning reminder day (0=Mon..6=Sun, default 6=Sun)."""
    row = conn.execute(
        "SELECT value FROM app_meta WHERE key = 'meal_plan_day_of_week'"
    ).fetchone()
    if row:
        try:
            val = int(row["value"])
            if 0 <= val <= 6:
                return val
        except ValueError:
            pass
    return 6


def compute_plan_totals(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically sum planned meal calories, macros, and caffeine."""
    return {
        "calories": sum(int(i["calories"]) for i in items),
        "protein_g": round(sum(float(i["protein_g"]) for i in items), 1),
        "carbs_g": round(sum(float(i["carbs_g"]) for i in items), 1),
        "fat_g": round(sum(float(i["fat_g"]) for i in items), 1),
        "caffeine_mg": sum(int(i["caffeine_mg"]) for i in items),
    }


def save_meal_plan_items(db_path: str, items: list[MealPlanItemInput]) -> list[dict[str, Any]]:
    """Atomically replace all rows in meal_plan_items."""
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db_session(db_path) as conn:
        conn.execute("DELETE FROM meal_plan_items")
        for idx, item in enumerate(items, start=1):
            conn.execute(
                """
                INSERT INTO meal_plan_items (
                    slot, description, calories, protein_g, carbs_g, fat_g,
                    caffeine_mg, sort_order, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.slot,
                    item.description.strip(),
                    item.calories,
                    item.protein_g,
                    item.carbs_g,
                    item.fat_g,
                    item.caffeine_mg,
                    item.sort_order or idx,
                    now_iso,
                ),
            )
        rows = conn.execute(
            "SELECT * FROM meal_plan_items ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("")
def get_meal_plan(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        items = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM meal_plan_items ORDER BY sort_order ASC, id ASC"
            ).fetchall()
        ]
        targets_row = conn.execute("SELECT * FROM daily_targets WHERE id = 1").fetchone()
        plan_dow = get_meal_plan_day_of_week(conn)

    return {
        "items": items,
        "totals": compute_plan_totals(items),
        "targets": dict(targets_row) if targets_row else None,
        "meal_plan_day_of_week": plan_dow,
        "meal_plan_day_name": WEEKDAY_NAMES[plan_dow],
    }


@router.put("")
def replace_meal_plan(
    req: ReplaceMealPlanRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    saved = save_meal_plan_items(settings.db_path, req.items)
    return {"ok": True, "items": saved, "totals": compute_plan_totals(saved)}


@router.post("/items")
def add_meal_plan_item(
    req: MealPlanItemInput,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db_session(settings.db_path) as conn:
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM meal_plan_items"
        ).fetchone()[0]
        cur = conn.execute(
            """
            INSERT INTO meal_plan_items (
                slot, description, calories, protein_g, carbs_g, fat_g,
                caffeine_mg, sort_order, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req.slot,
                req.description.strip(),
                req.calories,
                req.protein_g,
                req.carbs_g,
                req.fat_g,
                req.caffeine_mg,
                req.sort_order or (max_order + 1),
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT * FROM meal_plan_items WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return {"ok": True, "item": dict(row)}


@router.delete("/items/{item_id}")
def delete_meal_plan_item(
    item_id: int,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        cur = conn.execute("DELETE FROM meal_plan_items WHERE id = ?", (item_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Meal plan item not found.")
    return {"ok": True, "deleted_id": item_id}


@router.post("/log")
def log_planned_meals(
    req: LogMealPlanRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """One-tap log either a single meal plan item or the full plan into today's nutrition_logs."""
    target_iso = req.date or date.today().isoformat()
    with db_session(settings.db_path) as conn:
        if req.log_all:
            items = conn.execute(
                "SELECT * FROM meal_plan_items ORDER BY sort_order ASC, id ASC"
            ).fetchall()
        elif req.item_id is not None:
            row = conn.execute(
                "SELECT * FROM meal_plan_items WHERE id = ?", (req.item_id,)
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Meal plan item not found.")
            items = [row]
        else:
            raise HTTPException(status_code=422, detail="Provide item_id or set log_all=true.")

        for item in items:
            conn.execute(
                """
                INSERT INTO nutrition_logs (
                    date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    target_iso,
                    item["slot"],
                    item["description"],
                    item["calories"],
                    item["protein_g"],
                    item["carbs_g"],
                    item["fat_g"],
                    item["caffeine_mg"],
                ),
            )

    return {"ok": True, "date": target_iso, "logged_count": len(items)}


@router.post("/addon")
def log_addon_meal(
    req: MealPlanItemInput,
    target_date: Optional[str] = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Log an ad-hoc extra item directly to today's nutrition_logs without editing the template."""
    d_iso = target_date or date.today().isoformat()
    with db_session(settings.db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO nutrition_logs (
                date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                d_iso,
                req.slot,
                req.description.strip(),
                req.calories,
                req.protein_g,
                req.carbs_g,
                req.fat_g,
                req.caffeine_mg,
            ),
        )
        log_id = cur.lastrowid
    return {"ok": True, "nutrition_log_id": log_id, "date": d_iso}


@router.put("/reminder-day")
def set_meal_plan_day(
    req: ReminderDayRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Update the fixed weekly day for meal-planning reminders."""
    with db_session(settings.db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('meal_plan_day_of_week', ?)",
            (str(req.day_of_week),),
        )
    return {
        "ok": True,
        "meal_plan_day_of_week": req.day_of_week,
        "meal_plan_day_name": WEEKDAY_NAMES[req.day_of_week],
    }
