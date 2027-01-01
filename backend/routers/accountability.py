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

WEEKDAY_NAMES: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


class WeighInDayRequest(BaseModel):
    day_of_week: int = Field(..., ge=0, le=6)


def get_weighin_day_of_week(conn: sqlite3.Connection) -> int:
    """Return configured weekly weigh-in reminder weekday (0=Mon..6=Sun, default 0)."""
    row = conn.execute(
        "SELECT value FROM app_meta WHERE key = 'weighin_day_of_week'"
    ).fetchone()
    if row:
        try:
            val = int(row["value"])
            if 0 <= val <= 6:
                return val
        except ValueError:
            pass
    return 0


def evaluate_implied_checklist(
    conn: sqlite3.Connection,
    ref_iso: str,
    totals: dict[str, Any],
    targets: Optional[dict[str, Any]],
) -> dict[str, dict[str, str]]:
    """Derive checklist completion automatically from workouts, weigh-ins, and nutrition logs."""
    implied: dict[str, dict[str, str]] = {}

    # 1. Morning Workout: implied done if any completed lift or cardio logged today
    has_completed_workout = conn.execute(
        "SELECT 1 FROM workout_logs WHERE date = ? AND status IN ('completed', 'partial') LIMIT 1",
        (ref_iso,),
    ).fetchone()
    has_cardio = conn.execute(
        "SELECT 1 FROM cardio_logs WHERE date = ? LIMIT 1",
        (ref_iso,),
    ).fetchone()
    if has_completed_workout or has_cardio:
        implied["morning_workout"] = {"status": "done", "reason": "Auto · Workout logged"}
    else:
        has_skipped_workout = conn.execute(
            "SELECT 1 FROM workout_logs WHERE date = ? AND status = 'skipped' LIMIT 1",
            (ref_iso,),
        ).fetchone()
        if has_skipped_workout:
            implied["morning_workout"] = {"status": "skipped", "reason": "Auto · Workout skipped"}

    # 2. Weekly Weigh-In: implied done if any weigh-in logged today
    weighin = conn.execute(
        "SELECT weight_lbs FROM weigh_ins WHERE date = ? ORDER BY id DESC LIMIT 1",
        (ref_iso,),
    ).fetchone()
    if weighin:
        implied["morning_weighin"] = {
            "status": "done",
            "reason": f"Auto · {weighin['weight_lbs']} lbs",
        }

    # 3. Post-Workout Protein Shake: implied done if post_workout meal or >=20g shake logged
    post_protein = conn.execute(
        """
        SELECT description, protein_g FROM nutrition_logs
        WHERE date = ?
          AND (
              meal_type = 'post_workout'
              OR (lower(description) LIKE '%shake%' AND protein_g >= 15)
              OR (lower(description) LIKE '%protein%' AND protein_g >= 20)
          )
        LIMIT 1
        """,
        (ref_iso,),
    ).fetchone()
    if post_protein:
        implied["post_workout_protein"] = {
            "status": "done",
            "reason": f"Auto · {post_protein['description']}",
        }

    # 4. Hit Protein Target: implied done when today's protein meets/exceeds target
    if targets and targets.get("protein_g") and totals.get("protein_g", 0) >= targets["protein_g"]:
        implied["hit_protein"] = {
            "status": "done",
            "reason": f"Auto · {totals['protein_g']}g / {targets['protein_g']}g",
        }

    # 5. Wake Water: implied done when >=16 oz water logged today
    if totals.get("water_oz", 0) >= 16:
        implied["wake_water"] = {
            "status": "done",
            "reason": f"Auto · {totals['water_oz']} oz logged",
        }

    return implied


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
    active_items = conn.execute(
        "SELECT item_key FROM daily_checklist_items WHERE is_active = 1"
    ).fetchall()
    active_keys = {r["item_key"] for r in active_items}
    active_count = len(active_keys)
    weighin_dow = get_weighin_day_of_week(conn)
    has_weighin_item = "morning_weighin" in active_keys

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
        d_obj = date.fromisoformat(d_iso)
        expected = active_count
        if has_weighin_item and d_obj.weekday() != weighin_dow:
            expected = max(0, active_count - 1)
        if expected > 0:
            return day_done_counts[d_iso] >= expected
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

        # Weekly weigh-in day & implied checklist items derived from today's logs
        weighin_dow = get_weighin_day_of_week(conn)
        is_weighin_day = ref.weekday() == weighin_dow
        targets_dict = dict(targets_row) if targets_row else None
        implied = evaluate_implied_checklist(conn, ref_iso, totals, targets_dict)
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

        # Merge active checklist items with today's manual logs + implied logs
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
            key = item["item_key"]
            # Only remind weekly weigh-in on the configured day of the week
            if key == "morning_weighin" and not is_weighin_day:
                continue

            log_entry = logs.get(key)
            implied_info = implied.get(key)
            status = log_entry["status"] if log_entry else "pending"
            auto_completed = False
            auto_reason: Optional[str] = None

            if implied_info:
                if status == "pending" or (status == "done" and implied_info["status"] == "done"):
                    status = implied_info["status"]
                    auto_completed = True
                    auto_reason = implied_info["reason"]
                    # Persist auto-derived done status so streaks & completion % stay accurate
                    if not log_entry or log_entry["status"] != status:
                        conn.execute(
                            """
                            INSERT INTO daily_checklist_logs (date, item_key, item_label, status, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(date, item_key) DO UPDATE SET
                                status = excluded.status,
                                updated_at = excluded.updated_at
                            """,
                            (ref_iso, key, item["item_label"], status, now_iso),
                        )

            hint: Optional[str] = None
            if key == "within_calories" and targets_dict:
                diff = targets_dict["calories"] - totals["calories"]
                hint = (
                    f"{totals['calories']} / {targets_dict['calories']} kcal · on track"
                    if diff >= 0
                    else f"Over cap by {abs(diff)} kcal"
                )

            checklist.append(
                {
                    "item_key": key,
                    "item_label": item["item_label"],
                    "status": status,
                    "auto_completed": auto_completed,
                    "auto_reason": auto_reason,
                    "is_weekly": key == "morning_weighin",
                    "hint": hint,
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
        "targets": targets_dict,
        "totals": totals,
        "meals": meal_rows,
        "scheduled_workout": scheduled_workout,
        "checklist": checklist,
        "completion": completion,
        "streak_days": accountability["streak_days"],
        "accountability_banner": accountability["banner"],
        "skip_categories": list(SKIP_CATEGORIES),
        "weighin_day_of_week": weighin_dow,
        "weighin_day_name": WEEKDAY_NAMES[weighin_dow],
        "is_weighin_day": is_weighin_day,
    }


@router.put("/checklist/weighin-day")
def set_weighin_day(
    req: WeighInDayRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Update the fixed weekly day on which the weigh-in reminder appears."""
    with db_session(settings.db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('weighin_day_of_week', ?)",
            (str(req.day_of_week),),
        )
    return {
        "ok": True,
        "weighin_day_of_week": req.day_of_week,
        "weighin_day_name": WEEKDAY_NAMES[req.day_of_week],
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
