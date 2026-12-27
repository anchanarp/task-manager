"""Phase 5 tests: UI rendering, CSP hygiene, accessibility markup, and static assets."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import create_app

_CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')
_INLINE_SCRIPT_RE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
_INLINE_EVENT_RE = re.compile(r"\son(?:click|change|submit|input|keydown|load)\s*=", re.IGNORECASE)
_INLINE_STYLE_RE = re.compile(r'\sstyle="[^"]*"', re.IGNORECASE)


def _extract_csrf(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match is not None
    return match.group(1)


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        "testing",
        {
            "DATABASE_PATH": str(tmp_path / "ui.db"),
            "WTF_CSRF_ENABLED": True,
            "RATELIMIT_ENABLED": False,
        },
    )


@pytest.fixture()
def signed_in_client(app):
    client = app.test_client()
    reg_html = client.get("/register").get_data(as_text=True)
    client.post(
        "/register",
        data={
            "csrf_token": _extract_csrf(reg_html),
            "username": "ui_user",
            "password": "StrongPassword!1",
            "confirm": "StrongPassword!1",
        },
    )
    login_html = client.get("/login").get_data(as_text=True)
    client.post(
        "/login",
        data={
            "csrf_token": _extract_csrf(login_html),
            "username": "ui_user",
            "password": "StrongPassword!1",
        },
    )
    return client


class TestCSPHygieneAndTemplates:
    @pytest.mark.parametrize("path", ["/login", "/register"])
    def test_auth_pages_are_csp_clean_and_accessible(self, app, path):
        client = app.test_client()
        html = client.get(path).get_data(as_text=True)

        assert not _INLINE_SCRIPT_RE.search(html), f"Inline script found on {path}"
        assert not _INLINE_EVENT_RE.search(html), f"Inline event handler found on {path}"
        assert not _INLINE_STYLE_RE.search(html), f"Inline style found on {path}"
        assert 'meta name="color-scheme" content="light dark"' in html
        assert 'meta name="csrf-token"' in html
        assert 'id="username"' in html and 'for="username"' in html
        assert 'id="password"' in html and 'for="password"' in html
        assert "Google" not in html and "GitHub" not in html and "Forgot" not in html
        assert 'href="#"' not in html
        assert "cdn.tailwindcss.com" not in html

    def test_dashboard_is_csp_clean_and_uses_server_data(self, signed_in_client):
        html = signed_in_client.get("/tasks").get_data(as_text=True)

        assert "@ui_user" in html
        assert not _INLINE_SCRIPT_RE.search(html)
        assert not _INLINE_EVENT_RE.search(html)
        assert not _INLINE_STYLE_RE.search(html)

        # Native modal dialogs without redundant role="dialog"/aria-modal
        assert '<dialog id="editDialog"' in html
        assert '<dialog id="confirmDialog"' in html
        assert 'role="dialog"' not in html
        assert 'aria-modal=' not in html

        # New feature controls present
        for control_id in (
            "newTaskTitle",
            "newTaskPriority",
            "newTaskDue",
            "taskSearch",
            "priorityFilter",
            "sortSelect",
            "statusFilters",
            "historySearch",
            "historyFilters",
            "clearDoneBtn",
            "clearHistoryBtn",
            "editTitle",
            "editPriority",
            "editDueDate",
            "themeToggle",
        ):
            assert f'id="{control_id}"' in html

        # No legacy localStorage task/history keys
        assert "flow_tasks" not in html
        assert "flow_history" not in html


class TestStaticAssets:
    @pytest.mark.parametrize(
        "asset_path",
        [
            "/static/css/base.css",
            "/static/css/auth.css",
            "/static/css/dashboard.css",
            "/static/js/theme-init.js",
            "/static/js/theme.js",
            "/static/js/dashboard.js",
        ],
    )
    def test_static_assets_served(self, app, asset_path):
        client = app.test_client()
        resp = client.get(asset_path)
        assert resp.status_code == 200
        text = resp.get_data(as_text=True)
        assert len(text) > 100
        if asset_path.endswith(".js"):
            assert "flow_tasks" not in text
            assert "flow_history" not in text
            assert "let history =" not in text
