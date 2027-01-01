# Personal Fitness & Nutrition Tracker — Project Context

## 1. Project Overview
Build an open-source, self-hosted, mobile-first Progressive Web App (PWA) for tracking **workouts**, **calorie/protein targets**, **natural-language daily check-ins**, **accountability/skip tracking with required reasons**, **per-set weight & rep logging**, **treadmill/cardio metrics (speed, incline, duration, distance, HR)**, and **7-day rolling weight trends**.

- **Distribution Model:** Public **GitHub repository** designed for anyone to clone, initialize with their own stats/goals, and self-host locally.
- **Zero Hardcoded Personal Data:** Do **not** hardcode one person's weight, height, macros, or food staples into the application logic. Provide sensible example templates (`config.example.yaml` / built-in presets) and a **first-run initialization flow** so new users can personalize the app in under 2 minutes.
- **Deployment Profiles (Env-Driven):**
  - **`local` (Laptop / Dev):** Run directly on localhost (`http://127.0.0.1:8000`) with a lightweight local Ollama model (or `MOCK_OLLAMA=true` for zero-LLM testing).
  - **`server` / `macmini` (Always-On Home Server):** Swap `.env` values to deploy on a Mac mini, Linux box, or home server under `launchd`/`systemd`, with a larger Ollama model and private HTTPS access via **Tailscale** (`tailscale serve`).
- **Privacy / Access:** Localhost in `local` mode; private mesh network only via Tailscale in `server` mode. All user data stays in a local git-ignored SQLite file (`data/fitness.db`).
- **AI Engine:** Local **Ollama** (`OLLAMA_BASE_URL`) used *strictly* for natural-language parsing, meal swaps, and weekly check-in summaries. All math (BMR/TDEE, macros, caffeine caps, 7-day averages, completion %, skip counts, rest timers, set volume, cardio pace) must be deterministic Python/SQLite code.

---

## 2. First-Run Initialization & Onboarding
Make cloning and running the repo effortless for new users with **two initialization paths** (both write to the same SQLite tables):

### Path A: Interactive Web Setup Wizard (`/setup`)
- On first launch, if `app_meta.initialized` is `0` (or `daily_targets` is empty), automatically redirect any page load to `/setup`.
- **Step 1 — Personal Profile & Biometrics:**
  - Display name / nickname (optional)
  - **Biological sex / gender** (`Male`, `Female`, `Prefer not to say` — used for Mifflin-St Jeor BMR formula; defaults to neutral midpoint if unspecified)
  - **Age** (years)
  - **Height** (`ft/in` or `cm` based on unit toggle)
  - **Current weight** (`lbs` or `kg`)
  - **Goal weight** (optional, `lbs` or `kg`)
  - **Activity level** (`Sedentary`, `Lightly Active`, `Moderately Active`, `Very Active`)
  - **Unit preference** (`lbs / mi / mph` or `kg / km / km/h`)
  - **Goal** (`Cut`, `Maintain`, `Lean Bulk`, or `Custom`)
  - **Training timing** (`Morning Fasted` vs. `Fed / Later in Day`)
  - *Deterministic calculation:* Compute estimated **BMR**, **TDEE**, and suggested daily **calories**, **protein**, **carbs**, **fats**, **caffeine soft cap**, and **water target** (all editable by the user before proceeding).
- **Step 2 — Workout Split Preset:** Let the user pick a starter template (editable anytime afterward):
  - `Upper / Lower (4 lift + 2 cardio)` *(default preset)*
  - `Push / Pull / Legs (3 or 6 day)`
  - `Full Body (3 lift + 2 cardio)`
  - `Start Blank / Custom`
- **Step 3 — Baseline / Current Lifts & Cardio (Optional, Skippable):**
  - Let users enter their current working weights (or toggle `BW` for bodyweight) for the main compound movements in their chosen preset (e.g., Bench Press / Incline DB Press, Squat, Deadlift, RDL, Overhead Press, Pull-Ups / Lat Pulldown, Row).
  - Optional baseline treadmill pace (`mph`/`km/h`) & incline (`%`) for Zone 2 / sprints.
  - Seed these into `baseline_lifts` (and/or `workout_templates`) so their **very first Workout tab** already has realistic pre-filled weights instead of starting blank at `0`.
