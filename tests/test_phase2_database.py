"""Phase 2 tests: Database schema, WAL mode, constraints, cascades, and teardown."""

from __future__ import annotations

import importlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from app import create_app, db


@pytest.fixture()
def temp_app(tmp_path: Path):
    """Create an isolated testing app backed by a temporary SQLite file."""
    db_file = tmp_path / "test_flow.db"
    app = create_app("testing", {"DATABASE_PATH": str(db_file)})
    yield app


class TestDatabaseInitialization:
    """Verify automatic, idempotent initialization including under WSGI."""

    def test_create_app_initializes_schema_and_wal(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
            assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"

            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            assert {"schema_migrations", "users", "tasks", "activity_logs"} <= tables

            ver = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            assert ver == db.SCHEMA_VERSION

    def test_init_db_is_idempotent(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                ("alice", "scrypt:dummyhash"),
            )
            conn.commit()

            # Calling init_db again must preserve data and not fail.
            db.init_db()
            count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            assert count == 1

    def test_wsgi_initializes_fresh_database_without_main_block(self, tmp_path: Path, monkeypatch):
        fresh_db = tmp_path / "prod_fresh.db"
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("SECRET_KEY", "x" * 64)
        monkeypatch.setenv("ALLOW_SQLITE_IN_PRODUCTION", "1")
        monkeypatch.setenv("DATABASE_PATH", str(fresh_db))
        sys.modules.pop("wsgi", None)

        wsgi_mod = importlib.import_module("wsgi")
        assert fresh_db.exists()
        with wsgi_mod.app.app_context():
            conn = db.get_db()
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert {"users", "tasks", "activity_logs"} <= tables

    def test_indexes_exist(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            indexes = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            assert {
                "idx_tasks_user_done_id",
                "idx_tasks_user_due_date",
                "idx_tasks_user_priority",
                "idx_activity_user_created",
            } <= indexes

    def test_init_db_cli_command(self, temp_app):
        runner = temp_app.test_cli_runner()
        result = runner.invoke(args=["init-db"])
        assert result.exit_code == 0
        assert "Database initialized" in result.output


class TestConstraintsAndCascades:
    """Verify CHECK constraints, case-insensitive uniqueness, and foreign key rules."""

    def _create_user(self, conn: sqlite3.Connection, username: str) -> int:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            (username, "scrypt:hash"),
        )
        return int(cur.lastrowid)

    def test_username_uniqueness_is_case_insensitive(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            self._create_user(conn, "Alice")
            conn.commit()

            with pytest.raises(sqlite3.IntegrityError):
                self._create_user(conn, "alice")

    def test_task_constraints_enforce_valid_values(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            uid = self._create_user(conn, "bob")

            # Invalid priority
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO tasks (user_id, title, priority) VALUES (?, ?, ?)",
                    (uid, "Bad priority", "urgent"),
                )

            # Invalid done flag
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO tasks (user_id, title, done) VALUES (?, ?, ?)",
                    (uid, "Bad done", 2),
                )

            # Empty/whitespace title
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO tasks (user_id, title) VALUES (?, ?)",
                    (uid, "   "),
                )

            # Malformed due_date
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO tasks (user_id, title, due_date) VALUES (?, ?, ?)",
                    (uid, "Bad date", "12/27/2026"),
                )

            # Valid task succeeds
            conn.execute(
                "INSERT INTO tasks (user_id, title, priority, due_date) VALUES (?, ?, ?, ?)",
                (uid, "Valid task", "high", "2026-12-31"),
            )
            conn.commit()

    def test_deleting_task_sets_activity_task_id_null_and_keeps_log(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            uid = self._create_user(conn, "carol")
            cur = conn.execute(
                "INSERT INTO tasks (user_id, title, priority) VALUES (?, ?, ?)",
                (uid, "Write report", "high"),
            )
            tid = int(cur.lastrowid)
            log_id = db.log_activity(
                conn,
                user_id=uid,
                task_id=tid,
                action="created",
                task_title="Write report",
                priority="high",
                details={"due_date": "2026-12-30"},
            )
            conn.execute("DELETE FROM tasks WHERE id = ?", (tid,))
            conn.commit()

            row = conn.execute(
                "SELECT task_id, action, task_title, details FROM activity_logs WHERE id = ?",
                (log_id,),
            ).fetchone()
            assert row is not None
            assert row["task_id"] is None
            assert row["action"] == "created"
            assert row["task_title"] == "Write report"
            assert json.loads(row["details"]) == {"due_date": "2026-12-30"}

    def test_deleting_user_cascades_tasks_and_activity_logs(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            uid = self._create_user(conn, "dave")
            cur = conn.execute(
                "INSERT INTO tasks (user_id, title) VALUES (?, ?)",
                (uid, "Temp task"),
            )
            tid = int(cur.lastrowid)
            db.log_activity(
                conn,
                user_id=uid,
                task_id=tid,
                action="created",
                task_title="Temp task",
            )
            conn.commit()

            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
            conn.commit()

            assert conn.execute("SELECT COUNT(*) FROM tasks WHERE user_id = ?", (uid,)).fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM activity_logs WHERE user_id = ?", (uid,)).fetchone()[0] == 0

    def test_connection_closed_on_appcontext_teardown(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            assert conn.execute("SELECT 1").fetchone()[0] == 1

        # After teardown, connection must be closed.
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")

    def test_log_activity_rejects_invalid_action_or_priority(self, temp_app):
        with temp_app.app_context():
            conn = db.get_db()
            uid = self._create_user(conn, "eve")
            with pytest.raises(ValueError, match="action"):
                db.log_activity(conn, user_id=uid, action="exploded", task_title="Oops")
            with pytest.raises(ValueError, match="priority"):
                db.log_activity(conn, user_id=uid, action="created", task_title="Oops", priority="max")
