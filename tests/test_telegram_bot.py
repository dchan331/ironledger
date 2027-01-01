"""Tests for two-way Telegram bot meal-plan negotiation, photo scanning, and weekly reminders."""

import asyncio
from datetime import datetime
from pathlib import Path

from backend.config import Settings
from backend.db import db_session
from backend.setup_service import InitializeSetupRequest, initialize_database
from backend.telegram_bot import TelegramBotRunner


def _make_bot(tmp_path: Path, weighin_day: int = 0, mealplan_day: int = 6) -> tuple[TelegramBotRunner, list[tuple[str, str]], str]:
    db_file = str(tmp_path / "tg.db")
    initialize_database(
        db_file,
        InitializeSetupRequest(
            display_name="Dom",
            sex="male",
            age=33,
            height_cm=175.26,
            start_weight_lbs=172.0,
            weighin_day_of_week=weighin_day,
            meal_plan_day_of_week=mealplan_day,
        ),
    )
    settings = Settings(
        _env_file=None,
        db_path=db_file,
        mock_ollama=True,
        telegram_bot_token="test-token",
        telegram_chat_id="12345",
        telegram_reminder_hour=8,
        telegram_closeout_hour=21,
    )
    bot = TelegramBotRunner(settings)
    sent: list[tuple[str, str]] = []

    async def fake_send(chat_id: str | int, text: str) -> None:
        sent.append((str(chat_id), text))

    async def fake_download(_file_id: str) -> bytes:
        return b"\x89PNG\r\n\x1a\nMOCKLABEL"

    bot.send_message = fake_send  # type: ignore[method-assign]
    bot.download_photo = fake_download  # type: ignore[method-assign]
    return bot, sent, db_file


def test_telegram_mealplan_discussion_swap_and_finalize(tmp_path: Path) -> None:
    bot, sent, db_file = _make_bot(tmp_path)

    async def run() -> None:
        # Unauthorized chat is ignored
        unauth = await bot.handle_update({"message": {"chat": {"id": 99999}, "text": "/mealplan"}})
        assert unauth is None

        # 1. Start meal plan discussion
        r1 = await bot.handle_update({"message": {"chat": {"id": 12345}, "text": "/mealplan"}})
        assert r1 and "Total:" in r1
        assert "12345" in bot.meal_sessions

        # 2. Suggest an alternative swap
        r2 = await bot.handle_update(
            {"message": {"chat": {"id": 12345}, "text": "Swap salmon for 93/7 ground beef and use oats"}}
        )
        assert r2 and "93/7 ground beef" in r2 and "oats" in r2

        # 3. Finalize saves directly into SQLite meal_plan_items
        r3 = await bot.handle_update({"message": {"chat": {"id": 12345}, "text": "/finalize"}})
        assert r3 and "Finalized!" in r3
        assert "12345" not in bot.meal_sessions

    asyncio.run(run())

    with db_session(db_file) as conn:
        rows = conn.execute("SELECT * FROM meal_plan_items ORDER BY sort_order").fetchall()
        assert len(rows) == 5
        assert any("93/7 ground beef" in r["description"] for r in rows)


def test_telegram_label_photo_and_weekly_reminders(tmp_path: Path) -> None:
    bot, sent, db_file = _make_bot(tmp_path, weighin_day=0, mealplan_day=6)

    async def run() -> None:
        # Send Nutrition Facts photo with 2x caption
        r_photo = await bot.handle_update(
            {
                "message": {
                    "chat": {"id": 12345},
                    "photo": [{"file_id": "small"}, {"file_id": "large"}],
                    "caption": "2x",
                }
            }
        )
        assert r_photo and "400 kcal" in r_photo

        # Sunday 08:30 (2027-01-03 is Sunday, weekday=6) -> triggers mealplan reminder once
        sun_morning = datetime(2027, 1, 3, 8, 30)
        fired_sun = await bot.check_scheduled_reminders(now_dt=sun_morning)
        assert "mealplan" in fired_sun
        assert "weighin" not in fired_sun

        # Re-checking same Sunday must not duplicate
        assert await bot.check_scheduled_reminders(now_dt=sun_morning) == []

        # Monday 08:30 (2027-01-04 is Monday, weekday=0) -> triggers weighin reminder
        mon_morning = datetime(2027, 1, 4, 8, 30)
        fired_mon = await bot.check_scheduled_reminders(now_dt=mon_morning)
        assert "weighin" in fired_mon
        assert "mealplan" not in fired_mon

        # Log weigh-in via /weighin command
        r_wt = await bot.handle_update({"message": {"chat": {"id": 12345}, "text": "/weighin 171.4"}})
        assert r_wt and "171.4 lbs" in r_wt

    asyncio.run(run())

    with db_session(db_file) as conn:
        meals = conn.execute("SELECT * FROM nutrition_logs").fetchall()
        assert len(meals) == 1
        assert meals[0]["calories"] == 400
