"""Tasks blueprint: Flow 2.0 dashboard shell and user-isolated tasks/subtasks/history API."""

from __future__ import annotations

import calendar
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any

from flask import Blueprint, g, jsonify, render_template, request

from app.auth import login_required
from app.db import (
    VALID_ACTIVITY_ACTIONS,
    VALID_PRIORITIES,
    VALID_RECURRENCES,
    VALID_TASK_STATUSES,
    get_db,
    log_activity,
    seed_default_categories,
)
from app.extensions import limiter

bp = Blueprint("tasks", __name__)

TITLE_MAX_LENGTH = 200
SUBTASK_TITLE_MAX_LENGTH = 160
NOTES_MAX_LENGTH = 2000
HISTORY_DEFAULT_LIMIT = 100
HISTORY_MAX_LIMIT = 200

VALID_STATUS_FILTERS = ("all", "active", "done", "overdue", "todo", "in_progress")

SORT_SQL: dict[str, str] = {
    "newest": "t.done ASC, t.id DESC",
    "oldest": "t.done ASC, t.id ASC",
    "due_asc": "t.done ASC, CASE WHEN t.due_date IS NULL THEN 1 ELSE 0 END ASC, t.due_date ASC, t.id DESC",
    "due_desc": "t.done ASC, CASE WHEN t.due_date IS NULL THEN 1 ELSE 0 END ASC, t.due_date DESC, t.id DESC",
    "priority_high": (
        "t.done ASC, CASE t.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END ASC, t.id DESC"
    ),
    "priority_low": (
        "t.done ASC, CASE t.priority WHEN 'low' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END ASC, t.id DESC"
    ),
    "title_asc": "t.done ASC, t.title COLLATE NOCASE ASC, t.id DESC",
    "board": "t.sort_order ASC, t.id DESC",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_json_object() -> tuple[dict[str, Any] | None, tuple[Any, int] | None]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, (jsonify({"error": "Request body must be a JSON object."}), 400)
    return payload, None


def _validate_title(raw: Any, max_len: int = TITLE_MAX_LENGTH) -> tuple[str | None, str | None]:
    if not isinstance(raw, str):
        return None, "Task title must be a string."
    title = raw.strip()
    if not title:
        return None, "Task title is required."
    if len(title) > max_len:
        return None, f"Task title must be at most {max_len} characters."
    return title, None


def _validate_priority(raw: Any) -> tuple[str | None, str | None]:
    if not isinstance(raw, str):
        return None, "Priority must be one of: high, medium, low."
    priority = raw.strip().lower()
    if priority not in VALID_PRIORITIES:
        return None, "Priority must be one of: high, medium, low."
    return priority, None


def _validate_due_date(raw: Any) -> tuple[str | None, str | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, str):
        return None, "Due date must be a valid YYYY-MM-DD date or null."
    cleaned = raw.strip()
    if cleaned == "":
        return None, None
    if len(cleaned) != 10:
        return None, "Due date must use YYYY-MM-DD format."
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError:
        return None, "Due date must be a valid calendar date (YYYY-MM-DD)."
    return parsed.isoformat(), None


def _validate_reminder_at(raw: Any) -> tuple[str | None, str | None]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, None
    if not isinstance(raw, str):
        return None, "Reminder must be an ISO datetime string or null."
    cleaned = raw.strip()
    try:
        normalized = cleaned.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None, "Reminder must be a valid ISO datetime."
    return dt.strftime("%Y-%m-%dT%H:%M"), None


def _next_due_date(current_due: str | None, recurrence: str) -> str:
    base = date.fromisoformat(current_due) if current_due else datetime.now(timezone.utc).date()
    if recurrence == "daily":
        return (base + timedelta(days=1)).isoformat()
    if recurrence == "weekly":
        return (base + timedelta(days=7)).isoformat()
    # monthly: preserve day clamped to last day of target month
    month = base.month + 1
    year = base.year + (month - 1) // 12
    month = ((month - 1) % 12) + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day).isoformat()


def _validate_category_id(conn: sqlite3.Connection, user_id: int, raw: Any) -> tuple[int | None, str | None]:
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, bool) or not isinstance(raw, int):
        try:
            raw = int(raw)
        except (TypeError, ValueError):
            return None, "category_id must be an integer or null."
    row = conn.execute(
        "SELECT id FROM categories WHERE id = ? AND user_id = ?",
        (raw, user_id),
    ).fetchone()
    if row is None:
        return None, "Category not found."
    return int(row["id"]), None


