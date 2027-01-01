"""Local Ollama structured-output extraction and coaching client (with MOCK_OLLAMA mode)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Optional

import httpx
from pydantic import BaseModel, Field

from backend.config import Settings


class ExerciseLog(BaseModel):
    name: str
    sets: int
    reps: list[int]
    weight_lbs: Optional[float] = None
    notes: Optional[str] = None


class CardioLog(BaseModel):
    session_type: Literal["zone2", "sprints", "walk", "other"] = "zone2"
    duration_min: Optional[float] = None
    distance: Optional[float] = None
    speed: Optional[float] = None
    incline_pct: Optional[float] = None
    avg_hr: Optional[int] = None
    rounds: Optional[int] = None
    sprint_speed: Optional[float] = None
    recovery_speed: Optional[float] = None
    work_sec: Optional[int] = None
    rest_sec: Optional[int] = None
    notes: Optional[str] = None


class SkippedItem(BaseModel):
    item_type: Literal["checklist", "workout", "exercise"]
    item_name: str
    reason_category: Literal[
        "Tired / Poor Sleep",
        "Too Busy / Schedule",
        "Sore / Injured",
        "Lack of Motivation",
        "Travel / Vacation",
        "Forgot",
        "Other",
    ]
    reason_text: str


class MealLog(BaseModel):
    description: str
    meal_type: Literal[
        "pre_workout",
        "post_workout",
        "breakfast",
        "lunch",
        "dinner",
        "snack",
    ]
    est_calories: int
    est_protein_g: int
    est_carbs_g: int
    est_fat_g: int
    caffeine_mg: int = 0


class CheckInExtraction(BaseModel):
    weight_lbs: Optional[float] = None
    water_oz: Optional[int] = None
    workout_name: Optional[str] = None
    exercises: list[ExerciseLog] = Field(default_factory=list)
    cardio: list[CardioLog] = Field(default_factory=list)
    meals: list[MealLog] = Field(default_factory=list)
    skipped_items: list[SkippedItem] = Field(default_factory=list)
    recovery_notes: list[str] = Field(default_factory=list)


def mock_extract_checkin(raw_text: str, known_items: list[dict[str, Any]]) -> CheckInExtraction:
    """Deterministic zero-LLM parser used when MOCK_OLLAMA=true."""
    lower = raw_text.lower()
    extraction = CheckInExtraction()

    # Extract weight (e.g. "172.4 lbs" or "weighed 172.4")
    wt_match = re.search(r"(?:weighed|weight|wt|at)\s*(\d{2,3}(?:\.\d+)?)\s*(?:lbs?|lb)?", lower)
    if not wt_match:
        wt_match = re.search(r"(\d{2,3}(?:\.\d+)?)\s*(?:lbs?|lb)\b", lower)
    if wt_match:
        val = float(wt_match.group(1))
        if 70 <= val <= 450:
            extraction.weight_lbs = val

    # Extract water intake (e.g. "20 oz water")
    water_match = re.search(r"(\d{1,3})\s*oz\s*(?:of\s*)?water", lower)
    if water_match:
        extraction.water_oz = int(water_match.group(1))

    # Match user's known_items (food memory) with optional leading quantity
    for item in known_items:
        name_lower = item["name"].lower()
        tokens = [name_lower]
        if name_lower == "whole egg":
            tokens.append("egg")
        elif name_lower == "aeropress black coffee":
            tokens.append("coffee")
        elif name_lower == "plain greek yogurt":
            tokens.append("greek yogurt")

        matched_token = next((tok for tok in tokens if tok in lower), None)
        if not matched_token:
            continue

        qty_match = re.search(rf"(\d+)\s+(?:x\s+)?(?:whole\s+)?{re.escape(matched_token)}s?", lower)
        qty = int(qty_match.group(1)) if qty_match else 1
        meal_type: Literal["pre_workout", "post_workout", "breakfast", "lunch", "dinner", "snack"] = "snack"
        if item.get("caffeine_mg", 0) > 0:
            meal_type = "pre_workout"
        elif "shake" in name_lower:
            meal_type = "post_workout"
        elif any(k in name_lower for k in ("egg", "toast", "yogurt", "banana")):
            meal_type = "breakfast"

        extraction.meals.append(
            MealLog(
                description=f"{qty}x {item['name']}" if qty > 1 else item["name"],
                meal_type=meal_type,
                est_calories=int(round(item["calories"] * qty)),
                est_protein_g=int(round(item["protein_g"] * qty)),
                est_carbs_g=int(round(item["carbs_g"] * qty)),
                est_fat_g=int(round(item["fat_g"] * qty)),
                caffeine_mg=int(round(item.get("caffeine_mg", 0) * qty)),
            )
        )

    # Simple treadmill cardio detection
    speed_match = re.search(r"(\d+(?:\.\d+)?)\s*mph", lower)
    dur_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:min|mins|minutes)", lower)
    incline_match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*incline", lower)
    if speed_match or "treadmill" in lower or "zone 2" in lower or "sprints" in lower:
        s_type: Literal["zone2", "sprints", "walk", "other"] = (
            "sprints" if "sprint" in lower else ("walk" if "walk" in lower else "zone2")
        )
        extraction.cardio.append(
            CardioLog(
                session_type=s_type,
                duration_min=float(dur_match.group(1)) if dur_match else None,
                speed=float(speed_match.group(1)) if speed_match else None,
                incline_pct=float(incline_match.group(1)) if incline_match else None,
            )
        )

    # Simple skip extraction (e.g. "skipped leg curl because knee felt tight")
    skip_match = re.search(r"skipped\s+([^.,;]+?)\s+because\s+([^.,;]+)", raw_text, re.IGNORECASE)
    if skip_match:
        item_name = skip_match.group(1).strip()
        reason = skip_match.group(2).strip()
        if len(reason) < 5:
            reason = f"Skipped: {reason}"
        category: Literal[
            "Tired / Poor Sleep",
            "Too Busy / Schedule",
            "Sore / Injured",
            "Lack of Motivation",
            "Travel / Vacation",
            "Forgot",
            "Other",
        ] = "Other"
        r_low = reason.lower()
        if any(w in r_low for w in ("sleep", "tired", "exhausted", "alarm")):
            category = "Tired / Poor Sleep"
        elif any(w in r_low for w in ("busy", "meeting", "work", "late", "schedule")):
            category = "Too Busy / Schedule"
        elif any(w in r_low for w in ("sore", "pain", "tight", "injured", "knee", "shoulder")):
            category = "Sore / Injured"

        extraction.skipped_items.append(
            SkippedItem(
                item_type="exercise",
                item_name=item_name,
                reason_category=category,
                reason_text=reason,
            )
        )

    if any(w in lower for w in ("sore", "slept", "sleep", "energy", "tired", "fatigue")):
        extraction.recovery_notes.append(raw_text.strip()[:200])

    return extraction


async def parse_checkin_text(
    raw_text: str,
    known_items: list[dict[str, Any]],
    settings: Settings,
) -> CheckInExtraction:
    """Parse a natural-language check-in via local Ollama structured outputs or mock mode."""
    if settings.mock_ollama:
        return mock_extract_checkin(raw_text, known_items)

    known_summary = json.dumps(known_items, ensure_ascii=False)
    system_prompt = (
        "You are a precise fitness & nutrition log parser. "
        "Extract weigh-in, water intake, workouts, per-exercise sets, cardio sessions, meals, "
        "skipped items (with category and reason), and recovery notes from the user's check-in. "
        "Whenever a food matches the user's known_items list below, use those exact macro and caffeine values:\n"
        f"{known_summary}\n"
        "Return ONLY JSON matching the requested schema. Do not invent facts not in the check-in."
    )

    payload = {
        "model": settings.ollama_model,
        "keep_alive": settings.ollama_keep_alive,
        "stream": False,
        "format": CheckInExtraction.model_json_schema(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": raw_text},
        ],
    }

    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    async with httpx.AsyncClient(timeout=settings.ollama_timeout_sec) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        data = response.json()
        content = data["message"]["content"]
        return CheckInExtraction.model_validate_json(content)


async def ask_local_coach(
    question: str,
    context_summary: dict[str, Any],
    settings: Settings,
) -> str:
    """Answer coaching questions grounded strictly in the user's SQLite ledger."""
    if settings.mock_ollama:
        acc = context_summary.get("accountability", {})
        trend = context_summary.get("weight_trend", {})
        return (
            f"[Mock Coach] Grounded in your last 21 days: "
            f"7-day skips = {acc.get('skips_7d', 0)} (top excuse: {acc.get('top_excuse') or 'none'}), "
            f"all-done streak = {acc.get('streak_days', 0)} days, "
            f"latest 7-day rolling avg = {trend.get('latest_rolling_avg') or 'N/A'} lbs. "
            f"Regarding '{question.strip()}': protect your sleep window to cut excuses and stay within your daily protein & calorie targets."
        )

    system_prompt = (
        "You are IronLedger's blunt, supportive local fitness & accountability coach. "
        "Base your answer strictly on the user's deterministic SQLite stats below. "
        "Call out repeated skip excuses directly, highlight strength/cardio consistency, "
        "and keep responses concise and actionable (3-6 bullet points max).\n\n"
        f"USER LEDGER CONTEXT (LAST 21 DAYS):\n{json.dumps(context_summary, indent=2)}"
    )

    payload = {
        "model": settings.ollama_model,
        "keep_alive": settings.ollama_keep_alive,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": question},
        ],
    }

    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    async with httpx.AsyncClient(timeout=settings.ollama_timeout_sec) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        return response.json()["message"]["content"].strip()
