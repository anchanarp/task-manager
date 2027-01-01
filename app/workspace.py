"""Workspace blueprint: Flow 2.0 APIs for categories, tags, habits, focus, notes,
mood, preferences, reminders, analytics, global search, and CSV/PDF export."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from typing import Any

from flask import Blueprint, Response, g, jsonify, request
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.auth import login_required
from app.db import (
    IntegrityError,
    VALID_FOCUS_MODES,
    VALID_MOODS,
    VALID_PASTEL_COLORS,
    VALID_THEMES,
    date_prefix_sql,
    get_db,
    seed_default_categories,
)
from app.extensions import limiter

bp = Blueprint("workspace", __name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_json_object() -> tuple[dict[str, Any] | None, tuple[Any, int] | None]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, (jsonify({"error": "Request body must be a JSON object."}), 400)
    return payload, None


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula injection (CWE-1236)."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _compute_habit_streak(log_dates: set[str], today: date) -> int:
    """Compute consecutive-day streak ending today (or yesterday if not done yet today)."""
    cursor = today if today.isoformat() in log_dates else today - timedelta(days=1)
    streak = 0
    while cursor.isoformat() in log_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


# ── Categories API ───────────────────────────────────────

@bp.route("/api/categories", methods=["GET"])
@login_required
def list_categories():
    conn = get_db()
    user_id = g.user["id"]
    seed_default_categories(conn, user_id)
    conn.commit()
    rows = conn.execute(
        """
        SELECT c.id, c.name, c.color, c.created_at,
               COUNT(CASE WHEN t.is_archived = 0 THEN 1 END) AS task_count
        FROM categories c
        LEFT JOIN tasks t ON t.category_id = c.id AND t.user_id = c.user_id
        WHERE c.user_id = ?
        GROUP BY c.id
        ORDER BY LOWER(c.name) ASC
        """,
        (user_id,),
    ).fetchall()
    return jsonify({"categories": [dict(r) for r in rows]}), 200


@bp.route("/api/categories", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
def create_category():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    name = (payload.get("name") or "").strip() if isinstance(payload.get("name"), str) else ""
    color = (payload.get("color") or "lavender").strip().lower()
    if not name or len(name) > 40:
        return jsonify({"error": "Category name must be 1–40 characters."}), 400
    if color not in VALID_PASTEL_COLORS:
        return jsonify({"error": "Invalid pastel color."}), 400

    conn = get_db()
    user_id = g.user["id"]
    try:
        cat_id = conn.insert_returning_id(
            "INSERT INTO categories (user_id, name, color) VALUES (?, ?, ?) RETURNING id",
            (user_id, name, color),
        )
        conn.commit()
    except IntegrityError:
        conn.rollback()
        return jsonify({"error": "A category with that name already exists."}), 409

    row = conn.execute(
        "SELECT id, name, color, created_at FROM categories WHERE id = ?",
        (cat_id,),
    ).fetchone()
    return jsonify({"category": dict(row)}), 201


@bp.route("/api/categories/<int:category_id>", methods=["DELETE"])
@login_required
def delete_category(category_id: int):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM categories WHERE id = ? AND user_id = ?",
        (category_id, g.user["id"]),
    )
    if cur.rowcount == 0:
        return jsonify({"error": "Category not found."}), 404
    conn.commit()
    return jsonify({"deleted_id": category_id}), 200


# ── Tags API ─────────────────────────────────────────────

@bp.route("/api/tags", methods=["GET"])
@login_required
def list_tags():
    rows = get_db().execute(
        "SELECT id, name, color, created_at FROM tags WHERE user_id = ? ORDER BY LOWER(name) ASC",
        (g.user["id"],),
    ).fetchall()
    return jsonify({"tags": [dict(r) for r in rows]}), 200


@bp.route("/api/tags", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
def create_tag():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    name = (payload.get("name") or "").strip() if isinstance(payload.get("name"), str) else ""
    color = (payload.get("color") or "pink").strip().lower()
    if not name or len(name) > 30:
        return jsonify({"error": "Tag name must be 1–30 characters."}), 400
    if color not in VALID_PASTEL_COLORS:
        return jsonify({"error": "Invalid pastel color."}), 400

    conn = get_db()
    try:
        tag_id = conn.insert_returning_id(
            "INSERT INTO tags (user_id, name, color) VALUES (?, ?, ?) RETURNING id",
            (g.user["id"], name, color),
        )
        conn.commit()
    except IntegrityError:
        conn.rollback()
        return jsonify({"error": "A tag with that name already exists."}), 409

    row = conn.execute(
        "SELECT id, name, color, created_at FROM tags WHERE id = ?",
        (tag_id,),
    ).fetchone()
    return jsonify({"tag": dict(row)}), 201


@bp.route("/api/tags/<int:tag_id>", methods=["DELETE"])
@login_required
def delete_tag(tag_id: int):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM tags WHERE id = ? AND user_id = ?",
        (tag_id, g.user["id"]),
    )
    if cur.rowcount == 0:
        return jsonify({"error": "Tag not found."}), 404
    conn.commit()
    return jsonify({"deleted_id": tag_id}), 200


# ── Habits API ───────────────────────────────────────────

@bp.route("/api/habits", methods=["GET"])
@login_required
def list_habits():
    conn = get_db()
    user_id = g.user["id"]
    today = _utc_today()
    today_iso = today.isoformat()
    week_dates = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]

    habits = conn.execute(
        "SELECT id, title, color, created_at FROM habits WHERE user_id = ? AND is_archived = 0 ORDER BY id ASC",
        (user_id,),
    ).fetchall()

    log_rows = conn.execute(
        "SELECT habit_id, log_date FROM habit_logs WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    logs_by_habit: dict[int, set[str]] = {}
    for lr in log_rows:
        logs_by_habit.setdefault(lr["habit_id"], set()).add(lr["log_date"])

    result = []
    for h in habits:
        dates = logs_by_habit.get(h["id"], set())
        result.append({
            "id": h["id"],
            "title": h["title"],
            "color": h["color"],
            "done_today": today_iso in dates,
            "streak": _compute_habit_streak(dates, today),
            "last_7_days": [{"date": d, "done": d in dates} for d in week_dates],
            "total_completions": len(dates),
            "created_at": h["created_at"],
        })
    return jsonify({"habits": result, "today": today_iso}), 200


@bp.route("/api/habits", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
def create_habit():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    title = (payload.get("title") or "").strip() if isinstance(payload.get("title"), str) else ""
    color = (payload.get("color") or "pink").strip().lower()
    if not title or len(title) > 100:
        return jsonify({"error": "Habit title must be 1–100 characters."}), 400
    if color not in VALID_PASTEL_COLORS:
        return jsonify({"error": "Invalid pastel color."}), 400

    conn = get_db()
    habit_id = conn.insert_returning_id(
        "INSERT INTO habits (user_id, title, color) VALUES (?, ?, ?) RETURNING id",
        (g.user["id"], title, color),
    )
    conn.commit()
    return jsonify({
        "habit": {
            "id": habit_id,
            "title": title,
            "color": color,
            "done_today": False,
            "streak": 0,
            "total_completions": 0,
        }
    }), 201


@bp.route("/api/habits/<int:habit_id>/toggle", methods=["POST"])
@login_required
@limiter.limit("120 per minute")
def toggle_habit(habit_id: int):
    payload = request.get_json(silent=True) or {}
    today = _utc_today()
    log_date_raw = payload.get("date") if isinstance(payload, dict) else None
    if log_date_raw:
        try:
            target_date = date.fromisoformat(str(log_date_raw)).isoformat()
        except ValueError:
            return jsonify({"error": "Invalid date format (YYYY-MM-DD)."}), 400
    else:
        target_date = today.isoformat()

    conn = get_db()
    user_id = g.user["id"]
    habit = conn.execute(
        "SELECT id FROM habits WHERE id = ? AND user_id = ?",
        (habit_id, user_id),
    ).fetchone()
    if habit is None:
        return jsonify({"error": "Habit not found."}), 404

    existing = conn.execute(
        "SELECT id FROM habit_logs WHERE habit_id = ? AND log_date = ?",
        (habit_id, target_date),
    ).fetchone()
    if existing:
        conn.execute("DELETE FROM habit_logs WHERE id = ?", (existing["id"],))
        done = False
    else:
        conn.execute(
            "INSERT INTO habit_logs (habit_id, user_id, log_date) VALUES (?, ?, ?)",
            (habit_id, user_id, target_date),
        )
        done = True
    conn.commit()

    all_dates = {
        r["log_date"]
        for r in conn.execute(
            "SELECT log_date FROM habit_logs WHERE habit_id = ? AND user_id = ?",
            (habit_id, user_id),
        ).fetchall()
    }
    return jsonify({
        "habit_id": habit_id,
        "date": target_date,
        "done": done,
        "streak": _compute_habit_streak(all_dates, today),
        "total_completions": len(all_dates),
    }), 200


@bp.route("/api/habits/<int:habit_id>", methods=["DELETE"])
@login_required
def delete_habit(habit_id: int):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM habits WHERE id = ? AND user_id = ?",
        (habit_id, g.user["id"]),
    )
    if cur.rowcount == 0:
        return jsonify({"error": "Habit not found."}), 404
    conn.commit()
    return jsonify({"deleted_id": habit_id}), 200


# ── Focus Timer Sessions API ─────────────────────────────

@bp.route("/api/focus", methods=["GET"])
@login_required
def list_focus_sessions():
    conn = get_db()
    user_id = g.user["id"]
    today_prefix = _utc_today().isoformat()
    week_ago = (_utc_today() - timedelta(days=6)).isoformat()

    rows = conn.execute(
        """
        SELECT fs.id, fs.task_id, t.title AS task_title, fs.mode,
               fs.duration_minutes, fs.completed, fs.started_at, fs.completed_at
        FROM focus_sessions fs
        LEFT JOIN tasks t ON t.id = fs.task_id AND t.user_id = fs.user_id
        WHERE fs.user_id = ?
        ORDER BY fs.started_at DESC, fs.id DESC
        LIMIT 30
        """,
        (user_id,),
    ).fetchall()

    started_day = date_prefix_sql("started_at")
    stats_row = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN mode = 'focus' AND {started_day} = ? THEN duration_minutes ELSE 0 END), 0) AS today_minutes,
            COALESCE(SUM(CASE WHEN mode = 'focus' AND {started_day} >= ? THEN duration_minutes ELSE 0 END), 0) AS week_minutes,
            COALESCE(SUM(CASE WHEN mode = 'focus' THEN 1 ELSE 0 END), 0) AS total_sessions
        FROM focus_sessions
        WHERE user_id = ? AND completed = 1
        """,
        (today_prefix, week_ago, user_id),
    ).fetchone()

    return jsonify({
        "sessions": [dict(r) for r in rows],
        "stats": {
            "today_minutes": int(stats_row["today_minutes"]),
            "week_minutes": int(stats_row["week_minutes"]),
            "total_sessions": int(stats_row["total_sessions"]),
        },
    }), 200


