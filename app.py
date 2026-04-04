import os
import sqlite3 

if not os.path.exists("app.db"):
    conn = sqlite3.connect("app.db")
    conn.close()

import sqlite3
from functools import wraps

from click import confirm
from flask import (Flask, render_template, render_template_string,
                   request, redirect, url_for, session, flash)
from werkzeug.security import generate_password_hash, check_password_hash


from flask import send_from_directory

@app.route('/manifest.json')
def manifest():
    return send_from_directory('.', 'manifest.json')

@app.route('/service-worker.js')
def sw():
    return send_from_directory('.', 'service-worker.js')

# ──────────────────────────────────────────────
# App — single instance
# ──────────────────────────────────────────────

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-in-production")

DATABASE = "app.db"   # one file, two tables


# ──────────────────────────────────────────────
# Database
# ──────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create all tables if they don't exist."""
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                username   TEXT    NOT NULL UNIQUE,
                password   TEXT    NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                text       TEXT    NOT NULL,
                done       INTEGER NOT NULL DEFAULT 0,
                priority   TEXT    NOT NULL DEFAULT 'medium',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()


# ──────────────────────────────────────────────
# Auth decorator
# ──────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to access this page.", "error")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


# ──────────────────────────────────────────────
# Inline HTML templates
# ──────────────────────────────────────────────

