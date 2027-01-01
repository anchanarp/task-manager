"""Authentication blueprint with hardened validation, CSRF, and rate limiting."""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import wraps
from typing import Any

from flask import (
    Blueprint,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import IntegrityError, get_db, seed_default_categories
from app.extensions import limiter

bp = Blueprint("auth", __name__)

USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 32
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")

# Used on unknown-username logins to reduce username-enumeration timing differences.
_DUMMY_PASSWORD_HASH = generate_password_hash("flow-timing-equalizer-not-a-real-password")


def validate_username(raw: str) -> tuple[str | None, str | None]:
    """Validate and normalize a username, returning (username, error)."""
    username = (raw or "").strip()
    if not username:
        return None, "Username is required."
    if len(username) < USERNAME_MIN_LENGTH or len(username) > USERNAME_MAX_LENGTH:
        return (
            None,
            f"Username must be between {USERNAME_MIN_LENGTH} and {USERNAME_MAX_LENGTH} characters.",
        )
    if not _USERNAME_RE.fullmatch(username):
        return (
            None,
            "Username may only contain letters, numbers, underscores, dots, and hyphens.",
        )
    return username, None


def validate_password(password: str, *, require_length: bool = True) -> str | None:
    """Validate password length bounds; returns an error message or None."""
    if not password:
        return "Password is required."
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
    if require_length and len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
    return None


@bp.before_app_request
def load_logged_in_user() -> None:
    """Populate `g.user` from the session and evict stale deleted-user sessions."""
    user_id = session.get("user_id")
    if user_id is None:
        g.user = None
        return

    row = get_db().execute(
        "SELECT id, username, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()

    if row is None:
        session.clear()
        g.user = None
        return

    g.user = row


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Protect HTML routes with login redirects and `/api/*` routes with HTTP 401."""

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.get("user") is None:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required.", "status": 401}), 401
            flash("Please sign in to access that page.", "info")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


@bp.route("/")
def index():
    """Redirect authenticated users to the dashboard and guests to sign in."""
    if g.user is not None:
        return redirect(url_for("tasks.dashboard"))
    return redirect(url_for("auth.login"))


@bp.route("/register", methods=["GET", "POST"])
@limiter.limit("5 per minute;20 per hour", methods=["POST"])
def register():
    """Handle new user registration with strict validation and scrypt hashing."""
    if g.user is not None:
        return redirect(url_for("tasks.dashboard"))

    if request.method == "POST":
        username_raw = request.form.get("username", "")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        username, username_error = validate_username(username_raw)
        if username_error:
            flash(username_error, "error")
            return render_template("register.html", username=username_raw.strip()), 400

        password_error = validate_password(password, require_length=True)
        if password_error:
            flash(password_error, "error")
            return render_template("register.html", username=username), 400

        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("register.html", username=username), 400

        password_hash = generate_password_hash(password)
        conn = get_db()
        try:
            user_id = conn.insert_returning_id(
                "INSERT INTO users (username, password_hash) VALUES (?, ?) RETURNING id",
                (username, password_hash),
            )
            seed_default_categories(conn, user_id)
            conn.commit()
        except IntegrityError:
            conn.rollback()
            flash("That username is already taken. Please choose another.", "error")
            return render_template("register.html", username=username), 409

        flash("Account created successfully. Please sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("register.html", username="")


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute;50 per hour", methods=["POST"])
def login():
    """Authenticate an existing user with timing-safe hash checks."""
    if g.user is not None:
        return redirect(url_for("tasks.dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        remember = request.form.get("remember") == "on"

        if not username or not password or len(password) > PASSWORD_MAX_LENGTH:
            flash("Invalid username or password.", "error")
            return render_template("login.html", username=username), 401

        row = get_db().execute(
            "SELECT id, username, password_hash FROM users WHERE LOWER(username) = LOWER(?)",
            (username,),
        ).fetchone()

        stored_hash = row["password_hash"] if row is not None else _DUMMY_PASSWORD_HASH
        password_ok = check_password_hash(stored_hash, password)

        if row is None or not password_ok:
            flash("Invalid username or password.", "error")
            return render_template("login.html", username=username), 401

        session.clear()
        session["user_id"] = row["id"]
        session.permanent = remember

        flash(f"Welcome back, {row['username']}.", "success")
        return redirect(url_for("tasks.dashboard"))

    return render_template("login.html", username="")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Log out the current user via CSRF-protected POST request."""
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
