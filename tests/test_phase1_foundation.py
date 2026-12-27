"""Phase 1 tests: Foundation, configuration, security headers, and backup integrity."""

from __future__ import annotations

import hashlib
import importlib
import sqlite3
import sys
from pathlib import Path

import pytest

from app import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = PROJECT_ROOT.parent
BACKUP_DIR = WORKSPACE_ROOT / "backups" / "original_2026-12-27"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class TestAppFactoryAndConfig:
    """Verify application factory behaves safely across environments."""

    def test_development_creates_app_with_random_secret(self, monkeypatch):
        monkeypatch.delenv("SECRET_KEY", raising=False)
        app1 = create_app("development")
        app2 = create_app("development")

        assert app1.config["ENV_NAME"] == "development"
        assert app1.config["SECRET_KEY"]
        assert len(app1.config["SECRET_KEY"]) >= 64
        assert app1.config["SECRET_KEY"] != app2.config["SECRET_KEY"]
        assert app1.config["SESSION_COOKIE_HTTPONLY"] is True
        assert app1.config["SESSION_COOKIE_SAMESITE"] == "Lax"
        assert app1.config["SESSION_COOKIE_SECURE"] is False
        assert app1.config["WTF_CSRF_ENABLED"] is True

    def test_database_path_is_absolute_in_instance(self):
        app = create_app("testing")
        db_path = Path(app.config["DATABASE_PATH"])
        assert db_path.is_absolute()
        assert db_path.parent.name == "instance"

    def test_relative_database_path_rejected(self):
        with pytest.raises(RuntimeError, match="absolute path"):
            create_app("testing", {"DATABASE_PATH": "relative.db"})

    def test_unknown_environment_rejected(self):
        with pytest.raises(RuntimeError, match="Unknown environment"):
            create_app("staging")

    @pytest.mark.parametrize(
        "bad_secret",
        [
            None,
            "",
            "   ",
            "change-me-in-production",
            "secret",
            "too-short-secret-value",
        ],
    )
    def test_production_rejects_missing_or_weak_secret(self, monkeypatch, bad_secret):
        if bad_secret is None:
            monkeypatch.delenv("SECRET_KEY", raising=False)
        else:
            monkeypatch.setenv("SECRET_KEY", bad_secret)

        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app("production")

    def test_production_succeeds_with_strong_secret_and_hardened_cookies(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "a" * 64)
        monkeypatch.setenv("ALLOW_SQLITE_IN_PRODUCTION", "1")
        app = create_app("production")

        assert app.config["ENV_NAME"] == "production"
        assert app.config["DEBUG"] is False
        assert app.config["TESTING"] is False
        assert app.config["SESSION_COOKIE_SECURE"] is True
        assert app.config["SESSION_COOKIE_HTTPONLY"] is True
        assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
        assert app.config["WTF_CSRF_ENABLED"] is True
        assert app.config["RATELIMIT_ENABLED"] is True
        assert app.config["ENABLE_HSTS"] is True

    def test_wsgi_fails_closed_without_secret(self, monkeypatch):
        monkeypatch.delenv("SECRET_KEY", raising=False)
        monkeypatch.setenv("APP_ENV", "production")
        sys.modules.pop("wsgi", None)

        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            importlib.import_module("wsgi")

    def test_wsgi_loads_with_strong_secret(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "b" * 64)
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("ALLOW_SQLITE_IN_PRODUCTION", "1")
        sys.modules.pop("wsgi", None)

        wsgi_mod = importlib.import_module("wsgi")
        assert wsgi_mod.app.config["ENV_NAME"] == "production"


class TestHeadersAndErrorHandlers:
    """Verify security headers, health endpoint, and safe error responses."""

    def test_health_endpoint_and_security_headers(self):
        app = create_app("testing")
        client = app.test_client()

        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.get_json() == {"status": "ok"}

        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert "Permissions-Policy" in resp.headers
        assert "script-src 'self'" in resp.headers["Content-Security-Policy"]
        assert "object-src 'none'" in resp.headers["Content-Security-Policy"]
        assert "Strict-Transport-Security" not in resp.headers

    def test_production_emits_hsts_header(self, monkeypatch):
        monkeypatch.setenv("SECRET_KEY", "c" * 64)
        monkeypatch.setenv("ALLOW_SQLITE_IN_PRODUCTION", "1")
        app = create_app("production")
        client = app.test_client()

        resp = client.get("/health")
        assert resp.status_code == 200
        assert "max-age=31536000" in resp.headers["Strict-Transport-Security"]

    def test_404_returns_html_or_json_without_traceback(self):
        app = create_app("testing")
        client = app.test_client()

        html_resp = client.get("/does-not-exist")
        assert html_resp.status_code == 404
        assert "text/html" in html_resp.content_type
        assert "Traceback" not in html_resp.get_data(as_text=True)

        api_resp = client.get("/api/does-not-exist")
        assert api_resp.status_code == 404
        assert api_resp.get_json() == {"error": "Resource not found.", "status": 404}

    def test_405_returns_safe_response(self):
        app = create_app("testing", {"WTF_CSRF_ENABLED": False})
        client = app.test_client()

        resp = client.post("/health", headers={"Accept": "application/json"})
        assert resp.status_code == 405
        assert resp.get_json() == {"error": "Method not allowed.", "status": 405}


class TestPackagingAndBackups:
    """Verify clean UTF-8 requirements files and untouched database backups."""

    def test_requirements_utf8_and_no_duplicates(self):
        for filename in ("requirements.txt", "requirements-dev.txt"):
            req_path = PROJECT_ROOT / filename
            raw = req_path.read_bytes()
            assert not raw.startswith((b"\xff\xfe", b"\xfe\xff")), f"{filename} must not be UTF-16"
            text = raw.decode("utf-8")
            pkgs = []
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or stripped.startswith("-r"):
                    continue
                name = stripped.split("==")[0].split(">=")[0].split("<=")[0].strip().lower()
                pkgs.append(name)
            assert len(pkgs) == len(set(pkgs)), f"Duplicate entries found in {filename}: {pkgs}"

    @pytest.mark.parametrize("db_name", ["app.db", "users.db"])
    def test_original_database_backups_match_and_pass_integrity(self, db_name):
        original = WORKSPACE_ROOT / db_name
        backup = BACKUP_DIR / "db" / db_name

        assert original.exists(), f"Original {db_name} missing"
        assert backup.exists(), f"Backup {db_name} missing"
        assert _sha256(original) == _sha256(backup)

        conn = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
        try:
            assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
        finally:
            conn.close()
