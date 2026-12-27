# Flow — Task Manager (Rebuilt v2)

A hardened, responsive, SQLite-backed Flask task manager with dark/light glassmorphism UI and an offline-ready PWA shell.

## Features
- **Authentication**: Register, sign in, "Keep me signed in", CSRF-protected `POST /logout`, `scrypt` password hashing, rate limiting, and hardened session cookies.
- **Tasks**: Create, edit, complete/reopen, delete, clear completed, priority levels (`high`, `medium`, `low`), optional due dates with overdue detection, search, status/priority filtering, and sorting.
- **Activity History**: Server-persisted per-user timeline (`created`, `updated` with field diffs, `completed`, `reopened`, `deleted`, `cleared_completed`), search, action filters, and clear history.
- **Design & Accessibility**: Flow dark/light glassmorphism theme (respects system preference + manual toggle), strict CSP (zero inline scripts/styles/handlers), keyboard-accessible controls, and native `<dialog>` modals.
- **PWA**: Local PNG icons (`any` + `maskable`), web app manifest, offline fallback page, and safe Service Worker (caches public static shell only — never caches private API data).

## Local Development

```bash
cd task-manager-v2
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python run.py
```

By default, the app starts at `http://127.0.0.1:5000` and initializes `instance/flow.db` automatically (with `WAL` mode and `PRAGMA foreign_keys = ON`).

## Production (Gunicorn)

Generate a strong `SECRET_KEY` (minimum 32 characters; required in production):

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Start with Gunicorn:

```bash
export APP_ENV=production
export SECRET_KEY="<your-64-char-hex-secret>"
gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app
```

For multi-worker deployments behind a reverse proxy, set `TRUST_PROXY_COUNT=1` and configure a shared `RATELIMIT_STORAGE_URI` (e.g. Redis).

## Running Tests

```bash
PYTHONPATH=. pytest -v --cov=app --cov-report=term-missing tests/
```

## Original Project & Backups
The original files in the parent folder remain untouched. Verified read-only backups of the original `app.db` and `users.db` (plus SHA-256 checksums) are stored in `../backups/original_2026-12-27/`.
