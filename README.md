# Flow 2.0 — Task Manager

A cute pastel pink/lavender (Light) & deep plum (Dark) Flask task manager with dual-backend database support: **PostgreSQL** (`psycopg` v3) for production and **SQLite** for local development.

## Features
- **Authentication:** Register, sign in, "Keep me signed in", CSRF-protected `POST /logout`, `scrypt` password hashing, rate limiting, and hardened session cookies.
- **Tasks & Productivity:** Overview dashboard, My Tasks (categories, tags, subtasks, recurrence, reminders, favorites, archive), Kanban Board, Calendar, Habit Tracker with streaks, Pomodoro Focus Timer, Notes, Analytics + Daily Mood Tracker, Activity History, and Settings.
- **Exports:** Formula-safe CSV export and downloadable PDF productivity reports (`reportlab`).
- **PWA:** Local pastel PNG icons (`any` + `maskable`), manifest, offline fallback page, and safe Service Worker (never caches private `/api/*` data).

## Local Development (SQLite)

```bash
cd task-manager-v2
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python run.py
```

When `DATABASE_URL` is unset in `development` / `testing`, the app automatically uses local SQLite at `instance/flow.db` (`WAL` mode + `PRAGMA foreign_keys = ON`).

## Production Setup (PostgreSQL — Neon + Render Free)

Render Free Web Services have **ephemeral local filesystems**, so production **must** use an external persistent PostgreSQL database via `DATABASE_URL`. In `APP_ENV=production`, the app **refuses to start** if `DATABASE_URL` is missing (unless `ALLOW_SQLITE_IN_PRODUCTION=1` is explicitly set for a host with persistent disk storage — **never** enable that on Render Free).

### 1. Create a Fresh Neon PostgreSQL Database
1. Sign up at https://neon.tech and create a new project (free tier currently includes persistent storage and scales to zero after idle — verify current limits on Neon's pricing page).
2. Copy the PostgreSQL connection string (`postgresql://...` with `?sslmode=require`).
3. Do **not** commit or paste the connection string into any file in this repo.

### 2. Configure Your Existing Render Web Service
- **Branch:** `main` (after merging `flow-v2` via Pull Request)
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn -w 1 --threads 4 -b 0.0.0.0:$PORT wsgi:app`
- **Health Check Path:** `/health`

### 3. Required Render Environment Variables
Set these in **Render Dashboard → Environment**:
- `APP_ENV` = `production`
- `PYTHON_VERSION` = `3.12.10`
- `TRUST_PROXY_COUNT` = `1`
- `SECRET_KEY` = *(generate with `python3 -c "import secrets; print(secrets.token_hex(32))"`)*
- `DATABASE_URL` = *(your Neon PostgreSQL connection string; `postgres://` is auto-normalized to `postgresql://` and remote TLS `sslmode=require` is enforced automatically)*

Schema tables and indexes initialize idempotently on first startup (never drops or resets existing tables).

## Running Tests

### SQLite Regression & Unit Compatibility Suite
```bash
PYTHONPATH=. pytest -v --cov=app --cov-report=term-missing tests/
```

### Optional Live PostgreSQL Integration Tests
Use a **dedicated empty/test PostgreSQL database** (never your production `DATABASE_URL`):

```bash
TEST_DATABASE_URL="postgresql://<user>:<password>@<test-host>/<test-db>?sslmode=require" \
  PYTHONPATH=. pytest -v tests/test_phase9_postgres_compat.py
```

When `TEST_DATABASE_URL` is not set, live PostgreSQL tests skip cleanly.
