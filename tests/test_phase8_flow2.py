"""Phase 8 tests: Flow 2.0 Schema v1→v2 migration, all new APIs, exports, mascots, and IDOR."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import create_app, db

_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extract_csrf(html: str) -> str:
    m = _CSRF_RE.search(html)
    assert m is not None
    return m.group(1)


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        "testing",
        {
            "DATABASE_PATH": str(tmp_path / "flow2.db"),
            "WTF_CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": False,
        },
    )


def _signed_in(app, username: str, password: str = "StrongPass!1"):
    client = app.test_client()
    reg_html = client.get("/register").get_data(as_text=True)
    assert client.post(
        "/register",
        data={
            "csrf_token": _extract_csrf(reg_html),
            "username": username,
            "password": password,
            "confirm": password,
        },
    ).status_code == 302

    login_html = client.get("/login").get_data(as_text=True)
    assert client.post(
        "/login",
        data={
            "csrf_token": _extract_csrf(login_html),
            "username": username,
            "password": password,
        },
    ).status_code == 302

    csrf = _extract_csrf(client.get("/tasks").get_data(as_text=True))
    return client, {"X-CSRFToken": csrf}


class TestSchemaMigrationV1ToV2:
    def test_existing_v1_database_migrates_without_data_loss(self, tmp_path: Path):
        legacy_db = tmp_path / "legacy_v1.db"
        conn = sqlite3.connect(legacy_db)
        conn.executescript(db._SCHEMA_V1_SQL)
        conn.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            ("legacy_user", "scrypt:hash"),
        )
        conn.execute(
            "INSERT INTO tasks (user_id, title, done, priority) VALUES (?, ?, ?, ?)",
            (1, "Completed v1 task", 1, "high"),
        )
        conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
        conn.commit()
        conn.close()

        app = create_app("testing", {"DATABASE_PATH": str(legacy_db)})
        with app.app_context():
            c = db.get_db()
            ver = c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            assert ver == 2
            row = c.execute("SELECT title, done, status, is_archived FROM tasks WHERE id = 1").fetchone()
            assert row["title"] == "Completed v1 task"
            assert row["done"] == 1
            assert row["status"] == "done"
            assert row["is_archived"] == 0


class TestFlow2FeaturesAndIsolation:
    def test_categories_tags_subtasks_kanban_recurring_favorite_archive(self, app):
        alice, hdrs = _signed_in(app, "alice_f2")
        bob, bob_hdrs = _signed_in(app, "bob_f2")

        # Default categories seeded automatically
        cats = alice.get("/api/categories").get_json()["categories"]
        assert {c["name"] for c in cats} >= {"Work", "Study", "Health", "Personal"}
        work_cat = next(c for c in cats if c["name"] == "Work")

        # Create custom tag
        tag_resp = alice.post("/api/tags", json={"name": "exam", "color": "lavender"}, headers=hdrs)
        assert tag_resp.status_code == 201
        tag_id = tag_resp.get_json()["tag"]["id"]

        today = datetime.now(timezone.utc).date().isoformat()
        next_week = (datetime.now(timezone.utc).date() + timedelta(days=7)).isoformat()

        # Create recurring task with category, tag, note, reminder
        created = alice.post(
            "/api/tasks",
            json={
                "title": "Weekly review",
                "priority": "high",
                "due_date": today,
                "category_id": work_cat["id"],
                "recurrence": "weekly",
                "notes": "Check goals",
                "reminder_at": f"{today}T09:00",
                "is_favorite": True,
                "tag_ids": [tag_id],
            },
            headers=hdrs,
        )
        assert created.status_code == 201
        task = created.get_json()["task"]
        tid = task["id"]
        assert task["is_favorite"] is True
        assert task["category"]["name"] == "Work"
        assert task["tags"][0]["name"] == "exam"

        # Add subtask
        sub = alice.post(f"/api/tasks/{tid}/subtasks", json={"title": "Step 1"}, headers=hdrs)
        assert sub.status_code == 201
        sub_id = sub.get_json()["subtask"]["id"]
        assert bob.patch(f"/api/subtasks/{sub_id}", json={"done": True}, headers=bob_hdrs).status_code == 404
        assert alice.patch(f"/api/subtasks/{sub_id}", json={"done": True}, headers=hdrs).status_code == 200

        # Kanban move to in_progress
        moved = alice.patch(f"/api/tasks/{tid}", json={"status": "in_progress"}, headers=hdrs)
        assert moved.status_code == 200
        assert moved.get_json()["task"]["status"] == "in_progress"
        assert moved.get_json()["task"]["done"] is False

        # Completing recurring task spawns next week's occurrence
        done_resp = alice.patch(f"/api/tasks/{tid}", json={"status": "done"}, headers=hdrs)
        assert done_resp.status_code == 200
        spawned = done_resp.get_json()["spawned_task"]
        assert spawned["due_date"] == next_week
        assert spawned["recurrence"] == "weekly"

        # Archive & restore
        assert alice.patch(f"/api/tasks/{tid}", json={"is_archived": True}, headers=hdrs).status_code == 200
        assert len(alice.get("/api/tasks?archived=1").get_json()["tasks"]) == 1
        assert alice.patch(f"/api/tasks/{tid}", json={"is_archived": False}, headers=hdrs).status_code == 200

        # Reminders include active tasks due today/with reminder, isolated per user
        alice.post(
            "/api/tasks",
            json={"title": "Take medicine", "due_date": today, "reminder_at": f"{today}T20:00"},
            headers=hdrs,
        )
        assert bob.get("/api/reminders").get_json()["count"] == 0
        assert alice.get("/api/reminders").get_json()["count"] == 1

    def test_habits_focus_notes_mood_prefs_search_analytics(self, app):
        alice, hdrs = _signed_in(app, "carol_f2")
        bob, bob_hdrs = _signed_in(app, "dave_f2")

        # Habits & streak math
        h = alice.post("/api/habits", json={"title": "Read book", "color": "mint"}, headers=hdrs)
        assert h.status_code == 201
        hid = h.get_json()["habit"]["id"]
        today = datetime.now(timezone.utc).date()
        assert alice.post(f"/api/habits/{hid}/toggle", json={"date": (today - timedelta(days=1)).isoformat()}, headers=hdrs).status_code == 200
        tog = alice.post(f"/api/habits/{hid}/toggle", json={"date": today.isoformat()}, headers=hdrs)
        assert tog.get_json()["streak"] == 2
        assert bob.post(f"/api/habits/{hid}/toggle", json={}, headers=bob_hdrs).status_code == 404

        # Focus session
        assert alice.post("/api/focus", json={"mode": "focus", "duration_minutes": 25}, headers=hdrs).status_code == 201
        assert alice.get("/api/focus").get_json()["stats"]["today_minutes"] == 25
        assert bob.get("/api/focus").get_json()["stats"]["today_minutes"] == 0

        # Notes CRUD + IDOR
        n = alice.post("/api/notes", json={"title": "Pastel ideas", "content": "Hearts and stars", "color": "pink"}, headers=hdrs)
        assert n.status_code == 201
        nid = n.get_json()["note"]["id"]
        assert alice.patch(f"/api/notes/{nid}", json={"is_pinned": True}, headers=hdrs).status_code == 200
        assert bob.delete(f"/api/notes/{nid}", headers=bob_hdrs).status_code == 404

        # Mood upsert
        assert alice.put("/api/mood", json={"mood": "happy", "note": "Feeling great!"}, headers=hdrs).status_code == 200
        assert alice.get("/api/mood").get_json()["today"]["mood"] == "happy"

        # Preferences
        pref_resp = alice.patch(
            "/api/preferences",
            json={"theme": "dark", "focus_minutes": 30, "animations_enabled": False},
            headers=hdrs,
        )
        assert pref_resp.status_code == 200
        assert pref_resp.get_json()["preferences"]["focus_minutes"] == 30

        # Global search finds notes & habits, isolated from Bob
        s_alice = alice.get("/api/search?q=Pastel").get_json()
        assert len(s_alice["notes"]) == 1
        assert bob.get("/api/search?q=Pastel").get_json()["notes"] == []

        # Analytics returns 7-day weekly array
        analytics = alice.get("/api/analytics").get_json()
        assert len(analytics["weekly"]) == 7
        assert analytics["total_focus_minutes_week"] == 25

    def test_csv_formula_sanitization_and_pdf_export(self, app):
        client, hdrs = _signed_in(app, "export_user")
        client.post("/api/tasks", json={"title": "=CMD('calc')"}, headers=hdrs)

        csv_resp = client.get("/api/export/csv")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.content_type
        csv_text = csv_resp.get_data(as_text=True)
        assert "'=CMD('calc')" in csv_text

        pdf_resp = client.get("/api/export/pdf")
        assert pdf_resp.status_code == 200
        assert "application/pdf" in pdf_resp.content_type
        assert pdf_resp.data.startswith(b"%PDF-")

    def test_flow2_ui_assets_and_sidebar_present(self, app):
        client, _ = _signed_in(app, "ui_f2")
        html = client.get("/tasks").get_data(as_text=True)

        for label in ("Overview", "My Tasks", "Board", "Calendar", "Habits", "Focus", "Analytics", "Notes", "History", "Settings"):
            assert label in html

        for asset in (
            "/static/icons/lucide-sprite.svg",
            "/static/images/hero_girl.png",
            "/static/images/sidebar_cat.png",
            "/static/images/focus_cat.png",
            "/static/images/empty_cat.png",
            "/static/images/avatar_default.png",
        ):
            assert client.get(asset).status_code == 200
