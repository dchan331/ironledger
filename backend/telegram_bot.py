"""Two-way multi-user Telegram bot for meal planning, label photo scanning, and reminders."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
import logging
import re
from typing import Any, Optional

import httpx

from backend.config import Settings
from backend.db import db_session
from backend.llm import (
    draft_or_revise_meal_plan,
    parse_checkin_text,
    scale_label_by_servings,
    scan_nutrition_label,
)
from backend.routers.accountability import (
    WEEKDAY_NAMES,
    get_weighin_day_of_week,
)
from backend.routers.meal_plan import (
    MealPlanItemInput,
    compute_plan_totals,
    get_meal_plan_day_of_week,
    save_meal_plan_items,
)
from backend.users import (
    ensure_default_user_migrated,
    get_user_by_telegram_chat,
    list_users,
)

logger = logging.getLogger("ironledger.telegram")


SLOT_ORDER: tuple[str, ...] = (
    "pre_workout",
    "breakfast",
    "post_workout",
    "lunch",
    "dinner",
    "snack",
)

SLOT_LABELS: dict[str, str] = {
    "pre_workout": "☕ Pre-Workout",
    "breakfast": "🍳 Breakfast",
    "post_workout": "🥤 Post-Workout",
    "lunch": "🥗 Lunch",
    "dinner": "🍽 Dinner",
    "snack": "🍎 Snack",
}


def format_meal_plan_message(
    reply: str,
    items: list[dict[str, Any]],
    targets: Optional[dict[str, Any]],
    footer: str = "Reply with any swaps, or send /finalize to save this plan.",
) -> str:
    """Format a meal plan draft cleanly for mobile Telegram readability."""
    totals = compute_plan_totals(items)
    ordered = sorted(
        items,
        key=lambda x: (
            SLOT_ORDER.index(x["slot"]) if x["slot"] in SLOT_ORDER else len(SLOT_ORDER),
        ),
    )

    lines = [reply.strip(), "", "━━━━━━━━━━━━━━━━━━━━"]
    for item in ordered:
        label = SLOT_LABELS.get(item["slot"], item["slot"].replace("_", " ").title())
        cals = round(float(item["calories"]))
        p = round(float(item["protein_g"]))
        c = round(float(item["carbs_g"]))
        f = round(float(item["fat_g"]))
        lines.append(f"{label}\n{item['description'].strip()}\n{cals} kcal  |  {p}g P · {c}g C · {f}g F")
        lines.append("")

    lines.append("━━━━━━━━━━━━━━━━━━━━")
    t_cals = round(float(totals["calories"]))
    t_p = round(float(totals["protein_g"]))
    t_c = round(float(totals["carbs_g"]))
    t_f = round(float(totals["fat_g"]))
    if targets:
        lines.append(
            f"Total: {t_cals} / {round(float(targets['calories']))} kcal\n"
            f"Macros: {t_p}/{round(float(targets['protein_g']))}g P · "
            f"{t_c}/{round(float(targets['carbs_g']))}g C · "
            f"{t_f}/{round(float(targets['fat_g']))}g F"
        )
    else:
        lines.append(f"Total: {t_cals} kcal\nMacros: {t_p}g P · {t_c}g C · {t_f}g F")

    if footer:
        lines.append("")
        lines.append(footer)
    return "\n".join(lines)


class TelegramBotRunner:
    """Lightweight async Telegram Bot API poller + per-user scheduler."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.api_base = f"https://api.telegram.org/bot{settings.telegram_bot_token}"
        self.file_base = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}"
        self.offset: int = 0
        # Per-chat interactive meal plan session state
        self.meal_sessions: dict[str, dict[str, Any]] = {}

    async def send_message(self, chat_id: str | int, text: str) -> None:
        if not self.settings.telegram_bot_token:
            return
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self.api_base}/sendMessage",
                json={"chat_id": str(chat_id), "text": text[:4000]},
            )
            resp.raise_for_status()

    async def send_typing(self, chat_id: str | int) -> None:
        if not self.settings.telegram_bot_token or self.settings.mock_ollama:
            return
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                await client.post(
                    f"{self.api_base}/sendChatAction",
                    json={"chat_id": str(chat_id), "action": "typing"},
                )
        except Exception:
            pass

    async def download_photo(self, file_id: str) -> bytes:
        async with httpx.AsyncClient(timeout=30) as client:
            info = await client.get(f"{self.api_base}/getFile", params={"file_id": file_id})
            info.raise_for_status()
            file_path = info.json()["result"]["file_path"]
            file_resp = await client.get(f"{self.file_base}/{file_path}")
            file_resp.raise_for_status()
            return file_resp.content

    def _resolve_user_for_chat(self, chat_id: str) -> Optional[dict[str, Any]]:
        """Map an incoming Telegram chat_id to its isolated IronLedger user DB."""
        ensure_default_user_migrated(self.settings)
        linked = get_user_by_telegram_chat(self.settings.db_path, chat_id)
        if linked:
            return linked

        env_chat = (self.settings.telegram_chat_id or "").strip()
        if env_chat and env_chat == chat_id:
            users = list_users(self.settings.db_path)
            if users:
                return users[0]
            return {
                "slug": "default",
                "display_name": "Athlete",
                "db_path": self.settings.db_path,
                "telegram_chat_id": chat_id,
            }
        return None

    def _load_profile_and_targets(self, user_db_path: str) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
        with db_session(user_db_path) as conn:
            prof = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
            targ = conn.execute("SELECT * FROM daily_targets WHERE id = 1").fetchone()
        default_targets = {
            "calories": 2050,
            "protein_g": 155,
            "carbs_g": 195,
            "fat_g": 65,
            "caffeine_cap_mg": 400,
            "water_target_oz": 80,
        }
        return (dict(prof) if prof else None, dict(targ) if targ else default_targets)

    async def handle_update(self, update: dict[str, Any]) -> Optional[str]:
        """Process a single Telegram update routed strictly to that chat's linked user DB."""
        message = update.get("message") or update.get("edited_message")
        if not message:
            return None
        chat_id = str(message["chat"]["id"])
        text = (message.get("text") or "").strip()
        lower = text.lower()

        user = self._resolve_user_for_chat(chat_id)
        if user is None:
            # Allow /start to display the chat ID so the user can link it inside /users or /setup
            if lower == "/start":
                reply = (
                    f"Your Telegram Chat ID is: {chat_id}\n\n"
                    "Open IronLedger → Users (/users) or Setup Step 5 and paste this Chat ID "
                    "to link Telegram to your personal profile."
                )
                await self.send_message(chat_id, reply)
                return reply
            return None

        user_db = user["db_path"]

        # 1. Handle Nutrition Label photo messages
        if message.get("photo"):
            largest = message["photo"][-1]
            caption = (message.get("caption") or "").strip()
            servings = 1.0
            mult_match = re.search(r"(\d+(?:\.\d+)?)\s*x?", caption)
            if mult_match:
                try:
                    servings = max(0.1, min(20.0, float(mult_match.group(1))))
                except ValueError:
                    servings = 1.0

            image_bytes = await self.download_photo(largest["file_id"])
            label = await scan_nutrition_label(image_bytes, self.settings)
            scaled = scale_label_by_servings(label, servings)
            today_iso = date.today().isoformat()
            with db_session(user_db) as conn:
                conn.execute(
                    """
                    INSERT INTO nutrition_logs (
                        date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg
                    ) VALUES (?, 'snack', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        today_iso,
                        scaled["description"],
                        scaled["calories"],
                        scaled["protein_g"],
                        scaled["carbs_g"],
                        scaled["fat_g"],
                        scaled["caffeine_mg"],
                    ),
                )
            reply = (
                f"Logged to {user['display_name']}'s ledger from label photo:\n"
                f"• {scaled['description']}\n"
                f"• {scaled['calories']} kcal | {scaled['protein_g']}g P · {scaled['carbs_g']}g C · {scaled['fat_g']}g F"
            )
            await self.send_message(chat_id, reply)
            return reply

        if not text:
            return None

        # 2. Core commands
        if lower in ("/start", "/help"):
            reply = (
                f"IronLedger Bot (linked to {user['display_name']}):\n"
                "• /mealplan — Draft & discuss your weekly meal plan\n"
                "• /finalize — Save the discussed meal plan to your Meals tab\n"
                "• /cancel — Exit meal-plan draft mode\n"
                "• /today — View today's macros\n"
                "• /weighin 171.6 — Log a morning weigh-in\n"
                "• Send any Nutrition Facts photo (optional caption like '1.5x') to scan & log it\n"
                "• Or send any plain text check-in!"
            )
            await self.send_message(chat_id, reply)
            return reply

        if lower == "/cancel":
            self.meal_sessions.pop(chat_id, None)
            reply = "Cancelled meal plan draft. Send /mealplan anytime to start fresh."
            await self.send_message(chat_id, reply)
            return reply

        if lower == "/finalize" or (
            chat_id in self.meal_sessions and lower in ("finalize", "save", "save it", "lock it in")
        ):
            session = self.meal_sessions.get(chat_id)
            if not session or not session.get("draft"):
                reply = "No active meal plan draft to finalize. Send /mealplan first!"
                await self.send_message(chat_id, reply)
                return reply

            items = [MealPlanItemInput(**i) for i in session["draft"]]
            saved = save_meal_plan_items(user_db, items)
            _, targets = self._load_profile_and_targets(user_db)
            self.meal_sessions.pop(chat_id, None)
            reply = format_meal_plan_message(
                f"Finalized! Saved to {user['display_name']}'s IronLedger Meals tab:",
                saved,
                targets,
                footer="Open the Meals tab on your phone to 1-tap log meals.",
            )
            await self.send_message(chat_id, reply)
            return reply

        if lower.startswith("/mealplan"):
            pref = text[len("/mealplan") :].strip() or "Suggest a clean whole-food meal plan matching my daily targets."
            profile, targets = self._load_profile_and_targets(user_db)
            with db_session(user_db) as conn:
                existing = [
                    {
                        "slot": r["slot"],
                        "description": r["description"],
                        "calories": r["calories"],
                        "protein_g": r["protein_g"],
                        "carbs_g": r["carbs_g"],
                        "fat_g": r["fat_g"],
                        "caffeine_mg": r["caffeine_mg"],
                    }
                    for r in conn.execute(
                        "SELECT * FROM meal_plan_items ORDER BY sort_order ASC, id ASC"
                    ).fetchall()
                ]
            if not self.settings.mock_ollama:
                await self.send_message(
                    chat_id,
                    f"Drafting your meal plan with {self.settings.ollama_model} (this can take ~15-45s locally)...",
                )
                await self.send_typing(chat_id)
            draft_resp = await draft_or_revise_meal_plan(
                user_message=pref,
                targets=targets,
                profile=profile,
                current_draft=existing or None,
                history=[],
                settings=self.settings,
            )
            draft_dicts = [item.model_dump() for item in draft_resp.items]
            self.meal_sessions[chat_id] = {
                "draft": draft_dicts,
                "history": [
                    {"role": "user", "content": pref},
                    {"role": "assistant", "content": draft_resp.reply},
                ],
            }
            reply = format_meal_plan_message(draft_resp.reply, draft_dicts, targets)
            await self.send_message(chat_id, reply)
            return reply

        # 3. Continue active meal-plan discussion
        if chat_id in self.meal_sessions and not text.startswith("/"):
            session = self.meal_sessions[chat_id]
            profile, targets = self._load_profile_and_targets(user_db)
            if not self.settings.mock_ollama:
                await self.send_typing(chat_id)
            draft_resp = await draft_or_revise_meal_plan(
                user_message=text,
                targets=targets,
                profile=profile,
                current_draft=session["draft"],
                history=session["history"],
                settings=self.settings,
            )
            draft_dicts = [item.model_dump() for item in draft_resp.items]
            session["draft"] = draft_dicts
            session["history"].append({"role": "user", "content": text})
            session["history"].append({"role": "assistant", "content": draft_resp.reply})
            reply = format_meal_plan_message(draft_resp.reply, draft_dicts, targets)
            await self.send_message(chat_id, reply)
            return reply

        # 4. /weighin <lbs>
        if lower.startswith("/weighin"):
            wt_match = re.search(r"(\d{2,3}(?:\.\d+)?)", text)
            if not wt_match:
                reply = "Usage: /weighin 171.6"
                await self.send_message(chat_id, reply)
                return reply
            wt = float(wt_match.group(1))
            today_iso = date.today().isoformat()
            with db_session(user_db) as conn:
                conn.execute(
                    "INSERT INTO weigh_ins (date, weight_lbs, notes) VALUES (?, ?, 'Logged via Telegram')",
                    (today_iso, wt),
                )
            reply = f"Logged morning weigh-in for {user['display_name']}: {wt} lbs ({today_iso})."
            await self.send_message(chat_id, reply)
            return reply

        # 5. /today quick status
        if lower == "/today":
            today_iso = date.today().isoformat()
            _, targets = self._load_profile_and_targets(user_db)
            with db_session(user_db) as conn:
                meals = conn.execute(
                    "SELECT calories, protein_g, carbs_g, fat_g FROM nutrition_logs WHERE date = ?",
                    (today_iso,),
                ).fetchall()
            cals = sum(m["calories"] for m in meals)
            prot = round(sum(m["protein_g"] for m in meals), 1)
            reply = (
                f"Today for {user['display_name']} ({today_iso}):\n"
                f"• Calories: {cals} / {targets['calories']} kcal\n"
                f"• Protein: {prot} / {targets['protein_g']}g\n"
                "Send /mealplan to tweak meals or text a check-in to log."
            )
            await self.send_message(chat_id, reply)
            return reply

        # 6. Plain-text quick check-in parse & log
        extraction = await parse_checkin_text(text, self.settings)
        today_iso = date.today().isoformat()
        logged_parts: list[str] = []
        with db_session(user_db) as conn:
            if extraction.weight_lbs is not None:
                conn.execute(
                    "INSERT INTO weigh_ins (date, weight_lbs, notes) VALUES (?, ?, 'Telegram check-in')",
                    (today_iso, extraction.weight_lbs),
                )
                logged_parts.append(f"Weight: {extraction.weight_lbs} lbs")
            if extraction.water_oz:
                conn.execute(
                    "INSERT INTO recovery_notes (date, note, category) VALUES (?, ?, 'water')",
                    (today_iso, str(extraction.water_oz)),
                )
                logged_parts.append(f"Water: {extraction.water_oz} oz")
            for m in extraction.meals:
                conn.execute(
                    """
                    INSERT INTO nutrition_logs (
                        date, meal_type, description, calories, protein_g, carbs_g, fat_g, caffeine_mg
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        today_iso,
                        m.meal_type,
                        m.description,
                        m.est_calories,
                        m.est_protein_g,
                        m.est_carbs_g,
                        m.est_fat_g,
                        m.caffeine_mg,
                    ),
                )
                logged_parts.append(f"{m.description} ({m.est_calories} kcal, {m.est_protein_g}g P)")

        reply = (
            f"Logged to {user['display_name']}'s IronLedger:\n• " + "\n• ".join(logged_parts)
            if logged_parts
            else "Didn't detect a weigh-in or meal to log. Try /mealplan, /weighin 171.6, or send a Nutrition Facts photo!"
        )
        await self.send_message(chat_id, reply)
        return reply

    async def _check_reminders_for_user(
        self,
        chat_id: str,
        user_db: str,
        now: datetime,
    ) -> list[str]:
        today_iso = now.date().isoformat()
        dow = now.weekday()
        sent: list[str] = []

        with db_session(user_db) as conn:
            init_row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'initialized'"
            ).fetchone()
            if not init_row or init_row["value"] != "1":
                return []

            weighin_dow = get_weighin_day_of_week(conn)
            mealplan_dow = get_meal_plan_day_of_week(conn)

            def already_sent(tag: str) -> bool:
                row = conn.execute(
                    "SELECT value FROM app_meta WHERE key = ?", (f"tg_sent_{tag}_{today_iso}",)
                ).fetchone()
                return bool(row)

            def mark_sent(tag: str) -> None:
                conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, '1')",
                    (f"tg_sent_{tag}_{today_iso}",),
                )

            if dow == weighin_dow and now.hour >= self.settings.telegram_reminder_hour and not already_sent("weighin"):
                has_weighin = conn.execute(
                    "SELECT 1 FROM weigh_ins WHERE date = ? LIMIT 1", (today_iso,)
                ).fetchone()
                if not has_weighin:
                    msg = (
                        f"⚖️ Weekly Weigh-In Day ({WEEKDAY_NAMES[weighin_dow]})!\n"
                        "Step on the scale and reply with /weighin <lbs> to log it."
                    )
                    await self.send_message(chat_id, msg)
                    mark_sent("weighin")
                    sent.append("weighin")

            if dow == mealplan_dow and now.hour >= self.settings.telegram_reminder_hour and not already_sent("mealplan"):
                msg = (
                    f"🥗 Weekly Meal Plan Day ({WEEKDAY_NAMES[mealplan_dow]})!\n"
                    "Reply /mealplan to review, swap foods, and lock in this week's meals."
                )
                await self.send_message(chat_id, msg)
                mark_sent("mealplan")
                sent.append("mealplan")

            if now.hour >= self.settings.telegram_closeout_hour and not already_sent("closeout"):
                active_keys = [
                    r["item_key"]
                    for r in conn.execute(
                        "SELECT item_key FROM daily_checklist_items WHERE is_active = 1"
                    ).fetchall()
                    if not (r["item_key"] == "morning_weighin" and dow != weighin_dow)
                ]
                logged_keys = {
                    r["item_key"]
                    for r in conn.execute(
                        "SELECT item_key FROM daily_checklist_logs WHERE date = ? AND status IN ('done', 'skipped')",
                        (today_iso,),
                    ).fetchall()
                }
                pending_count = sum(1 for k in active_keys if k not in logged_keys)
                if pending_count > 0:
                    msg = (
                        f"🌙 Close Out Day: {pending_count} checklist item(s) still pending.\n"
                        "Open IronLedger to check them off or log a skip reason."
                    )
                    await self.send_message(chat_id, msg)
                    mark_sent("closeout")
                    sent.append("closeout")

        return sent

    async def check_scheduled_reminders(self, now_dt: Optional[datetime] = None) -> list[str]:
        """Run once-per-day reminders independently for every linked IronLedger user."""
        ensure_default_user_migrated(self.settings)
        now = now_dt or datetime.now()
        targets: list[tuple[str, str]] = []
        seen_chats: set[str] = set()

        for u in list_users(self.settings.db_path):
            cid = (u.get("telegram_chat_id") or "").strip()
            if cid and cid not in seen_chats:
                targets.append((cid, u["db_path"]))
                seen_chats.add(cid)

        env_chat = (self.settings.telegram_chat_id or "").strip()
        if env_chat and env_chat not in seen_chats:
            targets.append((env_chat, self.settings.db_path))

        all_sent: list[str] = []
        for cid, user_db in targets:
            all_sent.extend(await self._check_reminders_for_user(cid, user_db, now))
        return all_sent

    async def run_forever(self) -> None:
        """Background long-polling loop + periodic reminder check."""
        logger.info("IronLedger Telegram bot polling started.")
        while True:
            try:
                await self.check_scheduled_reminders()
                async with httpx.AsyncClient(timeout=35) as client:
                    resp = await client.get(
                        f"{self.api_base}/getUpdates",
                        params={"offset": self.offset, "timeout": 25},
                    )
                    if resp.status_code == 200:
                        for upd in resp.json().get("result", []):
                            self.offset = max(self.offset, int(upd["update_id"]) + 1)
                            try:
                                await self.handle_update(upd)
                            except Exception as exc:
                                logger.exception("Failed handling Telegram update %s", upd.get("update_id"))
                                msg = upd.get("message") or upd.get("edited_message") or {}
                                cid = msg.get("chat", {}).get("id")
                                if cid:
                                    try:
                                        await self.send_message(
                                            cid,
                                            f"Sorry, hit an error talking to {self.settings.ollama_model}: {type(exc).__name__}: {str(exc)[:200]}",
                                        )
                                    except Exception:
                                        pass
            except asyncio.CancelledError:
                logger.info("IronLedger Telegram bot stopped.")
                raise
            except Exception:
                logger.exception("Telegram polling error; retrying in 5s")
                await asyncio.sleep(5)