@bp.route("/api/focus", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
def create_focus_session():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    mode = str(payload.get("mode", "focus")).strip().lower()
    if mode not in VALID_FOCUS_MODES:
        return jsonify({"error": "Invalid focus mode."}), 400
    duration = payload.get("duration_minutes", 25)
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1 or duration > 180:
        return jsonify({"error": "duration_minutes must be an integer between 1 and 180."}), 400

    conn = get_db()
    user_id = g.user["id"]
    task_id = payload.get("task_id")
    if task_id is not None:
        if isinstance(task_id, bool) or not isinstance(task_id, int):
            return jsonify({"error": "task_id must be an integer or null."}), 400
        exists = conn.execute(
            "SELECT id FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, user_id),
        ).fetchone()
        if exists is None:
            return jsonify({"error": "Task not found."}), 404

    now_iso = _utc_now_iso()
    session_id = conn.insert_returning_id(
        """
        INSERT INTO focus_sessions (user_id, task_id, mode, duration_minutes, completed, started_at, completed_at)
        VALUES (?, ?, ?, ?, 1, ?, ?)
        RETURNING id
        """,
        (user_id, task_id, mode, duration, now_iso, now_iso),
    )
    conn.commit()
    return jsonify({"id": session_id, "mode": mode, "duration_minutes": duration}), 201


# ── Notes API ────────────────────────────────────────────

@bp.route("/api/notes", methods=["GET"])
@login_required
def list_notes():
    search = request.args.get("q", "").strip()
    user_id = g.user["id"]
    clauses = ["n.user_id = ?"]
    params: list[Any] = [user_id]
    if search:
        esc = f"%{_escape_like(search)}%"
        clauses.append("(LOWER(n.title) LIKE LOWER(?) ESCAPE '\\' OR LOWER(n.content) LIKE LOWER(?) ESCAPE '\\')")
        params.extend([esc, esc])

    rows = get_db().execute(
        f"""
        SELECT n.id, n.title, n.content, n.category_id, c.name AS category_name,
               c.color AS category_color, n.color, n.is_pinned, n.is_favorite,
               n.created_at, n.updated_at
        FROM notes n
        LEFT JOIN categories c ON c.id = n.category_id AND c.user_id = n.user_id
        WHERE {' AND '.join(clauses)}
        ORDER BY n.is_pinned DESC, n.updated_at DESC, n.id DESC
        """,
        params,
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["is_pinned"] = bool(r["is_pinned"])
        item["is_favorite"] = bool(r["is_favorite"])
        result.append(item)
    return jsonify({"notes": result}), 200


@bp.route("/api/notes", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
def create_note():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    title = (payload.get("title") or "").strip() if isinstance(payload.get("title"), str) else ""
    content = (payload.get("content") or "") if isinstance(payload.get("content"), str) else ""
    color = str(payload.get("color", "lavender")).strip().lower()
    if not title or len(title) > 140:
        return jsonify({"error": "Note title must be 1–140 characters."}), 400
    if len(content) > 10000:
        return jsonify({"error": "Note content is too long (max 10,000 characters)."}), 400
    if color not in VALID_PASTEL_COLORS:
        return jsonify({"error": "Invalid pastel color."}), 400

    conn = get_db()
    user_id = g.user["id"]
    now_iso = _utc_now_iso()
    note_id = conn.insert_returning_id(
        """
        INSERT INTO notes (user_id, title, content, color, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        RETURNING id
        """,
        (user_id, title, content, color, now_iso, now_iso),
    )
    conn.commit()
    row = conn.execute(
        "SELECT id, title, content, color, is_pinned, is_favorite, created_at, updated_at FROM notes WHERE id = ?",
        (note_id,),
    ).fetchone()
    note = dict(row)
    note["is_pinned"] = bool(note["is_pinned"])
    note["is_favorite"] = bool(note["is_favorite"])
    return jsonify({"note": note}), 201


@bp.route("/api/notes/<int:note_id>", methods=["PATCH"])
@login_required
@limiter.limit("60 per minute")
def update_note(note_id: int):
    payload, err = _parse_json_object()
    if err is not None:
        return err
    conn = get_db()
    user_id = g.user["id"]
    existing = conn.execute(
        "SELECT * FROM notes WHERE id = ? AND user_id = ?",
        (note_id, user_id),
    ).fetchone()
    if existing is None:
        return jsonify({"error": "Note not found."}), 404

    title = existing["title"]
    content = existing["content"]
    color = existing["color"]
    is_pinned = int(existing["is_pinned"])
    is_favorite = int(existing["is_favorite"])

    if "title" in payload:
        val = (payload["title"] or "").strip() if isinstance(payload["title"], str) else ""
        if not val or len(val) > 140:
            return jsonify({"error": "Note title must be 1–140 characters."}), 400
        title = val
    if "content" in payload:
        if not isinstance(payload["content"], str) or len(payload["content"]) > 10000:
            return jsonify({"error": "Note content must be up to 10,000 characters."}), 400
        content = payload["content"]
    if "color" in payload:
        val = str(payload["color"]).strip().lower()
        if val not in VALID_PASTEL_COLORS:
            return jsonify({"error": "Invalid pastel color."}), 400
        color = val
    if "is_pinned" in payload:
        if not isinstance(payload["is_pinned"], bool):
            return jsonify({"error": "is_pinned must be a boolean."}), 400
        is_pinned = 1 if payload["is_pinned"] else 0
    if "is_favorite" in payload:
        if not isinstance(payload["is_favorite"], bool):
            return jsonify({"error": "is_favorite must be a boolean."}), 400
        is_favorite = 1 if payload["is_favorite"] else 0

    now_iso = _utc_now_iso()
    conn.execute(
        """
        UPDATE notes SET title = ?, content = ?, color = ?, is_pinned = ?, is_favorite = ?, updated_at = ?
        WHERE id = ? AND user_id = ?
        """,
        (title, content, color, is_pinned, is_favorite, now_iso, note_id, user_id),
    )
    conn.commit()
    return jsonify({
        "note": {
            "id": note_id,
            "title": title,
            "content": content,
            "color": color,
            "is_pinned": bool(is_pinned),
            "is_favorite": bool(is_favorite),
            "updated_at": now_iso,
        }
    }), 200


@bp.route("/api/notes/<int:note_id>", methods=["DELETE"])
@login_required
def delete_note(note_id: int):
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM notes WHERE id = ? AND user_id = ?",
        (note_id, g.user["id"]),
    )
    if cur.rowcount == 0:
        return jsonify({"error": "Note not found."}), 404
    conn.commit()
    return jsonify({"deleted_id": note_id}), 200


# ── Daily Mood Tracker API ───────────────────────────────

@bp.route("/api/mood", methods=["GET"])
@login_required
def list_moods():
    today_iso = _utc_today().isoformat()
    rows = get_db().execute(
        "SELECT id, mood_date, mood, note, created_at FROM mood_logs WHERE user_id = ? ORDER BY mood_date DESC LIMIT 14",
        (g.user["id"],),
    ).fetchall()
    logs = [dict(r) for r in rows]
    today_entry = next((m for m in logs if m["mood_date"] == today_iso), None)
    return jsonify({"today": today_entry, "logs": logs}), 200


@bp.route("/api/mood", methods=["PUT"])
@login_required
@limiter.limit("60 per minute")
def upsert_mood():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    mood = str(payload.get("mood", "")).strip().lower()
    note = str(payload.get("note", "")).strip()
    if mood not in VALID_MOODS:
        return jsonify({"error": "Mood must be one of: happy, calm, neutral, tired, stressed."}), 400
    if len(note) > 200:
        return jsonify({"error": "Mood note must be at most 200 characters."}), 400

    today_iso = _utc_today().isoformat()
    conn = get_db()
    conn.execute(
        """
        INSERT INTO mood_logs (user_id, mood_date, mood, note)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, mood_date) DO UPDATE SET mood = excluded.mood, note = excluded.note
        """,
        (g.user["id"], today_iso, mood, note),
    )
    conn.commit()
    return jsonify({"mood_date": today_iso, "mood": mood, "note": note}), 200


# ── User Preferences API ─────────────────────────────────

@bp.route("/api/preferences", methods=["GET"])
@login_required
def get_preferences():
    conn = get_db()
    user_id = g.user["id"]
    seed_default_categories(conn, user_id)
    conn.commit()
    row = conn.execute(
        "SELECT theme, focus_minutes, short_break_minutes, long_break_minutes, "
        "daily_quote_enabled, animations_enabled FROM user_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    prefs = dict(row)
    prefs["daily_quote_enabled"] = bool(prefs["daily_quote_enabled"])
    prefs["animations_enabled"] = bool(prefs["animations_enabled"])
    return jsonify({"preferences": prefs}), 200


@bp.route("/api/preferences", methods=["PATCH"])
@login_required
@limiter.limit("60 per minute")
def update_preferences():
    payload, err = _parse_json_object()
    if err is not None:
        return err
    conn = get_db()
    user_id = g.user["id"]
    seed_default_categories(conn, user_id)
    row = conn.execute(
        "SELECT * FROM user_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()

    theme = row["theme"]
    focus_m = int(row["focus_minutes"])
    short_m = int(row["short_break_minutes"])
    long_m = int(row["long_break_minutes"])
    quote_on = int(row["daily_quote_enabled"])
    anim_on = int(row["animations_enabled"])

    if "theme" in payload:
        val = str(payload["theme"]).strip().lower()
        if val not in VALID_THEMES:
            return jsonify({"error": "theme must be system, light, or dark."}), 400
        theme = val
    for key, bounds in (("focus_minutes", (5, 120)), ("short_break_minutes", (1, 30)), ("long_break_minutes", (5, 60))):
        if key in payload:
            val = payload[key]
            if isinstance(val, bool) or not isinstance(val, int) or not (bounds[0] <= val <= bounds[1]):
                return jsonify({"error": f"{key} must be between {bounds[0]} and {bounds[1]}."}), 400
            if key == "focus_minutes":
                focus_m = val
            elif key == "short_break_minutes":
                short_m = val
            else:
                long_m = val
    if "daily_quote_enabled" in payload:
        if not isinstance(payload["daily_quote_enabled"], bool):
            return jsonify({"error": "daily_quote_enabled must be a boolean."}), 400
        quote_on = 1 if payload["daily_quote_enabled"] else 0
    if "animations_enabled" in payload:
        if not isinstance(payload["animations_enabled"], bool):
            return jsonify({"error": "animations_enabled must be a boolean."}), 400
        anim_on = 1 if payload["animations_enabled"] else 0

    conn.execute(
        """
        UPDATE user_preferences
        SET theme = ?, focus_minutes = ?, short_break_minutes = ?, long_break_minutes = ?,
            daily_quote_enabled = ?, animations_enabled = ?, updated_at = ?
        WHERE user_id = ?
        """,
        (theme, focus_m, short_m, long_m, quote_on, anim_on, _utc_now_iso(), user_id),
    )
    conn.commit()
    return jsonify({
        "preferences": {
            "theme": theme,
            "focus_minutes": focus_m,
            "short_break_minutes": short_m,
            "long_break_minutes": long_m,
            "daily_quote_enabled": bool(quote_on),
            "animations_enabled": bool(anim_on),
        }
    }), 200


# ── Reminders, Analytics & Global Search ─────────────────

@bp.route("/api/reminders", methods=["GET"])
@login_required
def list_reminders():
    today_iso = _utc_today().isoformat()
    tomorrow_iso = (_utc_today() + timedelta(days=1)).isoformat()
    conn = get_db()
    rows = conn.execute(
        """
        SELECT id, title, priority, due_date, reminder_at
        FROM tasks
        WHERE user_id = ? AND is_archived = 0 AND done = 0
          AND (
            (due_date IS NOT NULL AND due_date <= ?)
            OR (reminder_at IS NOT NULL AND reminder_at != '')
          )
        ORDER BY CASE WHEN due_date IS NOT NULL THEN due_date ELSE '9999-99-99' END ASC, id DESC
        LIMIT 20
        """,
        (g.user["id"], tomorrow_iso),
    ).fetchall()

    items = []
    for r in rows:
        kind = "overdue" if (r["due_date"] and r["due_date"] < today_iso) else (
            "today" if r["due_date"] == today_iso else "upcoming"
        )
        items.append({
            "id": r["id"],
            "title": r["title"],
            "priority": r["priority"],
            "due_date": r["due_date"],
            "reminder_at": r["reminder_at"],
            "kind": kind,
        })
    return jsonify({"reminders": items, "count": len(items)}), 200


@bp.route("/api/analytics", methods=["GET"])
@login_required
def get_analytics():
    conn = get_db()
    user_id = g.user["id"]
    today = _utc_today()
    monday = today - timedelta(days=today.weekday())
    week_days = [monday + timedelta(days=i) for i in range(7)]
    week_labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    completed_day = date_prefix_sql("completed_at")
    completed_rows = conn.execute(
        f"""
        SELECT {completed_day} AS day, COUNT(*) AS cnt
        FROM tasks
        WHERE user_id = ? AND completed_at IS NOT NULL AND {completed_day} >= ?
        GROUP BY {completed_day}
        """,
        (user_id, monday.isoformat()),
    ).fetchall()
    completed_by_day = {r["day"]: int(r["cnt"]) for r in completed_rows}

    started_day = date_prefix_sql("started_at")
    focus_rows = conn.execute(
        f"""
        SELECT {started_day} AS day, SUM(duration_minutes) AS mins
        FROM focus_sessions
        WHERE user_id = ? AND mode = 'focus' AND completed = 1 AND {started_day} >= ?
        GROUP BY {started_day}
        """,
        (user_id, monday.isoformat()),
    ).fetchall()
    focus_by_day = {r["day"]: int(r["mins"] or 0) for r in focus_rows}

    weekly = [
        {
            "label": week_labels[i],
            "date": d.isoformat(),
            "completed": completed_by_day.get(d.isoformat(), 0),
            "focus_minutes": focus_by_day.get(d.isoformat(), 0),
        }
        for i, d in enumerate(week_days)
    ]

    cat_rows = conn.execute(
        """
        SELECT COALESCE(c.name, 'Uncategorized') AS name,
               COALESCE(c.color, 'lavender') AS color,
               COUNT(*) AS total,
               SUM(CASE WHEN t.done = 1 THEN 1 ELSE 0 END) AS done
        FROM tasks t
        LEFT JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
        WHERE t.user_id = ? AND t.is_archived = 0
        GROUP BY COALESCE(c.name, 'Uncategorized'), COALESCE(c.color, 'lavender')
        ORDER BY total DESC
        """,
        (user_id,),
    ).fetchall()

    pri_rows = conn.execute(
        """
        SELECT priority, COUNT(*) AS cnt
        FROM tasks
        WHERE user_id = ? AND is_archived = 0
        GROUP BY priority
        """,
        (user_id,),
    ).fetchall()
    priority_breakdown = {"high": 0, "medium": 0, "low": 0}
    for pr in pri_rows:
        priority_breakdown[pr["priority"]] = int(pr["cnt"])

    upcoming_rows = conn.execute(
        """
        SELECT id, title, priority, due_date
        FROM tasks
        WHERE user_id = ? AND is_archived = 0 AND done = 0
          AND due_date IS NOT NULL AND due_date >= ?
        ORDER BY due_date ASC, id DESC
        LIMIT 5
        """,
        (user_id, today.isoformat()),
    ).fetchall()

    return jsonify({
        "weekly": weekly,
        "categories": [dict(r) for r in cat_rows],
        "priorities": priority_breakdown,
        "upcoming": [dict(r) for r in upcoming_rows],
        "total_focus_minutes_week": sum(focus_by_day.values()),
    }), 200


@bp.route("/api/search", methods=["GET"])
@login_required
def global_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"tasks": [], "notes": [], "habits": [], "tags": []}), 200

    conn = get_db()
    user_id = g.user["id"]
    esc = f"%{_escape_like(q)}%"

    tasks = conn.execute(
        """
        SELECT id, title, status, priority, due_date, done
        FROM tasks
        WHERE user_id = ? AND is_archived = 0
          AND (LOWER(title) LIKE LOWER(?) ESCAPE '\\' OR LOWER(COALESCE(notes, '')) LIKE LOWER(?) ESCAPE '\\')
        ORDER BY done ASC, id DESC
        LIMIT 8
        """,
        (user_id, esc, esc),
    ).fetchall()

    notes = conn.execute(
        """
        SELECT id, title, color
        FROM notes
        WHERE user_id = ? AND (LOWER(title) LIKE LOWER(?) ESCAPE '\\' OR LOWER(content) LIKE LOWER(?) ESCAPE '\\')
        ORDER BY updated_at DESC
        LIMIT 6
        """,
        (user_id, esc, esc),
    ).fetchall()

    habits = conn.execute(
        "SELECT id, title, color FROM habits WHERE user_id = ? AND is_archived = 0 AND LOWER(title) LIKE LOWER(?) ESCAPE '\\' LIMIT 5",
        (user_id, esc),
    ).fetchall()

    tags = conn.execute(
        "SELECT id, name, color FROM tags WHERE user_id = ? AND LOWER(name) LIKE LOWER(?) ESCAPE '\\' LIMIT 5",
        (user_id, esc),
    ).fetchall()

    return jsonify({
        "tasks": [dict(r) for r in tasks],
        "notes": [dict(r) for r in notes],
        "habits": [dict(r) for r in habits],
        "tags": [dict(r) for r in tags],
    }), 200


# ── CSV & PDF Exports ────────────────────────────────────

@bp.route("/api/export/csv", methods=["GET"])
@login_required
def export_csv():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT t.title, t.status, t.priority, COALESCE(c.name, '') AS category,
               COALESCE(t.due_date, '') AS due_date, t.recurrence,
               CASE WHEN t.is_favorite = 1 THEN 'yes' ELSE 'no' END AS favorite,
               CASE WHEN t.is_archived = 1 THEN 'yes' ELSE 'no' END AS archived,
               t.created_at, COALESCE(t.completed_at, '') AS completed_at
        FROM tasks t
        LEFT JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
        WHERE t.user_id = ?
        ORDER BY t.id DESC
        """,
        (g.user["id"],),
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Title", "Status", "Priority", "Category", "Due Date", "Recurrence", "Favorite", "Archived", "Created At", "Completed At"])
    for r in rows:
        writer.writerow([_csv_safe(r[col]) for col in r.keys()])

    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="flow-tasks-export.csv"',
            "Cache-Control": "no-store",
        },
    )


@bp.route("/api/export/pdf", methods=["GET"])
@login_required
def export_pdf():
    conn = get_db()
    user_id = g.user["id"]
    today_iso = _utc_today().isoformat()

    rows = conn.execute(
        """
        SELECT t.title, t.status, t.priority, COALESCE(c.name, '—') AS category,
               COALESCE(t.due_date, '—') AS due_date
        FROM tasks t
        LEFT JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
        WHERE t.user_id = ? AND t.is_archived = 0
        ORDER BY t.done ASC, CASE t.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END ASC, t.id DESC
        LIMIT 200
        """,
        (user_id,),
    ).fetchall()

    total = len(rows)
    done = sum(1 for r in rows if r["status"] == "done")
    rate = round((done / total) * 100) if total else 0

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.6 * inch, bottomMargin=0.6 * inch)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "FlowTitle",
        parent=styles["Title"],
        textColor=colors.HexColor("#7e22ce"),
        fontSize=20,
        spaceAfter=6,
    )
    sub_style = ParagraphStyle(
        "FlowSub",
        parent=styles["Normal"],
        textColor=colors.HexColor("#6b5086"),
        fontSize=10,
        spaceAfter=14,
    )

    story = [
        Paragraph("Flow 2.0 — Productivity Report", title_style),
        Paragraph(
            f"Prepared for {g.user['username']} · {today_iso} · "
            f"Total: {total} | Completed: {done} ({rate}%)",
            sub_style,
        ),
        Spacer(1, 8),
    ]

    table_data = [["Title", "Status", "Priority", "Category", "Due Date"]]
    for r in rows:
        safe_title = str(r["title"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        table_data.append([
            Paragraph(safe_title, styles["Normal"]),
            r["status"].replace("_", " ").title(),
            r["priority"].title(),
            r["category"],
            r["due_date"],
        ])

    if len(table_data) == 1:
        table_data.append(["No active tasks yet", "—", "—", "—", "—"])

    tbl = Table(table_data, colWidths=[3.0 * inch, 0.95 * inch, 0.85 * inch, 1.05 * inch, 1.0 * inch], repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3e8ff")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#4c1d95")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fdf2f8")]),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e9d5ff")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(tbl)
    doc.build(story)

    return Response(
        buf.getvalue(),
        mimetype="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="flow-productivity-report.pdf"',
            "Cache-Control": "no-store",
        },
    )