def _sync_task_tags(conn: sqlite3.Connection, user_id: int, task_id: int, raw_tag_ids: Any) -> str | None:
    if not isinstance(raw_tag_ids, list):
        return "tag_ids must be a list of tag IDs."
    valid_ids: list[int] = []
    for item in raw_tag_ids:
        if isinstance(item, bool) or not isinstance(item, int):
            return "Each tag ID must be an integer."
        row = conn.execute(
            "SELECT id FROM tags WHERE id = ? AND user_id = ?",
            (item, user_id),
        ).fetchone()
        if row is None:
            return "One or more selected tags were not found."
        if item not in valid_ids:
            valid_ids.append(item)

    conn.execute("DELETE FROM task_tags WHERE task_id = ?", (task_id,))
    conn.executemany(
        "INSERT INTO task_tags (task_id, tag_id) VALUES (?, ?)",
        [(task_id, tid) for tid in valid_ids],
    )
    return None


def _load_task_extras(
    conn: sqlite3.Connection,
    task_ids: list[int],
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]]]:
    if not task_ids:
        return {}, {}

    placeholders = ",".join("?" for _ in task_ids)

    subtasks_map: dict[int, list[dict[str, Any]]] = {tid: [] for tid in task_ids}
    sub_rows = conn.execute(
        f"""
        SELECT id, task_id, title, done, sort_order, created_at
        FROM subtasks
        WHERE task_id IN ({placeholders})
        ORDER BY sort_order ASC, id ASC
        """,
        task_ids,
    ).fetchall()
    for sr in sub_rows:
        subtasks_map[sr["task_id"]].append({
            "id": sr["id"],
            "task_id": sr["task_id"],
            "title": sr["title"],
            "done": bool(sr["done"]),
            "sort_order": sr["sort_order"],
            "created_at": sr["created_at"],
        })

    tags_map: dict[int, list[dict[str, Any]]] = {tid: [] for tid in task_ids}
    tag_rows = conn.execute(
        f"""
        SELECT tt.task_id, tg.id, tg.name, tg.color
        FROM task_tags tt
        JOIN tags tg ON tg.id = tt.tag_id
        WHERE tt.task_id IN ({placeholders})
        ORDER BY tg.name COLLATE NOCASE ASC
        """,
        task_ids,
    ).fetchall()
    for tr in tag_rows:
        tags_map[tr["task_id"]].append({
            "id": tr["id"],
            "name": tr["name"],
            "color": tr["color"],
        })

    return subtasks_map, tags_map


def _serialize_task(
    row: sqlite3.Row,
    today_iso: str,
    subtasks: list[dict[str, Any]] | None = None,
    tags: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    due = row["due_date"]
    done = bool(row["done"])
    sub_list = subtasks if subtasks is not None else []
    tag_list = tags if tags is not None else []
    category = None
    if row["category_id"] is not None and row["category_name"] is not None:
        category = {
            "id": row["category_id"],
            "name": row["category_name"],
            "color": row["category_color"],
        }
    return {
        "id": row["id"],
        "title": row["title"],
        "done": done,
        "status": row["status"],
        "priority": row["priority"],
        "due_date": due,
        "is_overdue": bool(due and not done and due < today_iso),
        "category_id": row["category_id"],
        "category": category,
        "is_favorite": bool(row["is_favorite"]),
        "is_archived": bool(row["is_archived"]),
        "recurrence": row["recurrence"],
        "notes": row["notes"] or "",
        "sort_order": row["sort_order"],
        "reminder_at": row["reminder_at"],
        "subtasks": sub_list,
        "subtask_done": sum(1 for s in sub_list if s["done"]),
        "subtask_total": len(sub_list),
        "tags": tag_list,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
    }


def _fetch_task_row(conn: sqlite3.Connection, task_id: int, user_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT
            t.id, t.title, t.done, t.status, t.priority, t.due_date,
            t.category_id, c.name AS category_name, c.color AS category_color,
            t.is_favorite, t.is_archived, t.recurrence, t.notes, t.sort_order, t.reminder_at,
            t.created_at, t.updated_at, t.completed_at
        FROM tasks t
        LEFT JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
        WHERE t.id = ? AND t.user_id = ?
        """,
        (task_id, user_id),
    ).fetchone()


def _compute_stats(conn: sqlite3.Connection, user_id: int, today_iso: str) -> dict[str, int]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            COALESCE(SUM(CASE WHEN done = 1 THEN 1 ELSE 0 END), 0) AS done,
            COALESCE(SUM(CASE WHEN done = 0 THEN 1 ELSE 0 END), 0) AS active,
            COALESCE(SUM(CASE WHEN done = 0 AND due_date IS NOT NULL AND due_date < ? THEN 1 ELSE 0 END), 0) AS overdue
        FROM tasks
        WHERE user_id = ? AND is_archived = 0
        """,
        (today_iso, user_id),
    ).fetchone()

    total = int(row["total"])
    done = int(row["done"])
    active = int(row["active"])
    overdue = int(row["overdue"])
    rate = round((done / total) * 100) if total else 0
    return {
        "total": total,
        "done": done,
        "active": active,
        "overdue": overdue,
        "completion_rate": rate,
    }


def _compute_history_stats(conn: sqlite3.Connection, user_id: int) -> dict[str, int]:
    stats = {"total": 0}
    for action in VALID_ACTIVITY_ACTIONS:
        stats[action] = 0

    rows = conn.execute(
        """
        SELECT action, COUNT(*) AS cnt
        FROM activity_logs
        WHERE user_id = ?
        GROUP BY action
        """,
        (user_id,),
    ).fetchall()

    for row in rows:
        count = int(row["cnt"])
        stats[row["action"]] = count
        stats["total"] += count
    return stats


def _serialize_activity(row: sqlite3.Row) -> dict[str, Any]:
    details = None
    if row["details"]:
        try:
            details = json.loads(row["details"])
        except json.JSONDecodeError:
            details = None
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "action": row["action"],
        "task_title": row["task_title"],
        "priority": row["priority"],
        "details": details,
        "created_at": row["created_at"],
    }


