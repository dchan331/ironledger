# IronLedger

An open-source, self-hosted, mobile-first Progressive Web App (PWA) for tracking **workouts**, **calorie & protein targets**, **treadmill/cardio metrics**, **7-day rolling weight trends**, **natural-language daily check-ins**, and **no-silent-skips accountability**.

> Every rep, macro, run, weigh-in, and excuse — recorded locally on your own deterministic SQLite ledger, with a local Ollama AI coach on top.

## Quick Start (3 Commands)

```bash
# 1. Clone and install dependencies
git clone https://github.com/dchan331/ironledger.git && cd ironledger
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# 2. Configure environment (defaults to local laptop profile)
cp .env.example .env

# 3. Start the app and open the First-Run Setup Wizard
uvicorn backend.main:app --reload
```

Open **`http://127.0.0.1:8000`** — IronLedger automatically creates the SQLite schema and redirects you to **`/setup`** to personalize your biometrics, Mifflin-St Jeor BMR/TDEE targets, workout split, baseline lifts, and staple foods in under 2 minutes.

---

## Demo Mode (Zero Ollama Required)

Want to preview 14 days of weigh-ins, lifting logs, treadmill sessions, meals, charts, and the Reality Check accountability banner immediately without installing Ollama?

```bash
python scripts/init_db.py --demo
MOCK_OLLAMA=true uvicorn backend.main:app --reload
```

Other CLI initialization modes:
- `python scripts/init_db.py` — interactive terminal setup
- `python scripts/init_db.py --config config.yaml` — headless seed from a git-ignored YAML file (modeled after `config.example.yaml`)
- `python scripts/init_db.py --reset` — backs up and wipes `data/fitness.db` cleanly

---

## Core Features

- **Zero Hardcoded Personal Data:** Clean JSON presets in `presets/` (`upper_lower_4day`, `ppl`, `full_body`, `default_checklist`) paired with a deterministic Mifflin-St Jeor calculator.
- **No Silent Skips Accountability:** Marking any checklist habit, workout, or exercise as skipped requires an excuse category + ≥5-character reason (enforced in UI, API, and SQLite `CHECK` constraint), powering all-done streaks, End-of-Day Closeout, and blunt **Reality Check** banners.
- **Per-Set Lifting Logger:** Automatically pre-fills working weight & reps from your most recent completed set (falling back to `baseline_lifts`), with `-5`/`+5` buttons, a first-class `BW` toggle, built-in rest timer, and skip-free one-off **Swap Exercise**.
- **Treadmill & Cardio Logger:** Dedicated Zone 2 steady-state and HIIT sprint interval forms (speed, incline, duration, rounds, work/rest, avg HR) with automatic pace/distance math and last-session pre-fill.
- **Natural-Language Check-In Parser:** Saves raw text to `journal_entries` *before* calling local Ollama with Pydantic `CheckInExtraction` JSON-schema structured outputs, rendering an editable **Confirm / Tweak Card** before committing to SQLite.
- **7-Day Rolling Weight Trends & Local Coach:** Raw weigh-ins + 7-day rolling average SVG chart, automatic plateau detection, and **Ask My Coach** (`/api/ask`) grounded in your last 21 days of SQLite data.

---

## Self-Hosting & Scale-Up (Mac mini / Linux + Tailscale HTTPS)

Moving IronLedger from your laptop to an always-on home server is a config-only `.env` change:

```env
APP_PROFILE=macmini   # or "server" — scales default Ollama model to qwen3.5:9b & 30m keep-alive
OLLAMA_MODEL=qwen3.5:9b
OLLAMA_KEEP_ALIVE=30m
```

### Option A: macOS Mac mini (`launchd`)
1. Edit paths in [`deploy/com.fitness.tracker.plist`](deploy/com.fitness.tracker.plist) to match your Mac mini checkout path.
2. Install and start the agent:
   ```bash
   cp deploy/com.fitness.tracker.plist ~/Library/LaunchAgents/
   launchctl load -w ~/Library/LaunchAgents/com.fitness.tracker.plist
   ```

