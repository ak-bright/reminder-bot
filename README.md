# ReminderBot

A Telegram bot that makes sure university students never miss assignments, quizzes and deadlines.

Just type what's due, in your own words:
```
Data structures assignment due Friday 5pm
quiz on chapter 4 next Tuesday morning      (morning -> 8:00 AM)
remind me in 2 hours to call my group leader
DCIT 201 lecture every Monday and Wednesday 10am
```
Claude Haiku describes the task and the time; our own code works out the exact date
(`core/when.py`) and dateparser gives a second opinion. If anything is unclear, the bot
asks one question with buttons. A scheduler checks the database every 30 seconds and
sends alerts 1 day, 3 hours and 30 minutes before each deadline, retrying if Telegram
is unreachable.

Also:
- 📷 **Photos** of a whiteboard, timetable or assignment sheet: the bot lists the tasks
  it finds and saves them when you press **Save all**.
- ↪️ **Forwarded** class-group announcements are read for deadlines.
- 🔁 **Repeating** reminders ("every Monday 8am").
- 📚 **Courses**: a code like `DCIT 201` in a message tags the reminder. See `/courses`.
- ☀️ **Daily digest** at a time you choose: `/digest 7:00`.
- 📅 **`/export`** sends a `.ics` file for Google Calendar (import it on a computer:
  Settings → Import & export).
- 🤖 Questions ("what's due this week?") go to a study helper (Claude Sonnet), limited
  to 30 per user per day.

Without `ANTHROPIC_API_KEY`, only the strict `/remind` format works:
```
/remind 2026-11-21 17:00 | Data Structures assignment
/remind tomorrow 9:00 | Quiz on chapter 4
/remind in 2h | Call my group leader     (one alert, exactly in 2 hours)
```

## Run locally (Windows / PowerShell)

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Set up the project:
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   copy .env.example .env      # then paste your token into TELEGRAM_BOT_TOKEN
                               # and your Claude API key into ANTHROPIC_API_KEY
   ```
3. Start the bot: `python -m reminderbot`
   It creates or updates the database by itself (`reminderbot.db` in this folder).
   While it runs, http://localhost:8080/health shows `{"status": "ok"}`.
4. Open your bot in Telegram and send `/start`.

## Deploy

The bot must run all the time (the scheduler sends the alerts), so it needs an
always-on server: a small VPS (e.g. 1 GB RAM) or a platform such as Railway or Fly.io.

### Option A: a VPS with Docker (simplest)

1. Install Docker on the server, then copy the project there (e.g. `git clone`).
2. Create `.env` from `.env.example`: set `TELEGRAM_BOT_TOKEN`, `ANTHROPIC_API_KEY`
   and a strong `POSTGRES_PASSWORD`. Leave `BOT_MODE=polling`.
3. Start it:
   ```bash
   docker compose up -d --build
   docker compose logs -f bot          # watch it start
   curl http://localhost:8080/health   # {"status":"ok"}
   ```
   `docker-compose.yml` runs the bot together with Postgres. The database lives in a
   Docker volume, so it survives restarts and rebuilds. Both containers restart by
   themselves after a crash or a reboot, and Docker restarts the bot if `/health` fails.
4. To update: `git pull && docker compose up -d --build`. Migrations run at startup.

Polling works fine on a VPS: the server only makes outgoing connections, so you
don't need a domain name or HTTPS.

### Option B: webhook mode (a platform with an HTTPS address)

With a webhook, Telegram sends each message straight to the bot instead of the bot
asking for them. You need a public `https://` address: platforms like Railway give you
one, and on a VPS you can put a reverse proxy such as Caddy in front of port 8080.

1. Create a Postgres database on the platform and set `DATABASE_URL` to it
   (a `postgres://...` URL is fine; the bot adds the async driver itself).
2. Set these environment variables (in the platform's settings, never in git):
   ```
   TELEGRAM_BOT_TOKEN=...
   ANTHROPIC_API_KEY=...
   BOT_MODE=webhook
   WEBHOOK_URL=https://your-app.example.com
   WEBHOOK_SECRET=a-long-random-string_with-letters-digits
   PORT=8080            # or whatever port the platform tells you to listen on
   ```
3. Deploy with the `Dockerfile`, and point the platform's health check at `/health`.
   At startup the bot tells Telegram to send updates to `WEBHOOK_URL/telegram`. Requests
   without the right `WEBHOOK_SECRET` header are refused.

Run only **one** copy of the bot per token. (Two copies wouldn't double-send alerts,
because each alert is claimed in the database first, but Telegram only delivers each
message to one of them.)

## Database
- Development uses SQLite; production uses Postgres (`DATABASE_URL`).
- Tables are defined in `src/reminderbot/db/models.py`; migrations live in `src/reminderbot/db/migrations/`.
- After changing `models.py`, create a migration and check it:
  ```powershell
  alembic revision --autogenerate -m "what changed"
  alembic upgrade head
  ```
  A test fails if the models and migrations don't match.
- To start over locally with an empty database, stop the bot and delete `reminderbot.db`.

## Tests and lint
```powershell
pytest -q
ruff check .
ruff format --check .
```
- Live AI tests (real API calls, cost a few cents): `set RUN_LIVE_AI_TESTS=1`, then `pytest -q tests/live`.
- Postgres tests: set `TEST_POSTGRES_URL` to an **empty, throwaway** database (they wipe it).
- GitHub Actions (`.github/workflows/ci.yml`) runs all of this, with a real Postgres,
  on every push.

See `CLAUDE.md` for the architecture and the project rules.
