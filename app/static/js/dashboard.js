/* ═══════════════════════════════════════════════════
   FLOW 2.0 — COMPLETE DASHBOARD CLIENT
   100% SQLite API-backed with CSRF headers.
   Safe DOM construction (no innerHTML for user content).
   Zero task/history data stored in localStorage.
   ═══════════════════════════════════════════════════ */
(function () {
  "use strict";

  var appShell = document.getElementById("appShell");
  if (!appShell) return;

  var USERNAME = appShell.dataset.username || "";
  var SPRITE = appShell.dataset.sprite || "/static/icons/lucide-sprite.svg";
  var EMPTY_CAT_SRC = appShell.dataset.emptyCat || "/static/images/empty_cat.png";
  var CSRF_TOKEN = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  var RING_CIRCUMFERENCE = 314.16;

  var DAILY_QUOTES = [
    ["Small consistent actions lead to big results.", "Flow 2.0 Daily Note"],
    ["Progress feels sweeter when you take it one task at a time.", "Flow 2.0 Daily Note"],
    ["Rest is part of productivity. Breathe, hydrate, and focus.", "Flow 2.0 Daily Note"],
    ["A calm plan beats a rushed sprint every single day.", "Flow 2.0 Daily Note"],
    ["Celebrate every tiny checkmark — momentum loves kindness.", "Flow 2.0 Daily Note"],
  ];

  var ACTION_META = {
    created:           { label: "Created",           symbol: "+" },
    updated:           { label: "Updated",           symbol: "✎" },
    completed:         { label: "Completed",         symbol: "✓" },
    reopened:          { label: "Reopened",          symbol: "↺" },
    moved:             { label: "Moved",             symbol: "→" },
    deleted:           { label: "Deleted",           symbol: "×" },
    cleared_completed: { label: "Cleared completed", symbol: "⌫" },
    archived:          { label: "Archived",          symbol: "▣" },
    restored:          { label: "Restored",          symbol: "↩" },
    recurring_spawned: { label: "Next repeat",       symbol: "⟳" },
  };

  var MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
  ];
  var SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  var state = {
    activeView: "overview",
    today: "",
    tasks: [],
    allTasks: [],
    categories: [],
    tags: [],
    habits: [],
    notes: [],
    activityEvents: [],
    prefs: {
      theme: appShell.dataset.prefTheme || "system",
      focus_minutes: Number(appShell.dataset.focusMinutes || 25),
      short_break_minutes: Number(appShell.dataset.shortBreak || 5),
      long_break_minutes: Number(appShell.dataset.longBreak || 15),
      daily_quote_enabled: appShell.dataset.quoteEnabled !== "0",
      animations_enabled: appShell.dataset.animationsEnabled !== "0",
    },
    status: "all",
    priority: "all",
    categoryFilter: "",
    favoriteOnly: false,
    archivedOnly: false,
    search: "",
    sort: "newest",
    historyAction: "all",
    historySearch: "",
    notesSearch: "",
    calYear: new Date().getFullYear(),
    calMonth: new Date().getMonth(),
    selectedDate: "",
    editingTaskId: null,
    editingNoteId: null,
    selectedMood: "",
    pendingConfirm: null,
    dragTaskId: null,
    timer: {
      mode: "focus",
      totalSec: Number(appShell.dataset.focusMinutes || 25) * 60,
      remainingSec: Number(appShell.dataset.focusMinutes || 25) * 60,
      running: false,
      intervalId: null,
    },
  };

  /* ── Helpers ── */
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function iconSvg(symbolId, extraClass) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", "icon" + (extraClass ? " " + extraClass : ""));
    svg.setAttribute("aria-hidden", "true");
    var use = document.createElementNS(ns, "use");
    use.setAttribute("href", SPRITE + "#" + symbolId);
    svg.appendChild(use);
    return svg;
  }

  function toast(kind, msg) {
    var container = document.getElementById("toastContainer");
    var t = el("div", "toast");
    t.setAttribute("role", kind === "error" ? "alert" : "status");
    t.appendChild(el("span", "toast-dot " + kind));
    t.appendChild(el("span", "", msg));
    container.appendChild(t);
    setTimeout(function () { t.remove(); }, 3000);
  }

  function celebrateAt(anchorEl) {
    if (!state.prefs.animations_enabled) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    var rect = anchorEl ? anchorEl.getBoundingClientRect() : { left: window.innerWidth / 2, top: 120, width: 0, height: 0 };
    var glyphs = ["✨", "💖", "🌸", "⭐"];
    for (var i = 0; i < 4; i++) {
      var span = el("span", "celebrate-burst", glyphs[i % glyphs.length]);
      span.style.left = Math.round(rect.left + rect.width / 2 + (i - 1.5) * 18) + "px";
      span.style.top = Math.round(rect.top - 4) + "px";
      document.body.appendChild(span);
      setTimeout((function (node) { return function () { node.remove(); }; })(span), 900);
    }
  }

  function emptyState(title, subtitle) {
    var box = el("div", "empty-state");
    var img = document.createElement("img");
    img.src = EMPTY_CAT_SRC;
    img.alt = "Sleeping cat illustration";
    box.appendChild(img);
    box.appendChild(el("h3", "", title));
    box.appendChild(el("p", "", subtitle));
    return box;
  }

  function api(url, options) {
    var opts = Object.assign({ credentials: "same-origin" }, options || {});
    opts.headers = Object.assign({ Accept: "application/json" }, opts.headers || {});
    var method = (opts.method || "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD") {
      opts.headers["X-CSRFToken"] = CSRF_TOKEN;
      if (opts.body && !opts.headers["Content-Type"]) {
        opts.headers["Content-Type"] = "application/json";
      }
    }
    return fetch(url, opts).then(function (resp) {
      if (resp.status === 401) {
        window.location.href = "/login";
        return Promise.reject(new Error("Please sign in again."));
      }
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok) throw new Error(data.error || "Request failed (" + resp.status + ").");
        return data;
      });
    });
  }

  function formatShortDate(iso) {
    if (!iso) return "";
    var p = iso.split("-");
    return Number(p[2]) + " " + SHORT_MONTHS[Number(p[1]) - 1];
  }

  function isoDateFromParts(y, m, d) {
    return y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0");
  }

  /* ── Greeting & daily quote ── */
  function updateGreeting(activeCount) {
    var hr = new Date().getHours();
    var period = hr < 12 ? "Good Morning" : (hr < 17 ? "Good Afternoon" : "Good Evening");
    document.getElementById("heroGreeting").textContent = period + ", " + USERNAME + "! 💜";
    var plural = activeCount === 1 ? "task" : "tasks";
    document.getElementById("heroSub").textContent = activeCount > 0
      ? "You have " + activeCount + " active " + plural + ". Let's make it cozy and productive!"
      : "You're all caught up! Enjoy a calm break or plan something new.";

    var quoteIdx = new Date().getDate() % DAILY_QUOTES.length;
    document.getElementById("quoteText").textContent = '"' + DAILY_QUOTES[quoteIdx][0] + '"';
    document.getElementById("quoteAuthor").textContent = "— " + DAILY_QUOTES[quoteIdx][1];
    document.getElementById("quoteCard").hidden = !state.prefs.daily_quote_enabled;
  }

  /* ── Navigation & mobile drawer ── */
  function closeSidebar() {
    document.getElementById("sidebar").classList.remove("is-open");
    document.getElementById("sidebarBackdrop").classList.remove("is-open");
    document.getElementById("menuBtn").setAttribute("aria-expanded", "false");
  }

  function switchView(viewName) {
    state.activeView = viewName;
    document.querySelectorAll(".view-pane").forEach(function (pane) {
      pane.hidden = pane.id !== "view-" + viewName;
    });
    document.querySelectorAll(".sidebar-link").forEach(function (btn) {
      if (btn.dataset.view === viewName) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });
    closeSidebar();
    closeDropdowns();

    if (viewName === "overview") refreshOverview();
    else if (viewName === "tasks") loadTasks();
    else if (viewName === "board") loadAllTasks().then(renderBoard);
    else if (viewName === "calendar") loadAllTasks().then(renderFullCalendar);
    else if (viewName === "habits") loadHabits();
    else if (viewName === "focus") { loadAllTasks().then(populateFocusTaskSelect); loadFocusSessions(); }
    else if (viewName === "analytics") { loadAnalytics(); loadMood(); }
    else if (viewName === "notes") loadNotes();
    else if (viewName === "history") loadHistory();
    else if (viewName === "settings") { loadCategories(); loadTags(); syncPrefsForm(); }
  }

  document.getElementById("sidebarNav").addEventListener("click", function (e) {
    var btn = e.target.closest("button[data-view]");
    if (btn) switchView(btn.dataset.view);
  });

  document.querySelectorAll("[data-goto]").forEach(function (btn) {
    btn.addEventListener("click", function () { switchView(btn.dataset.goto); });
  });

  document.getElementById("menuBtn").addEventListener("click", function () {
    var open = document.getElementById("sidebar").classList.toggle("is-open");
    document.getElementById("sidebarBackdrop").classList.toggle("is-open", open);
    this.setAttribute("aria-expanded", String(open));
  });
  document.getElementById("sidebarBackdrop").addEventListener("click", closeSidebar);

  /* ── Dropdowns (Reminders & User menu) ── */
  function closeDropdowns() {
    document.getElementById("remindersPanel").hidden = true;
    document.getElementById("userMenuPanel").hidden = true;
    document.getElementById("remindersBtn").setAttribute("aria-expanded", "false");
    document.getElementById("userMenuBtn").setAttribute("aria-expanded", "false");
  }

  document.getElementById("remindersBtn").addEventListener("click", function (e) {
    e.stopPropagation();
    var panel = document.getElementById("remindersPanel");
    var willOpen = panel.hidden;
    closeDropdowns();
    panel.hidden = !willOpen;
    this.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) loadReminders();
  });

  document.getElementById("userMenuBtn").addEventListener("click", function (e) {
    e.stopPropagation();
    var panel = document.getElementById("userMenuPanel");
    var willOpen = panel.hidden;
    closeDropdowns();
    panel.hidden = !willOpen;
    this.setAttribute("aria-expanded", String(willOpen));
  });

  document.getElementById("menuGoSettings").addEventListener("click", function () { switchView("settings"); });
  document.addEventListener("click", function (e) {
    if (!e.target.closest(".popover-wrap")) closeDropdowns();
  });

  /* ── Light dismiss fallback for <dialog closedby="any"> ── */
  var dialogs = [
    document.getElementById("editDialog"),
    document.getElementById("noteDialog"),
    document.getElementById("searchDialog"),
    document.getElementById("confirmDialog"),
  ];
  if (typeof HTMLDialogElement !== "undefined" && !("closedBy" in HTMLDialogElement.prototype)) {
    dialogs.forEach(function (dlg) {
      if (!dlg) return;
      var downOut = false;
      function outside(ev) {
        var r = dlg.getBoundingClientRect();
        return ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom;
      }
      dlg.addEventListener("pointerdown", function (ev) { downOut = outside(ev); });
      dlg.addEventListener("pointerup", function (ev) { if (downOut && outside(ev)) dlg.close(); });
    });
  }

  /* ── Update KPI Stats ── */
  function updateStats(stats) {
    if (!stats) return;
    document.getElementById("stTotal").textContent = String(stats.total);
    document.getElementById("stDone").textContent = String(stats.done);
    document.getElementById("stActive").textContent = String(stats.active);
    document.getElementById("stOverdue").textContent = String(stats.overdue);
    document.getElementById("navActiveBadge").textContent = String(stats.active);
    document.getElementById("progressPct").textContent = stats.completion_rate + "%";
    document.getElementById("progressBar").value = stats.completion_rate;
    updateGreeting(stats.active);
  }

  /* ── Loaders ── */
  function loadAllTasks() {
    return api("/api/tasks?sort=board").then(function (data) {
      state.allTasks = data.tasks || [];
      state.today = data.today || state.today;
      if (!state.selectedDate) state.selectedDate = state.today || isoDateFromParts(state.calYear, state.calMonth, new Date().getDate());
      updateStats(data.stats);
      return state.allTasks;
    });
  }

  function loadTasks() {
    var params = new URLSearchParams({
      status: state.status,
      priority: state.priority,
      sort: state.sort,
      archived: state.archivedOnly ? "1" : "0",
    });
    if (state.search) params.set("q", state.search);
    if (state.categoryFilter) params.set("category_id", state.categoryFilter);
    if (state.favoriteOnly) params.set("favorite", "1");

    return api("/api/tasks?" + params.toString())
      .then(function (data) {
        state.tasks = data.tasks || [];
        state.today = data.today || state.today;
        updateStats(data.stats);
        renderTasksList();
      })
      .catch(function (err) { toast("error", err.message); });
  }

  function loadCategories() {
    return api("/api/categories").then(function (data) {
      state.categories = data.categories || [];
      populateCategorySelects();
      renderSettingsCategories();
    }).catch(function () {});
  }

  function loadTags() {
    return api("/api/tags").then(function (data) {
      state.tags = data.tags || [];
      renderSettingsTags();
    }).catch(function () {});
  }

  function populateCategorySelects() {
    ["quickTaskCategory", "categoryFilter", "editCategory"].forEach(function (id) {
      var sel = document.getElementById(id);
      if (!sel) return;
      var prev = sel.value;
      sel.textContent = "";
      sel.appendChild(new Option(id === "categoryFilter" ? "All categories" : "No category", ""));
      state.categories.forEach(function (cat) {
        sel.appendChild(new Option(cat.name, String(cat.id)));
      });
      sel.value = prev;
    });
  }

  function loadReminders() {
    return api("/api/reminders").then(function (data) {
      var items = data.reminders || [];
      document.getElementById("notifDot").hidden = items.length === 0;
      var list = document.getElementById("remindersList");
      list.textContent = "";
      if (!items.length) {
        list.appendChild(el("div", "dropdown-item", "No upcoming reminders right now. You're all set!"));
        return;
      }
      items.forEach(function (item) {
        var row = el("div", "dropdown-item");
        var top = el("strong", "", item.title);
        var meta = el("span", "pill " + (item.kind === "overdue" ? "pill-danger" : (item.kind === "today" ? "pill-pink" : "pill-lavender")),
          item.kind === "overdue" ? "Overdue · " + formatShortDate(item.due_date) : (item.due_date ? "Due " + formatShortDate(item.due_date) : "Reminder set"));
        row.appendChild(top);
        row.appendChild(meta);
        list.appendChild(row);
      });
    }).catch(function () {});
  }

  function loadHabits() {
    return api("/api/habits").then(function (data) {
      state.habits = data.habits || [];
      renderMiniHabits();
      renderFullHabits();
    }).catch(function () {});
  }

  function loadNotes() {
    var qs = state.notesSearch ? "?q=" + encodeURIComponent(state.notesSearch) : "";
    return api("/api/notes" + qs).then(function (data) {
      state.notes = data.notes || [];
      renderNotes();
    }).catch(function (err) { toast("error", err.message); });
  }

  function loadHistory() {
    var params = new URLSearchParams({ action: state.historyAction, limit: "150" });
    if (state.historySearch) params.set("q", state.historySearch);
    return api("/api/history?" + params.toString()).then(function (data) {
      state.activityEvents = data.events || [];
      var s = data.stats || {};
      document.getElementById("hsTotal").textContent = String(s.total || 0);
      document.getElementById("hsCreated").textContent = String(s.created || 0);
      document.getElementById("hsCompleted").textContent = String(s.completed || 0);
      document.getElementById("hsDeleted").textContent = String((s.deleted || 0) + (s.cleared_completed || 0));
      document.getElementById("histBadge").textContent = String(s.total || 0);
      renderHistory();
    }).catch(function (err) { toast("error", err.message); });
  }

  function refreshHistoryBadge() {
    return api("/api/history?limit=1").then(function (data) {
      document.getElementById("histBadge").textContent = String((data.stats && data.stats.total) || 0);
    }).catch(function () {});
  }

  function loadAnalytics() {
    return api("/api/analytics").then(function (data) {
      renderBarChart("weeklyChartOverview", data.weekly || []);
      renderBarChart("weeklyChartAnalytics", data.weekly || []);
      renderCategoryBreakdown(data.categories || []);
      renderPriorityBreakdown(data.priorities || {}, data.total_focus_minutes_week || 0);
      renderUpcoming(data.upcoming || []);
    }).catch(function () {});
  }

  function loadFocusSessions() {
    return api("/api/focus").then(function (data) {
      var stats = data.stats || {};
      document.getElementById("focusTodayMin").textContent = (stats.today_minutes || 0) + "m";
      document.getElementById("focusWeekMin").textContent = (stats.week_minutes || 0) + "m";
      var list = document.getElementById("focusSessionList");
      list.textContent = "";
      var sessions = data.sessions || [];
      if (!sessions.length) {
        list.appendChild(el("p", "page-subtitle", "Complete a Pomodoro session to see it logged here."));
        return;
      }
      sessions.slice(0, 8).forEach(function (s) {
        var row = el("div", "task-row");
        var body = el("div", "task-row-body");
        body.appendChild(el("div", "task-row-title", s.task_title || "General focus"));
        body.appendChild(el("span", "pill pill-lavender", s.mode.replace("_", " ") + " · " + s.duration_minutes + " min"));
        row.appendChild(body);
        list.appendChild(row);
      });
    }).catch(function () {});
  }

  function loadMood() {
    return api("/api/mood").then(function (data) {
      var today = data.today;
      state.selectedMood = today ? today.mood : "";
      document.getElementById("moodNoteInput").value = today ? (today.note || "") : "";
      document.querySelectorAll(".mood-btn").forEach(function (btn) {
        btn.setAttribute("aria-pressed", String(btn.dataset.mood === state.selectedMood));
      });
      var list = document.getElementById("moodHistoryList");
      list.textContent = "";
      var emoji = { happy: "😊", calm: "🌸", neutral: "😌", tired: "😴", stressed: "🌧" };
      (data.logs || []).slice(0, 5).forEach(function (m) {
        var row = el("div", "task-row");
        row.appendChild(el("span", "", emoji[m.mood] || "🌸"));
        var body = el("div", "task-row-body");
        body.appendChild(el("div", "task-row-title", m.mood_date + " — " + m.mood));
        if (m.note) body.appendChild(el("div", "page-subtitle", m.note));
        row.appendChild(body);
        list.appendChild(row);
      });
    }).catch(function () {});
  }

  function refreshOverview() {
    return Promise.all([loadAllTasks(), loadAnalytics(), loadHabits(), loadReminders(), refreshHistoryBadge()]).then(function () {
      renderTodayTasks();
      renderMiniCalendar();
    });
  }

  /* ── SVG Weekly Productivity Chart (CSP-safe attributes) ── */
  function renderBarChart(containerId, weekly) {
    var container = document.getElementById(containerId);
    if (!container) return;
    container.textContent = "";

    var maxVal = 1;
    weekly.forEach(function (d) { if (d.completed > maxVal) maxVal = d.completed; });

    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 320 155");
    svg.setAttribute("class", "chart-svg");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Weekly completed tasks bar chart");

    var defs = document.createElementNS(ns, "defs");
    var grad = document.createElementNS(ns, "linearGradient");
    grad.setAttribute("id", containerId + "Grad");
    grad.setAttribute("x1", "0");
    grad.setAttribute("y1", "0");
    grad.setAttribute("x2", "0");
    grad.setAttribute("y2", "1");
    var s1 = document.createElementNS(ns, "stop");
    s1.setAttribute("offset", "0%");
    s1.setAttribute("stop-color", "#f472b6");
    var s2 = document.createElementNS(ns, "stop");
    s2.setAttribute("offset", "100%");
    s2.setAttribute("stop-color", "#c084fc");
    grad.appendChild(s1);
    grad.appendChild(s2);
    defs.appendChild(grad);
    svg.appendChild(defs);

    weekly.forEach(function (d, idx) {
      var x = 18 + idx * 43;
      var track = document.createElementNS(ns, "rect");
      track.setAttribute("x", String(x));
      track.setAttribute("y", "16");
      track.setAttribute("width", "24");
      track.setAttribute("height", "108");
      track.setAttribute("rx", "10");
      track.setAttribute("fill", "rgba(192,132,252,0.16)");
      svg.appendChild(track);

      var barH = d.completed > 0 ? Math.max(18, Math.round((d.completed / maxVal) * 108)) : 12;
      var bar = document.createElementNS(ns, "rect");
      bar.setAttribute("x", String(x));
      bar.setAttribute("y", String(124 - barH));
      bar.setAttribute("width", "24");
      bar.setAttribute("height", String(barH));
      bar.setAttribute("rx", "10");
      bar.setAttribute("fill", d.completed > 0 ? "url(#" + containerId + "Grad)" : "rgba(244,114,182,0.28)");
      svg.appendChild(bar);

      var label = document.createElementNS(ns, "text");
      label.setAttribute("x", String(x + 12));
      label.setAttribute("y", "145");
      label.setAttribute("text-anchor", "middle");
      label.setAttribute("font-size", "11");
      label.setAttribute("font-weight", "600");
      label.setAttribute("fill", "currentColor");
      label.textContent = d.label;
      svg.appendChild(label);

      if (d.completed > 0) {
        var val = document.createElementNS(ns, "text");
        val.setAttribute("x", String(x + 12));
        val.setAttribute("y", String(118 - barH));
        val.setAttribute("text-anchor", "middle");
        val.setAttribute("font-size", "10");
        val.setAttribute("font-weight", "700");
        val.setAttribute("fill", "currentColor");
        val.textContent = String(d.completed);
        svg.appendChild(val);
      }
    });

    container.appendChild(svg);
  }

  /* ── Render Overview Today's Tasks ── */
  function renderTodayTasks() {
    var list = document.getElementById("todayTaskList");
    list.textContent = "";
    var todayItems = state.allTasks.filter(function (t) {
      return t.due_date === state.today || (!t.done && t.is_overdue);
    });
    if (!todayItems.length) todayItems = state.allTasks.slice(0, 4);
    else todayItems = todayItems.slice(0, 5);

    document.getElementById("todayCount").textContent = String(todayItems.length);
    if (!todayItems.length) {
      list.appendChild(emptyState("No tasks for today", "Add a task above to start your day gently."));
      return;
    }

    todayItems.forEach(function (task) {
      var row = el("div", "task-row" + (task.done ? " is-done" : ""));
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "task-check";
      cb.checked = task.done;
      cb.setAttribute("aria-label", (task.done ? "Reopen: " : "Complete: ") + task.title);
      cb.addEventListener("change", function () { toggleTaskDone(task.id, cb.checked, cb); });

      var body = el("div", "task-row-body");
      body.appendChild(el("div", "task-row-title", task.title));
      var meta = el("div", "task-row-meta");
      if (task.category) meta.appendChild(el("span", "pill pill-" + task.category.color, task.category.name));
      if (task.due_date) {
        meta.appendChild(el("span", "pill " + (task.is_overdue ? "pill-danger" : "pill-lavender"), formatShortDate(task.due_date)));
      }
      body.appendChild(meta);

      var star = el("button", "star-btn");
      star.type = "button";
      star.setAttribute("aria-pressed", String(task.is_favorite));
      star.setAttribute("aria-label", task.is_favorite ? "Remove from favorites" : "Add to favorites");
      star.appendChild(iconSvg("i-star", "icon-sm"));
      star.addEventListener("click", function () { toggleFavorite(task.id, !task.is_favorite); });

      row.appendChild(cb);
      row.appendChild(body);
      row.appendChild(star);
      list.appendChild(row);
    });
  }

  /* ── Render Full My Tasks List (with subtasks, tags, archive) ── */
  function renderTasksList() {
    var list = document.getElementById("taskList");
    list.textContent = "";
    if (!state.tasks.length) {
      list.appendChild(emptyState(state.archivedOnly ? "Archive is empty" : "No matching tasks", "Add a task or adjust your filters."));
      return;
    }

    state.tasks.forEach(function (task) {
      var card = el("article", "task-card" + (task.done ? " is-done" : ""));
      var top = el("div", "task-card-top");

      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "task-check";
      cb.checked = task.done;
      cb.setAttribute("aria-label", (task.done ? "Reopen: " : "Complete: ") + task.title);
      cb.addEventListener("change", function () { toggleTaskDone(task.id, cb.checked, cb); });

      var body = el("div", "task-card-body");
      body.appendChild(el("div", "task-card-title", task.title));
      if (task.notes) body.appendChild(el("div", "task-card-notes", task.notes));

      var meta = el("div", "task-card-meta");
      var priPill = task.priority === "high" ? "pill-danger" : (task.priority === "low" ? "pill-mint" : "pill-butter");
      meta.appendChild(el("span", "pill " + priPill, task.priority));
      if (task.category) meta.appendChild(el("span", "pill pill-" + task.category.color, task.category.name));
      if (task.due_date) {
        meta.appendChild(el("span", "pill " + (task.is_overdue ? "pill-danger" : "pill-lavender"),
          (task.is_overdue ? "Overdue · " : "Due ") + formatShortDate(task.due_date)));
      }
      if (task.recurrence && task.recurrence !== "none") {
        meta.appendChild(el("span", "pill pill-sky", "↻ " + task.recurrence));
      }
      if (task.reminder_at) {
        meta.appendChild(el("span", "pill pill-peach", "🔔 Reminder"));
      }
      if (task.subtask_total > 0) {
        meta.appendChild(el("span", "pill pill-mint", task.subtask_done + "/" + task.subtask_total + " subtasks"));
      }
      (task.tags || []).forEach(function (tg) {
        meta.appendChild(el("span", "pill pill-" + tg.color, "#" + tg.name));
      });
      body.appendChild(meta);

      var actions = el("div", "task-card-actions");
      var star = el("button", "star-btn");
      star.type = "button";
      star.setAttribute("aria-pressed", String(task.is_favorite));
      star.setAttribute("aria-label", "Favorite");
      star.appendChild(iconSvg("i-star", "icon-sm"));
      star.addEventListener("click", function () { toggleFavorite(task.id, !task.is_favorite); });

      var editBtn = el("button", "icon-btn");
      editBtn.type = "button";
      editBtn.setAttribute("aria-label", "Edit task");
      editBtn.appendChild(iconSvg("i-edit", "icon-sm"));
      editBtn.addEventListener("click", function () { openEditDialog(task); });

      var archBtn = el("button", "icon-btn");
      archBtn.type = "button";
      archBtn.setAttribute("aria-label", task.is_archived ? "Restore task" : "Archive task");
      archBtn.appendChild(iconSvg("i-archive", "icon-sm"));
      archBtn.addEventListener("click", function () {
        api("/api/tasks/" + task.id, { method: "PATCH", body: JSON.stringify({ is_archived: !task.is_archived }) })
          .then(function () {
            toast("info", task.is_archived ? "Task restored." : "Task archived.");
            return loadTasks();
          }).catch(function (err) { toast("error", err.message); });
      });

      var delBtn = el("button", "icon-btn danger");
      delBtn.type = "button";
      delBtn.setAttribute("aria-label", "Delete task");
      delBtn.appendChild(iconSvg("i-trash", "icon-sm"));
      delBtn.addEventListener("click", function () {
        api("/api/tasks/" + task.id, { method: "DELETE" })
          .then(function () {
            toast("info", "Task deleted.");
            return Promise.all([loadTasks(), refreshHistoryBadge()]);
          }).catch(function (err) { toast("error", err.message); });
      });

      actions.appendChild(star);
      actions.appendChild(editBtn);
      actions.appendChild(archBtn);
      actions.appendChild(delBtn);

      top.appendChild(cb);
      top.appendChild(body);
      top.appendChild(actions);
      card.appendChild(top);

      // Subtasks inline section
      var subBox = el("div", "subtasks-box");
      (task.subtasks || []).forEach(function (st) {
        var srow = el("div", "subtask-row" + (st.done ? " is-done" : ""));
        var scb = document.createElement("input");
        scb.type = "checkbox";
        scb.className = "task-check";
        scb.checked = st.done;
        scb.addEventListener("change", function () {
          api("/api/subtasks/" + st.id, { method: "PATCH", body: JSON.stringify({ done: scb.checked }) })
            .then(loadTasks).catch(function (err) { toast("error", err.message); });
        });
        srow.appendChild(scb);
        srow.appendChild(el("span", "flex-1", st.title));
        var sdel = el("button", "icon-btn danger");
        sdel.type = "button";
        sdel.setAttribute("aria-label", "Delete subtask");
        sdel.appendChild(iconSvg("i-trash", "icon-sm"));
        sdel.addEventListener("click", function () {
          api("/api/subtasks/" + st.id, { method: "DELETE" }).then(loadTasks);
        });
        srow.appendChild(sdel);
        subBox.appendChild(srow);
      });
      var sform = el("form", "subtask-add-form");
      var sinput = el("input", "control");
      sinput.type = "text";
      sinput.placeholder = "+ Add subtask...";
      sinput.maxLength = 160;
      var sbtn = el("button", "btn-secondary", "Add");
      sbtn.type = "submit";
      sform.appendChild(sinput);
      sform.appendChild(sbtn);
      sform.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var val = sinput.value.trim();
        if (!val) return;
        api("/api/tasks/" + task.id + "/subtasks", { method: "POST", body: JSON.stringify({ title: val }) })
          .then(loadTasks).catch(function (err) { toast("error", err.message); });
      });
      subBox.appendChild(sform);
      card.appendChild(subBox);

      list.appendChild(card);
    });
  }

  /* ── Kanban Board ── */
  function renderBoard() {
    var cols = {
      todo: document.getElementById("colTodo"),
      in_progress: document.getElementById("colProgress"),
      done: document.getElementById("colDone"),
    };
    var counts = { todo: 0, in_progress: 0, done: 0 };
    Object.keys(cols).forEach(function (k) { cols[k].textContent = ""; });

    state.allTasks.forEach(function (task) {
      var st = task.status || (task.done ? "done" : "todo");
      counts[st] = (counts[st] || 0) + 1;

      var card = el("div", "kanban-card");
      card.draggable = true;
      card.addEventListener("dragstart", function () { state.dragTaskId = task.id; });
      card.appendChild(el("div", "kanban-card-title", task.title));

      var meta = el("div", "task-row-meta");
      if (task.category) meta.appendChild(el("span", "pill pill-" + task.category.color, task.category.name));
      if (task.due_date) meta.appendChild(el("span", "pill " + (task.is_overdue ? "pill-danger" : "pill-lavender"), formatShortDate(task.due_date)));
      card.appendChild(meta);

      var moveRow = el("div", "kanban-move-row");
      var moveSel = el("select", "control");
      moveSel.setAttribute("aria-label", "Move task status");
      moveSel.appendChild(new Option("To Do", "todo"));
      moveSel.appendChild(new Option("In Progress", "in_progress"));
      moveSel.appendChild(new Option("Done", "done"));
      moveSel.value = st;
      moveSel.addEventListener("change", function () {
        moveTaskStatus(task.id, moveSel.value, card);
      });
      var editBtn = el("button", "icon-btn");
      editBtn.type = "button";
      editBtn.setAttribute("aria-label", "Edit task");
      editBtn.appendChild(iconSvg("i-edit", "icon-sm"));
      editBtn.addEventListener("click", function () { openEditDialog(task); });
      moveRow.appendChild(moveSel);
      moveRow.appendChild(editBtn);
      card.appendChild(moveRow);

      cols[st].appendChild(card);
    });

    document.getElementById("colCountTodo").textContent = String(counts.todo);
    document.getElementById("colCountProgress").textContent = String(counts.in_progress);
    document.getElementById("colCountDone").textContent = String(counts.done);
  }

  function moveTaskStatus(taskId, newStatus, anchorEl) {
    api("/api/tasks/" + taskId, { method: "PATCH", body: JSON.stringify({ status: newStatus }) })
      .then(function (data) {
        if (newStatus === "done") celebrateAt(anchorEl);
        toast("success", data.spawned_task ? "Completed! Next repeat scheduled." : "Moved to " + newStatus.replace("_", " ") + ".");
        return loadAllTasks().then(function () {
          renderBoard();
          refreshHistoryBadge();
        });
      }).catch(function (err) { toast("error", err.message); });
  }

  document.querySelectorAll(".kanban-col").forEach(function (col) {
    col.addEventListener("dragover", function (e) { e.preventDefault(); col.classList.add("is-drag-over"); });
    col.addEventListener("dragleave", function () { col.classList.remove("is-drag-over"); });
    col.addEventListener("drop", function (e) {
      e.preventDefault();
      col.classList.remove("is-drag-over");
      if (state.dragTaskId) {
        var tid = state.dragTaskId;
        state.dragTaskId = null;
        moveTaskStatus(tid, col.dataset.status, col);
      }
    });
  });

  /* ── Calendars (Mini + Full) ── */
  function buildMonthCells(year, month) {
    var first = new Date(year, month, 1).getDay();
    var daysInMonth = new Date(year, month + 1, 0).getDate();
    var prevDays = new Date(year, month, 0).getDate();
    var cells = [];
    for (var i = first - 1; i >= 0; i--) {
      var pm = month - 1;
      var py = pm < 0 ? year - 1 : year;
      pm = (pm + 12) % 12;
      cells.push({ y: py, m: pm, d: prevDays - i, muted: true });
    }
    for (var d = 1; d <= daysInMonth; d++) cells.push({ y: year, m: month, d: d, muted: false });
    while (cells.length % 7 !== 0) {
      var nm = month + 1;
      var ny = nm > 11 ? year + 1 : year;
      nm = nm % 12;
      cells.push({ y: ny, m: nm, d: cells.length - first - daysInMonth + 1, muted: true });
    }
    return cells;
  }

  function renderMiniCalendar() {
    document.getElementById("miniCalLabel").textContent = SHORT_MONTHS[state.calMonth] + " " + state.calYear;
    var grid = document.getElementById("miniCalGrid");
    grid.textContent = "";
    WEEKDAYS.forEach(function (w) { grid.appendChild(el("div", "cal-weekday", w)); });

    var dueSet = {};
    state.allTasks.forEach(function (t) { if (t.due_date && !t.done) dueSet[t.due_date] = true; });

    buildMonthCells(state.calYear, state.calMonth).forEach(function (c) {
      var iso = isoDateFromParts(c.y, c.m, c.d);
      var btn = el("button", "cal-day" + (c.muted ? " is-muted" : "") + (iso === state.today ? " is-today" : "") + (dueSet[iso] ? " has-task" : ""), String(c.d));
      btn.type = "button";
      btn.addEventListener("click", function () {
        state.selectedDate = iso;
        switchView("calendar");
      });
      grid.appendChild(btn);
    });
  }

  function renderFullCalendar() {
    document.getElementById("fullCalLabel").textContent = MONTH_NAMES[state.calMonth] + " " + state.calYear;
    var grid = document.getElementById("fullCalGrid");
    grid.textContent = "";
    WEEKDAYS.forEach(function (w) { grid.appendChild(el("div", "cal-weekday", w)); });

    var tasksByDate = {};
    state.allTasks.forEach(function (t) {
      if (t.due_date) {
        if (!tasksByDate[t.due_date]) tasksByDate[t.due_date] = [];
        tasksByDate[t.due_date].push(t);
      }
    });

    buildMonthCells(state.calYear, state.calMonth).forEach(function (c) {
      var iso = isoDateFromParts(c.y, c.m, c.d);
      var btn = el("button", "full-cal-day" + (c.muted ? " is-muted" : "") + (iso === state.selectedDate ? " is-selected" : ""));
      btn.type = "button";
      btn.appendChild(el("span", "", String(c.d)));
      var dots = el("div", "full-cal-dots");
      (tasksByDate[iso] || []).slice(0, 4).forEach(function (t) {
        dots.appendChild(el("span", "cal-dot " + t.priority));
      });
      btn.appendChild(dots);
      btn.addEventListener("click", function () {
        state.selectedDate = iso;
        renderFullCalendar();
      });
      grid.appendChild(btn);
    });

    document.getElementById("selectedDayTitle").textContent = state.selectedDate ? "Tasks on " + formatShortDate(state.selectedDate) : "Selected Day";
    var dayList = document.getElementById("selectedDayTasks");
    dayList.textContent = "";
    var dayItems = tasksByDate[state.selectedDate] || [];
    if (!dayItems.length) {
      dayList.appendChild(el("p", "page-subtitle", "No tasks scheduled for this date."));
    } else {
      dayItems.forEach(function (t) {
        var row = el("div", "task-row" + (t.done ? " is-done" : ""));
        var cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "task-check";
        cb.checked = t.done;
        cb.addEventListener("change", function () { toggleTaskDone(t.id, cb.checked, cb).then(renderFullCalendar); });
        row.appendChild(cb);
        row.appendChild(el("span", "task-row-title flex-1", t.title));
        row.appendChild(el("span", "pill pill-pink", t.priority));
        dayList.appendChild(row);
      });
    }
  }

  ["miniCalPrev", "fullCalPrev"].forEach(function (id) {
    document.getElementById(id).addEventListener("click", function () {
      state.calMonth -= 1;
      if (state.calMonth < 0) { state.calMonth = 11; state.calYear -= 1; }
      renderMiniCalendar();
      renderFullCalendar();
    });
  });
  ["miniCalNext", "fullCalNext"].forEach(function (id) {
    document.getElementById(id).addEventListener("click", function () {
      state.calMonth += 1;
      if (state.calMonth > 11) { state.calMonth = 0; state.calYear += 1; }
      renderMiniCalendar();
      renderFullCalendar();
    });
  });

  document.getElementById("calendarAddForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var inp = document.getElementById("calendarTaskTitle");
    var title = inp.value.trim();
    if (!title || !state.selectedDate) return;
    api("/api/tasks", { method: "POST", body: JSON.stringify({ title: title, due_date: state.selectedDate }) })
      .then(function () {
        inp.value = "";
        toast("success", "Scheduled task for " + formatShortDate(state.selectedDate));
        return loadAllTasks().then(renderFullCalendar);
      }).catch(function (err) { toast("error", err.message); });
  });

  /* ── Habits ── */
  function renderMiniHabits() {
    var list = document.getElementById("habitMiniList");
    list.textContent = "";
    if (!state.habits.length) {
      list.appendChild(el("p", "page-subtitle", "Add daily habits to track streaks here."));
      return;
    }
    state.habits.slice(0, 4).forEach(function (h) {
      var row = el("div", "habit-mini-row");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "task-check";
      cb.checked = h.done_today;
      cb.setAttribute("aria-label", h.title);
      cb.addEventListener("change", function () {
        api("/api/habits/" + h.id + "/toggle", { method: "POST", body: JSON.stringify({}) })
          .then(function (d) {
            if (d.done) celebrateAt(cb);
            return loadHabits();
          }).catch(function (err) { toast("error", err.message); });
      });
      row.appendChild(cb);
      row.appendChild(el("span", "habit-mini-title", h.title));
      row.appendChild(el("span", "streak-pill", "🔥 " + h.streak + "d"));
      list.appendChild(row);
    });
  }

  function renderFullHabits() {
    var list = document.getElementById("habitFullList");
    list.textContent = "";
    if (!state.habits.length) {
      list.appendChild(emptyState("No habits yet", "Create a gentle daily habit above to start your streak."));
      return;
    }
    state.habits.forEach(function (h) {
      var card = el("div", "habit-full-card");
      card.appendChild(el("span", "pill pill-" + h.color, h.title));
      card.appendChild(el("span", "streak-pill", "🔥 " + h.streak + " day streak"));
      var dots = el("div", "habit-week-dots");
      (h.last_7_days || []).forEach(function (day) {
        var b = el("button", "habit-day-dot" + (day.done ? " is-done" : ""), day.date.slice(8));
        b.type = "button";
        b.title = day.date;
        b.addEventListener("click", function () {
          api("/api/habits/" + h.id + "/toggle", { method: "POST", body: JSON.stringify({ date: day.date }) })
            .then(function (d) { if (d.done) celebrateAt(b); return loadHabits(); });
        });
        dots.appendChild(b);
      });
      var del = el("button", "icon-btn danger");
      del.type = "button";
      del.setAttribute("aria-label", "Delete habit");
      del.appendChild(iconSvg("i-trash", "icon-sm"));
      del.addEventListener("click", function () {
        api("/api/habits/" + h.id, { method: "DELETE" }).then(loadHabits);
      });
      card.appendChild(dots);
      card.appendChild(del);
      list.appendChild(card);
    });
  }

  document.getElementById("habitAddForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var titleInp = document.getElementById("newHabitTitle");
    var colorSel = document.getElementById("newHabitColor");
    if (!titleInp.value.trim()) return;
    api("/api/habits", { method: "POST", body: JSON.stringify({ title: titleInp.value.trim(), color: colorSel.value }) })
      .then(function () {
        titleInp.value = "";
        toast("success", "Habit added.");
        return loadHabits();
      }).catch(function (err) { toast("error", err.message); });
  });

  /* ── Focus Timer (Shared Mini + Big) ── */
  function modeDurationMinutes(mode) {
    if (mode === "short_break") return state.prefs.short_break_minutes;
    if (mode === "long_break") return state.prefs.long_break_minutes;
    return state.prefs.focus_minutes;
  }

  function renderTimer() {
    var m = Math.floor(state.timer.remainingSec / 60);
    var s = state.timer.remainingSec % 60;
    var formatted = String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
    var label = state.timer.mode === "focus" ? "Focus Time" : (state.timer.mode === "short_break" ? "Short Break" : "Long Break");
    var frac = state.timer.totalSec > 0 ? (state.timer.remainingSec / state.timer.totalSec) : 1;
    var offset = String((RING_CIRCUMFERENCE * (1 - frac)).toFixed(2));

    document.getElementById("miniTimerText").textContent = formatted;
    document.getElementById("miniTimerLabel").textContent = label;
    document.getElementById("miniTimerRing").setAttribute("stroke-dashoffset", offset);
    document.getElementById("miniTimerIcon").firstElementChild.setAttribute("href", SPRITE + (state.timer.running ? "#i-pause" : "#i-play"));

    document.getElementById("bigTimerText").textContent = formatted;
    document.getElementById("bigTimerLabel").textContent = label;
    document.getElementById("bigTimerRing").setAttribute("stroke-dashoffset", offset);
    document.getElementById("bigTimerToggle").textContent = state.timer.running ? "Pause" : "Start Session";
  }

  function completeFocusSession() {
    clearInterval(state.timer.intervalId);
    state.timer.running = false;
    var taskVal = document.getElementById("focusTaskSelect").value;
    var mins = modeDurationMinutes(state.timer.mode);
    api("/api/focus", {
      method: "POST",
      body: JSON.stringify({
        mode: state.timer.mode,
        duration_minutes: mins,
        task_id: taskVal ? Number(taskVal) : null,
      }),
    }).then(function () {
      celebrateAt(document.getElementById("miniTimerToggle"));
      toast("success", "Logged " + mins + " min " + state.timer.mode.replace("_", " ") + " session!");
      resetTimer();
      loadFocusSessions();
    }).catch(function (err) { toast("error", err.message); });
  }

  function toggleTimer() {
    if (state.timer.running) {
      clearInterval(state.timer.intervalId);
      state.timer.running = false;
      renderTimer();
      return;
    }
    state.timer.running = true;
    renderTimer();
    state.timer.intervalId = setInterval(function () {
      state.timer.remainingSec -= 1;
      if (state.timer.remainingSec <= 0) {
        state.timer.remainingSec = 0;
        renderTimer();
        completeFocusSession();
      } else {
        renderTimer();
      }
    }, 1000);
  }

  function resetTimer() {
    clearInterval(state.timer.intervalId);
    state.timer.running = false;
    var mins = modeDurationMinutes(state.timer.mode);
    state.timer.totalSec = mins * 60;
    state.timer.remainingSec = mins * 60;
    renderTimer();
  }

  document.getElementById("miniTimerToggle").addEventListener("click", toggleTimer);
  document.getElementById("miniTimerReset").addEventListener("click", resetTimer);
  document.getElementById("bigTimerToggle").addEventListener("click", toggleTimer);
  document.getElementById("bigTimerReset").addEventListener("click", resetTimer);
  document.getElementById("bigTimerComplete").addEventListener("click", completeFocusSession);

  document.querySelectorAll("button[data-fmode]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.timer.mode = btn.dataset.fmode;
      document.querySelectorAll("button[data-fmode]").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      resetTimer();
    });
  });

  function populateFocusTaskSelect() {
    var sel = document.getElementById("focusTaskSelect");
    var prev = sel.value;
    sel.textContent = "";
    sel.appendChild(new Option("General focus session", ""));
    state.allTasks.filter(function (t) { return !t.done; }).forEach(function (t) {
      sel.appendChild(new Option(t.title, String(t.id)));
    });
    sel.value = prev;
  }

  /* ── Analytics widgets ── */
  function renderCategoryBreakdown(items) {
    var box = document.getElementById("categoryBreakdown");
    box.textContent = "";
    if (!items.length) {
      box.appendChild(el("p", "page-subtitle", "No categorized tasks yet."));
      return;
    }
    items.forEach(function (c) {
      var wrap = el("div", "cat-bar-row");
      var meta = el("div", "cat-bar-meta");
      meta.appendChild(el("span", "pill pill-" + c.color, c.name));
      meta.appendChild(el("span", "", (c.done || 0) + "/" + c.total));
      var prog = document.createElement("progress");
      prog.className = "progress-bar";
      prog.max = Math.max(1, c.total);
      prog.value = c.done || 0;
      wrap.appendChild(meta);
      wrap.appendChild(prog);
      box.appendChild(wrap);
    });
  }

  function renderPriorityBreakdown(pri, focusWeekMin) {
    var box = document.getElementById("priorityBreakdown");
    box.textContent = "";
    var row = el("div", "filter-pills");
    row.appendChild(el("span", "pill pill-danger", "High: " + (pri.high || 0)));
    row.appendChild(el("span", "pill pill-butter", "Medium: " + (pri.medium || 0)));
    row.appendChild(el("span", "pill pill-mint", "Low: " + (pri.low || 0)));
    row.appendChild(el("span", "pill pill-lavender", "Focus this week: " + focusWeekMin + "m"));
    box.appendChild(row);
  }

  function renderUpcoming(items) {
    var box = document.getElementById("upcomingList");
    box.textContent = "";
    items.forEach(function (u) {
      var row = el("div", "task-row");
      row.appendChild(el("span", "task-row-title flex-1", u.title));
      row.appendChild(el("span", "pill pill-pink", formatShortDate(u.due_date)));
      box.appendChild(row);
    });
  }

  /* ── Mood Tracker ── */
  document.getElementById("moodOptions").addEventListener("click", function (e) {
    var btn = e.target.closest(".mood-btn");
    if (!btn) return;
    state.selectedMood = btn.dataset.mood;
    document.querySelectorAll(".mood-btn").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b === btn));
    });
  });

  document.getElementById("moodForm").addEventListener("submit", function (e) {
    e.preventDefault();
    if (!state.selectedMood) { toast("error", "Pick a mood first."); return; }
    api("/api/mood", {
      method: "PUT",
      body: JSON.stringify({ mood: state.selectedMood, note: document.getElementById("moodNoteInput").value.trim() }),
    }).then(function () {
      toast("success", "Daily mood saved.");
      return loadMood();
    }).catch(function (err) { toast("error", err.message); });
  });

  /* ── Notes ── */
  function renderNotes() {
    var grid = document.getElementById("notesGrid");
    grid.textContent = "";
    if (!state.notes.length) {
      grid.appendChild(emptyState("No notes yet", "Click '+ New Note' to save an idea or quick list."));
      return;
    }
    state.notes.forEach(function (n) {
      var card = el("article", "note-card note-" + n.color);
      var head = el("div", "card-header");
      head.appendChild(el("h3", "note-card-title", n.title));
      var pin = el("button", "icon-btn");
      pin.type = "button";
      pin.setAttribute("aria-label", n.is_pinned ? "Unpin note" : "Pin note");
      pin.appendChild(iconSvg("i-pin", "icon-sm"));
      pin.addEventListener("click", function () {
        api("/api/notes/" + n.id, { method: "PATCH", body: JSON.stringify({ is_pinned: !n.is_pinned }) }).then(loadNotes);
      });
      head.appendChild(pin);
      card.appendChild(head);
      card.appendChild(el("p", "note-card-body", n.content || ""));
      var foot = el("div", "note-card-foot");
      foot.appendChild(el("span", "pill pill-lavender", n.is_pinned ? "Pinned" : n.color));
      var btns = el("div", "inline-form-row");
      var edit = el("button", "icon-btn");
      edit.type = "button";
      edit.appendChild(iconSvg("i-edit", "icon-sm"));
      edit.addEventListener("click", function () { openNoteDialog(n); });
      var del = el("button", "icon-btn danger");
      del.type = "button";
      del.appendChild(iconSvg("i-trash", "icon-sm"));
      del.addEventListener("click", function () {
        api("/api/notes/" + n.id, { method: "DELETE" }).then(loadNotes);
      });
      btns.appendChild(edit);
      btns.appendChild(del);
      foot.appendChild(btns);
      card.appendChild(foot);
      grid.appendChild(card);
    });
  }

  var noteDialog = document.getElementById("noteDialog");
  function openNoteDialog(note) {
    state.editingNoteId = note ? note.id : null;
    document.getElementById("noteDialogTitle").textContent = note ? "Edit Note" : "New Note";
    document.getElementById("noteTitle").value = note ? note.title : "";
    document.getElementById("noteColor").value = note ? note.color : "lavender";
    document.getElementById("noteContent").value = note ? note.content : "";
    document.getElementById("noteError").textContent = "";
    noteDialog.showModal();
  }
  document.getElementById("newNoteBtn").addEventListener("click", function () { openNoteDialog(null); });
  document.getElementById("qaNewNote").addEventListener("click", function () { openNoteDialog(null); });
  document.getElementById("noteCancelBtn").addEventListener("click", function () { noteDialog.close(); });
  document.getElementById("noteForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var payload = {
      title: document.getElementById("noteTitle").value.trim(),
      color: document.getElementById("noteColor").value,
      content: document.getElementById("noteContent").value,
    };
    var req = state.editingNoteId
      ? api("/api/notes/" + state.editingNoteId, { method: "PATCH", body: JSON.stringify(payload) })
      : api("/api/notes", { method: "POST", body: JSON.stringify(payload) });
    req.then(function () {
      noteDialog.close();
      toast("success", "Note saved.");
      return loadNotes();
    }).catch(function (err) { document.getElementById("noteError").textContent = err.message; });
  });

  /* ── History ── */
  function renderHistory() {
    var elView = document.getElementById("historyView");
    elView.textContent = "";
    if (!state.activityEvents.length) {
      elView.appendChild(emptyState("No activity yet", "Changes appear here as you create and complete tasks."));
      return;
    }
    var groups = {};
    var order = [];
    state.activityEvents.forEach(function (ev) {
      var k = new Date(ev.created_at).toDateString();
      if (!groups[k]) { groups[k] = []; order.push(k); }
      groups[k].push(ev);
    });
    order.forEach(function (k) {
      var section = el("section", "");
      section.appendChild(el("h3", "hist-day-title", k));
      var list = el("div", "hist-list");
      groups[k].forEach(function (ev) {
        var meta = ACTION_META[ev.action] || { label: ev.action, symbol: "•" };
        var row = el("article", "hist-entry");
        row.appendChild(el("span", "hist-dot", meta.symbol));
        var content = el("div", "task-row-body");
        var head = el("div", "task-row-meta");
        head.appendChild(el("strong", "", meta.label));
        head.appendChild(el("span", "pill pill-pink", ev.priority));
        content.appendChild(head);
        content.appendChild(el("div", "task-row-title", ev.task_title));
        if (ev.details && typeof ev.details === "object") {
          var diffs = el("div", "hist-diffs");
          Object.keys(ev.details).forEach(function (f) {
            var v = ev.details[f];
            if (v && typeof v === "object" && "from" in v && "to" in v) {
              diffs.appendChild(el("span", "diff-chip", f + ": " + (v.from === null ? "none" : v.from) + " → " + (v.to === null ? "none" : v.to)));
            }
          });
          if (diffs.childNodes.length) content.appendChild(diffs);
        }
        row.appendChild(content);
        list.appendChild(row);
      });
      section.appendChild(list);
      elView.appendChild(section);
    });
  }

  /* ── Settings (Preferences, Categories, Tags) ── */
  function syncPrefsForm() {
    document.getElementById("prefTheme").value = state.prefs.theme || "system";
    document.getElementById("prefFocusMin").value = String(state.prefs.focus_minutes);
    document.getElementById("prefShortMin").value = String(state.prefs.short_break_minutes);
    document.getElementById("prefLongMin").value = String(state.prefs.long_break_minutes);
    document.getElementById("prefAnimations").checked = !!state.prefs.animations_enabled;
    document.getElementById("prefQuote").checked = !!state.prefs.daily_quote_enabled;
  }

  document.getElementById("prefsForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var payload = {
      theme: document.getElementById("prefTheme").value,
      focus_minutes: Number(document.getElementById("prefFocusMin").value),
      short_break_minutes: Number(document.getElementById("prefShortMin").value),
      long_break_minutes: Number(document.getElementById("prefLongMin").value),
      animations_enabled: document.getElementById("prefAnimations").checked,
      daily_quote_enabled: document.getElementById("prefQuote").checked,
    };
    api("/api/preferences", { method: "PATCH", body: JSON.stringify(payload) }).then(function (data) {
      state.prefs = data.preferences;
      document.body.dataset.animations = state.prefs.animations_enabled ? "on" : "off";
      var meta = document.querySelector('meta[name="color-scheme"]');
      if (state.prefs.theme === "system") {
        try { localStorage.removeItem("color-scheme"); } catch (err) {}
        if (meta) meta.content = "light dark";
      } else {
        try { localStorage.setItem("color-scheme", state.prefs.theme); } catch (err) {}
        if (meta) meta.content = state.prefs.theme;
      }
      resetTimer();
      updateGreeting(Number(document.getElementById("stActive").textContent || 0));
      toast("success", "Preferences saved!");
    }).catch(function (err) { toast("error", err.message); });
  });

  function renderSettingsCategories() {
    var list = document.getElementById("settingsCatList");
    list.textContent = "";
    state.categories.forEach(function (c) {
      var row = el("div", "task-row");
      row.appendChild(el("span", "pill pill-" + c.color, c.name));
      row.appendChild(el("span", "page-subtitle flex-1", (c.task_count || 0) + " tasks"));
      var del = el("button", "icon-btn danger");
      del.type = "button";
      del.appendChild(iconSvg("i-trash", "icon-sm"));
      del.addEventListener("click", function () {
        api("/api/categories/" + c.id, { method: "DELETE" }).then(loadCategories);
      });
      row.appendChild(del);
      list.appendChild(row);
    });
  }

  function renderSettingsTags() {
    var list = document.getElementById("settingsTagList");
    list.textContent = "";
    state.tags.forEach(function (tg) {
      var btn = el("button", "filter-pill", "#" + tg.name + " ×");
      btn.type = "button";
      btn.addEventListener("click", function () {
        api("/api/tags/" + tg.id, { method: "DELETE" }).then(loadTags);
      });
      list.appendChild(btn);
    });
  }

  document.getElementById("catAddForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var inp = document.getElementById("newCatName");
    api("/api/categories", { method: "POST", body: JSON.stringify({ name: inp.value.trim(), color: document.getElementById("newCatColor").value }) })
      .then(function () { inp.value = ""; toast("success", "Category added."); return loadCategories(); })
      .catch(function (err) { toast("error", err.message); });
  });

  document.getElementById("tagAddForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var inp = document.getElementById("newTagName");
    api("/api/tags", { method: "POST", body: JSON.stringify({ name: inp.value.trim() }) })
      .then(function () { inp.value = ""; toast("success", "Tag added."); return loadTags(); })
      .catch(function (err) { toast("error", err.message); });
  });

  /* ── Task mutations ── */
  function toggleTaskDone(taskId, isDone, anchorEl) {
    return api("/api/tasks/" + taskId, { method: "PATCH", body: JSON.stringify({ done: isDone }) })
      .then(function (data) {
        if (isDone) celebrateAt(anchorEl);
        toast("success", data.spawned_task ? "Completed! Next occurrence scheduled." : (isDone ? "Task completed! ✨" : "Task reopened."));
        return Promise.all([refreshOverview(), state.activeView === "tasks" ? loadTasks() : Promise.resolve()]);
      }).catch(function (err) { toast("error", err.message); });
  }

  function toggleFavorite(taskId, nextVal) {
    return api("/api/tasks/" + taskId, { method: "PATCH", body: JSON.stringify({ is_favorite: nextVal }) })
      .then(function () {
        return Promise.all([refreshOverview(), state.activeView === "tasks" ? loadTasks() : Promise.resolve()]);
      }).catch(function (err) { toast("error", err.message); });
  }

  document.getElementById("quickAddForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var titleInp = document.getElementById("quickTaskTitle");
    var catSel = document.getElementById("quickTaskCategory");
    var dueInp = document.getElementById("quickTaskDue");
    if (!titleInp.value.trim()) return;
    api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        title: titleInp.value.trim(),
        category_id: catSel.value ? Number(catSel.value) : null,
        due_date: dueInp.value || null,
      }),
    }).then(function () {
      titleInp.value = "";
      dueInp.value = "";
      toast("success", "Task added! 🌸");
      return refreshOverview();
    }).catch(function (err) { toast("error", err.message); });
  });

  document.getElementById("addTaskForm").addEventListener("submit", function (e) {
    e.preventDefault();
    var titleInp = document.getElementById("newTaskTitle");
    if (!titleInp.value.trim()) return;
    api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        title: titleInp.value.trim(),
        priority: document.getElementById("newTaskPriority").value,
        due_date: document.getElementById("newTaskDue").value || null,
      }),
    }).then(function () {
      titleInp.value = "";
      document.getElementById("newTaskDue").value = "";
      toast("success", "Task added!");
      return Promise.all([loadTasks(), refreshHistoryBadge()]);
    }).catch(function (err) { toast("error", err.message); });
  });

  document.getElementById("qaNewTask").addEventListener("click", function () {
    document.getElementById("quickTaskTitle").focus();
  });
  document.getElementById("boardAddBtn").addEventListener("click", function () {
    switchView("tasks");
    document.getElementById("newTaskTitle").focus();
  });

  /* ── Edit Task Dialog ── */
  var editDialog = document.getElementById("editDialog");
  function openEditDialog(task) {
    state.editingTaskId = task.id;
    document.getElementById("editTitle").value = task.title;
    document.getElementById("editPriority").value = task.priority;
    document.getElementById("editStatus").value = task.status || (task.done ? "done" : "todo");
    document.getElementById("editCategory").value = task.category_id ? String(task.category_id) : "";
    document.getElementById("editDueDate").value = task.due_date || "";
    document.getElementById("editRecurrence").value = task.recurrence || "none";
    document.getElementById("editReminder").value = task.reminder_at || "";
    document.getElementById("editNotes").value = task.notes || "";
    document.getElementById("editError").textContent = "";

    var tagBox = document.getElementById("editTagsList");
    tagBox.textContent = "";
    var activeIds = {};
    (task.tags || []).forEach(function (t) { activeIds[t.id] = true; });
    if (!state.tags.length) {
      tagBox.appendChild(el("span", "page-subtitle", "Create tags in Settings to label tasks."));
    } else {
      state.tags.forEach(function (tg) {
        var b = el("button", "filter-pill", "#" + tg.name);
        b.type = "button";
        b.dataset.tagId = String(tg.id);
        b.setAttribute("aria-pressed", String(!!activeIds[tg.id]));
        b.addEventListener("click", function () {
          b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"));
        });
        tagBox.appendChild(b);
      });
    }
    editDialog.showModal();
  }

  document.getElementById("editCancelBtn").addEventListener("click", function () { editDialog.close(); });
  document.getElementById("editForm").addEventListener("submit", function (e) {
    e.preventDefault();
    if (!state.editingTaskId) return;
    var tagIds = [];
    document.querySelectorAll("#editTagsList button[data-tag-id]").forEach(function (b) {
      if (b.getAttribute("aria-pressed") === "true") tagIds.push(Number(b.dataset.tagId));
    });
    api("/api/tasks/" + state.editingTaskId, {
      method: "PATCH",
      body: JSON.stringify({
        title: document.getElementById("editTitle").value.trim(),
        priority: document.getElementById("editPriority").value,
        status: document.getElementById("editStatus").value,
        category_id: document.getElementById("editCategory").value ? Number(document.getElementById("editCategory").value) : null,
        due_date: document.getElementById("editDueDate").value || null,
        recurrence: document.getElementById("editRecurrence").value,
        reminder_at: document.getElementById("editReminder").value || null,
        notes: document.getElementById("editNotes").value,
        tag_ids: tagIds,
      }),
    }).then(function () {
      editDialog.close();
      toast("success", "Task updated!");
      return Promise.all([refreshOverview(), loadTasks(), state.activeView === "board" ? loadAllTasks().then(renderBoard) : Promise.resolve()]);
    }).catch(function (err) { document.getElementById("editError").textContent = err.message; });
  });

  /* ── Filters & Search ── */
  var taskSearchTimer = null;
  document.getElementById("taskSearch").addEventListener("input", function () {
    var val = this.value.trim();
    clearTimeout(taskSearchTimer);
    taskSearchTimer = setTimeout(function () { state.search = val; loadTasks(); }, 200);
  });
  document.getElementById("priorityFilter").addEventListener("change", function () { state.priority = this.value; loadTasks(); });
  document.getElementById("categoryFilter").addEventListener("change", function () { state.categoryFilter = this.value; loadTasks(); });
  document.getElementById("sortSelect").addEventListener("change", function () { state.sort = this.value; loadTasks(); });
  document.getElementById("statusFilters").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-status]");
    if (!b) return;
    state.status = b.dataset.status;
    this.querySelectorAll("button[data-status]").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
    loadTasks();
  });
  document.getElementById("favoriteFilterBtn").addEventListener("click", function () {
    state.favoriteOnly = !state.favoriteOnly;
    this.setAttribute("aria-pressed", String(state.favoriteOnly));
    loadTasks();
  });
  document.getElementById("archiveFilterBtn").addEventListener("click", function () {
    state.archivedOnly = !state.archivedOnly;
    this.setAttribute("aria-pressed", String(state.archivedOnly));
    loadTasks();
  });

  var histTimer = null;
  document.getElementById("historySearch").addEventListener("input", function () {
    var val = this.value.trim();
    clearTimeout(histTimer);
    histTimer = setTimeout(function () { state.historySearch = val; loadHistory(); }, 200);
  });
  document.getElementById("historyFilters").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-action]");
    if (!b) return;
    state.historyAction = b.dataset.action;
    this.querySelectorAll("button[data-action]").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
    loadHistory();
  });

  var notesTimer = null;
  document.getElementById("notesSearch").addEventListener("input", function () {
    var val = this.value.trim();
    clearTimeout(notesTimer);
    notesTimer = setTimeout(function () { state.notesSearch = val; loadNotes(); }, 200);
  });

  /* ── Confirm dialog ── */
  var confirmDialog = document.getElementById("confirmDialog");
  function openConfirm(title, desc, fn) {
    document.getElementById("confirmTitle").textContent = title;
    document.getElementById("confirmDesc").textContent = desc;
    state.pendingConfirm = fn;
    confirmDialog.showModal();
  }
  confirmDialog.addEventListener("close", function () {
    var chosen = confirmDialog.returnValue;
    var fn = state.pendingConfirm;
    confirmDialog.returnValue = "";
    state.pendingConfirm = null;
    if (chosen === "confirm" && fn) fn();
  });
  document.getElementById("confirmOkBtn").addEventListener("click", function () { confirmDialog.close("confirm"); });

  document.getElementById("clearDoneBtn").addEventListener("click", function () {
    openConfirm("Clear completed tasks?", "All completed active tasks will be deleted permanently.", function () {
      api("/api/tasks/clear-done", { method: "POST" }).then(function (d) {
        toast("info", "Cleared " + (d.cleared_count || 0) + " completed task(s).");
        return Promise.all([loadTasks(), refreshOverview()]);
      });
    });
  });

  document.getElementById("clearHistoryBtn").addEventListener("click", function () {
    openConfirm("Clear activity history?", "All recorded activity logs for your account will be removed.", function () {
      api("/api/history", { method: "DELETE" }).then(function () {
        toast("info", "Activity history cleared.");
        return loadHistory();
      });
    });
  });

  /* ── Global Search (Cmd+K / Ctrl+K) ── */
  var searchDialog = document.getElementById("searchDialog");
  var globalSearchInput = document.getElementById("globalSearchInput");
  var globalTimer = null;

  function openGlobalSearch() {
    globalSearchInput.value = "";
    document.getElementById("globalSearchResults").textContent = "";
    searchDialog.showModal();
  }

  document.getElementById("globalSearchTrigger").addEventListener("click", openGlobalSearch);
  document.getElementById("searchCloseBtn").addEventListener("click", function () { searchDialog.close(); });
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openGlobalSearch();
    }
  });

  globalSearchInput.addEventListener("input", function () {
    var q = this.value.trim();
    clearTimeout(globalTimer);
    globalTimer = setTimeout(function () {
      var box = document.getElementById("globalSearchResults");
      box.textContent = "";
      if (!q) return;
      api("/api/search?q=" + encodeURIComponent(q)).then(function (data) {
        (data.tasks || []).forEach(function (t) {
          var b = el("button", "search-result-btn");
          b.type = "button";
          b.appendChild(el("span", "", t.title));
          b.appendChild(el("span", "pill pill-pink", "Task"));
          b.addEventListener("click", function () { searchDialog.close(); switchView("tasks"); });
          box.appendChild(b);
        });
        (data.notes || []).forEach(function (n) {
          var b = el("button", "search-result-btn");
          b.type = "button";
          b.appendChild(el("span", "", n.title));
          b.appendChild(el("span", "pill pill-lavender", "Note"));
          b.addEventListener("click", function () { searchDialog.close(); switchView("notes"); });
          box.appendChild(b);
        });
        (data.habits || []).forEach(function (h) {
          var b = el("button", "search-result-btn");
          b.type = "button";
          b.appendChild(el("span", "", h.title));
          b.appendChild(el("span", "pill pill-mint", "Habit"));
          b.addEventListener("click", function () { searchDialog.close(); switchView("habits"); });
          box.appendChild(b);
        });
        if (!box.childNodes.length) {
          box.appendChild(el("p", "page-subtitle", "No results found for \"" + q + "\"."));
        }
      });
    }, 180);
  });

  /* ── Init ── */
  renderTimer();
  Promise.all([loadCategories(), loadTags(), refreshOverview()]);
})();
