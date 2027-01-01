# IronLedger

An open-source, self-hosted, mobile-first Progressive Web App (PWA) for tracking **workouts**, **calorie & protein targets**, **treadmill/cardio metrics**, **7-day rolling weight trends**, **natural-language daily check-ins**, and **no-silent-skips accountability**.

> Every rep, macro, run, weigh-in, and excuse — recorded locally on your own deterministic SQLite ledger, with a local Ollama AI coach on top.

## Core Principles

- **Local-First & Private:** All personal data lives in a single git-ignored SQLite file (`data/fitness.db`). Run locally on your laptop (`APP_PROFILE=local`) or self-host on an always-on home server / Mac mini (`APP_PROFILE=server`) over private HTTPS via Tailscale.
- **Deterministic Math, Local AI Parsing:** BMR/TDEE (Mifflin-St Jeor), macros, caffeine caps, 7-day rolling averages, streaks, skip counts, rest timers, and set volume are computed deterministically in Python/SQLite. Local **Ollama** (`OLLAMA_BASE_URL`) is used strictly for structured natural-language check-in parsing, meal swaps, and coaching Q&A (with a `MOCK_OLLAMA=true` mode for zero-LLM testing).
- **Zero Hardcoded Personal Data:** Ships with a first-run `/setup` wizard and CLI initializer (`scripts/init_db.py`) so anyone can clone, configure their own stats/split/staple foods in under 2 minutes, or explore with `--demo`.
- **No Silent Skips:** Skipping a daily habit, workout, or exercise requires picking a category and logging a real reason — powering streaks, excuse breakdowns, and "Reality Check" accountability banners.

## Tech Stack

- **Backend:** Python 3.11+, FastAPI, Uvicorn, SQLite (WAL mode), Pydantic
- **Frontend:** Mobile-first PWA (HTML + Tailwind CSS + Alpine.js served directly by FastAPI — zero build step)
- **Local AI:** Ollama REST API with Pydantic JSON schema structured outputs (`CheckInExtraction`)
- **Self-Hosting:** macOS `launchd` / Linux `systemd` + `tailscale serve`

## Milestone Roadmap

Development is structured into small, narrative-focused PRs (see [`docs/PROJECT_CONTEXT.md`](docs/PROJECT_CONTEXT.md) for the full specification):

- [ ] **PR #1:** Project scaffold, `.env` profile switch (`local` vs. `server`), and `/api/health`
- [ ] **PR #2:** SQLite schema & First-Run Initialization (`scripts/init_db.py` + `/setup` wizard with Mifflin-St Jeor BMR/TDEE calculator and baseline lifts)
- [ ] **PR #3:** Daily checklist & accountability / "no silent skips" enforcement (required reason + streak & Reality Check banner)
- [ ] **PR #4:** Workout logger with per-set weight/rep inputs, `BW` toggle, and one-off exercise swaps
- [ ] **PR #5:** Treadmill & cardio logger (Zone 2 steady-state & sprint intervals)
- [ ] **PR #6:** Natural-language check-in parser via Ollama structured outputs + Confirm/Tweak card
- [ ] **PR #7:** Food memory (`known_items`) & 7-day rolling weight trend dashboard
- [ ] **PR #8:** Home server deployment configs (`launchd` / `systemd` + Tailscale HTTPS setup)

## License

MIT — see [`LICENSE`](LICENSE).
