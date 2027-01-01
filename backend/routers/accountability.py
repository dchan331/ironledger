"""Daily checklist, today summary, and no-silent-skips accountability endpoints."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import sqlite3
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from backend.config import Settings, get_settings
from backend.db import db_session

router = APIRouter(prefix="/api", tags=["accountability"])

SkipCategory = Literal[
    "Tired / Poor Sleep",
    "Too Busy / Schedule",
    "Sore / Injured",
    "Lack of Motivation",
    "Travel / Vacation",
    "Forgot",
    "Other",
]

SKIP_CATEGORIES: tuple[str, ...] = (
    "Tired / Poor Sleep",
    "Too Busy / Schedule",
    "Sore / Injured",
    "Lack of Motivation",
    "Travel / Vacation",
    "Forgot",
    "Other",
)


class ChecklistUpdateRequest(BaseModel):
    item_key: str = Field(..., min_length=1)
    status: Literal["pending", "done", "skipped"]
    date: Optional[str] = None
    reason_category: Optional[SkipCategory] = None
    reason_text: Optional[str] = None

    @model_validator(mode="after")
    def enforce_skip_reason(self) -> "ChecklistUpdateRequest":
        if self.status == "skipped":
            if not self.reason_category:
                raise ValueError("Skipping requires a reason_category.")
            if not self.reason_text or len(self.reason_text.strip()) < 5:
                raise ValueError("Skipping requires a reason_text of at least 5 characters.")
        return self


class SkipLogRequest(BaseModel):
    item_type: Literal["checklist", "workout", "exercise"]
    item_name: str = Field(..., min_length=1)
    reason_category: SkipCategory
    reason_text: str = Field(..., min_length=5)
    date: Optional[str] = None

    @model_validator(mode="after")
    def validate_trimmed_reason(self) -> "SkipLogRequest":
        if len(self.reason_text.strip()) < 5:
            raise ValueError("reason_text must be at least 5 non-whitespace characters.")
        return self


def compute_accountability(
    conn: sqlite3.Connection,
    days: int = 30,
    reference_date: Optional[date] = None,
) -> dict[str, Any]:
    """Deterministically compute streak, completion %, skip breakdowns, and Reality Check banner."""
    today = reference_date or date.today()
    start_window = (today - timedelta(days=days - 1)).isoformat()
    start_7d = (today - timedelta(days=6)).isoformat()
    today_iso = today.isoformat()

    skip_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, date, created_at, item_type, item_name, reason_category, reason_text
            FROM skip_logs
            WHERE date BETWEEN ? AND ?
            ORDER BY date DESC, id DESC
            """,
            (start_window, today_iso),
        ).fetchall()
    ]

    skips_7d_rows = [r for r in skip_rows if r["date"] >= start_7d]
    skips_7d = len(skips_7d_rows)
    skips_30d = len(skip_rows)

    cat_counts_window = Counter(r["reason_category"] for r in skip_rows)
    cat_counts_7d = Counter(r["reason_category"] for r in skips_7d_rows)
    item_counts_window = Counter(r["item_name"] for r in skip_rows)

    top_excuse_7d = cat_counts_7d.most_common(1)[0] if cat_counts_7d else None
    top_excuse_window = cat_counts_window.most_common(1)[0] if cat_counts_window else None

    # Check if any item was skipped on 2+ consecutive days in the last 7 days
    item_dates: dict[str, set[date]] = defaultdict(set)
    for r in skips_7d_rows:
        item_dates[r["item_name"]].add(date.fromisoformat(r["date"]))

    repeated_item: Optional[str] = None
    for item_name, dates_set in item_dates.items():
        ordered = sorted(dates_set)
        for a, b in zip(ordered, ordered[1:]):
            if (b - a).days == 1:
                repeated_item = item_name
                break
        if repeated_item:
            break

    banner: Optional[dict[str, Any]] = None
    if skips_7d >= 3 or repeated_item:
        excuse_label = (
            f"{top_excuse_7d[0]} ({top_excuse_7d[1]}x)"
            if top_excuse_7d
            else "Unspecified"
        )
        if repeated_item and skips_7d < 3:
            msg = (
                f"Reality Check: You skipped '{repeated_item}' back-to-back days "
                f"({skips_7d} total skips in 7d · top excuse: {excuse_label})."
            )
        else:
            msg = (
                f"Reality Check: {skips_7d} skips in the last 7 days. "
                f"Top excuse: {excuse_label}. Lock it in today."
            )
        banner = {
            "active": True,
            "skips_7d": skips_7d,
            "top_excuse": top_excuse_7d[0] if top_excuse_7d else None,
            "repeated_item": repeated_item,
            "message": msg,
        }

    # Checklist completion % over window
    log_rows = conn.execute(
        """
        SELECT date, status
        FROM daily_checklist_logs
        WHERE date BETWEEN ? AND ?
        """,
        (start_window, today_iso),
    ).fetchall()
    total_logged = len(log_rows)
    done_logged = sum(1 for r in log_rows if r["status"] == "done")
    completion_pct = round((done_logged / total_logged) * 100, 1) if total_logged else 0.0

    # All-done streak: consecutive days (ending today if completed, else yesterday)
    # with at least 1 checklist item done, 0 pending/skipped checklist logs, and 0 skip_logs.
    active_count = conn.execute(
        "SELECT COUNT(*) FROM daily_checklist_items WHERE is_active = 1"
    ).fetchone()[0]

    day_done_counts: dict[str, int] = defaultdict(int)
    day_non_done_counts: dict[str, int] = defaultdict(int)
    for r in conn.execute(
        "SELECT date, status FROM daily_checklist_logs WHERE date <= ?", (today_iso,)
    ).fetchall():
        if r["status"] == "done":
            day_done_counts[r["date"]] += 1
        else:
            day_non_done_counts[r["date"]] += 1

    skip_dates = {
        r["date"]
        for r in conn.execute(
            "SELECT DISTINCT date FROM skip_logs WHERE date <= ?", (today_iso,)
        ).fetchall()
    }

    def is_all_done_day(d_iso: str) -> bool:
        if d_iso in skip_dates or day_non_done_counts[d_iso] > 0:
            return False
        if active_count > 0:
            return day_done_counts[d_iso] >= active_count
        return day_done_counts[d_iso] > 0

    streak_days = 0
    cursor = today if is_all_done_day(today_iso) else today - timedelta(days=1)
    while is_all_done_day(cursor.isoformat()):
        streak_days += 1
        cursor -= timedelta(days=1)

    return {
        "days": days,
        "streak_days": streak_days,
        "completion_pct": completion_pct,
        "skips_7d": skips_7d,
        "skips_30d": skips_30d,
        "top_excuse": top_excuse_window[0] if top_excuse_window else None,
        "by_category": [
            {"category": cat, "count": cnt}
            for cat, cnt in cat_counts_window.most_common()
        ],
        "by_item": [
            {"item_name": name, "count": cnt}
            for name, cnt in item_counts_window.most_common()
        ],
        "banner": banner,
        "recent_skips": skip_rows[:25],
    }


