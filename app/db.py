"""SQLite database layer, idempotent v1→v2 schema migration, and activity logging."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import click
from flask import Flask, current_app, g
from flask.cli import with_appcontext

SCHEMA_VERSION = 2

VALID_PRIORITIES = ("high", "medium", "low")
VALID_TASK_STATUSES = ("todo", "in_progress", "done")
VALID_RECURRENCES = ("none", "daily", "weekly", "monthly")
VALID_MOODS = ("happy", "calm", "neutral", "tired", "stressed")
VALID_FOCUS_MODES = ("focus", "short_break", "long_break")
VALID_THEMES = ("system", "light", "dark")
VALID_PASTEL_COLORS = ("pink", "lavender", "mint", "peach", "sky", "butter")

VALID_ACTIVITY_ACTIONS = (
    "created",
    "updated",
    "completed",
    "reopened",
    "deleted",
    "cleared_completed",
    "archived",
    "restored",
    "moved",
    "recurring_spawned",
)

DEFAULT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("Work", "pink"),
    ("Study", "lavender"),
    ("Health", "mint"),
    ("Personal", "peach"),
)

_SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE
                  CHECK (length(trim(username)) BETWEEN 3 AND 32),
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title        TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 200),
    done         INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    priority     TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('high', 'medium', 'low')),
    due_date     TEXT CHECK (
                     due_date IS NULL
                     OR (
                         length(due_date) = 10
                         AND due_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'
                     )
                 ),
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id    INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    action     TEXT NOT NULL,
    task_title TEXT NOT NULL,
    priority   TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('high', 'medium', 'low')),
    details    TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_tasks_user_done_id
    ON tasks(user_id, done, id DESC);

CREATE INDEX IF NOT EXISTS idx_tasks_user_due_date
    ON tasks(user_id, due_date);

CREATE INDEX IF NOT EXISTS idx_tasks_user_priority
    ON tasks(user_id, priority);

CREATE INDEX IF NOT EXISTS idx_activity_user_created
    ON activity_logs(user_id, created_at DESC, id DESC);
"""

_SCHEMA_V2_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 40),
    color      TEXT NOT NULL DEFAULT 'lavender'
               CHECK (color IN ('pink', 'lavender', 'mint', 'peach', 'sky', 'butter')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE(user_id, name COLLATE NOCASE)
);

CREATE TABLE IF NOT EXISTS tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 30),
    color      TEXT NOT NULL DEFAULT 'pink'
               CHECK (color IN ('pink', 'lavender', 'mint', 'peach', 'sky', 'butter')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE(user_id, name COLLATE NOCASE)
);

CREATE TABLE IF NOT EXISTS task_tags (
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, tag_id)
);

CREATE TABLE IF NOT EXISTS subtasks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 160),
    done       INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS habits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 100),
    color       TEXT NOT NULL DEFAULT 'pink'
                CHECK (color IN ('pink', 'lavender', 'mint', 'peach', 'sky', 'butter')),
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS habit_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    habit_id   INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    log_date   TEXT NOT NULL CHECK (
                   length(log_date) = 10
                   AND log_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'
               ),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE(habit_id, log_date)
);

CREATE TABLE IF NOT EXISTS focus_sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id          INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    mode             TEXT NOT NULL DEFAULT 'focus'
                     CHECK (mode IN ('focus', 'short_break', 'long_break')),
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes BETWEEN 1 AND 180),
    completed        INTEGER NOT NULL DEFAULT 1 CHECK (completed IN (0, 1)),
    started_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    completed_at     TEXT
);

CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    title       TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 140),
    content     TEXT NOT NULL DEFAULT '',
    color       TEXT NOT NULL DEFAULT 'lavender'
                CHECK (color IN ('pink', 'lavender', 'mint', 'peach', 'sky', 'butter')),
    is_pinned   INTEGER NOT NULL DEFAULT 0 CHECK (is_pinned IN (0, 1)),
    is_favorite INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0, 1)),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS mood_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mood_date  TEXT NOT NULL CHECK (
                   length(mood_date) = 10
                   AND mood_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'
               ),
    mood       TEXT NOT NULL CHECK (mood IN ('happy', 'calm', 'neutral', 'tired', 'stressed')),
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE(user_id, mood_date)
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id             INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    theme               TEXT NOT NULL DEFAULT 'system' CHECK (theme IN ('system', 'light', 'dark')),
    focus_minutes       INTEGER NOT NULL DEFAULT 25 CHECK (focus_minutes BETWEEN 5 AND 120),
    short_break_minutes INTEGER NOT NULL DEFAULT 5 CHECK (short_break_minutes BETWEEN 1 AND 30),
    long_break_minutes  INTEGER NOT NULL DEFAULT 15 CHECK (long_break_minutes BETWEEN 5 AND 60),
    daily_quote_enabled INTEGER NOT NULL DEFAULT 1 CHECK (daily_quote_enabled IN (0, 1)),
    animations_enabled  INTEGER NOT NULL DEFAULT 1 CHECK (animations_enabled IN (0, 1)),
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""