@bp.route("/tasks")
@login_required
def dashboard():
    """Render the authenticated Flow 2.0 dashboard shell."""
    conn = get_db()
    user_id = g.user["id"]
    seed_default_categories(conn, user_id)
    conn.commit()

    today_iso = _utc_today_iso()
    stats = _compute_stats(conn, user_id, today_iso)
    history_stats = _compute_history_stats(conn, user_id)
    categories = [
        dict(r)
        for r in conn.execute(
            "SELECT id, name, color FROM categories WHERE user_id = ? ORDER BY name COLLATE NOCASE ASC",
            (user_id,),
        ).fetchall()
    ]
    prefs_row = conn.execute(
        "SELECT theme, focus_minutes, short_break_minutes, long_break_minutes, "
        "daily_quote_enabled, animations_enabled FROM user_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    prefs = dict(prefs_row) if prefs_row else {
        "theme": "system",
        "focus_minutes": 25,
        "short_break_minutes": 5,
        "long_break_minutes": 15,
        "daily_quote_enabled": 1,
        "animations_enabled": 1,
    }

    return render_template(
        "dashboard.html",
        user=g.user,
        stats=stats,
        history_count=history_stats["total"],
        categories=categories,
        prefs=prefs,
    )


@bp.route("/api/tasks", methods=["GET"])
@login_required
def list_tasks():
    """List the signed-in user's tasks with rich filtering, search, sorting, and extras."""
    status = request.args.get("status", "all").strip().lower()
    priority = request.args.get("priority", "all").strip().lower()
    search = request.args.get("q", "").strip()
    sort_key = request.args.get("sort", "newest").strip().lower()
    archived_param = request.args.get("archived", "0").strip().lower()
    favorite_only = request.args.get("favorite", "0").strip() == "1"
    today_only = request.args.get("today", "0").strip() == "1"
    category_id_raw = request.args.get("category_id", "").strip()
    tag_id_raw = request.args.get("tag_id", "").strip()

    if status not in VALID_STATUS_FILTERS:
        return jsonify({"error": "Invalid status filter."}), 400
    if priority != "all" and priority not in VALID_PRIORITIES:
        return jsonify({"error": "Invalid priority filter."}), 400
    if sort_key not in SORT_SQL:
        return jsonify({"error": "Invalid sort option."}), 400

    today_iso = _utc_today_iso()
    user_id = g.user["id"]
    clauses = ["t.user_id = ?"]
    params: list[Any] = [user_id]

    if archived_param == "1":
        clauses.append("t.is_archived = 1")
    elif archived_param != "all":
        clauses.append("t.is_archived = 0")

    if status == "active":
        clauses.append("t.done = 0")
    elif status == "done":
        clauses.append("t.done = 1")
    elif status in ("todo", "in_progress"):
        clauses.append("t.status = ?")
        params.append(status)
    elif status == "overdue":
        clauses.append("t.done = 0 AND t.due_date IS NOT NULL AND t.due_date < ?")
        params.append(today_iso)

    if priority != "all":
        clauses.append("t.priority = ?")
        params.append(priority)

    if favorite_only:
        clauses.append("t.is_favorite = 1")

    if today_only:
        clauses.append("t.due_date = ?")
        params.append(today_iso)

    if category_id_raw:
        try:
            clauses.append("t.category_id = ?")
            params.append(int(category_id_raw))
        except ValueError:
            return jsonify({"error": "category_id must be an integer."}), 400

    if tag_id_raw:
        try:
            clauses.append(
                "EXISTS (SELECT 1 FROM task_tags tt WHERE tt.task_id = t.id AND tt.tag_id = ?)"
            )
            params.append(int(tag_id_raw))
        except ValueError:
            return jsonify({"error": "tag_id must be an integer."}), 400

    if search:
        escaped = f"%{_escape_like(search)}%"
        clauses.append(
            "(t.title LIKE ? ESCAPE '\\' COLLATE NOCASE OR COALESCE(t.notes, '') LIKE ? ESCAPE '\\' COLLATE NOCASE)"
        )
        params.extend([escaped, escaped])

    where_sql = " AND ".join(clauses)
    order_sql = SORT_SQL[sort_key]

    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT
            t.id, t.title, t.done, t.status, t.priority, t.due_date,
            t.category_id, c.name AS category_name, c.color AS category_color,
            t.is_favorite, t.is_archived, t.recurrence, t.notes, t.sort_order, t.reminder_at,
            t.created_at, t.updated_at, t.completed_at
        FROM tasks t
        LEFT JOIN categories c ON c.id = t.category_id AND c.user_id = t.user_id
        WHERE {where_sql}
        ORDER BY {order_sql}
        """,
        params,
    ).fetchall()

    task_ids = [int(r["id"]) for r in rows]
    subtasks_map, tags_map = _load_task_extras(conn, task_ids)

    return jsonify({
        "tasks": [
            _serialize_task(r, today_iso, subtasks_map.get(r["id"], []), tags_map.get(r["id"], []))
            for r in rows
        ],
        "stats": _compute_stats(conn, user_id, today_iso),
        "today": today_iso,
    }), 200


@bp.route("/api/tasks", methods=["POST"])
@login_required
@limiter.limit("120 per minute")
def create_task():
    """Create a new task owned by the signed-in user."""
    payload, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    title, title_err = _validate_title(payload.get("title"))
    if title_err:
        return jsonify({"error": title_err}), 400

    priority, pri_err = _validate_priority(payload.get("priority", "medium"))
    if pri_err:
        return jsonify({"error": pri_err}), 400

    due_date, due_err = _validate_due_date(payload.get("due_date"))
    if due_err:
        return jsonify({"error": due_err}), 400

    status_raw = payload.get("status", "todo")
    if not isinstance(status_raw, str) or status_raw not in VALID_TASK_STATUSES:
        return jsonify({"error": "Invalid status value."}), 400
    done = 1 if status_raw == "done" else 0

    recurrence_raw = payload.get("recurrence", "none")
    if not isinstance(recurrence_raw, str) or recurrence_raw not in VALID_RECURRENCES:
        return jsonify({"error": "Invalid recurrence value."}), 400

    is_favorite = payload.get("is_favorite", False)
    if not isinstance(is_favorite, bool):
        return jsonify({"error": "is_favorite must be a boolean."}), 400

    notes_raw = payload.get("notes", "")
    if notes_raw is None:
        notes_raw = ""
    if not isinstance(notes_raw, str) or len(notes_raw) > NOTES_MAX_LENGTH:
        return jsonify({"error": f"Notes must be a string up to {NOTES_MAX_LENGTH} characters."}), 400

    reminder_at, rem_err = _validate_reminder_at(payload.get("reminder_at"))
    if rem_err:
        return jsonify({"error": rem_err}), 400

    conn = get_db()
    user_id = g.user["id"]
    category_id, cat_err = _validate_category_id(conn, user_id, payload.get("category_id"))
    if cat_err:
        return jsonify({"error": cat_err}), 400

    now_iso = _utc_now_iso()
    today_iso = _utc_today_iso()
    completed_at = now_iso if done else None

    cur = conn.execute(
        """
        INSERT INTO tasks (
            user_id, title, done, status, priority, due_date,
            category_id, is_favorite, recurrence, notes, reminder_at,
            created_at, updated_at, completed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id, title, done, status_raw, priority, due_date,
            category_id, 1 if is_favorite else 0, recurrence_raw, notes_raw.strip(), reminder_at,
            now_iso, now_iso, completed_at,
        ),
    )
    task_id = int(cur.lastrowid)

    if "tag_ids" in payload:
        tag_err = _sync_task_tags(conn, user_id, task_id, payload["tag_ids"])
        if tag_err:
            conn.rollback()
            return jsonify({"error": tag_err}), 400

    details = {"due_date": due_date} if due_date else None
    log_activity(
        conn,
        user_id=user_id,
        task_id=task_id,
        action="created",
        task_title=title,
        priority=priority,
        details=details,
    )
    conn.commit()

    row = _fetch_task_row(conn, task_id, user_id)
    sub_map, tag_map = _load_task_extras(conn, [task_id])

    return jsonify({
        "task": _serialize_task(row, today_iso, sub_map.get(task_id, []), tag_map.get(task_id, [])),
        "stats": _compute_stats(conn, user_id, today_iso),
    }), 201


