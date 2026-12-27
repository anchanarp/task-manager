"""Phase 9 tests: Dual-backend PostgreSQL compatibility, adapter safety, and optional live PG tests."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app import create_app, db
from app.config import normalize_database_url, redact_database_url

_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extract_csrf(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match is not None
    return match.group(1)


class TestDatabaseUrlSelectionAndFailClosed:
    """Verify DATABASE_URL normalization, secret redaction, and production fail-closed guard."""

    def test_production_fails_closed_without_database_url(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "s" * 64)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("ALLOW_SQLITE_IN_PRODUCTION", raising=False)

        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            create_app("production")

    def test_postgres_scheme_normalized_and_tls_enforced(self):
        raw = "postgres://demo_user:demo_pass@db.neon.example/flowdb"
        normalized = normalize_database_url(raw)
        assert normalized is not None
        assert normalized.startswith("postgresql://")
        assert "sslmode=require" in normalized

    def test_existing_sslmode_preserved(self):
        raw = "postgresql://demo_user:demo_pass@db.neon.example/flowdb?sslmode=verify-full"
        normalized = normalize_database_url(raw)
        assert normalized is not None
        assert "sslmode=verify-full" in normalized

    def test_localhost_postgres_does_not_force_sslmode(self):
        raw = "postgresql://demo_user:demo_pass@localhost:5432/flow_test"
        normalized = normalize_database_url(raw)
        assert normalized == raw

    def test_invalid_scheme_rejected_without_leaking_credentials(self):
        secret_pw = "UltraSecretValue9876"
        bad_url = f"mysql://admin:{secret_pw}@example.com/db"
        with pytest.raises(RuntimeError, match="postgres:// or postgresql://") as exc_info:
            normalize_database_url(bad_url)
        assert secret_pw not in str(exc_info.value)

    def test_missing_hostname_rejected_without_leaking_credentials(self):
        secret_pw = "AnotherSecret5432"
        with pytest.raises(RuntimeError, match="hostname") as exc_info:
            normalize_database_url(f"postgresql://user:{secret_pw}@/db")
        assert secret_pw not in str(exc_info.value)

    def test_redact_database_url_hides_credentials(self):
        url = "postgresql://secret_user:top_secret_pw@ep-cool.neon.tech:5432/neondb?sslmode=require"
        redacted = redact_database_url(url)
        assert "secret_user" not in redacted
        assert "top_secret_pw" not in redacted
        assert "ep-cool.neon.tech:5432/neondb" in redacted

    def test_development_defaults_to_sqlite_when_database_url_unset(self, monkeypatch, tmp_path: Path):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        app = create_app("development", {"DATABASE_PATH": str(tmp_path / "dev.db")})
        assert app.config["DB_BACKEND"] == "sqlite"
        assert app.config["DATABASE_URL"] is None


class TestPlaceholderConversionAndAdapter:
    """Verify safe SQL lexer conversion and DBConnection behavior."""

    def test_convert_placeholders_preserves_quoted_question_marks(self):
        sql = (
            "SELECT * FROM tasks "
            "WHERE title = 'Why?' AND notes = 'It''s ok?' AND \"col?\" = ? "
            "/* comment with ? */ -- line comment with ?\n"
            "AND priority = ? AND title LIKE ?"
        )
        converted = db.convert_placeholders(sql)
        assert "'Why?'" in converted
        assert "'It''s ok?'" in converted
        assert '"col?"' in converted
        assert "/* comment with ? */" in converted
        assert "-- line comment with ?" in converted
        assert converted.count("%s") == 3
        assert '"col?" = %s' in converted
        assert "priority = %s" in converted
        assert "title LIKE %s" in converted

    def test_convert_placeholders_escapes_unquoted_percent(self):
        sql = "SELECT id FROM tasks WHERE id % 2 = ? AND title = '100%'"
        converted = db.convert_placeholders(sql)
        assert "id %% 2 = %s" in converted
        assert "'100%'" in converted

    def test_postgres_schema_statements_contain_no_sqlite_only_syntax(self):
        for stmt in db._POSTGRES_SCHEMA_STATEMENTS:
            upper = stmt.upper()
            assert "AUTOINCREMENT" not in upper
            assert "COLLATE NOCASE" not in upper
            assert "GLOB " not in upper
            assert "STRFTIME(" not in upper
            assert "PRAGMA " not in upper
            assert "INSERT OR IGNORE" not in upper

    def test_postgres_backend_selection_and_mocked_init(self, monkeypatch):
        fake_cursor = MagicMock()
        fake_cursor.fetchone.return_value = {"id": 1}
        fake_raw = MagicMock()
        fake_raw.cursor.return_value = fake_cursor

        monkeypatch.setenv("SECRET_KEY", "p" * 64)
        monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@pg.example.com/flowdb")

        with patch.object(db, "psycopg") as mock_psycopg:
            mock_psycopg.connect.return_value = fake_raw
            app = create_app("production")

            assert app.config["DB_BACKEND"] == "postgresql"
            assert app.config["DATABASE_URL"].startswith("postgresql://")
            assert "sslmode=require" in app.config["DATABASE_URL"]
            # Schema statements executed + committed + connection closed
            assert fake_cursor.execute.call_count >= len(db._POSTGRES_SCHEMA_STATEMENTS)
            assert fake_raw.commit.called
            assert fake_raw.close.called

    def test_close_db_rolls_back_on_error_and_closes(self, tmp_path: Path):
        app = create_app("testing", {"DATABASE_PATH": str(tmp_path / "rb.db")})
        with app.app_context():
            conn = db.get_db()
            conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                ("uncommitted_user", "scrypt:hash"),
            )
            # Simulate request exception during teardown
            db.close_db(RuntimeError("Simulated failure"))

        with app.app_context():
            count = db.get_db().execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE username = ?",
                ("uncommitted_user",),
            ).fetchone()["cnt"]
            assert int(count) == 0

    def test_integrity_error_tuple_covers_sqlite_and_psycopg(self):
        assert sqlite3.IntegrityError in db.IntegrityError
        if db.psycopg is not None:
            assert db.psycopg.IntegrityError in db.IntegrityError


# ── Optional Live PostgreSQL Integration Tests ───────────

_TEST_PG_URL = os.environ.get("TEST_DATABASE_URL", "").strip()


@pytest.mark.skipif(
    not _TEST_PG_URL,
    reason="TEST_DATABASE_URL not set; skipping live PostgreSQL integration tests.",
)
class TestLivePostgreSQLIntegration:
    """End-to-end tests executed ONLY against an explicit TEST_DATABASE_URL."""

    def test_live_postgres_full_app_workflows_and_isolation(self):
        app = create_app(
            "testing",
            {
                "DATABASE_URL": _TEST_PG_URL,
                "WTF_CSRF_ENABLED": True,
                "RATELIMIT_ENABLED": False,
            },
        )
        assert app.config["DB_BACKEND"] == "postgresql"

        with app.app_context():
            ver = db.get_db().execute(
                "SELECT MAX(version) AS ver FROM schema_migrations"
            ).fetchone()["ver"]
            assert int(ver) == 2

        alice = app.test_client()
        bob = app.test_client()
        suffix = os.urandom(4).hex()
        u_alice = f"pg_a_{suffix}"
        u_bob = f"pg_b_{suffix}"
        pw = "LivePgTest!2026"

        def reg_and_login(client, username):
            r_html = client.get("/register").get_data(as_text=True)
            assert client.post(
                "/register",
                data={"csrf_token": _extract_csrf(r_html), "username": username, "password": pw, "confirm": pw},
            ).status_code == 302
            l_html = client.get("/login").get_data(as_text=True)
            assert client.post(
                "/login",
                data={"csrf_token": _extract_csrf(l_html), "username": username, "password": pw},
            ).status_code == 302
            dash = client.get("/tasks").get_data(as_text=True)
            return {"X-CSRFToken": _extract_csrf(dash)}

        hdrs_a = reg_and_login(alice, u_alice)
        hdrs_b = reg_and_login(bob, u_bob)

        # Case-insensitive duplicate username rejected (use one client so CSRF cookie matches)
        dup_client = app.test_client()
        dup_html = dup_client.get("/register").get_data(as_text=True)
        assert dup_client.post(
            "/register",
            data={"csrf_token": _extract_csrf(dup_html), "username": u_alice.upper(), "password": pw, "confirm": pw},
        ).status_code == 409

        # Task CRUD + subtasks + categories + tags + Kanban
        cats = alice.get("/api/categories").get_json()["categories"]
        assert len(cats) >= 4
        tag = alice.post("/api/tags", json={"name": f"pg_{suffix}"}, headers=hdrs_a).get_json()["tag"]
        t = alice.post(
            "/api/tasks",
            json={"title": "PG Task?", "priority": "high", "category_id": cats[0]["id"], "tag_ids": [tag["id"]]},
            headers=hdrs_a,
        ).get_json()["task"]
        tid = t["id"]
        assert alice.post(f"/api/tasks/{tid}/subtasks", json={"title": "Sub 1"}, headers=hdrs_a).status_code == 201
        assert alice.patch(f"/api/tasks/{tid}", json={"status": "in_progress"}, headers=hdrs_a).status_code == 200
        assert alice.patch(f"/api/tasks/{tid}", json={"status": "done"}, headers=hdrs_a).status_code == 200

        # Isolation: Bob cannot see or delete Alice's task
        assert bob.get("/api/tasks").get_json()["tasks"] == []
        assert bob.delete(f"/api/tasks/{tid}", headers=hdrs_b).status_code == 404

        # Habits, Notes, Mood, History, Exports
        h = alice.post("/api/habits", json={"title": "PG Habit"}, headers=hdrs_a).get_json()["habit"]
        assert alice.post(f"/api/habits/{h['id']}/toggle", json={}, headers=hdrs_a).get_json()["streak"] == 1
        assert alice.post("/api/notes", json={"title": "PG Note", "content": "Hello PG?"}, headers=hdrs_a).status_code == 201
        assert alice.put("/api/mood", json={"mood": "happy", "note": "All green"}, headers=hdrs_a).status_code == 200
        assert len(alice.get("/api/history").get_json()["events"]) >= 2
        assert alice.get("/api/export/csv").status_code == 200
        assert alice.get("/api/export/pdf").data.startswith(b"%PDF-")

        # Delete synthetic test users cleanly (CASCADE removes their test rows only)
        with app.app_context():
            conn = db.get_db()
            conn.execute("DELETE FROM users WHERE LOWER(username) IN (?, ?)", (u_alice.lower(), u_bob.lower()))
            conn.commit()