BASE_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>{% block title %}App{% endblock %}</title>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      min-height: 100vh; display: flex; align-items: center; justify-content: center;
      background: #0f0f13; font-family: 'Georgia', serif; color: #e8e4dc;
    }
    .card {
      background: #18181f; border: 1px solid #2e2e3a; border-radius: 12px;
      padding: 2.5rem 2.75rem; width: 100%; max-width: 400px;
      box-shadow: 0 8px 40px rgba(0,0,0,0.5);
    }
    h1 { font-size: 1.65rem; font-weight: normal; color: #f0ebe0; margin-bottom: 0.35rem; }
    .subtitle { font-size: 0.85rem; color: #6b6880; margin-bottom: 1.8rem; font-family: monospace; }
    label {
      display: block; font-size: 0.78rem; letter-spacing: 0.08em; text-transform: uppercase;
      color: #8a8699; margin-bottom: 0.45rem; margin-top: 1.1rem; font-family: monospace;
    }
    input[type="text"], input[type="password"] {
      width: 100%; padding: 0.7rem 0.9rem; background: #0f0f13;
      border: 1px solid #2e2e3a; border-radius: 7px; color: #e8e4dc;
      font-size: 0.95rem; font-family: inherit; transition: border-color 0.2s; outline: none;
    }
    input:focus { border-color: #7c6af7; }
    .btn {
      display: block; width: 100%; margin-top: 1.8rem; padding: 0.75rem;
      background: #7c6af7; color: #fff; border: none; border-radius: 7px;
      font-size: 0.95rem; cursor: pointer; font-family: monospace;
      transition: background 0.2s, transform 0.1s;
    }
    .btn:hover  { background: #6b59e6; }
    .btn:active { transform: scale(0.98); }
    .link-row { margin-top: 1.3rem; text-align: center; font-size: 0.83rem; color: #6b6880; }
    .link-row a { color: #9e90f9; text-decoration: none; }
    .link-row a:hover { text-decoration: underline; }
    .flash { padding: 0.6rem 0.85rem; border-radius: 6px; font-size: 0.83rem; margin-bottom: 1.2rem; font-family: monospace; }
    .flash.error   { background: #2a1a1a; border: 1px solid #7a2a2a; color: #f08080; }
    .flash.success { background: #1a2a1e; border: 1px solid #2a6a3a; color: #80d090; }
    .flash.info    { background: #1a1a2a; border: 1px solid #3a3a7a; color: #9090f0; }
    .dashboard-nav {
      display: flex; justify-content: space-between; align-items: center;
      margin-bottom: 1.6rem; padding-bottom: 1.2rem; border-bottom: 1px solid #2e2e3a;
    }
    .tag { font-size: 0.72rem; font-family: monospace; background: #221f3a; color: #9e90f9; padding: 0.22rem 0.65rem; border-radius: 4px; border: 1px solid #3a3560; }
    .info-row { font-size: 0.85rem; color: #6b6880; margin-top: 0.7rem; }
    .info-row span { color: #c0bbd4; }
  </style>
</head>
<body>
  <div class="card">
    {% for cat, msg in get_flashed_messages(with_categories=True) %}
      <div class="flash {{ cat }}">{{ msg }}</div>
    {% endfor %}
    {% block content %}{% endblock %}
  </div>
</body>
</html>
"""

REGISTER_HTML = """
{% extends base %}
{% block title %}Register{% endblock %}
{% block content %}
  <h1>Create account</h1>
  <p class="subtitle">// new_user_registration</p>
  <form method="POST" action="/register">
    <label>Username</label>
    <input type="text" name="username" placeholder="choose a username" required autofocus/>
    <label>Password</label>
    <input type="password" name="password" placeholder="min. 6 characters" required/>
    <label>Confirm password</label>
    <input type="password" name="confirm" placeholder="repeat password" required/>
    <button class="btn" type="submit">Register</button>
  </form>
  <div class="link-row">Already have an account? <a href="/login">Log in</a></div>
{% endblock %}
"""

LOGIN_HTML = """
{% extends base %}
{% block title %}Login{% endblock %}
{% block content %}
  <h1>Welcome back</h1>
  <p class="subtitle">// user_authentication</p>
  <form method="POST" action="/login">
    <label>Username</label>
    <input type="text" name="username" placeholder="your username" required autofocus/>
    <label>Password</label>
    <input type="password" name="password" placeholder="your password" required/>
    <button class="btn" type="submit">Log in</button>
  </form>
  <div class="link-row">No account yet? <a href="/register">Register</a></div>
{% endblock %}
"""

DASHBOARD_HTML = """
{% extends base %}
{% block title %}Dashboard{% endblock %}
{% block content %}
  <div class="dashboard-nav">
    <h1>Dashboard</h1>
    <a href="/logout"><span class="tag">logout →</span></a>
  </div>
  <p class="info-row">Logged in as <span>{{ username }}</span></p>
  <p class="info-row" style="margin-top:0.4rem">Session active &nbsp;<span style="color:#80d090">✓</span></p>
{% endblock %}
"""


def render(template, **kwargs):
    return render_template_string(template, base=BASE_HTML, **kwargs)


# ──────────────────────────────────────────────
# Auth routes
# ──────────────────────────────────────────────

@app.route("/")
def home():
    """Root: redirect to tasks dashboard if logged in, otherwise to login."""
    if "user_id" in session:
        return redirect(url_for("tasks_index"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("tasks_index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm  = request.form.get("confirm", "")

        print("USERNAME:", username)
        print("PASSWORD:", password)
        print("CONFIRM:", confirm)

        if not username or not password:
            flash("Username and password are required.", "error")
            return render_template("register.html")
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
            return render_template("register.html")
        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("register.html")

        try:
            with get_db() as conn:
                conn.execute(
                    "INSERT INTO users (username, password) VALUES (?, ?)",
                    (username, generate_password_hash(password))
                )
                conn.commit()
        except sqlite3.IntegrityError:
            flash("Username already taken. Please choose another.", "error")
            return render_template("register.html")

        flash("Account created! You can now log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("tasks_index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with get_db() as conn:
            user = conn.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()

        if user and check_password_hash(user["password"], password):
            session.clear()
            session["user_id"]  = user["id"]
            session["username"] = user["username"]
            flash(f"Welcome back, {username}!", "success")
            return redirect(url_for("tasks_index"))

        flash("Invalid username or password.", "error")

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    username = session.get("username", "")
    session.clear()
    flash(f"Goodbye, {username}. You've been logged out.", "info")
    return redirect(url_for("login"))


# ──────────────────────────────────────────────
# Task routes  (all protected by @login_required)
# ──────────────────────────────────────────────

@app.route("/tasks")
@login_required
def tasks_index():
    with get_db() as conn:
        tasks = conn.execute(
            "SELECT id, text, done, priority FROM tasks "
            "WHERE user_id = ? ORDER BY id DESC",
            (session["user_id"],)
        ).fetchall()
    
        return render_template("dashboard.html", tasks=tasks, username=session["username"])

@app.route("/add", methods=["POST"])
@login_required
def add():
    text     = request.form.get("task", "").strip()
    priority = request.form.get("priority", "medium")
    if text:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO tasks (user_id, text, priority) VALUES (?, ?, ?)",
                (session["user_id"], text, priority)
            )
            conn.commit()
    return redirect(url_for("tasks_index"))


@app.route("/delete/<int:task_id>")
@login_required
def delete(task_id):
    # user_id check prevents one user from deleting another's tasks
    with get_db() as conn:
        conn.execute(
            "DELETE FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, session["user_id"])
        )
        conn.commit()
    return redirect(url_for("tasks_index"))


@app.route("/toggle/<int:task_id>")
@login_required
def toggle(task_id):
    with get_db() as conn:
        conn.execute(
            "UPDATE tasks SET done = 1 - done WHERE id = ? AND user_id = ?",
            (task_id, session["user_id"])
        )
        conn.commit()
    return redirect(url_for("tasks_index"))


@app.route("/clear-done")
@login_required
def clear_done():
    with get_db() as conn:
        conn.execute(
            "DELETE FROM tasks WHERE done = 1 AND user_id = ?",
            (session["user_id"],)
        )
        conn.commit()
    return redirect(url_for("tasks_index"))
# ──────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────

if __name__ == "__main__":
    init_db()
    print("Database initialised — starting Flask...")
    app.run(host="0.0.0.0", port=10000)