_V2_TASK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("status", "TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'done'))"),
    ("category_id", "INTEGER REFERENCES categories(id) ON DELETE SET NULL"),
    ("is_favorite", "INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0, 1))"),
    ("is_archived", "INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1))"),
    ("recurrence", "TEXT NOT NULL DEFAULT 'none' CHECK (recurrence IN ('none', 'daily', 'weekly', 'monthly'))"),
    ("notes", "TEXT"),
    ("sort_order", "INTEGER NOT NULL DEFAULT 0"),
    ("reminder_at", "TEXT"),
)

_V2_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_tasks_user_status
    ON tasks(user_id, is_archived, status, sort_order, id DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_user_category
    ON tasks(user_id, category_id);
CREATE INDEX IF NOT EXISTS idx_tasks_user_favorite
    ON tasks(user_id, is_favorite);
CREATE INDEX IF NOT EXISTS idx_subtasks_task
    ON subtasks(task_id, sort_order, id ASC);
CREATE INDEX IF NOT EXISTS idx_habits_user
    ON habits(user_id, is_archived, id ASC);
CREATE INDEX IF NOT EXISTS idx_habit_logs_user_date
    ON habit_logs(user_id, log_date DESC);
CREATE INDEX IF NOT EXISTS idx_focus_user_started
    ON focus_sessions(user_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_notes_user_updated
    ON notes(user_id, is_pinned DESC, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_mood_user_date
    ON mood_logs(user_id, mood_date DESC);
"""


def _connect(database_path: str, *, enable_wal: bool = False) -> sqlite3.Connection:
    """Open a configured SQLite connection with foreign keys and busy timeout."""
    conn = sqlite3.connect(database_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    if enable_wal:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def get_db() -> sqlite3.Connection:
    """Return the request-scoped SQLite connection, creating it if needed."""
    if "db" not in g:
        g.db = _connect(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    """Close the request-scoped SQLite connection if open."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def _migrate_v2(conn: sqlite3.Connection) -> None:
    """Apply non-destructive Flow 2.0 schema additions."""
    conn.executescript(_SCHEMA_V2_TABLES_SQL)

    existing_cols = {
        row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
    }
    for col_name, col_def in _V2_TASK_COLUMNS:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")

    conn.execute("UPDATE tasks SET status = 'done' WHERE done = 1 AND status = 'todo'")
    conn.executescript(_V2_INDEXES_SQL)
    conn.execute("INSERT OR IGNORE INTO schema_migrations (version) VALUES (1)")
    conn.execute("INSERT OR IGNORE INTO schema_migrations (version) VALUES (2)")


def init_db(database_path: str | None = None) -> None:
    """Create schema, run v1→v2 migration, constraints, indexes, and enable WAL."""
    target_path = database_path or current_app.config["DATABASE_PATH"]
    conn = _connect(target_path, enable_wal=True)
    try:
        conn.executescript(_SCHEMA_V1_SQL)
        _migrate_v2(conn)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.commit()
    finally:
        conn.close()


def seed_default_categories(conn: sqlite3.Connection, user_id: int) -> None:
    """Seed friendly pastel starter categories and preferences for a new user."""
    existing = conn.execute(
        "SELECT COUNT(*) FROM categories WHERE user_id = ?",
        (user_id,),
    ).fetchone()[0]
    if existing == 0:
        conn.executemany(
            "INSERT OR IGNORE INTO categories (user_id, name, color) VALUES (?, ?, ?)",
            [(user_id, name, color) for name, color in DEFAULT_CATEGORIES],
        )
    conn.execute(
        "INSERT OR IGNORE INTO user_preferences (user_id) VALUES (?)",
        (user_id,),
    )


def log_activity(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    action: str,
    task_title: str,
    priority: str = "medium",
    task_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> int:
    """Record a task activity event for the given user and return its row ID."""
    if action not in VALID_ACTIVITY_ACTIONS:
        raise ValueError(f"Unsupported activity action: {action!r}")
    if priority not in VALID_PRIORITIES:
        raise ValueError(f"Unsupported priority: {priority!r}")

    details_json = json.dumps(details, separators=(",", ":")) if details else None
    cursor = conn.execute(
        """
        INSERT INTO activity_logs (user_id, task_id, action, task_title, priority, details)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, task_id, action, task_title, priority, details_json),
    )
    return int(cursor.lastrowid)


@click.command("init-db")
@with_appcontext
def init_db_command() -> None:
    """Initialize or verify the SQLite database schema."""
    init_db()
    click.echo(f"Database initialized at {current_app.config['DATABASE_PATH']}")


def init_app(app: Flask) -> None:
    """Register database teardown, CLI command, and run idempotent startup init."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)

    with app.app_context():
        init_db(app.config["DATABASE_PATH"])
