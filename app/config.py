"""Application configuration classes and environment validation."""

from __future__ import annotations

import os
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

BASE_DIR = Path(__file__).resolve().parent.parent
INSTANCE_DIR = BASE_DIR / "instance"

_WEAK_SECRET_VALUES = frozenset({
    "",
    "change-me",
    "change-me-in-production",
    "secret",
    "dev",
    "development",
    "your-secret-key",
    "replace-with-random-secret",
})

_MIN_PRODUCTION_SECRET_LENGTH = 32
_LOCAL_DB_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def validate_secret_key(secret_key: str | None, *, require_strong: bool) -> str:
    """Validate and return a safe SECRET_KEY for the active environment.

    In production (`require_strong=True`), fails closed if SECRET_KEY is
    missing, matches a known placeholder, or is shorter than 32 characters.
    In development/testing, falls back to a cryptographically random key.
    """
    value = (secret_key or "").strip()

    if require_strong:
        if not value:
            raise RuntimeError(
                "SECRET_KEY environment variable is required in production. "
                "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
            )
        if value.lower() in _WEAK_SECRET_VALUES:
            raise RuntimeError(
                "SECRET_KEY is set to an insecure placeholder value. "
                "Generate a strong random key before running in production."
            )
        if len(value) < _MIN_PRODUCTION_SECRET_LENGTH:
            raise RuntimeError(
                f"SECRET_KEY must be at least {_MIN_PRODUCTION_SECRET_LENGTH} characters "
                "in production."
            )
        return value

    if not value or value.lower() in _WEAK_SECRET_VALUES:
        return secrets.token_hex(32)
    return value


def normalize_database_url(raw_url: str | None) -> str | None:
    """Validate and normalize a PostgreSQL DATABASE_URL without leaking secrets.

    - Returns None when unset or blank.
    - Accepts `postgres://` (normalizing to `postgresql://`) and `postgresql://`.
    - Enforces `sslmode=require` on remote hosts when `sslmode` is not specified.
    - Never includes the raw URL or password in raised error messages.
    """
    if raw_url is None:
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None

    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme == "postgres":
        scheme = "postgresql"
    if scheme != "postgresql":
        raise RuntimeError(
            "DATABASE_URL must use the postgres:// or postgresql:// scheme."
        )
    if not parts.hostname:
        raise RuntimeError(
            "DATABASE_URL is missing a valid PostgreSQL hostname."
        )

    query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
    host_lower = parts.hostname.lower()
    if host_lower not in _LOCAL_DB_HOSTS and "sslmode" not in query_items:
        query_items["sslmode"] = "require"

    return urlunsplit((
        scheme,
        parts.netloc,
        parts.path,
        urlencode(query_items),
        parts.fragment,
    ))


def redact_database_url(url: str | None) -> str:
    """Return a safe redacted representation of a database URL for logs."""
    if not url:
        return "<unset>"
    try:
        parts = urlsplit(url)
        host = parts.hostname or "<unknown-host>"
        port = f":{parts.port}" if parts.port else ""
        path = parts.path or ""
        return f"{parts.scheme}://***@{host}{port}{path}"
    except Exception:
        return "<redacted-database-url>"


class BaseConfig:
    """Shared defaults hardened for security and clean local operation."""

    ENV_NAME = "base"
    DEBUG = False
    TESTING = False

    SECRET_KEY: str | None = os.environ.get("SECRET_KEY")

    # Optional PostgreSQL connection string (used in production when set).
    DATABASE_URL: str | None = None
    DB_BACKEND: str = "sqlite"

    # Explicit opt-in required to allow SQLite when APP_ENV=production.
    # Never enable this on ephemeral filesystems such as Render Free.
    ALLOW_SQLITE_IN_PRODUCTION: bool = False

    # Always resolve the local SQLite path absolutely inside instance/
    DATABASE_PATH = str(
        Path(os.environ.get("DATABASE_PATH", INSTANCE_DIR / "flow.db")).resolve()
    )

    # Hardened session cookies
    SESSION_COOKIE_NAME = "flow_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = True
    PERMANENT_SESSION_LIFETIME = timedelta(
        days=int(os.environ.get("SESSION_LIFETIME_DAYS", "7"))
    )

    # Request size limit (1 MiB)
    MAX_CONTENT_LENGTH = 1 * 1024 * 1024

    # CSRF protection (Flask-WTF)
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600
    WTF_CSRF_SSL_STRICT = True

    # Rate limiting (Flask-Limiter 4.x expects a semicolon-delimited string).
    # Auth and write routes have tighter per-route limits; keep general browsing generous.
    RATELIMIT_ENABLED = True
    RATELIMIT_DEFAULT = "2000 per day;600 per hour"
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True

    # Set > 0 when deployed behind trusted reverse proxy (e.g. Render/Nginx)
    TRUST_PROXY_COUNT = int(os.environ.get("TRUST_PROXY_COUNT", "0"))

    # Security header toggle (enabled whenever cookies require HTTPS)
    ENABLE_HSTS = True

    # Content Security Policy (strict; no unsafe-inline scripts)
    CONTENT_SECURITY_POLICY = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    )


class DevelopmentConfig(BaseConfig):
    """Local development settings allowing HTTP on localhost."""

    ENV_NAME = "development"
    DEBUG = False
    SESSION_COOKIE_SECURE = False
    WTF_CSRF_SSL_STRICT = False
    ENABLE_HSTS = False


class TestingConfig(BaseConfig):
    """Automated test configuration."""

    ENV_NAME = "testing"
    TESTING = True
    DEBUG = False
    SESSION_COOKIE_SECURE = False
    WTF_CSRF_SSL_STRICT = False
    ENABLE_HSTS = False
    RATELIMIT_ENABLED = False


class ProductionConfig(BaseConfig):
    """Production configuration requiring strong secrets, HTTPS cookies, and PostgreSQL."""

    ENV_NAME = "production"
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True
    WTF_CSRF_SSL_STRICT = True
    ENABLE_HSTS = True
    ALLOW_SQLITE_IN_PRODUCTION = False


CONFIG_MAP: dict[str, type[BaseConfig]] = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config_class(env_name: str | None = None) -> type[BaseConfig]:
    """Resolve config class from explicit name or APP_ENV/FLASK_ENV."""
    resolved = (
        env_name
        or os.environ.get("APP_ENV")
        or os.environ.get("FLASK_ENV")
        or "development"
    ).strip().lower()

    if resolved not in CONFIG_MAP:
        valid = ", ".join(sorted(CONFIG_MAP))
        raise RuntimeError(f"Unknown environment '{resolved}'. Expected one of: {valid}.")
    return CONFIG_MAP[resolved]
