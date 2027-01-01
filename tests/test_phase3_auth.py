"""Phase 3 tests: Authentication, session security, CSRF, and rate limiting."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from app import create_app, db

_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extract_csrf(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match is not None, "CSRF token input missing from form"
    return match.group(1)


@pytest.fixture()
def app(tmp_path: Path):
    """Testing app with CSRF enabled and rate limiting off for fast unit tests."""
    return create_app(
        "testing",
        {
            "DATABASE_PATH": str(tmp_path / "auth.db"),
            "WTF_CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": False,
        },
    )


@pytest.fixture()
def client(app):
    return app.test_client()


def _register(client, username: str, password: str, confirm: str | None = None):
    get_resp = client.get("/register")
    assert get_resp.status_code == 200
    token = _extract_csrf(get_resp.get_data(as_text=True))
    return client.post(
        "/register",
        data={
            "csrf_token": token,
            "username": username,
            "password": password,
            "confirm": password if confirm is None else confirm,
        },
        follow_redirects=False,
    )


def _login(client, username: str, password: str, *, remember: bool = False):
    get_resp = client.get("/login")
    assert get_resp.status_code == 200
    token = _extract_csrf(get_resp.get_data(as_text=True))
    payload = {
        "csrf_token": token,
        "username": username,
        "password": password,
    }
    if remember:
        payload["remember"] = "on"
    return client.post("/login", data=payload, follow_redirects=False)


class TestRegistrationAndPasswordSecurity:
    def test_register_creates_hashed_user_and_never_logs_password(self, app, client, capsys, caplog):
        secret_pw = "SuperS3cure!Pass#99"
        with caplog.at_level(logging.DEBUG):
            resp = _register(client, "alice_dev", secret_pw)

        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/login")

        captured = capsys.readouterr()
        assert secret_pw not in captured.out
        assert secret_pw not in captured.err
        assert secret_pw not in caplog.text

        with app.app_context():
            row = db.get_db().execute(
                "SELECT username, password_hash FROM users WHERE username = ?",
                ("alice_dev",),
            ).fetchone()
            assert row is not None
            assert row["password_hash"] != secret_pw
            assert row["password_hash"].startswith("scrypt:")

    def test_register_rejects_duplicate_username_case_insensitively(self, client):
        assert _register(client, "Alice", "ValidPass123").status_code == 302
        dup = _register(client, "alice", "AnotherPass123")
        assert dup.status_code == 409
        assert "already taken" in dup.get_data(as_text=True).lower()

    @pytest.mark.parametrize(
        "username,password,confirm,expected_snippet",
        [
            ("", "ValidPass123", "ValidPass123", "required"),
            ("ab", "ValidPass123", "ValidPass123", "between 3 and 32"),
            ("a" * 33, "ValidPass123", "ValidPass123", "between 3 and 32"),
            ("bad name!", "ValidPass123", "ValidPass123", "only contain"),
            ("valid_user", "short", "short", "at least 8"),
            ("valid_user", "x" * 129, "x" * 129, "at most 128"),
            ("valid_user", "ValidPass123", "Mismatch123", "do not match"),
        ],
    )
    def test_register_validation_rules(self, client, username, password, confirm, expected_snippet):
        resp = _register(client, username, password, confirm)
        assert resp.status_code == 400
        assert expected_snippet in resp.get_data(as_text=True).lower()


class TestLoginLogoutAndSessions:
    def test_login_logout_flow_and_flash_feedback(self, client):
        # Unauthenticated root redirects to login
        root = client.get("/")
        assert root.status_code == 302
        assert root.headers["Location"].endswith("/login")

        # Register and login
        assert _register(client, "bob_user", "StrongPass!1").status_code == 302
        bad = _login(client, "bob_user", "WrongPassword")
        assert bad.status_code == 401
        assert "invalid username or password" in bad.get_data(as_text=True).lower()

        good = _login(client, "bob_user", "StrongPass!1")
        assert good.status_code == 302
        assert good.headers["Location"].endswith("/tasks")

        dash = client.get("/tasks")
        assert dash.status_code == 200
        dash_html = dash.get_data(as_text=True)
        assert "bob_user" in dash_html

        # GET /logout must be rejected
        assert client.get("/logout").status_code == 405

        # POST /logout with CSRF succeeds and clears session
        token = _extract_csrf(dash_html)
        logout_resp = client.post("/logout", data={"csrf_token": token})
        assert logout_resp.status_code == 302
        assert logout_resp.headers["Location"].endswith("/login")

        # Protected page redirects back to login after logout
        after = client.get("/tasks")
        assert after.status_code == 302
        assert after.headers["Location"].endswith("/login")

    def test_remember_me_sets_permanent_session(self, client):
        _register(client, "carol", "StrongPass!2")

        # Without remember me: session cookie has no Expires/Max-Age
        r1 = _login(client, "carol", "StrongPass!2", remember=False)
        assert r1.status_code == 302
        cookie_hdr_1 = r1.headers.get("Set-Cookie", "")
        assert "HttpOnly" in cookie_hdr_1
        assert "SameSite=Lax" in cookie_hdr_1
        assert "Expires=" not in cookie_hdr_1

        # Logout and log back in with remember me
        dash_html = client.get("/tasks").get_data(as_text=True)
        client.post("/logout", data={"csrf_token": _extract_csrf(dash_html)})

        r2 = _login(client, "carol", "StrongPass!2", remember=True)
        assert r2.status_code == 302
        cookie_hdr_2 = r2.headers.get("Set-Cookie", "")
        assert "Expires=" in cookie_hdr_2

    def test_stale_session_for_deleted_user_is_cleared(self, app, client):
        _register(client, "dave", "StrongPass!3")
        _login(client, "dave", "StrongPass!3")
        assert client.get("/tasks").status_code == 200

        with app.app_context():
            conn = db.get_db()
            conn.execute("DELETE FROM users WHERE username = ?", ("dave",))
            conn.commit()

        resp = client.get("/tasks")
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/login")

    def test_auth_pages_have_no_dead_social_or_forgot_links(self, client):
        login_html = client.get("/login").get_data(as_text=True)
        reg_html = client.get("/register").get_data(as_text=True)

        for html in (login_html, reg_html):
            assert "Google" not in html
            assert "GitHub" not in html
            assert "Forgot" not in html
            assert 'href="#"' not in html
            assert "cdn.tailwindcss.com" not in html

    def test_unknown_username_returns_generic_error(self, client):
        resp = _login(client, "nonexistent_user", "AnyPassword123")
        assert resp.status_code == 401
        assert "invalid username or password" in resp.get_data(as_text=True).lower()


class TestCSRFAndRateLimiting:
    def test_csrf_required_on_register_login_and_logout(self, client):
        # Missing CSRF token on POST /register -> 400
        assert client.post(
            "/register",
            data={"username": "no_csrf", "password": "ValidPassword1", "confirm": "ValidPassword1"},
        ).status_code == 400

        # Missing CSRF token on POST /login -> 400
        assert client.post(
            "/login",
            data={"username": "no_csrf", "password": "ValidPassword1"},
        ).status_code == 400

        # Register & login legitimately, then verify POST /logout without CSRF -> 400
        assert _register(client, "csrf_user", "ValidPassword1").status_code == 302
        assert _login(client, "csrf_user", "ValidPassword1").status_code == 302
        assert client.post("/logout").status_code == 400

    def test_login_rate_limiting_returns_429(self, tmp_path: Path):
        rl_app = create_app(
            "testing",
            {
                "DATABASE_PATH": str(tmp_path / "rl.db"),
                "WTF_CSRF_ENABLED": True,
                "RATELIMIT_ENABLED": True,
                "RATELIMIT_STORAGE_URI": "memory://",
            },
        )
        rl_client = rl_app.test_client()

        statuses = []
        for _ in range(12):
            resp = _login(rl_client, "nobody", "WrongPass123")
            statuses.append(resp.status_code)

        assert 429 in statuses
        assert statuses[:10] == [401] * 10
