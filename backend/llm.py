"""Local Ollama structured-output extraction and coaching client (with MOCK_OLLAMA mode)."""

from __future__ import annotations

import base64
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


class NutritionLabelExtraction(BaseModel):
    product_name: str = "Scanned Food"
    serving_size: str = "1 serving"
    calories: int = Field(..., ge=0, le=5000)
    protein_g: float = Field(0.0, ge=0.0, le=300.0)
    carbs_g: float = Field(0.0, ge=0.0, le=500.0)
    fat_g: float = Field(0.0, ge=0.0, le=300.0)
    caffeine_mg: int = Field(0, ge=0, le=1000)


class MealPlanDraftItem(BaseModel):
    slot: Literal[
        "pre_workout",
        "post_workout",
        "breakfast",
        "lunch",
        "dinner",
        "snack",
    ]
    description: str
    calories: int = Field(..., ge=0, le=5000)
    protein_g: float = Field(0.0, ge=0.0, le=300.0)
    carbs_g: float = Field(0.0, ge=0.0, le=500.0)
    fat_g: float = Field(0.0, ge=0.0, le=300.0)
    caffeine_mg: int = Field(0, ge=0, le=1000)


class MealPlanDraftResponse(BaseModel):
    reply: str
    items: list[MealPlanDraftItem] = Field(default_factory=list)


_MOCK_FOOD_ESTIMATES: tuple[dict[str, Any], ...] = (
    {"name": "Celsius", "tokens": ("celsius",), "calories": 10, "protein_g": 0, "carbs_g": 0, "fat_g": 0, "caffeine_mg": 200, "meal_type": "pre_workout"},
    {"name": "Black coffee", "tokens": ("coffee", "aeropress", "espresso"), "calories": 5, "protein_g": 0, "carbs_g": 0, "fat_g": 0, "caffeine_mg": 95, "meal_type": "pre_workout"},
    {"name": "Protein shake", "tokens": ("protein shake", "whey"), "calories": 120, "protein_g": 25, "carbs_g": 3, "fat_g": 1, "caffeine_mg": 0, "meal_type": "post_workout"},
    {"name": "Banana", "tokens": ("banana",), "calories": 100, "protein_g": 1, "carbs_g": 27, "fat_g": 0, "caffeine_mg": 0, "meal_type": "breakfast"},
    {"name": "Whole egg", "tokens": ("whole egg", "egg"), "calories": 70, "protein_g": 6, "carbs_g": 0, "fat_g": 5, "caffeine_mg": 0, "meal_type": "breakfast"},
    {"name": "Toast", "tokens": ("toast",), "calories": 120, "protein_g": 4, "carbs_g": 23, "fat_g": 1, "caffeine_mg": 0, "meal_type": "breakfast"},
    {"name": "Greek yogurt", "tokens": ("greek yogurt", "yogurt"), "calories": 110, "protein_g": 17, "carbs_g": 6, "fat_g": 2, "caffeine_mg": 0, "meal_type": "breakfast"},
)