@bp.route("/api/tasks/<int:task_id>", methods=["PATCH"])
@login_required
@limiter.limit("120 per minute")
def update_task(task_id: int):
    """Edit task fields, Kanban status, favorite/archive flags, tags, or completion."""
    payload, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    allowed_fields = {
        "title", "priority", "due_date", "done", "status", "category_id",
        "is_favorite", "is_archived", "recurrence", "notes", "sort_order",
        "reminder_at", "tag_ids",
    }
    unknown = set(payload) - allowed_fields
    if unknown:
        return jsonify({"error": f"Unknown field(s): {', '.join(sorted(unknown))}."}), 400
    if not payload:
        return jsonify({"error": "No fields provided to update."}), 400

    conn = get_db()
    user_id = g.user["id"]
    existing = _fetch_task_row(conn, task_id, user_id)
    if existing is None:
        return jsonify({"error": "Task not found."}), 404

    new_title = existing["title"]
    new_priority = existing["priority"]
    new_due_date = existing["due_date"]
    new_done = int(existing["done"])
    new_status = existing["status"]
    new_category_id = existing["category_id"]
    new_favorite = int(existing["is_favorite"])
    new_archived = int(existing["is_archived"])
    new_recurrence = existing["recurrence"]
    new_notes = existing["notes"] or ""
    new_sort_order = int(existing["sort_order"])
    new_reminder_at = existing["reminder_at"]
    new_completed_at = existing["completed_at"]

    changes: dict[str, dict[str, Any]] = {}
    status_moved = False
    archive_changed: str | None = None
    done_changed = False
    tags_changed = False

    if "title" in payload:
        val, err = _validate_title(payload["title"])
        if err:
            return jsonify({"error": err}), 400
        if val != new_title:
            changes["title"] = {"from": new_title, "to": val}
            new_title = val

    if "priority" in payload:
        val, err = _validate_priority(payload["priority"])
        if err:
            return jsonify({"error": err}), 400
        if val != new_priority:
            changes["priority"] = {"from": new_priority, "to": val}
            new_priority = val

    if "due_date" in payload:
        val, err = _validate_due_date(payload["due_date"])
        if err:
            return jsonify({"error": err}), 400
        if val != new_due_date:
            changes["due_date"] = {"from": new_due_date, "to": val}
            new_due_date = val

    if "category_id" in payload:
        val, err = _validate_category_id(conn, user_id, payload["category_id"])
        if err:
            return jsonify({"error": err}), 400
        if val != new_category_id:
            new_category_id = val
            changes["category_id"] = {"from": existing["category_id"], "to": val}

    if "recurrence" in payload:
        val = payload["recurrence"]
        if not isinstance(val, str) or val not in VALID_RECURRENCES:
            return jsonify({"error": "Invalid recurrence value."}), 400
        if val != new_recurrence:
            changes["recurrence"] = {"from": new_recurrence, "to": val}
            new_recurrence = val

    if "notes" in payload:
        val = "" if payload["notes"] is None else payload["notes"]
        if not isinstance(val, str) or len(val) > NOTES_MAX_LENGTH:
            return jsonify({"error": f"Notes must be a string up to {NOTES_MAX_LENGTH} characters."}), 400
        val = val.strip()
        if val != new_notes:
            new_notes = val
            changes["notes"] = {"from": "updated", "to": "updated"}

    if "reminder_at" in payload:
        val, err = _validate_reminder_at(payload["reminder_at"])
        if err:
            return jsonify({"error": err}), 400
        if val != new_reminder_at:
            changes["reminder_at"] = {"from": new_reminder_at, "to": val}
            new_reminder_at = val

    if "is_favorite" in payload:
        if not isinstance(payload["is_favorite"], bool):
            return jsonify({"error": "is_favorite must be a boolean."}), 400
        new_favorite = 1 if payload["is_favorite"] else 0

    if "is_archived" in payload:
        if not isinstance(payload["is_archived"], bool):
            return jsonify({"error": "is_archived must be a boolean."}), 400
        requested_arch = 1 if payload["is_archived"] else 0
        if requested_arch != new_archived:
            new_archived = requested_arch
            archive_changed = "archived" if new_archived else "restored"

    if "sort_order" in payload:
        val = payload["sort_order"]
        if isinstance(val, bool) or not isinstance(val, int) or val < 0 or val > 100000:
            return jsonify({"error": "sort_order must be a non-negative integer."}), 400
        new_sort_order = val

    now_iso = _utc_now_iso()
    today_iso = _utc_today_iso()

    if "done" in payload:
        if not isinstance(payload["done"], bool):
            return jsonify({"error": "done must be a boolean."}), 400
        requested_done = 1 if payload["done"] else 0
        if requested_done != new_done:
            done_changed = True
            new_done = requested_done
            new_status = "done" if new_done == 1 else "todo"
            new_completed_at = now_iso if new_done == 1 else None

    if "status" in payload:
        val = payload["status"]
        if not isinstance(val, str) or val not in VALID_TASK_STATUSES:
            return jsonify({"error": "Invalid status value."}), 400
        if val != new_status:
            prev_status = new_status
            new_status = val
            status_moved = True
            if val == "done" and new_done == 0:
                new_done = 1
                new_completed_at = now_iso
                done_changed = True
            elif val != "done" and new_done == 1:
                new_done = 0
                new_completed_at = None
                done_changed = True
            if not done_changed:
                changes["status"] = {"from": prev_status, "to": new_status}

    if "tag_ids" in payload:
        tag_err = _sync_task_tags(conn, user_id, task_id, payload["tag_ids"])
        if tag_err:
            conn.rollback()
            return jsonify({"error": tag_err}), 400
        tags_changed = True

    should_update = (
        changes or done_changed or status_moved or archive_changed
        or ("is_favorite" in payload) or ("sort_order" in payload) or tags_changed
    )
    spawned_task_id: int | None = None

    if should_update:
        conn.execute(
            """
            UPDATE tasks
            SET title = ?, priority = ?, due_date = ?, done = ?, status = ?,
                category_id = ?, is_favorite = ?, is_archived = ?, recurrence = ?,
                notes = ?, sort_order = ?, reminder_at = ?, updated_at = ?, completed_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                new_title, new_priority, new_due_date, new_done, new_status,
                new_category_id, new_favorite, new_archived, new_recurrence,
                new_notes, new_sort_order, new_reminder_at, now_iso, new_completed_at,
                task_id, user_id,
            ),
        )

        if changes and not status_moved:
            log_activity(
                conn,
                user_id=user_id,
                task_id=task_id,
                action="updated",
                task_title=new_title,
                priority=new_priority,
                details=changes,
            )
        elif status_moved and not done_changed:
            log_activity(
                conn,
                user_id=user_id,
                task_id=task_id,
                action="moved",
                task_title=new_title,
                priority=new_priority,
                details=changes,
            )

        if done_changed:
            log_activity(
                conn,
                user_id=user_id,
                task_id=task_id,
                action="completed" if new_done == 1 else "reopened",
                task_title=new_title,
                priority=new_priority,
            )
            # Spawn next recurring occurrence automatically on completion
            if new_done == 1 and new_recurrence != "none":
                next_due = _next_due_date(new_due_date, new_recurrence)
                cur = conn.execute(
                    """
                    INSERT INTO tasks (
                        user_id, title, done, status, priority, due_date,
                        category_id, is_favorite, recurrence, notes, created_at, updated_at
                    )
                    VALUES (?, ?, 0, 'todo', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id, new_title, new_priority, next_due,
                        new_category_id, new_favorite, new_recurrence, new_notes,
                        now_iso, now_iso,
                    ),
                )
                spawned_task_id = int(cur.lastrowid)
                # Copy tags to spawned task
                conn.execute(
                    "INSERT INTO task_tags (task_id, tag_id) SELECT ?, tag_id FROM task_tags WHERE task_id = ?",
                    (spawned_task_id, task_id),
                )
                log_activity(
                    conn,
                    user_id=user_id,
                    task_id=spawned_task_id,
                    action="recurring_spawned",
                    task_title=new_title,
                    priority=new_priority,
                    details={"due_date": next_due, "recurrence": new_recurrence},
                )

        if archive_changed:
            log_activity(
                conn,
                user_id=user_id,
                task_id=task_id,
                action=archive_changed,
                task_title=new_title,
                priority=new_priority,
            )

        conn.commit()

    updated = _fetch_task_row(conn, task_id, user_id)
    sub_map, tag_map = _load_task_extras(conn, [task_id])
    resp_body: dict[str, Any] = {
        "task": _serialize_task(updated, today_iso, sub_map.get(task_id, []), tag_map.get(task_id, [])),
        "stats": _compute_stats(conn, user_id, today_iso),
    }
    if spawned_task_id is not None:
        srow = _fetch_task_row(conn, spawned_task_id, user_id)
        ssub, stag = _load_task_extras(conn, [spawned_task_id])
        resp_body["spawned_task"] = _serialize_task(
            srow, today_iso, ssub.get(spawned_task_id, []), stag.get(spawned_task_id, [])
        )
    return jsonify(resp_body), 200


