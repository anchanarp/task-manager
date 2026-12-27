"""Flow Task Manager application factory."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from app import auth, db, tasks, workspace
from app.config import get_config_class, normalize_database_url, validate_secret_key
from app.extensions import csrf, limiter


def _wants_json_response() -> bool:
    """Return True when the client expects a JSON error payload."""
    if request.path.startswith("/api/"):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return (
        best == "application/json"
        and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]
    )


def _register_security_headers(app: Flask) -> None:
    """Attach hardened HTTP security headers to every response."""

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=()",
        )

        csp = app.config.get("CONTENT_SECURITY_POLICY")
        if csp:
            response.headers.setdefault("Content-Security-Policy", csp)

        if app.config.get("ENABLE_HSTS"):
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response


def _register_error_handlers(app: Flask) -> None:
    """Register safe error handlers that never expose stack traces."""

    error_messages = {
        400: "Bad request.",
        403: "Access forbidden.",
        404: "Resource not found.",
        405: "Method not allowed.",
        413: "Request payload too large.",
        429: "Too many requests. Please slow down and try again.",
        500: "An unexpected internal error occurred.",
    }

    for status_code, message in error_messages.items():

        def make_handler(code: int, msg: str):
            def handle_error(err: HTTPException | Exception):
                description = msg
                if code == 429:
                    app.logger.warning("Rate limit exceeded on %s", request.path)
                elif code >= 500:
                    app.logger.exception("Unhandled server error on %s", request.path)

                if _wants_json_response():
                    return jsonify({"error": description, "status": code}), code

                html = (
                    "<!DOCTYPE html>"
                    "<html lang=\"en\"><head><meta charset=\"UTF-8\">"
                    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">"
                    f"<title>{code} — Flow</title></head>"
                    "<body><main>"
                    f"<h1>{code}</h1><p>{description}</p>"
                    "<p><a href=\"/\">Return home</a></p>"
                    "</main></body></html>"
                )
                return Response(html, status=code, mimetype="text/html")

            return handle_error

        app.register_error_handler(status_code, make_handler(status_code, message))


def _register_core_routes(app: Flask) -> None:
    """Register platform and PWA routes served strictly from static/."""

    @app.route("/health")
    @limiter.exempt
    def health() -> tuple[Response, int]:
        return jsonify({"status": "ok"}), 200

    @app.route("/offline")
    @limiter.exempt
    def offline() -> str:
        return render_template("offline.html")

    @app.route("/manifest.json")
    @limiter.exempt
    def manifest() -> Response:
        return send_from_directory(
            app.static_folder,
            "manifest.json",
            mimetype="application/manifest+json",
        )

    @app.route("/sw.js")
    @limiter.exempt
    def service_worker() -> Response:
        resp = send_from_directory(
            Path(app.static_folder) / "js",
            "sw.js",
            mimetype="application/javascript",
        )
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp


def create_app(
    env_name: str | None = None,
    test_config: dict[str, Any] | None = None,
) -> Flask:
    """Create and configure a Flask application instance."""
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder="templates",
        static_folder="static",
    )

    config_cls = get_config_class(env_name)
    app.config.from_object(config_cls)

    if test_config:
        app.config.update(test_config)

    # Re-read SECRET_KEY at factory invocation time so env overrides apply cleanly.
    explicit_secret = (
        test_config["SECRET_KEY"]
        if test_config and "SECRET_KEY" in test_config
        else os.environ.get("SECRET_KEY")
    )
    require_strong = app.config.get("ENV_NAME") == "production"
    app.config["SECRET_KEY"] = validate_secret_key(
        explicit_secret,
        require_strong=require_strong,
    )

    # Re-read DATABASE_URL and explicit SQLite-in-production opt-in.
    raw_database_url = (
        test_config["DATABASE_URL"]
        if test_config and "DATABASE_URL" in test_config
        else os.environ.get("DATABASE_URL")
    )
    normalized_db_url = normalize_database_url(raw_database_url)
    app.config["DATABASE_URL"] = normalized_db_url

    allow_sqlite_prod = (
        bool(test_config["ALLOW_SQLITE_IN_PRODUCTION"])
        if test_config and "ALLOW_SQLITE_IN_PRODUCTION" in test_config
        else os.environ.get("ALLOW_SQLITE_IN_PRODUCTION", "").strip().lower() in ("1", "true", "yes")
    )
    app.config["ALLOW_SQLITE_IN_PRODUCTION"] = allow_sqlite_prod

    if normalized_db_url:
        app.config["DB_BACKEND"] = "postgresql"
    else:
        if require_strong and not allow_sqlite_prod:
            raise RuntimeError(
                "DATABASE_URL environment variable is required in production. "
                "Configure a persistent PostgreSQL DATABASE_URL (e.g. Neon PostgreSQL) "
                "or set ALLOW_SQLITE_IN_PRODUCTION=1 only when using persistent disk storage."
            )
        app.config["DB_BACKEND"] = "sqlite"

        if not (test_config and "DATABASE_PATH" in test_config) and os.environ.get("DATABASE_PATH"):
            app.config["DATABASE_PATH"] = os.environ["DATABASE_PATH"]

        db_path = Path(app.config["DATABASE_PATH"])
        if not db_path.is_absolute():
            raise RuntimeError("DATABASE_PATH must be an absolute path.")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    # Re-read TRUST_PROXY_COUNT if passed via env after module import.
    if not (test_config and "TRUST_PROXY_COUNT" in test_config) and os.environ.get("TRUST_PROXY_COUNT"):
        app.config["TRUST_PROXY_COUNT"] = int(os.environ["TRUST_PROXY_COUNT"])

    # Optionally trust reverse proxy headers (X-Forwarded-For / Proto / Host).
    proxy_count = int(app.config.get("TRUST_PROXY_COUNT", 0))
    if proxy_count > 0:
        app.wsgi_app = ProxyFix(  # type: ignore[assignment]
            app.wsgi_app,
            x_for=proxy_count,
            x_proto=proxy_count,
            x_host=proxy_count,
            x_prefix=proxy_count,
        )

    # Initialize database (PostgreSQL or local SQLite; idempotent schema setup).
    db.init_app(app)

    # Initialize extensions.
    csrf.init_app(app)
    limiter.init_app(app)

    # Register middleware, error handlers, blueprints, and core routes.
    _register_security_headers(app)
    _register_error_handlers(app)
    _register_core_routes(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(tasks.bp)
    app.register_blueprint(workspace.bp)

    return app