@router.get("/today")
def get_today(
    target_date: Optional[str] = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ref = date.fromisoformat(target_date) if target_date else date.today()
    ref_iso = ref.isoformat()

    with db_session(settings.db_path) as conn:
        profile_row = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
        targets_row = conn.execute("SELECT * FROM daily_targets WHERE id = 1").fetchone()

        meal_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM nutrition_logs WHERE date = ? ORDER BY id ASC",
                (ref_iso,),
            ).fetchall()
        ]
        totals = {
            "calories": sum(m["calories"] for m in meal_rows),
            "protein_g": round(sum(m["protein_g"] for m in meal_rows), 1),
            "carbs_g": round(sum(m["carbs_g"] for m in meal_rows), 1),
            "fat_g": round(sum(m["fat_g"] for m in meal_rows), 1),
            "caffeine_mg": sum(m["caffeine_mg"] for m in meal_rows),
            "water_oz": 0,
        }

        water_rows = conn.execute(
            "SELECT note FROM recovery_notes WHERE date = ? AND category = 'water'",
            (ref_iso,),
        ).fetchall()
        for wr in water_rows:
            try:
                totals["water_oz"] += int(float(wr["note"]))
            except ValueError:
                pass

        # Scheduled workout for weekday
        tpl_row = conn.execute(
            "SELECT * FROM workout_templates WHERE day_of_week = ?",
            (ref.weekday(),),
        ).fetchone()
        scheduled_workout = dict(tpl_row) if tpl_row else None

        # Merge active checklist items with today's log status
        items = conn.execute(
            "SELECT item_key, item_label, sort_order FROM daily_checklist_items WHERE is_active = 1 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
        logs = {
            r["item_key"]: dict(r)
            for r in conn.execute(
                "SELECT item_key, status, updated_at FROM daily_checklist_logs WHERE date = ?",
                (ref_iso,),
            ).fetchall()
        }
        checklist = []
        for item in items:
            log_entry = logs.get(item["item_key"])
            checklist.append(
                {
                    "item_key": item["item_key"],
                    "item_label": item["item_label"],
                    "status": log_entry["status"] if log_entry else "pending",
                    "updated_at": log_entry["updated_at"] if log_entry else None,
                }
            )

        done_count = sum(1 for c in checklist if c["status"] == "done")
        skipped_count = sum(1 for c in checklist if c["status"] == "skipped")
        total_count = len(checklist)
        completion = {
            "done": done_count,
            "skipped": skipped_count,
            "pending": total_count - done_count - skipped_count,
            "total": total_count,
            "pct": round((done_count / total_count) * 100) if total_count else 0,
        }

        accountability = compute_accountability(conn, days=30, reference_date=ref)

    return {
        "date": ref_iso,
        "profile": dict(profile_row) if profile_row else None,
        "targets": dict(targets_row) if targets_row else None,
        "totals": totals,
        "meals": meal_rows,
        "scheduled_workout": scheduled_workout,
        "checklist": checklist,
        "completion": completion,
        "streak_days": accountability["streak_days"],
        "accountability_banner": accountability["banner"],
        "skip_categories": list(SKIP_CATEGORIES),
    }


@router.post("/checklist/update")
def update_checklist(
    req: ChecklistUpdateRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    target_iso = req.date or date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with db_session(settings.db_path) as conn:
        item = conn.execute(
            "SELECT item_key, item_label FROM daily_checklist_items WHERE item_key = ?",
            (req.item_key,),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail=f"Checklist item '{req.item_key}' not found.")

        conn.execute(
            """
            INSERT INTO daily_checklist_logs (date, item_key, item_label, status, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(date, item_key) DO UPDATE SET
                status = excluded.status,
                item_label = excluded.item_label,
                updated_at = excluded.updated_at
            """,
            (target_iso, item["item_key"], item["item_label"], req.status, now_iso),
        )

        if req.status == "skipped":
            conn.execute(
                """
                INSERT INTO skip_logs (date, created_at, item_type, item_name, reason_category, reason_text)
                VALUES (?, ?, 'checklist', ?, ?, ?)
                """,
                (
                    target_iso,
                    now_iso,
                    item["item_label"],
                    req.reason_category,
                    req.reason_text.strip(),  # type: ignore[union-attr]
                ),
            )

    return {"ok": True, "item_key": req.item_key, "status": req.status, "date": target_iso}


@router.post("/skip")
def log_skip(
    req: SkipLogRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    target_iso = req.date or date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with db_session(settings.db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO skip_logs (date, created_at, item_type, item_name, reason_category, reason_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                target_iso,
                now_iso,
                req.item_type,
                req.item_name.strip(),
                req.reason_category,
                req.reason_text.strip(),
            ),
        )
        skip_id = cur.lastrowid

        if req.item_type == "workout":
            conn.execute(
                """
                INSERT INTO workout_logs (date, workout_name, duration_min, status, notes)
                VALUES (?, ?, 0, 'skipped', ?)
                """,
                (target_iso, req.item_name.strip(), f"[{req.reason_category}] {req.reason_text.strip()}"),
            )

    return {"ok": True, "skip_id": skip_id, "date": target_iso}


@router.get("/accountability")
def get_accountability(
    days: int = Query(30, ge=7, le=365),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with db_session(settings.db_path) as conn:
        return compute_accountability(conn, days=days)