@bp.route("/api/tasks/<int:task_id>", methods=["DELETE"])
@login_required
@limiter.limit("120 per minute")
def delete_task(task_id: int):
    """Delete a task owned by the signed-in user and record activity."""
    conn = get_db()
    user_id = g.user["id"]
    existing = conn.execute(
        "SELECT id, title, priority FROM tasks WHERE id = ? AND user_id = ?",
        (task_id, user_id),
    ).fetchone()

    if existing is None:
        return jsonify({"error": "Task not found."}), 404

    log_activity(
        conn,
        user_id=user_id,
        task_id=task_id,
        action="deleted",
        task_title=existing["title"],
        priority=existing["priority"],
    )
    conn.execute("DELETE FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id))
    conn.commit()

    today_iso = _utc_today_iso()
    return jsonify({
        "deleted_id": task_id,
        "stats": _compute_stats(conn, user_id, today_iso),
    }), 200


@bp.route("/api/tasks/clear-done", methods=["POST"])
@login_required
@limiter.limit("60 per minute")
def clear_done():
    """Delete all completed non-archived tasks for the signed-in user."""
    conn = get_db()
    user_id = g.user["id"]
    cursor = conn.execute(
        "DELETE FROM tasks WHERE user_id = ? AND done = 1 AND is_archived = 0",
        (user_id,),
    )
    cleared_count = int(cursor.rowcount)

    if cleared_count > 0:
        label = "task" if cleared_count == 1 else "tasks"
        log_activity(
            conn,
            user_id=user_id,
            action="cleared_completed",
            task_title=f"Cleared {cleared_count} completed {label}",
            priority="medium",
            details={"count": cleared_count},
        )
    conn.commit()

    today_iso = _utc_today_iso()
    return jsonify({
        "cleared_count": cleared_count,
        "stats": _compute_stats(conn, user_id, today_iso),
    }), 200


# ── Subtasks API ─────────────────────────────────────────

@bp.route("/api/tasks/<int:task_id>/subtasks", methods=["POST"])
@login_required
@limiter.limit("120 per minute")
def create_subtask(task_id: int):
    payload, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    title, err = _validate_title(payload.get("title"), max_len=SUBTASK_TITLE_MAX_LENGTH)
    if err:
        return jsonify({"error": err}), 400

    conn = get_db()
    user_id = g.user["id"]
    parent = conn.execute(
        "SELECT id FROM tasks WHERE id = ? AND user_id = ?",
        (task_id, user_id),
    ).fetchone()
    if parent is None:
        return jsonify({"error": "Task not found."}), 404

    cur = conn.execute(
        "INSERT INTO subtasks (task_id, user_id, title) VALUES (?, ?, ?)",
        (task_id, user_id, title),
    )
    sub_id = int(cur.lastrowid)
    conn.commit()

    row = conn.execute(
        "SELECT id, task_id, title, done, sort_order, created_at FROM subtasks WHERE id = ?",
        (sub_id,),
    ).fetchone()
    return jsonify({
        "subtask": {
            "id": row["id"],
            "task_id": row["task_id"],
            "title": row["title"],
            "done": bool(row["done"]),
            "sort_order": row["sort_order"],
            "created_at": row["created_at"],
        }
    }), 201


@bp.route("/api/subtasks/<int:subtask_id>", methods=["PATCH"])
@login_required
@limiter.limit("120 per minute")
def update_subtask(subtask_id: int):
    payload, err_response = _parse_json_object()
    if err_response is not None:
        return err_response

    conn = get_db()
    user_id = g.user["id"]
    existing = conn.execute(
        "SELECT id, task_id, title, done, sort_order FROM subtasks WHERE id = ? AND user_id = ?",
        (subtask_id, user_id),
    ).fetchone()
    if existing is None:
        return jsonify({"error": "Subtask not found."}), 404

    new_title = existing["title"]
    new_done = int(existing["done"])
    if "title" in payload:
        val, err = _validate_title(payload["title"], max_len=SUBTASK_TITLE_MAX_LENGTH)
        if err:
            return jsonify({"error": err}), 400
        new_title = val
    if "done" in payload:
        if not isinstance(payload["done"], bool):
            return jsonify({"error": "done must be a boolean."}), 400
        new_done = 1 if payload["done"] else 0

    conn.execute(
        "UPDATE subtasks SET title = ?, done = ? WHERE id = ? AND user_id = ?",
        (new_title, new_done, subtask_id, user_id),
    )
    conn.commit()
    return jsonify({
        "subtask": {
            "id": subtask_id,
            "task_id": existing["task_id"],
            "title": new_title,
            "done": bool(new_done),
        }
    }), 200


@bp.route("/api/subtasks/<int:subtask_id>", methods=["DELETE"])
@login_required
@limiter.limit("120 per minute")
def delete_subtask(subtask_id: int):
    conn = get_db()
    user_id = g.user["id"]
    cur = conn.execute(
        "DELETE FROM subtasks WHERE id = ? AND user_id = ?",
        (subtask_id, user_id),
    )
    if cur.rowcount == 0:
        return jsonify({"error": "Subtask not found."}), 404
    conn.commit()
    return jsonify({"deleted_id": subtask_id}), 200


# ── History API ──────────────────────────────────────────

@bp.route("/api/history", methods=["GET"])
@login_required
def list_history():
    """Return the signed-in user's activity history with filtering and search."""
    action = request.args.get("action", "all").strip().lower()
    search = request.args.get("q", "").strip()
    limit_raw = request.args.get("limit", str(HISTORY_DEFAULT_LIMIT)).strip()

    if action != "all" and action not in VALID_ACTIVITY_ACTIONS:
        return jsonify({"error": "Invalid activity action filter."}), 400

    try:
        limit = max(1, min(HISTORY_MAX_LIMIT, int(limit_raw)))
    except ValueError:
        return jsonify({"error": "limit must be an integer."}), 400

    user_id = g.user["id"]
    clauses = ["user_id = ?"]
    params: list[Any] = [user_id]

    if action != "all":
        clauses.append("action = ?")
        params.append(action)

    if search:
        clauses.append("task_title LIKE ? ESCAPE '\\' COLLATE NOCASE")
        params.append(f"%{_escape_like(search)}%")

    where_sql = " AND ".join(clauses)
    params.append(limit)

    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT id, task_id, action, task_title, priority, details, created_at
        FROM activity_logs
        WHERE {where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        params,
    ).fetchall()

    return jsonify({
        "events": [_serialize_activity(r) for r in rows],
        "stats": _compute_history_stats(conn, user_id),
    }), 200


@bp.route("/api/history", methods=["DELETE"])
@login_required
@limiter.limit("30 per minute")
def clear_history():
    """Clear all activity logs owned by the signed-in user."""
    conn = get_db()
    user_id = g.user["id"]
    cursor = conn.execute("DELETE FROM activity_logs WHERE user_id = ?", (user_id,))
    conn.commit()
    return jsonify({"cleared_count": int(cursor.rowcount)}), 200
