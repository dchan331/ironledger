"""SQLite connection management and idempotent 16-table schema for IronLedger."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    display_name TEXT NOT NULL DEFAULT '',
    sex TEXT NOT NULL DEFAULT 'unspecified' CHECK (sex IN ('male', 'female', 'unspecified')),
    age INTEGER NOT NULL,
    height_cm REAL NOT NULL,
    start_weight_lbs REAL NOT NULL,
    goal_weight_lbs REAL,
    activity_level TEXT NOT NULL DEFAULT 'moderately_active',
    unit_system TEXT NOT NULL DEFAULT 'imperial' CHECK (unit_system IN ('imperial', 'metric')),
    goal_type TEXT NOT NULL DEFAULT 'cut' CHECK (goal_type IN ('cut', 'maintain', 'lean_bulk', 'custom')),
    training_timing TEXT NOT NULL DEFAULT 'morning_fasted',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS baseline_lifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise_name TEXT NOT NULL UNIQUE,
    working_weight_lbs REAL,
    working_reps INTEGER,
    is_bodyweight INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_targets (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    calories INTEGER NOT NULL,
    protein_g INTEGER NOT NULL,
    carbs_g INTEGER NOT NULL,
    fat_g INTEGER NOT NULL,
    caffeine_cap_mg INTEGER NOT NULL DEFAULT 400,
    water_target_oz INTEGER NOT NULL DEFAULT 64
);

CREATE TABLE IF NOT EXISTS journal_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    parsed_json TEXT
);

CREATE TABLE IF NOT EXISTS weigh_ins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    weight_lbs REAL NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS workout_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_of_week INTEGER NOT NULL UNIQUE CHECK (day_of_week BETWEEN 0 AND 6),
    day_name TEXT NOT NULL,
    workout_name TEXT NOT NULL,
    focus TEXT NOT NULL DEFAULT '',
    workout_type TEXT NOT NULL DEFAULT 'lift' CHECK (workout_type IN ('lift', 'cardio', 'rest')),
    est_duration_min INTEGER NOT NULL DEFAULT 45,
    cardio_session_type TEXT,
    default_speed REAL,
    default_incline_pct REAL,
    default_duration_min REAL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS workout_template_exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL REFERENCES workout_templates(id) ON DELETE CASCADE,
    exercise_name TEXT NOT NULL,
    target_sets INTEGER NOT NULL DEFAULT 3,
    target_reps TEXT NOT NULL DEFAULT '8-10',
    rest_sec INTEGER NOT NULL DEFAULT 90,
    is_bodyweight INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS workout_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    workout_name TEXT NOT NULL,
    duration_min REAL,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'partial', 'skipped')),
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS exercise_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workout_log_id INTEGER REFERENCES workout_logs(id) ON DELETE CASCADE,
    exercise_name TEXT NOT NULL,
    set_number INTEGER NOT NULL,
    reps INTEGER NOT NULL,
    weight_lbs REAL,
    is_bodyweight INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'skipped')),
    notes TEXT NOT NULL DEFAULT '',
    logged_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cardio_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workout_log_id INTEGER REFERENCES workout_logs(id) ON DELETE SET NULL,
    date TEXT NOT NULL,
    session_type TEXT NOT NULL CHECK (session_type IN ('zone2', 'sprints', 'walk', 'other')),
    machine TEXT NOT NULL DEFAULT 'treadmill',
    duration_min REAL,
    distance REAL,
    distance_unit TEXT NOT NULL DEFAULT 'mi',
    speed REAL,
    speed_unit TEXT NOT NULL DEFAULT 'mph',
    incline_pct REAL,
    avg_hr INTEGER,
    rounds INTEGER,
    sprint_speed REAL,
    recovery_speed REAL,
    work_sec INTEGER,
    rest_sec INTEGER,
    notes TEXT NOT NULL DEFAULT '',
    logged_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nutrition_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    meal_type TEXT NOT NULL,
    description TEXT NOT NULL,
    calories INTEGER NOT NULL,
    protein_g REAL NOT NULL DEFAULT 0,
    carbs_g REAL NOT NULL DEFAULT 0,
    fat_g REAL NOT NULL DEFAULT 0,
    caffeine_mg INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS meal_plan_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT NOT NULL,
    description TEXT NOT NULL,
    calories INTEGER NOT NULL,
    protein_g REAL NOT NULL DEFAULT 0,
    carbs_g REAL NOT NULL DEFAULT 0,
    fat_g REAL NOT NULL DEFAULT 0,
    caffeine_mg INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recovery_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    note TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general'
);

CREATE TABLE IF NOT EXISTS daily_checklist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_key TEXT NOT NULL UNIQUE,
    item_label TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS daily_checklist_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    item_key TEXT NOT NULL,
    item_label TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'skipped')),
    updated_at TEXT NOT NULL,
    UNIQUE(date, item_key)
);

CREATE TABLE IF NOT EXISTS skip_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    item_type TEXT NOT NULL CHECK (item_type IN ('checklist', 'workout', 'exercise')),
    item_name TEXT NOT NULL,
    reason_category TEXT NOT NULL,
    reason_text TEXT NOT NULL CHECK (length(trim(reason_text)) >= 5)
);

CREATE INDEX IF NOT EXISTS idx_weigh_ins_date ON weigh_ins(date);
CREATE INDEX IF NOT EXISTS idx_nutrition_logs_date ON nutrition_logs(date);
CREATE INDEX IF NOT EXISTS idx_skip_logs_date ON skip_logs(date);
CREATE INDEX IF NOT EXISTS idx_cardio_logs_date ON cardio_logs(date);
CREATE INDEX IF NOT EXISTS idx_exercise_sets_name ON exercise_sets(exercise_name, logged_at);
"""


def get_connection(db_path: str) -> sqlite3.Connection:
    """Open a WAL-mode SQLite connection with foreign keys enabled."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session(db_path: str) -> Iterator[sqlite3.Connection]:
    """Context manager that commits on success and rolls back on failure."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(db_path: str) -> None:
    """Idempotently create all tables and seed app_meta.initialized if missing."""
    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT OR IGNORE INTO app_meta (key, value) VALUES ('initialized', '0')"
        )
