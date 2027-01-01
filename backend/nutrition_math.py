"""Deterministic Mifflin-St Jeor BMR/TDEE and macro target calculations."""

from typing import Literal

from pydantic import BaseModel, Field

SexType = Literal["male", "female", "unspecified"]
ActivityLevel = Literal[
    "sedentary",
    "lightly_active",
    "moderately_active",
    "very_active",
]
GoalType = Literal["cut", "maintain", "lean_bulk", "custom"]

ACTIVITY_MULTIPLIERS: dict[ActivityLevel, float] = {
    "sedentary": 1.2,
    "lightly_active": 1.375,
    "moderately_active": 1.55,
    "very_active": 1.725,
}

GOAL_CALORIE_DELTAS: dict[GoalType, int] = {
    "cut": -450,
    "maintain": 0,
    "lean_bulk": 250,
    "custom": 0,
}

SEX_OFFSETS: dict[SexType, int] = {
    "male": 5,
    "female": -161,
    "unspecified": -78,  # Neutral midpoint between +5 and -161
}

LBS_TO_KG = 0.45359237


class TargetCalculationRequest(BaseModel):
    sex: SexType = "unspecified"
    age: int = Field(..., ge=13, le=100)
    height_cm: float = Field(..., ge=100.0, le=250.0)
    weight_lbs: float = Field(..., ge=60.0, le=600.0)
    activity_level: ActivityLevel = "moderately_active"
    goal_type: GoalType = "cut"


class TargetCalculationResult(BaseModel):
    bmr: int
    tdee: int
    calories: int
    protein_g: int
    carbs_g: int
    fat_g: int
    caffeine_cap_mg: int
    water_target_oz: int


def _round_to(value: float, step: int = 5) -> int:
    return int(round(value / step) * step)


def calculate_targets(req: TargetCalculationRequest) -> TargetCalculationResult:
    """Compute BMR, TDEE, and daily macro/hydration targets deterministically."""
    weight_kg = req.weight_lbs * LBS_TO_KG
    bmr_exact = 10.0 * weight_kg + 6.25 * req.height_cm - 5.0 * req.age + SEX_OFFSETS[req.sex]
    bmr = round(bmr_exact)
    tdee = round(bmr_exact * ACTIVITY_MULTIPLIERS[req.activity_level])

    raw_calories = tdee + GOAL_CALORIE_DELTAS[req.goal_type]
    safe_floor = max(1200, round(bmr * 0.95))
    calories = _round_to(max(safe_floor, raw_calories), step=10)

    protein_factor = 0.9 if req.goal_type in ("cut", "lean_bulk") else 0.8
    protein_g = _round_to(req.weight_lbs * protein_factor, step=5)

    fat_g = max(45, _round_to((calories * 0.28) / 9.0, step=5))
    remaining_kcal = calories - (protein_g * 4) - (fat_g * 9)
    carbs_g = max(50, _round_to(remaining_kcal / 4.0, step=5))

    water_target_oz = max(64, _round_to(req.weight_lbs * 0.5, step=4))

    return TargetCalculationResult(
        bmr=bmr,
        tdee=tdee,
        calories=calories,
        protein_g=protein_g,
        carbs_g=carbs_g,
        fat_g=fat_g,
        caffeine_cap_mg=400,
        water_target_oz=water_target_oz,
    )