def mock_extract_checkin(raw_text: str) -> CheckInExtraction:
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

    # Estimate common items in mock mode
    for item in _MOCK_FOOD_ESTIMATES:
        matched_token = next((tok for tok in item["tokens"] if tok in lower), None)
        if not matched_token:
            continue

        qty_match = re.search(rf"(\d+)\s+(?:x\s+)?(?:whole\s+)?{re.escape(matched_token)}s?", lower)
        qty = int(qty_match.group(1)) if qty_match else 1
        extraction.meals.append(
            MealLog(
                description=f"{qty}x {item['name']}" if qty > 1 else item["name"],
                meal_type=item["meal_type"],
                est_calories=int(round(item["calories"] * qty)),
                est_protein_g=int(round(item["protein_g"] * qty)),
                est_carbs_g=int(round(item["carbs_g"] * qty)),
                est_fat_g=int(round(item["fat_g"] * qty)),
                caffeine_mg=int(round(item["caffeine_mg"] * qty)),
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
    settings: Settings,
) -> CheckInExtraction:
    """Parse a natural-language check-in via local Ollama structured outputs or mock mode."""
    if settings.mock_ollama:
        return mock_extract_checkin(raw_text)

    system_prompt = (
        "You are a precise fitness & nutrition log parser. "
        "Extract weigh-in, water intake, workouts, per-exercise sets, cardio sessions, meals "
        "(with realistic calorie, protein, carb, fat, and caffeine estimates), "
        "skipped items (with category and reason), and recovery notes from the user's check-in. "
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


def scale_label_by_servings(
    label: NutritionLabelExtraction,
    servings: float = 1.0,
) -> dict[str, Any]:
    """Deterministically scale extracted per-serving label macros by a serving multiplier."""
    mult = max(0.1, min(20.0, float(servings)))
    suffix = f" ({mult:g}x {label.serving_size})" if mult != 1.0 else f" ({label.serving_size})"
    return {
        "description": f"{label.product_name}{suffix}",
        "calories": round(label.calories * mult),
        "protein_g": round(label.protein_g * mult, 1),
        "carbs_g": round(label.carbs_g * mult, 1),
        "fat_g": round(label.fat_g * mult, 1),
        "caffeine_mg": round(label.caffeine_mg * mult),
        "servings": mult,
    }


async def scan_nutrition_label(
    image_bytes: bytes,
    settings: Settings,
) -> NutritionLabelExtraction:
    """Extract Nutrition Facts per-serving macros from a label photo via local vision Ollama."""
    if settings.mock_ollama:
        return NutritionLabelExtraction(
            product_name="Protein Bar (Mock Scan)",
            serving_size="1 bar (60g)",
            calories=200,
            protein_g=21.0,
            carbs_g=22.0,
            fat_g=6.0,
            caffeine_mg=0,
        )

    b64_image = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": settings.ollama_vision_model,
        "keep_alive": settings.ollama_keep_alive,
        "stream": False,
        "format": NutritionLabelExtraction.model_json_schema(),
        "messages": [
            {
                "role": "system",
                "content": (
                    "Read the Nutrition Facts label in the photo accurately. "
                    "Extract product_name (or 'Scanned Food' if not visible), serving_size, "
                    "and exact per-serving calories, protein_g, carbs_g, fat_g, and caffeine_mg (0 if not listed). "
                    "Return ONLY JSON matching the schema."
                ),
            },
            {
                "role": "user",
                "content": "Extract the per-serving nutrition facts from this label photo.",
                "images": [b64_image],
            },
        ],
    }

    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    async with httpx.AsyncClient(timeout=max(settings.ollama_timeout_sec, 90)) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        content = response.json()["message"]["content"]
        return NutritionLabelExtraction.model_validate_json(content)


def _mock_meal_plan_draft(
    user_message: str,
    targets: dict[str, Any],
    current_draft: Optional[list[dict[str, Any]]],
) -> MealPlanDraftResponse:
    """Deterministic whole-food meal plan drafter & swapper for MOCK_OLLAMA=true."""
    lower = user_message.lower()
    if current_draft:
        items = [MealPlanDraftItem(**i) for i in current_draft]
        changes: list[str] = []
        if any(w in lower for w in ("beef", "steak", "turkey")):
            protein_choice = "93/7 ground beef" if "beef" in lower else ("lean sirloin steak" if "steak" in lower else "93/7 ground turkey")
            for idx, item in enumerate(items):
                if item.slot == "dinner":
                    items[idx] = MealPlanDraftItem(
                        slot="dinner",
                        description=f"6 oz {protein_choice}, 260g roasted potatoes, green veggies",
                        calories=610,
                        protein_g=46,
                        carbs_g=55,
                        fat_g=21,
                    )
                    changes.append(f"swapped dinner to {protein_choice}")
        if "oats" in lower or "oatmeal" in lower:
            for idx, item in enumerate(items):
                if item.slot == "post_workout":
                    items[idx] = MealPlanDraftItem(
                        slot="post_workout",
                        description="1 scoop whey, 2 whole eggs, 60g rolled oats w/ berries",
                        calories=620,
                        protein_g=47,
                        carbs_g=70,
                        fat_g=16,
                    )
                    changes.append("swapped breakfast carbs to oatmeal")
        summary = ", ".join(changes) if changes else "adjusted portions toward your targets"
        return MealPlanDraftResponse(
            reply=f"Updated your draft ({summary}). Let me know any other swaps or send /finalize to save it to IronLedger.",
            items=items,
        )

    cal_target = int(targets.get("calories", 2050))
    scale = max(0.75, min(1.4, cal_target / 2200.0))
    base_items = [
        MealPlanDraftItem(
            slot="pre_workout",
            description="Black coffee (1 cup) + 16-20 oz water",
            calories=5,
            protein_g=0,
            carbs_g=0,
            fat_g=0,
            caffeine_mg=95,
        ),
        MealPlanDraftItem(
            slot="post_workout",
            description="1 scoop whey, 2 whole eggs (1 tsp olive oil), 2 slices sourdough, 1 banana",
            calories=round(645 * scale),
            protein_g=round(46 * scale, 1),
            carbs_g=round(77 * scale, 1),
            fat_g=round(17.5 * scale, 1),
        ),
        MealPlanDraftItem(
            slot="lunch",
            description="5 oz cooked chicken breast, 240g cooked jasmine rice, 1/2 avocado, broccoli",
            calories=round(725 * scale),
            protein_g=round(55 * scale, 1),
            carbs_g=round(85 * scale, 1),
            fat_g=round(17 * scale, 1),
        ),
        MealPlanDraftItem(
            slot="dinner",
            description="5.5 oz cooked salmon, 260g roasted baby potatoes (1.5 tsp olive oil), green veggies",
            calories=round(640 * scale),
            protein_g=round(42 * scale, 1),
            carbs_g=round(57 * scale, 1),
            fat_g=round(26.5 * scale, 1),
        ),
        MealPlanDraftItem(
            slot="snack",
            description="170g plain 2% Greek yogurt + 1 cup berries",
            calories=round(190 * scale),
            protein_g=round(18 * scale, 1),
            carbs_g=round(21 * scale, 1),
            fat_g=round(4 * scale, 1),
        ),
    ]
    return MealPlanDraftResponse(
        reply="Here's a whole-food baseline plan tuned to your targets. Reply with any swaps you want (e.g. 'swap salmon for 93/7 beef' or 'oats instead of sourdough'), or send /finalize to save it!",
        items=base_items,
    )


async def draft_or_revise_meal_plan(
    user_message: str,
    targets: dict[str, Any],
    profile: Optional[dict[str, Any]],
    current_draft: Optional[list[dict[str, Any]]],
    history: list[dict[str, str]],
    settings: Settings,
) -> MealPlanDraftResponse:
    """Iteratively draft or revise a daily whole-food meal plan with local Ollama."""
    if settings.mock_ollama:
        return _mock_meal_plan_draft(user_message, targets, current_draft)

    system_prompt = (
        "You are IronLedger's practical nutrition planner. Build or revise a simple, realistic whole-food "
        "FULL-DAY meal plan that closely hits the user's daily calorie, protein, carb, and fat targets.\n\n"
        "STRICT RULES:\n"
        "1. Include ALL daily meal slots — NOT just lunch! Return 4 to 5 items total:\n"
        "   - pre_workout (coffee/water/optional banana if morning_fasted)\n"
        "   - post_workout OR breakfast (protein shake + eggs/oats/toast)\n"
        "   - lunch\n"
        "   - dinner\n"
        "   - snack\n"
        "2. Use the exact slot enum matching each meal ('pre_workout', 'post_workout', 'breakfast', 'lunch', 'dinner', 'snack').\n"
        "3. Specify realistic cooked weights/portions and ensure calories ≈ 4*protein_g + 4*carbs_g + 9*fat_g.\n"
        "4. The sum of ALL items must come close to DAILY TARGETS.\n"
        "5. Keep 'reply' very short (1-2 friendly sentences summarizing the plan or what changed).\n"
        "6. Always return the FULL updated list of 'items' in JSON.\n\n"
        f"USER PROFILE: {json.dumps(profile or {})}\n"
        f"DAILY TARGETS: {json.dumps(targets)}\n"
        f"CURRENT DRAFT: {json.dumps(current_draft or [])}"
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    messages.extend(history[-6:])
    messages.append({"role": "user", "content": user_message})

    payload = {
        "model": settings.ollama_model,
        "keep_alive": settings.ollama_keep_alive,
        "stream": False,
        "format": MealPlanDraftResponse.model_json_schema(),
        "messages": messages,
    }

    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    async with httpx.AsyncClient(timeout=max(settings.ollama_timeout_sec, 90)) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        content = response.json()["message"]["content"]
        return MealPlanDraftResponse.model_validate_json(content)
