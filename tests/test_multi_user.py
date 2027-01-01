"""Tests for SQLite-per-user isolation, multi-user onboarding, cookie switching, and Telegram routing."""

import asyncio
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.setup_service import InitializeSetupRequest, initialize_database
from backend.telegram_bot import TelegramBotRunner


def test_multi_user_onboarding_and_complete_data_isolation(tmp_path: Path) -> None:
    base_db = str(tmp_path / "fitness.db")
    # Existing single-user DB (Dom) gets auto-migrated into users_registry.db!
    initialize_database(
        base_db,
        InitializeSetupRequest(
            display_name="Dom",
            sex="male",
            age=33,
            height_cm=175.26,
            start_weight_lbs=172.0,
            weighin_day_of_week=0,
            meal_plan_day_of_week=6,
        ),
    )

    settings = Settings(_env_file=None, db_path=base_db, mock_ollama=True)
    app = create_app(settings_override=settings)

    with TestClient(app) as client:
        # 1. Existing user auto-registered
        users_before = client.get("/api/users").json()
        assert len(users_before["users"]) == 1
        assert users_before["users"][0]["slug"] == "dom"

        # 2. Onboard a second user (Alex on Android) via /api/setup/initialize?mode=new
        onboard = client.post(
            "/api/setup/initialize?mode=new",
            json={
                "display_name": "Alex",
                "sex": "female",
                "age": 29,
                "height_cm": 165.0,
                "start_weight_lbs": 135.0,
                "goal_weight_lbs": 130.0,
                "split_preset": "full_body_3day",
                "weighin_day_of_week": 4,  # Friday
                "meal_plan_day_of_week": 5,  # Saturday
                "telegram_chat_id": "22222",
            },
        )
        assert onboard.status_code == 200
        assert onboard.json()["user"]["slug"] == "alex"
        # Response cookie automatically binds this device to Alex
        assert client.cookies.get("ironledger_user") == "alex"

        # 3. Log a meal as Alex — must NOT appear in Dom's ledger!
        client.post(
            "/api/meal-plan/addon",
            json={
                "slot": "lunch",
                "description": "Alex's poke bowl",
                "calories": 550,
                "protein_g": 42,
                "carbs_g": 60,
                "fat_g": 12,
            },
        )
        alex_today = client.get("/api/today").json()
        assert alex_today["profile"]["display_name"] == "Alex"
        assert alex_today["totals"]["calories"] == 550
        assert alex_today["weighin_day_name"] == "Friday"

        # 4. Switch device cookie to Dom -> sees ONLY Dom's clean data!
        sel = client.post("/api/users/select", json={"slug": "dom"})
        assert sel.status_code == 200
        dom_today = client.get("/api/today").json()
        assert dom_today["profile"]["display_name"] == "Dom"
        assert dom_today["totals"]["calories"] == 0
        assert dom_today["weighin_day_name"] == "Monday"

        # 5. Link Dom's Telegram Chat ID via /api/users/dom/telegram
        link = client.put("/api/users/dom/telegram", json={"telegram_chat_id": "11111"})
        assert link.status_code == 200
        assert link.json()["telegram_linked"] is True

        # 6. Verify /users UI loads cleanly
        users_html = client.get("/users")
        assert users_html.status_code == 200
        assert "Onboard New User" in users_html.text

    # 7. Verify same Telegram bot routes messages & reminders to each user's own DB!
    tg_settings = Settings(
        _env_file=None,
        db_path=base_db,
        mock_ollama=True,
        telegram_bot_token="bot-token",
        telegram_reminder_hour=8,
    )
    bot = TelegramBotRunner(tg_settings)
    sent: list[tuple[str, str]] = []

    async def fake_send(chat_id: str | int, text: str) -> None:
        sent.append((str(chat_id), text))

    bot.send_message = fake_send  # type: ignore[method-assign]

    async def run_tg() -> None:
        r_dom = await bot.handle_update({"message": {"chat": {"id": 11111}, "text": "/weighin 171.2"}})
        r_alex = await bot.handle_update({"message": {"chat": {"id": 22222}, "text": "/weighin 134.1"}})
        assert r_dom and "Dom" in r_dom
        assert r_alex and "Alex" in r_alex

        # Saturday 08:30 (2027-01-02) -> Alex's meal_plan_day_of_week=5, NOT Dom's (6)
        sent.clear()
        await bot.check_scheduled_reminders(now_dt=datetime(2027, 1, 2, 8, 30))
        assert len(sent) == 1
        assert sent[0][0] == "22222"
        assert "Meal Plan Day" in sent[0][1]

    asyncio.run(run_tg())

    # Confirm Dom's DB has 171.2 and Alex's DB has 134.1 (zero cross-contamination)
    with TestClient(app) as client:
        dom_trends = client.get("/api/trends?days=30", headers={"X-IronLedger-User": "dom"}).json()
        alex_trends = client.get("/api/trends?days=30", headers={"X-IronLedger-User": "alex"}).json()
        assert dom_trends["latest_weight_lbs"] == 171.2
        assert alex_trends["latest_weight_lbs"] == 134.1
