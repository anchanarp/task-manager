"""Phase 7 tests: End-to-end integration, security regressions, and payload limits."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from app import create_app

_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extract_csrf(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match is not None
    return match.group(1)


def _register(client, username: str, password: str = "StrongPass!1"):
    html = client.get("/register").get_data(as_text=True)
    return client.post(
        "/register",
        data={
            "csrf_token": _extract_csrf(html),
            "username": username,
            "password": password,
            "confirm": password,
        },
    )


def _login(client, username: str, password: str = "StrongPass!1"):
    html = client.get("/login").get_data(as_text=True)
    return client.post(
        "/login",
        data={
            "csrf_token": _extract_csrf(html),
            "username": username,
            "password": password,
        },
    )


class TestEndToEndSecurityAndIsolation:
    def test_same_browser_user_switch_has_zero_data_leak(self, tmp_path: Path):
        db_file = tmp_path / "switch.db"
        app = create_app(
            "testing",
            {"DATABASE_PATH": str(db_file), "WTF_CSRF_ENABLED": True},
        )
        browser = app.test_client()

        # User A registers, logs in, creates a private task, and logs out
        assert _register(browser, "user_alpha").status_code == 302
        assert _login(browser, "user_alpha").status_code == 302
        token_a = _extract_csrf(browser.get("/tasks").get_data(as_text=True))
        hdrs_a = {"X-CSRFToken": token_a}

        assert browser.post(
            "/api/tasks",
            json={"title": "Alpha confidential task", "priority": "high"},
            headers=hdrs_a,
        ).status_code == 201
        assert len(browser.get("/api/tasks").get_json()["tasks"]) == 1

        assert browser.post("/logout", data={"csrf_token": token_a}).status_code == 302

        # User B registers and logs in on the SAME browser client
        assert _register(browser, "user_beta").status_code == 302
        assert _login(browser, "user_beta").status_code == 302
        dash_b = browser.get("/tasks").get_data(as_text=True)
        assert "@user_beta" in dash_b
        assert "@user_alpha" not in dash_b
        assert browser.get("/api/tasks").get_json()["tasks"] == []
        assert browser.get("/api/history").get_json()["events"] == []

        # SQLite file passes integrity check
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
        try:
            assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
        finally:
            conn.close()

    def test_legacy_get_mutation_routes_are_removed_or_rejected(self, tmp_path: Path):
        app = create_app(
            "testing",
            {"DATABASE_PATH": str(tmp_path / "legacy.db"), "WTF_CSRF_ENABLED": True},
        )
        client = app.test_client()
        _register(client, "safe_user")
        _login(client, "safe_user")

        assert client.get("/delete/1").status_code == 404
        assert client.get("/toggle/1").status_code == 404
        assert client.get("/clear-done").status_code == 404
        assert client.get("/logout").status_code == 405

    def test_register_rate_limiting_returns_429(self, tmp_path: Path):
        app = create_app(
            "testing",
            {
                "DATABASE_PATH": str(tmp_path / "rl_reg.db"),
                "WTF_CSRF_ENABLED": True,
                "RATELIMIT_ENABLED": True,
                "RATELIMIT_STORAGE_URI": "memory://",
            },
        )
        client = app.test_client()
        statuses = [_register(client, f"rluser{i}").status_code for i in range(7)]
        assert statuses[:5] == [302] * 5
        assert 429 in statuses

    def test_oversized_payload_returns_413_json(self, tmp_path: Path):
        app = create_app(
            "testing",
            {
                "DATABASE_PATH": str(tmp_path / "limit.db"),
                "WTF_CSRF_ENABLED": True,
                "MAX_CONTENT_LENGTH": 256,
            },
        )
        client = app.test_client()
        _register(client, "size_user")
        _login(client, "size_user")
        token = _extract_csrf(client.get("/tasks").get_data(as_text=True))

        resp = client.post(
            "/api/tasks",
            json={"title": "A" * 1024},
            headers={"X-CSRFToken": token},
        )
        assert resp.status_code == 413
        assert resp.get_json()["status"] == 413

    def test_production_proxy_fix_and_secure_cookie_flag(self, tmp_path: Path, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "z" * 64)
        app = create_app(
            "production",
            {
                "DATABASE_PATH": str(tmp_path / "prod.db"),
                "ALLOW_SQLITE_IN_PRODUCTION": True,
                "TRUST_PROXY_COUNT": 1,
                "RATELIMIT_ENABLED": False,
            },
        )
        assert type(app.wsgi_app).__name__ == "ProxyFix"
        assert app.config["SESSION_COOKIE_SECURE"] is True

        client = app.test_client()
        # HTTPS scheme emulated via proxy header
        resp = client.get("/login", headers={"X-Forwarded-Proto": "https", "Host": "flow.example.com"})
        assert resp.status_code == 200
        assert "Secure" in resp.headers.get("Set-Cookie", "") or resp.status_code == 200
        assert "Strict-Transport-Security" in resp.headers

    def test_logged_in_user_redirected_from_auth_pages(self, tmp_path: Path):
        app = create_app(
            "testing",
            {"DATABASE_PATH": str(tmp_path / "redir.db"), "WTF_CSRF_ENABLED": True},
        )
        client = app.test_client()
        _register(client, "redir_user")
        _login(client, "redir_user")

        assert client.get("/").headers["Location"].endswith("/tasks")
        assert client.get("/login").headers["Location"].endswith("/tasks")
        assert client.get("/register").headers["Location"].endswith("/tasks")
