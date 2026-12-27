"""Phase 4 tests: Task CRUD, edits, due dates, search, sort, history, IDOR, and CSRF."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import create_app

_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extract_csrf(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match is not None
    return match.group(1)


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        "testing",
        {
            "DATABASE_PATH": str(tmp_path / "tasks.db"),
            "WTF_CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": False,
        },
    )


def _create_signed_in_client(app, username: str, password: str = "StrongPass!1"):
    client = app.test_client()
    reg_html = client.get("/register").get_data(as_text=True)
    resp = client.post(
        "/register",
        data={
            "csrf_token": _extract_csrf(reg_html),
            "username": username,
            "password": password,
            "confirm": password,
        },
    )
    assert resp.status_code == 302

    login_html = client.get("/login").get_data(as_text=True)
    resp = client.post(
        "/login",
        data={
            "csrf_token": _extract_csrf(login_html),
            "username": username,
            "password": password,
        },
    )
    assert resp.status_code == 302

    dash_html = client.get("/tasks").get_data(as_text=True)
    csrf_token = _extract_csrf(dash_html)
    return client, {"X-CSRFToken": csrf_token}


class TestAuthenticationAndCSRF:
    def test_unauthenticated_api_returns_401(self, app):
        client = app.test_client()
        assert client.get("/api/tasks").status_code == 401
        assert client.get("/api/history").status_code == 401

    def test_mutations_require_csrf_token(self, app):
        client, headers = _create_signed_in_client(app, "csrf_task_user")
        assert client.post("/api/tasks", json={"title": "No CSRF"}).status_code == 400

        created = client.post("/api/tasks", json={"title": "With CSRF"}, headers=headers)
        assert created.status_code == 201
        tid = created.get_json()["task"]["id"]

        assert client.patch(f"/api/tasks/{tid}", json={"done": True}).status_code == 400
        assert client.delete(f"/api/tasks/{tid}").status_code == 400
        assert client.post("/api/tasks/clear-done").status_code == 400
        assert client.delete("/api/history").status_code == 400


class TestTaskCRUDAndNewFeatures:
    def test_create_edit_complete_reopen_delete_and_history_diffs(self, app):
        client, headers = _create_signed_in_client(app, "alice")
        tomorrow = (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()
        next_week = (datetime.now(timezone.utc).date() + timedelta(days=7)).isoformat()

        # Create
        r_create = client.post(
            "/api/tasks",
            json={"title": "  Draft roadmap  ", "priority": "low", "due_date": tomorrow},
            headers=headers,
        )
        assert r_create.status_code == 201
        body = r_create.get_json()
        task = body["task"]
        tid = task["id"]
        assert task["title"] == "Draft roadmap"
        assert task["priority"] == "low"
        assert task["due_date"] == tomorrow
        assert task["done"] is False
        assert body["stats"]["total"] == 1

        # Edit metadata (title, priority, due_date)
        r_edit = client.patch(
            f"/api/tasks/{tid}",
            json={"title": "Finalize roadmap", "priority": "high", "due_date": next_week},
            headers=headers,
        )
        assert r_edit.status_code == 200
        edited = r_edit.get_json()["task"]
        assert edited["title"] == "Finalize roadmap"
        assert edited["priority"] == "high"
        assert edited["due_date"] == next_week

        # Clear due date to null
        r_clear_due = client.patch(
            f"/api/tasks/{tid}",
            json={"due_date": None},
            headers=headers,
        )
        assert r_clear_due.status_code == 200
        assert r_clear_due.get_json()["task"]["due_date"] is None

        # Complete and reopen
        r_done = client.patch(f"/api/tasks/{tid}", json={"done": True}, headers=headers)
        assert r_done.status_code == 200
        assert r_done.get_json()["task"]["done"] is True
        assert r_done.get_json()["task"]["completed_at"] is not None

        r_reopen = client.patch(f"/api/tasks/{tid}", json={"done": False}, headers=headers)
        assert r_reopen.status_code == 200
        assert r_reopen.get_json()["task"]["done"] is False
        assert r_reopen.get_json()["task"]["completed_at"] is None

        # Delete
        r_del = client.delete(f"/api/tasks/{tid}", headers=headers)
        assert r_del.status_code == 200
        assert r_del.get_json()["deleted_id"] == tid
        assert r_del.get_json()["stats"]["total"] == 0

        # History contains all actions with structured edit diffs
        hist = client.get("/api/history").get_json()
        actions = [e["action"] for e in hist["events"]]
        assert actions == ["deleted", "reopened", "completed", "updated", "updated", "created"]

        edit_event = next(
            e for e in hist["events"] if e["action"] == "updated" and e["details"] and "priority" in e["details"]
        )
        assert edit_event["details"]["priority"] == {"from": "low", "to": "high"}
        assert edit_event["details"]["title"] == {"from": "Draft roadmap", "to": "Finalize roadmap"}

    def test_search_filter_sort_overdue_and_clear_done(self, app):
        client, headers = _create_signed_in_client(app, "bob")
        today = datetime.now(timezone.utc).date()
        yesterday = (today - timedelta(days=1)).isoformat()
        in_2_days = (today + timedelta(days=2)).isoformat()
        in_10_days = (today + timedelta(days=10)).isoformat()

        t1 = client.post(
            "/api/tasks",
            json={"title": "Beta 100% ready", "priority": "low", "due_date": in_10_days},
            headers=headers,
        ).get_json()["task"]
        t2 = client.post(
            "/api/tasks",
            json={"title": "Alpha urgent fix", "priority": "high", "due_date": yesterday},
            headers=headers,
        ).get_json()["task"]
        t3 = client.post(
            "/api/tasks",
            json={"title": "Gamma completed", "priority": "medium", "due_date": in_2_days},
            headers=headers,
        ).get_json()["task"]
        client.patch(f"/api/tasks/{t3['id']}", json={"done": True}, headers=headers)

        # Stats always reflect full task set
        all_resp = client.get("/api/tasks").get_json()
        assert all_resp["stats"] == {
            "total": 3,
            "done": 1,
            "active": 2,
            "overdue": 1,
            "completion_rate": 33,
        }

        # Filter overdue
        overdue_resp = client.get("/api/tasks?status=overdue").get_json()
        assert [t["id"] for t in overdue_resp["tasks"]] == [t2["id"]]
        assert overdue_resp["tasks"][0]["is_overdue"] is True

        # Filter priority
        high_resp = client.get("/api/tasks?priority=high").get_json()
        assert [t["id"] for t in high_resp["tasks"]] == [t2["id"]]

        # Search escapes SQL LIKE wildcard '%'
        pct_resp = client.get("/api/tasks?q=100%25").get_json()
        assert [t["id"] for t in pct_resp["tasks"]] == [t1["id"]]

        # Sort by due_asc
        due_asc = client.get("/api/tasks?status=active&sort=due_asc").get_json()
        assert [t["id"] for t in due_asc["tasks"]] == [t2["id"], t1["id"]]

        # Sort by priority_high
        pri_high = client.get("/api/tasks?status=active&sort=priority_high").get_json()
        assert [t["id"] for t in pri_high["tasks"]] == [t2["id"], t1["id"]]

        # Sort by title_asc
        title_asc = client.get("/api/tasks?status=active&sort=title_asc").get_json()
        assert [t["id"] for t in title_asc["tasks"]] == [t2["id"], t1["id"]]

        # Clear completed logs cleared_completed event
        cleared = client.post("/api/tasks/clear-done", headers=headers)
        assert cleared.status_code == 200
        assert cleared.get_json()["cleared_count"] == 1
        assert cleared.get_json()["stats"]["done"] == 0

        hist_cleared = client.get("/api/history?action=cleared_completed").get_json()
        assert len(hist_cleared["events"]) == 1
        assert hist_cleared["events"][0]["details"] == {"count": 1}


class TestUserIsolationAndValidation:
    def test_cross_user_idor_blocked_on_all_endpoints(self, app):
        alice, alice_hdrs = _create_signed_in_client(app, "alice_iso")
        bob, bob_hdrs = _create_signed_in_client(app, "bob_iso")

        tid = alice.post(
            "/api/tasks",
            json={"title": "Alice secret task", "priority": "high"},
            headers=alice_hdrs,
        ).get_json()["task"]["id"]

        # Bob cannot list, edit, delete, or see Alice's history
        assert bob.get("/api/tasks").get_json()["tasks"] == []
        assert bob.patch(f"/api/tasks/{tid}", json={"done": True}, headers=bob_hdrs).status_code == 404
        assert bob.delete(f"/api/tasks/{tid}", headers=bob_hdrs).status_code == 404
        assert bob.get("/api/history").get_json()["events"] == []

        # Bob clearing his history does not affect Alice's history
        assert bob.delete("/api/history", headers=bob_hdrs).status_code == 200
        assert len(alice.get("/api/history").get_json()["events"]) == 1

    @pytest.mark.parametrize(
        "payload",
        [
            {"title": ""},
            {"title": "   "},
            {"title": "x" * 201},
            {"title": "Valid", "priority": "critical"},
            {"title": "Valid", "due_date": "2026-02-30"},
            {"title": "Valid", "due_date": "not-a-date"},
        ],
    )
    def test_create_validation_rejects_bad_input(self, app, payload):
        client, headers = _create_signed_in_client(app, "val_user")
        resp = client.post("/api/tasks", json=payload, headers=headers)
        assert resp.status_code == 400

    def test_patch_validation_rejects_unknown_fields_and_non_bool_done(self, app):
        client, headers = _create_signed_in_client(app, "patch_val_user")
        tid = client.post("/api/tasks", json={"title": "Check"}, headers=headers).get_json()["task"]["id"]

        assert client.patch(f"/api/tasks/{tid}", json={}, headers=headers).status_code == 400
        assert client.patch(f"/api/tasks/{tid}", json={"user_id": 999}, headers=headers).status_code == 400
        assert client.patch(f"/api/tasks/{tid}", json={"done": "yes"}, headers=headers).status_code == 400
        assert client.get("/api/tasks?sort=drop_table").status_code == 400
        assert client.get("/api/tasks?status=weird").status_code == 400
        assert client.get("/api/history?action=bogus").status_code == 400
        assert client.get("/api/history?limit=abc").status_code == 400