### Option B: Linux Home Server (`systemd`)
1. Edit user & paths in [`deploy/fitness-tracker.service`](deploy/fitness-tracker.service).
2. Enable and start the service:
   ```bash
   sudo cp deploy/fitness-tracker.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now fitness-tracker
   ```

### Private HTTPS on Your Phone via Tailscale
Expose IronLedger strictly inside your private tailnet (zero public ports opened) and add it to your iOS/Android Home Screen as a standalone PWA:

```bash
tailscale serve --bg https / http://127.0.0.1:8000
```

### Multi-User Support (iPhone + Android Sharing One Home Server)
IronLedger uses a **SQLite-per-user** registry (`data/users_registry.db` + isolated `data/users/<slug>.db` files) so household members can share one Mac mini / home server with zero data overlap:
1. Open **`/users`** (or tap **Users** in the top bar) on a new phone and tap **+ Onboard New User** (`/setup?mode=new`).
2. Finishing setup binds that phone's browser cookie strictly to the new profile.
3. Each user can paste their own Telegram Chat ID (from messaging the bot `/start`) in **`/users`** or Setup Step 5 — the same Telegram bot automatically routes messages, `/mealplan`, `/finalize`, label photos, and weekly reminders to each person's own isolated database.

### Two-Way Telegram Bot (Notifications, Meal Plan Discussion & Label Photos)
1. Open Telegram, message **`@BotFather`** → `/newbot`, and copy your bot token into `.env` as `TELEGRAM_BOT_TOKEN=...`.
2. Start IronLedger and send `/start` to your new bot — it replies with your personal chat ID.
3. Paste `TELEGRAM_CHAT_ID=<your-id>` into `.env` and restart IronLedger (locks the bot strictly to you).
4. Use `/mealplan` to brainstorm & swap meals interactively, `/finalize` to save them to your **Meals** tab, `/weighin 171.6` to log weight, or send any **Nutrition Facts photo** (optional caption like `1.5x`) to scan & log it. IronLedger also sends scheduled reminders on your weekly Weigh-In Day and weekly Meal Plan Day.

---

## Running Tests

```bash
.venv/bin/pytest -v
```

## Milestone History

- [x] **PR #1:** Project scaffold, `.env` profile switch (`local` vs. `server`/`macmini`), and `/api/health`
- [x] **PR #2:** SQLite WAL schema, starter presets, and Mifflin-St Jeor BMR/TDEE calculator
- [x] **PR #3:** First-Run Initialization (`scripts/init_db.py`, `/api/setup/*`, and 5-step mobile `/setup` wizard)
- [x] **PR #4:** Daily checklist, "No Silent Skips" enforcement, Reality Check banner, and Today PWA tab
- [x] **PR #5:** Workout logger with per-set weight/rep inputs, `BW` toggle, rest timer, and one-off exercise swaps
- [x] **PR #6:** Treadmill & cardio logger (Zone 2 steady-state & HIIT sprint intervals)
- [x] **PR #7:** Natural-language check-in parser via Ollama structured outputs + Confirm/Tweak card
- [x] **PR #8:** 7-day rolling weight trends and 21-day grounded local AI coach
- [x] **PR #9:** Mac mini `launchd` / Linux `systemd` templates, PWA icons, and Tailscale HTTPS documentation
- [x] **PR #10:** Auto-complete implied checklist items & configurable weekly weigh-in reminder day
- [x] **PR #11–#13:** Streamlined UX (removed Food Memory and redundant calorie/protein checkboxes)
- [x] **PR #14:** Meal Plan tab, 1-tap logging, Edit/Add-On pane, and weekly Meal Plan Day in `/setup`
- [x] **PR #15:** Nutrition Facts photo scanner via local vision Ollama + serving multiplier
- [x] **PR #16:** Two-way Telegram bot (interactive `/mealplan` swaps → `/finalize`, label photos, and weekly reminders)
- [x] **PR #17:** Multi-user onboarding (SQLite-per-user registry, `/users` profile switcher, and per-user Telegram routing)

### Planned Next
- **Auto-Generated Weekly Grocery List:** Derive a consolidated shopping list directly from your finalized Meal Plan.

## License

MIT — see [`LICENSE`](LICENSE).
