/* Theme toggle (respects system default, stores override only when diverging)
   and accessible :user-invalid ARIA synchronization. */
(function () {
  "use strict";

  var STORAGE_KEY = "color-scheme";
  var meta = document.querySelector('meta[name="color-scheme"]');
  var mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");

  function getSystemScheme() {
    return mediaQuery.matches ? "dark" : "light";
  }

  function getCurrentScheme() {
    if (meta && (meta.content === "light" || meta.content === "dark")) {
      return meta.content;
    }
    return getSystemScheme();
  }

  function updateToggleLabel(btn) {
    if (!btn) return;
    var current = getCurrentScheme();
    var next = current === "dark" ? "light" : "dark";
    btn.setAttribute("aria-label", "Switch to " + next + " theme");
    btn.setAttribute("title", "Switch to " + next + " theme");
  }

  function applyStoredScheme() {
    if (!meta) return;
    try {
      var saved = localStorage.getItem(STORAGE_KEY);
      meta.content = saved === "light" || saved === "dark" ? saved : "light dark";
    } catch (err) {
      meta.content = "light dark";
    }
    updateToggleLabel(document.getElementById("themeToggle"));
  }

  function toggleScheme() {
    if (!meta) return;
    var target = getCurrentScheme() === "dark" ? "light" : "dark";
    var system = getSystemScheme();

    try {
      if (target === system) {
        localStorage.removeItem(STORAGE_KEY);
        meta.content = "light dark";
      } else {
        localStorage.setItem(STORAGE_KEY, target);
        meta.content = target;
      }
    } catch (err) {
      meta.content = target;
    }

    updateToggleLabel(document.getElementById("themeToggle"));
  }

  var toggleBtn = document.getElementById("themeToggle");
  if (toggleBtn) {
    updateToggleLabel(toggleBtn);
    toggleBtn.addEventListener("click", toggleScheme);
  }

  window.addEventListener("storage", function (e) {
    if (e.key === STORAGE_KEY) applyStoredScheme();
  });

  if (mediaQuery.addEventListener) {
    mediaQuery.addEventListener("change", function () {
      updateToggleLabel(document.getElementById("themeToggle"));
    });
  }

  /* Sync aria-invalid and aria-describedby with :user-invalid without premature errors */
  var flagged = new WeakSet();

  function linkError(el, shown) {
    var errorId = el.dataset.error;
    if (!errorId) return;
    var ids = (el.getAttribute("aria-describedby") || "")
      .split(/\s+/)
      .filter(function (id) {
        return id && id !== errorId;
      });
    if (shown) ids.push(errorId);
    if (ids.length) {
      el.setAttribute("aria-describedby", ids.join(" "));
    } else {
      el.removeAttribute("aria-describedby");
    }
  }

  function syncAria(el) {
    if (!el || !el.matches || !el.matches("input, select, textarea")) return;
    var invalid = false;
    try {
      invalid = el.matches(":user-invalid");
    } catch (err) {
      invalid = !el.validity.valid;
    }
    if (invalid) {
      el.setAttribute("aria-invalid", "true");
      linkError(el, true);
      flagged.add(el);
    } else if (flagged.has(el) || el.getAttribute("aria-invalid") !== "true") {
      el.setAttribute("aria-invalid", "false");
      linkError(el, false);
      flagged.delete(el);
    }
  }

  document.querySelectorAll("input, select, textarea").forEach(syncAria);
  document.addEventListener("blur", function (e) { syncAria(e.target); }, true);
  document.addEventListener("input", function (e) {
    if (e.target.hasAttribute && e.target.hasAttribute("aria-invalid")) syncAria(e.target);
  });
  document.addEventListener("invalid", function (e) { syncAria(e.target); }, true);
})();