- **Step 4 — Checklist & Staple Foods:** Pre-check common accountability checklist items and optional starter `known_items` (protein shake, coffee, eggs, etc.) that the user can toggle on/off or add their own.
- **Step 5 — AI Check:** Ping `OLLAMA_BASE_URL` to confirm Ollama is reachable and show the configured `OLLAMA_MODEL` (with a toggle to continue in `MOCK_OLLAMA` / manual-only mode if they haven't installed Ollama yet).
- Clicking **Finish Setup** seeds SQLite, sets `app_meta.initialized = 1`, and lands them on the **Today** tab.

### Path B: CLI Initialization (`python scripts/init_db.py`)
- Support headless/scripted setup for developers:
  - `python scripts/init_db.py` — interactive terminal prompts for profile (sex, age, height, weight, goal weight, activity), targets, units, split preset, and optional baseline lifts.
  - `python scripts/init_db.py --config config.yaml` — non-interactive seed from a local YAML file (git-ignored, modeled after `config.example.yaml`).
  - `python scripts/init_db.py --demo` — seeds realistic sample data (14 days of weigh-ins, lifts, cardio, meals, and skips) so contributors or evaluators can preview charts and accountability banners immediately.
  - `python scripts/init_db.py --reset` — prompts for confirmation, backs up, and wipes `data/fitness.db` to re-run setup cleanly.

---

## 3. Environment Configuration (`.env.example`)
Keep all hardware-specific settings in `.env` (git-ignored) so moving from a laptop to an always-on server is a config-only change:

```env
# Profile: "local" (laptop dev) or "server" (always-on home server / Mac mini)
APP_PROFILE=local
HOST=127.0.0.1
PORT=8000
DB_PATH=./data/fitness.db

# Ollama Settings
OLLAMA_BASE_URL=http://127.0.0.1:11434
# Laptop (lightweight, battery-friendly): qwen3.5:3b or llama3.2:3b or qwen2.5:7b
# Server 32GB+ (scale-up): qwen3.5:9b or gemma4:12b (or qwen3.8:27b if idle)
OLLAMA_MODEL=qwen3.5:3b
OLLAMA_KEEP_ALIVE=2m
OLLAMA_TIMEOUT_SEC=60

# Optional: set to true to run without Ollama installed
MOCK_OLLAMA=false
```

### Repository Hygiene (`.gitignore`)
Ensure personal data is **never** accidentally committed to GitHub:
- `.env`
- `config.yaml`
- `data/*.db`, `data/*.db-wal`, `data/*.db-shm`
- `.venv/`, `__pycache__/`, `*.pyc`, `.DS_Store`

---

## 4. Reference Preset Data (`presets/` — Author's Default Config)
Store starter presets as clean JSON/YAML files in `presets/` (e.g., `presets/upper_lower_4day.json`, `presets/default_foods.json`, `presets/default_checklist.json`) so the app stays generic while shipping with a great out-of-the-box configuration:

- **Example Cut Targets (5'9", 170–175 lbs, morning fasted):**
  - Calories: ~2,050 kcal/day (2,000–2,100) | Protein: 155g | Carbs: 195g | Fats: 65g
  - Caffeine Soft Cap: 400 mg/day | Water Target: 64+ oz (16–20 oz on wake)
- **Starter Checklist Items:**
  1. `16–20 oz Water on wake`
  2. `Morning Workout` (linked to scheduled split day)
  3. `Post-Workout Protein Shake` (or high-protein breakfast within 60m)
  4. `Hit Protein Target` (≥ target threshold)
  5. `Stayed Within Calorie Target` (≤ daily cap)
  6. `Logged Morning Weigh-In`
- **Starter `known_items` (Food Memory — editable per user):**
  - `Celsius (1 can)`: 10 kcal, 0g P, 0g C, 0g F, 200 mg caffeine
  - `AeroPress black coffee (1 cup)`: 5 kcal, 0g P, 0g C, 0g F, ~95 mg caffeine
  - `Protein shake (1 scoop whey/plant)`: 120 kcal, 25g P, 3g C, 1g F, 0 mg caffeine
  - `Half banana`: 50 kcal, 1g P, 13g C, 0g F, 0 mg caffeine
  - `Whole egg (1 large)`: 70 kcal, 6g P, 0g C, 5g F
  - `Egg white (1 large)`: 17 kcal, 3.6g P, 0g C, 0g F
  - `Sourdough toast (1 slice)`: 120 kcal, 4g P, 23g C, 1g F
  - `Plain Greek yogurt (3/4 cup, 0–2%)`: 110 kcal, 17g P, 6g C, 2g F

---

## 5. Weekly Workout Split Preset (`upper_lower_4day`)
4-day Upper/Lower lifting split + 2 treadmill cardio days + 1 rest day. Rest timers: **2–3 min** for first 2 compound lifts, **60–90s** for accessories.

| Day | Focus | Est. Time | Exercises |
|---|---|---|---|
| **Mon** | Upper A (Push/Strength) | 45–50m | Incline DB/BB Bench (3×6–8), Pull-Ups/Lat Pulldown (3×8–10), Seated DB OHP (3×8–10), Seated Cable Row (3×10–12), Lateral Raises (3×12–15), Triceps Rope Pushdowns (2×12–15) |
| **Tue** | Lower A (Squat/Quad) | 45–50m | Barbell/Goblet Squat (3×6–8), RDL (3×8–10), Walking Lunges/BSS (3×10/leg), Leg Curl (3×10–12), Hanging Leg Raises/Plank (3×12–15 or 45–60s) |
| **Wed** | Cardio 1: Zone 2 Run | 35–45m | Treadmill, conversational pace (~65–70% max HR), 1–2% incline. Avoid high caffeine beforehand. |
| **Thu** | Upper B (Pull/Hypertrophy) | 45–50m | Flat BB/DB Bench (3×8–10), Single-Arm DB Row (3×8–10/side), Dips/Cable Flyes (3×10–12), Face Pulls (3×15), Incline DB Curls (3×10–12), Overhead Triceps Ext (2×12–15) |
| **Fri** | Lower B (Hinge/Posterior) | 45–50m | Deadlift (3×5–6), Leg Press/Front Squat (3×8–10), Hamstring Curl/Hip Thrust (3×10–12), Standing Calf Raises (3×12–15), Ab Wheel/Cable Crunches (3×12–15) |
| **Sat** | Cardio 2: Sprint Intervals | 20–25m | 5m easy jog warm-up → 6–8 rounds (30s hard sprint RPE 8–9 / 90s walk or slow jog) → 5m cool-down walk. |
| **Sun** | Rest / Light Walk | — | Recovery day |

### Weight Logging, Cardio Metrics & Workout Adjustments
- **Per-set weight & rep inputs:** Editable inputs for each set (`weight` and `reps`), pre-filled with the user's **last logged weight/reps** (falling back to `baseline_lifts` entered during setup).
- **Bodyweight option:** Support `0` or a `BW` toggle for exercises like pull-ups, dips, or planks.
- **Treadmill & cardio logging:**
  - *Zone 2 / steady-state:* `duration_min`, `speed` (`mph` or `km/h`), `incline_pct`, `distance` (optional), `avg_hr` (optional), and `notes`.
  - *Sprint intervals (HIIT):* `rounds`, `work_sec` / `rest_sec`, `sprint_speed`, `recovery_speed`, `incline_pct`, total `duration_min`, `avg_hr` (optional), and `notes`.
  - Pre-fill treadmill speed, incline, and duration from the user's most recent matching cardio session (or setup baseline).
- **Quick adjustments:** One-off **Swap** button on any exercise (changes it for *today only* without counting as a skip) and editable `workout_templates` for permanent routine updates.

---

## 6. Accountability & Skip-Tracking Rules
1. **No Silent Skips:** Marking any daily checklist item, scheduled workout, or individual exercise as **Skipped** opens a mandatory modal/drawer requiring:
   - A **category** (`Tired / Poor Sleep`, `Too Busy / Schedule`, `Sore / Injured`, `Lack of Motivation`, `Travel / Vacation`, `Forgot`, `Other`)
   - A **short free-text reason** (minimum 5 characters—cannot submit blank)
2. **Daily Completion Score:** Crisp `X / Y completed` badge and percentage on the **Today** tab.
3. **Streaks & Skip Counters (Deterministic SQLite):**
   - Current **all-done streak** (consecutive days with 0 skips).
   - **7-day & 30-day skip count** broken down by item and top excuse category.
   - **Accountability Nudge / "Reality Check" Banner:** If the user skips ≥3 items in the last 7 days (or skips the same item 2+ times in a row), display a blunt banner showing their exact skip count and top excuse.
4. **End-of-Day Closeout:** One-tap **"Close Out Day"** button flagging any still-pending checklist items to either check off or log a skip reason.
5. **AI Coaching Tie-In:** `POST /api/ask` includes the user's profile (`user_profile`), `baseline_lifts`, and the last 21 days of `skip_logs`, `exercise_sets`, and `cardio_logs` so the local Ollama coach can call out repeated excuses, strength retention, and cardio pace changes.

---

## 7. Tech Stack & Architecture
- **Backend:** Python 3.11+ with **FastAPI** + **Uvicorn** + **SQLite** (WAL mode enabled, single file at `DB_PATH`).
- **Frontend:** Single-page mobile-first **PWA** (lightweight HTML + Tailwind CSS + Alpine.js served directly by FastAPI for zero-build simplicity). Includes `manifest.json` (`"display": "standalone"`), Apple touch icons, and the `/setup` first-run wizard.
- **LLM Integration:** Local Ollama REST API (`{OLLAMA_BASE_URL}/api/chat`) configured via `.env`, with `MOCK_OLLAMA=true` fallback.
- **Scale-Up / Self-Hosting:** Include ready-to-use deployment templates in `deploy/`:
  - `deploy/com.fitness.tracker.plist` (macOS `launchd` for Mac mini)
  - `deploy/fitness-tracker.service` (Linux `systemd` option)
  - `tailscale serve --bg https / http://127.0.0.1:8000` instructions in `README.md`.

---

## 8. SQLite Database Schema
Create these tables on startup (idempotent `CREATE TABLE IF NOT EXISTS`):

1. `app_meta` — `key` (PRIMARY KEY), `value` (stores `initialized`, `unit_system`, `goal_type`, `training_timing`, `display_name`)
2. `user_profile` — `id`, `display_name`, `sex` (`male` | `female` | `unspecified`), `age`, `height_cm` (REAL), `start_weight_lbs` (REAL), `goal_weight_lbs` (REAL, nullable), `activity_level`, `unit_system`, `goal_type`, `training_timing`, `updated_at`
3. `baseline_lifts` — `id`, `exercise_name` (UNIQUE), `working_weight_lbs` (REAL, nullable), `working_reps` (INTEGER, nullable), `is_bodyweight` (INTEGER default 0), `updated_at`
4. `daily_targets` — `id`, `calories`, `protein_g`, `carbs_g`, `fat_g`, `caffeine_cap_mg`, `water_target_oz`
5. `known_items` — `id`, `name`, `serving_desc`, `calories`, `protein_g`, `carbs_g`, `fat_g`, `caffeine_mg`
6. `journal_entries` — `id`, `date`, `created_at`, `raw_text`, `parsed_json` (always store raw text *before* calling Ollama)
7. `weigh_ins` — `id`, `date`, `weight_lbs`, `notes`
8. `workout_templates` & `workout_template_exercises` — (`id`, `template_id`, `exercise_name`, `target_sets`, `target_reps`, `rest_sec`, `sort_order`)
9. `workout_logs` — `id`, `date`, `workout_name`, `duration_min`, `status` (`completed` | `partial` | `skipped`), `notes`
10. `exercise_sets` — `id`, `workout_log_id`, `exercise_name`, `set_number`, `reps`, `weight_lbs` (REAL, nullable for BW), `is_bodyweight` (INTEGER default 0), `status` (`completed` | `skipped`), `notes`, `logged_at`
11. `cardio_logs` — `id`, `workout_log_id`, `date`, `session_type` (`zone2` | `sprints` | `walk` | `other`), `machine` (default `'treadmill'`), `duration_min`, `distance`, `distance_unit`, `speed` (REAL), `speed_unit`, `incline_pct` (REAL), `avg_hr` (INTEGER, nullable), `rounds` (INTEGER, nullable), `sprint_speed` (REAL, nullable), `recovery_speed` (REAL, nullable), `work_sec` (INTEGER, nullable), `rest_sec` (INTEGER, nullable), `notes`, `logged_at`
12. `nutrition_logs` — `id`, `date`, `meal_type`, `description`, `calories`, `protein_g`, `carbs_g`, `fat_g`, `caffeine_mg`
13. `recovery_notes` — `id`, `date`, `note`, `category`
14. `daily_checklist_items` — `id`, `item_key`, `item_label`, `sort_order`, `is_active`
15. `daily_checklist_logs` — `id`, `date`, `item_key`, `item_label`, `status` (`pending` | `done` | `skipped`), `updated_at`
16. `skip_logs` — `id`, `date`, `created_at`, `item_type` (`checklist` | `workout` | `exercise`), `item_name`, `reason_category`, `reason_text` (**NOT NULL**, min length 5)

---

## 9. Ollama Structured Output Contract (Pydantic)
Use Ollama's `format` parameter with `CheckInExtraction.model_json_schema()` to guarantee valid JSON when parsing natural-language check-ins.

```python
from typing import Literal, Optional
from pydantic import BaseModel, Field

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
    meal_type: Literal["pre_workout", "post_workout", "breakfast", "lunch", "dinner", "snack"]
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
```

### Mandatory UX Flow for Natural-Language Logging
1. User types (or uses voice dictation) into the check-in box on the **Today** tab.
2. Backend saves raw text to `journal_entries`, sends it + user's `known_items` list to Ollama, and returns the parsed `CheckInExtraction` JSON **without** committing child rows yet.
3. Frontend renders a **Confirm / Tweak Card** where the user can edit any number and tap **Save**.
4. Only on **Save** does the backend insert into the child SQLite tables.

---

## 10. API Endpoints to Implement
- `GET /api/setup/status` — returns `{ initialized: bool, profile: {...}, ollama_reachable: bool, mock_ollama: bool }`.
- `POST /api/setup/calculate-targets` — takes `sex`, `age`, `height_cm`, `weight_lbs`, `activity_level`, and `goal_type`, and returns deterministic Mifflin-St Jeor BMR/TDEE + suggested macros.
- `POST /api/setup/initialize` — saves `user_profile`, `baseline_lifts`, `daily_targets`, chosen workout preset, checklist items, and starter foods; sets `app_meta.initialized = 1`.
- `GET /api/setup/presets` — lists available starter workout splits and food/checklist presets from `presets/`.
- `GET /api/today` — today's targets, macro/caffeine/water totals, scheduled workout, checklist status, completion score, and accountability banner.
- `POST /api/checkin/parse` — saves raw text to `journal_entries`, calls Ollama with `CheckInExtraction` schema (or mock if `MOCK_OLLAMA=true`), returns draft JSON + `journal_entry_id`.
- `POST /api/checkin/commit` — writes confirmed/edited items from the draft card into SQLite.
- `POST /api/checklist/update` — marks a checklist item as `done` or `skipped` (enforces required reason when `skipped`).
- `POST /api/skip` — logs a skipped workout or exercise with a required reason into `skip_logs`.
- `GET /api/accountability?days=30` — returns all-done streak, completion %, 7/30-day skip counts, excuse category breakdown, and recent skip log.
- `POST /api/weighin` & `GET /api/trends?days=30` — weigh-in logging, **7-day rolling average**, and plateau flag.
- `GET /api/workouts/templates` & `PUT /api/workouts/templates/{id}` — view and permanently edit workout templates.
- `GET /api/workouts/today` — returns today's workout with pre-filled `last_weight`/`last_reps` (falling back to `baseline_lifts`, and last treadmill `speed`, `incline_pct`, `duration_min`).
- `POST /api/workouts/sets` & `GET /api/workouts/history?exercise_name=...` — per-set weight/rep logging and history.
- `POST /api/cardio/log` & `GET /api/cardio/history?session_type=...` — treadmill/cardio logging and history.
- `POST /api/ask` — Q&A coaching endpoint grounded in `user_profile`, `baseline_lifts`, and the last 21 days of SQLite data.
- `GET /api/known-items` / `POST /api/known-items` — manage food memory staples.
- `GET /api/health` — reports active `APP_PROFILE`, `OLLAMA_MODEL`, DB path, `initialized`, and Ollama reachability.

---

## 11. Frontend Views (Setup Wizard + 3-Tab Mobile Layout)
1. **Setup Wizard (`/setup`):** Shown automatically when uninitialized (and accessible later from Settings for resetting targets). Step-by-step mobile-friendly flow for **Profile & Biometrics (Sex, Age, Height, Weight, Goal Weight, Activity)** → **Workout Split Preset** → **Baseline Lifts & Cardio (Optional)** → **Checklist & Staple Foods** → **Ollama Check**.
2. **Today Tab:** Accountability banner + `X / Y Done` badge, natural-language check-in box + Confirm/Tweak card, macro/caffeine progress bars, interactive checklist with **Done / Skip (Reason Required)** toggles, and **Close Out Day**.
3. **Workout Tab:** Pre-loaded scheduled workout, **per-set weight & rep logger** (`lbs`/`kg`, `BW` toggle, `-5`/`+5`), **treadmill cardio logger** (speed, incline, duration, distance, avg HR, sprint intervals), **Swap Exercise**, built-in **Rest Timer**, and **Done / Skip**.
4. **Trend Tab:** Morning weigh-in input, raw + **7-day rolling average** chart, **Accountability & Skip Log Panel** (streak, excuse breakdown, recent skips), and **Ask My Coach** box.

---

## 12. Implementation Instructions for Antigravity
1. Scaffold a clean, open-source-ready directory layout: `backend/`, `frontend/`, `presets/`, `scripts/`, `deploy/`, `data/` (git-ignored), `.env.example`, `config.example.yaml`, `.gitignore`, `LICENSE` (MIT), and `README.md`.
2. Ensure the app starts cleanly on a **brand-new clone** with zero manual SQL steps—auto-create tables and route to `/setup` when uninitialized.
3. Implement `POST /api/setup/calculate-targets` using the Mifflin-St Jeor equation so anyone entering their sex, age, height, weight, and activity level gets accurate starting calories/macros.
4. Implement `scripts/init_db.py` supporting interactive mode, `--config`, `--demo`, and `--reset`.
5. Support `MOCK_OLLAMA=true` so contributors can test everything without installing Ollama.
6. Enforce skip-reason validation on **both** frontend and backend (category + ≥5-char reason).
7. Pre-fill lifting `weight`/`reps` from the most recent completed entry (falling back to `baseline_lifts` entered during setup) and treadmill `speed`/`incline_pct`/`duration_min` from the last matching cardio session.
8. Write a clear, welcoming `README.md` with:
   - **Quick Start (3 commands):** clone, install, `cp .env.example .env`, run `uvicorn` → open `/setup`.
   - **Demo Mode:** running `python scripts/init_db.py --demo` + `MOCK_OLLAMA=true`.
   - **Self-Hosting / Scale-Up:** Mac mini (`launchd`), Linux (`systemd`), and `tailscale serve` HTTPS instructions.

---

## 13. PR & Task Breakdown Guidelines (Content-Friendly Commits)
This repo will later be fed into a separate PR-to-video pipeline (e.g., `pr-to-short`) to backfill 30–45 second devlog Shorts. **Do not** add video/rendering dependencies to this repo, but structure every task and PR so each one tells a single, crisp engineering story.

### 1. Keep PRs Small & Narrative-Focused
- **One feature or behavior change per PR.** Avoid giant "kitchen-sink" PRs that bundle backend, UI, config, and unrelated refactors together.
- **Target ~1–3 core files** with a clear "aha" code moment (6–12 readable lines) worth highlighting on screen—for example, a Pydantic schema, a SQLite query, a TDEE formula, or a validation check.
- Keep commits on each branch clean and logical.

### 2. Required PR Description Template
When opening or drafting a PR, include these four short sections so the video script can be generated directly from `gh pr view`:

```markdown
### Hook (1 sentence)
What this PR unlocks or fixes in plain English.

### Context / Problem
What was missing, broken, or manual before this change (2–3 bullets max).

### Key Code Highlight
Link or paste the 6–12 most interesting lines changed and briefly explain why they matter.

### Verification / Result
How to run or see the change (endpoint, screenshot, or expected output).
```

### 3. Suggested PR Milestone Sequence
Break the initial build into discrete PRs roughly in this order:
- **PR #1:** Project scaffold, `.env` profile switch (`local` MacBook Air vs. `macmini`), and `/api/health`.
- **PR #2:** SQLite schema & First-Run Initialization (`scripts/init_db.py` + `/setup` wizard with BMR/TDEE calculator and baseline lifts).
- **PR #3:** Daily checklist & accountability / "no silent skips" enforcement (required reason + streak/guilt-trip banner).
- **PR #4:** Workout logger with per-set weight/rep inputs, `BW` toggle, and one-off exercise swaps.
- **PR #5:** Treadmill & cardio logger (speed, incline, duration, avg HR, and sprint intervals).
- **PR #6:** Natural-language check-in parser via Ollama structured outputs (Pydantic `CheckInExtraction` + confirm/tweak card).
- **PR #7:** Food memory (`known_items`) & 7-day rolling weight trend dashboard.
- **PR #8:** Mac mini deployment configs (`launchd` / `systemd` templates + Tailscale HTTPS README).
