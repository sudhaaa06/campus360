/**
 * Campus360 Phase 2 Enterprise Frontend Runtime
 * Handles theme toggling, collapsible & mobile sidebars, dropdowns,
 * permission-filtered global search, confirmation dialogs, skeletons,
 * password toggles, form submit states, toasts, and Chart.js rendering.
 */
(function () {
  "use strict";

  const THEME_KEY = "campus360-theme";
  const SIDEBAR_KEY = "campus360-sidebar-collapsed";

  function applyTheme(theme) {
    const isDark = theme === "dark";
    document.documentElement.classList.toggle("dark", isDark);
    localStorage.setItem(THEME_KEY, isDark ? "dark" : "light");
    document.querySelectorAll("[data-theme-icon='sun']").forEach((el) => {
      el.classList.toggle("hidden", !isDark);
    });
    document.querySelectorAll("[data-theme-icon='moon']").forEach((el) => {
      el.classList.toggle("hidden", isDark);
    });
    updateChartTheme();
  }

  function initThemeToggle() {
    const current = document.documentElement.classList.contains("dark") ? "dark" : "light";
    applyTheme(current);
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = document.documentElement.classList.contains("dark") ? "light" : "dark";
        applyTheme(next);
        showToast(`Switched to ${next} mode`, "info");
      });
    });
  }

  function initSidebar() {
    const sidebar = document.getElementById("campus-sidebar");
    const backdrop = document.getElementById("campus-sidebar-backdrop");
    const openBtn = document.getElementById("campus-sidebar-open");
    const closeBtn = document.getElementById("campus-sidebar-close");
    const collapseBtn = document.getElementById("campus-sidebar-collapse");
    if (!sidebar) return;

    const setMobileOpen = (open) => {
      sidebar.classList.toggle("-translate-x-full", !open);
      if (backdrop) backdrop.classList.toggle("hidden", !open);
      if (openBtn) openBtn.setAttribute("aria-expanded", String(open));
    };

    if (openBtn) openBtn.addEventListener("click", () => setMobileOpen(true));
    if (closeBtn) closeBtn.addEventListener("click", () => setMobileOpen(false));
    if (backdrop) backdrop.addEventListener("click", () => setMobileOpen(false));

    const applyCollapsed = (collapsed) => {
      sidebar.classList.toggle("c360-collapsed", collapsed);
      localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
      if (collapseBtn) {
        collapseBtn.setAttribute("aria-expanded", String(!collapsed));
      }
    };

    if (localStorage.getItem(SIDEBAR_KEY) === "1") {
      applyCollapsed(true);
    }

    if (collapseBtn) {
      collapseBtn.addEventListener("click", () => {
        applyCollapsed(!sidebar.classList.contains("c360-collapsed"));
      });
    }

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") setMobileOpen(false);
    });

    // Expandable 12-group sidebar submenus
    document.querySelectorAll("[data-nav-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (sidebar.classList.contains("c360-collapsed") && window.innerWidth >= 1024) {
          applyCollapsed(false);
        }
        const targetId = btn.getAttribute("data-nav-toggle");
        const submenu = targetId ? document.getElementById(targetId) : null;
        if (!submenu) return;
        const willOpen = submenu.classList.contains("hidden");
        submenu.classList.toggle("hidden", !willOpen);
        btn.setAttribute("aria-expanded", String(willOpen));
        const chevron = btn.querySelector(".c360-nav-chevron");
        if (chevron) {
          chevron.classList.toggle("rotate-180", willOpen);
        }
      });
    });
  }

  function initDropdowns() {
    const pairs = [
      { btn: document.getElementById("campus-notif-btn"), menu: document.getElementById("campus-notif-menu") },
      { btn: document.getElementById("campus-profile-btn"), menu: document.getElementById("campus-profile-menu") },
    ].filter((pair) => pair.btn && pair.menu);

    const closeAll = () => {
      pairs.forEach(({ btn, menu }) => {
        menu.classList.add("hidden");
        btn.setAttribute("aria-expanded", "false");
      });
    };

    pairs.forEach(({ btn, menu }) => {
      btn.addEventListener("click", (event) => {
        event.stopPropagation();
        const isHidden = menu.classList.contains("hidden");
        closeAll();
        if (isHidden) {
          menu.classList.remove("hidden");
          btn.setAttribute("aria-expanded", "true");
        }
      });
      menu.addEventListener("click", (event) => event.stopPropagation());
    });

    document.addEventListener("click", closeAll);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeAll();
    });
  }

  function initActionMenus() {
    const closeAllMenus = () => {
      document.querySelectorAll("[data-action-menu]").forEach((menu) => {
        menu.classList.add("hidden");
      });
      document.querySelectorAll("[data-action-menu-btn]").forEach((btn) => {
        btn.setAttribute("aria-expanded", "false");
      });
    };

    document.querySelectorAll("[data-action-menu-btn]").forEach((btn) => {
      btn.addEventListener("click", (event) => {
        event.stopPropagation();
        const container = btn.closest("[data-action-menu-container]");
        const menu = container ? container.querySelector("[data-action-menu]") : null;
        if (!menu) return;
        const wasHidden = menu.classList.contains("hidden");
        closeAllMenus();
        if (wasHidden) {
          menu.classList.remove("hidden");
          btn.setAttribute("aria-expanded", "true");
        }
      });
    });

    document.addEventListener("click", closeAllMenus);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeAllMenus();
    });
  }

  function initGlobalSearch() {
    const input = document.getElementById("campus-global-search-input");
    const panel = document.getElementById("campus-global-search-results");
    if (!input || !panel) return;

    const searchUrl = input.getAttribute("data-search-api");
    let debounceTimer = null;

    const hidePanel = () => panel.classList.add("hidden");

    const renderSkeleton = () => {
      panel.classList.remove("hidden");
      panel.innerHTML = `
        <div class="space-y-2.5 p-3">
          <div class="c360-skeleton h-4 w-1/3 rounded"></div>
          <div class="c360-skeleton h-10 w-full rounded-xl"></div>
          <div class="c360-skeleton h-10 w-full rounded-xl"></div>
        </div>
      `;
    };

    const renderResults = (data) => {
      panel.classList.remove("hidden");
      if (!data.flat_results || data.flat_results.length === 0) {
        panel.innerHTML = `
          <div class="p-4 text-center text-xs text-slate-500 dark:text-slate-400">
            No authorized matches for "<span class="font-semibold">${escapeHtml(data.query || "")}</span>".
          </div>
        `;
        return;
      }

      const itemsHtml = data.flat_results
        .map(
          (item) => `
          <a href="${escapeHtml(item.url)}" class="flex items-center justify-between gap-3 rounded-xl px-3 py-2 text-left hover:bg-slate-100 dark:hover:bg-slate-800/80">
            <div class="min-w-0">
              <p class="truncate text-xs font-semibold text-slate-900 dark:text-white">${escapeHtml(item.title)}</p>
              <p class="truncate text-[11px] text-slate-500 dark:text-slate-400">${escapeHtml(item.subtitle)}</p>
            </div>
            <span class="shrink-0 rounded-md bg-indigo-50 px-2 py-0.5 text-[10px] font-semibold text-[#4F46E5] dark:bg-indigo-500/15 dark:text-indigo-300">
              ${escapeHtml(item.category)}
            </span>
          </a>
        `
        )
        .join("");

      panel.innerHTML = `
        <div class="max-h-80 space-y-1 overflow-y-auto p-2">${itemsHtml}</div>
        <div class="border-t border-slate-200 px-3 py-2 text-right dark:border-slate-800">
          <a href="/auth/search/?q=${encodeURIComponent(data.query)}" class="text-xs font-semibold text-[#4F46E5] hover:underline dark:text-indigo-400">
            View all ${Number(data.total)} results →
          </a>
        </div>
      `;
    };

    input.addEventListener("input", () => {
      const q = input.value.trim();
      window.clearTimeout(debounceTimer);
      if (q.length < 2) {
        hidePanel();
        return;
      }
      renderSkeleton();
      debounceTimer = window.setTimeout(async () => {
        try {
          const resp = await fetch(`${searchUrl}?q=${encodeURIComponent(q)}`, {
            headers: { Accept: "application/json" },
          });
          if (!resp.ok) {
            hidePanel();
            return;
          }
          const data = await resp.json();
          renderResults(data);
        } catch (_) {
          hidePanel();
        }
      }, 220);
    });

    document.addEventListener("click", (event) => {
      if (!panel.contains(event.target) && event.target !== input) hidePanel();
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
        event.preventDefault();
        input.focus();
      } else if (event.key === "Escape") {
        hidePanel();
      }
    });
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function initConfirmDialogs() {
    const modal = document.getElementById("campus-confirm-modal");
    const titleEl = document.getElementById("campus-confirm-title");
    const bodyEl = document.getElementById("campus-confirm-body");
    const cancelBtn = document.getElementById("campus-confirm-cancel");
    const proceedBtn = document.getElementById("campus-confirm-proceed");
    if (!modal || !cancelBtn || !proceedBtn) return;

    let pendingForm = null;

    const closeModal = () => {
      modal.classList.add("hidden");
      pendingForm = null;
    };

    document.querySelectorAll("form[data-confirm]").forEach((form) => {
      form.addEventListener("submit", (event) => {
        if (form.getAttribute("data-confirmed") === "true") return;
        event.preventDefault();
        pendingForm = form;
        titleEl.textContent = form.getAttribute("data-confirm-title") || "Confirm Action";
        bodyEl.textContent = form.getAttribute("data-confirm") || "Are you sure you want to proceed?";
        modal.classList.remove("hidden");
        proceedBtn.focus();
      });
    });

    cancelBtn.addEventListener("click", closeModal);
    modal.addEventListener("click", (event) => {
      if (event.target === modal) closeModal();
    });
    proceedBtn.addEventListener("click", () => {
      if (!pendingForm) return;
      pendingForm.setAttribute("data-confirmed", "true");
      const formToSubmit = pendingForm;
      closeModal();
      formToSubmit.submit();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !modal.classList.contains("hidden")) closeModal();
    });
  }

  function initPasswordToggles() {
    document.querySelectorAll("[data-password-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.getAttribute("data-password-toggle");
        const input = document.getElementById(targetId);
        if (!input) return;
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        btn.setAttribute("aria-pressed", String(!showing));
        btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
        const eyeOpen = btn.querySelector("[data-eye='open']");
        const eyeClosed = btn.querySelector("[data-eye='closed']");
        if (eyeOpen && eyeClosed) {
          eyeOpen.classList.toggle("hidden", !showing);
          eyeClosed.classList.toggle("hidden", showing);
        }
      });
    });
  }

  function initLoadingButtons() {
    document.querySelectorAll("form[data-loading-form]").forEach((form) => {
      form.addEventListener("submit", (event) => {
        if (form.hasAttribute("data-confirm") && form.getAttribute("data-confirmed") !== "true") return;
        if (form.dataset.submitting === "1") {
          event.preventDefault();
          return;
        }
        const submitBtn = form.querySelector("button[type='submit']");
        if (!submitBtn || submitBtn.disabled) return;
        form.dataset.submitting = "1";
        const labelEl = submitBtn.querySelector("[data-btn-label]");
        const spinnerEl = submitBtn.querySelector("[data-btn-spinner]");
        const loadingText = submitBtn.getAttribute("data-loading-text") || "Processing...";
        if (labelEl) labelEl.textContent = loadingText;
        if (spinnerEl) spinnerEl.classList.remove("hidden");
        submitBtn.classList.add("opacity-85", "cursor-wait");
        submitBtn.disabled = true;
      });
    });
  }

  function showToast(message, level = "info") {
    const container = document.getElementById("campus-toast-container");
    if (!container || !message) return;

    const palette = {
      success: "border-emerald-500/40 bg-emerald-50 text-emerald-900 dark:bg-emerald-950/90 dark:text-emerald-100",
      error: "border-red-500/40 bg-red-50 text-red-900 dark:bg-red-950/90 dark:text-red-100",
      warning: "border-amber-500/40 bg-amber-50 text-amber-900 dark:bg-amber-950/90 dark:text-amber-100",
      info: "border-indigo-500/40 bg-white text-slate-800 dark:bg-slate-900 dark:text-slate-100",
    };

    const toast = document.createElement("div");
    toast.setAttribute("role", "status");
    toast.className = `c360-toast pointer-events-auto flex items-start gap-3 rounded-xl border px-4 py-3 text-sm shadow-lg ${palette[level] || palette.info}`;

    const textSpan = document.createElement("span");
    textSpan.className = "flex-1 font-medium";
    textSpan.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "ml-2 rounded-lg p-0.5 opacity-60 hover:opacity-100";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "×";
    closeBtn.addEventListener("click", () => toast.remove());

    toast.appendChild(textSpan);
    toast.appendChild(closeBtn);
    container.appendChild(toast);

    window.setTimeout(() => {
      toast.remove();
    }, 5000);
  }

  function initServerToasts() {
    const el = document.getElementById("campus-server-messages");
    if (!el) return;
    try {
      const items = JSON.parse(el.textContent || "[]");
      items.forEach((item) => showToast(item.message, item.level));
    } catch (_) {
      // Ignore malformed message payloads
    }
  }

  const chartInstances = [];

  function updateChartTheme() {
    if (typeof window.Chart === "undefined") return;
    const isDark = document.documentElement.classList.contains("dark");
    const tickColor = isDark ? "#94A3B8" : "#475569";
    const gridColor = isDark ? "rgba(148, 163, 184, 0.12)" : "rgba(148, 163, 184, 0.22)";
    chartInstances.forEach((chart) => {
      if (chart.options.plugins?.legend?.labels) {
        chart.options.plugins.legend.labels.color = tickColor;
      }
      if (chart.options.scales) {
        Object.values(chart.options.scales).forEach((scale) => {
          if (scale.ticks) scale.ticks.color = tickColor;
          if (scale.grid) scale.grid.color = gridColor;
        });
      }
      chart.update();
    });
  }

  function initCharts() {
    if (typeof window.Chart === "undefined") return;
    const palette = ["#4F46E5", "#6366F1", "#10B981", "#F59E0B", "#0EA5E9", "#8B5CF6", "#EF4444"];
    const isDark = document.documentElement.classList.contains("dark");
    const tickColor = isDark ? "#94A3B8" : "#475569";
    const gridColor = isDark ? "rgba(148, 163, 184, 0.12)" : "rgba(148, 163, 184, 0.22)";

    document.querySelectorAll("canvas[data-chart-source]").forEach((canvas) => {
      const sourceId = canvas.getAttribute("data-chart-source");
      const sourceEl = document.getElementById(sourceId);
      const skeletonEl = canvas.parentElement?.querySelector("[data-chart-skeleton]");
      if (!sourceEl) return;
      let spec;
      try {
        spec = JSON.parse(sourceEl.textContent || "{}");
      } catch (_) {
        return;
      }
      if (!spec.labels || !spec.datasets || spec.labels.length === 0) {
        if (skeletonEl) skeletonEl.classList.add("hidden");
        return;
      }

      const chartType = spec.type || "bar";
      const isDoughnut = chartType === "doughnut" || chartType === "pie";
      const isLine = chartType === "line";

      const datasets = spec.datasets.map((ds, idx) => {
        const color = palette[idx % palette.length];
        return {
          label: ds.label,
          data: ds.data,
          backgroundColor: isDoughnut
            ? spec.labels.map((_, i) => palette[i % palette.length])
            : isLine
            ? "rgba(79, 70, 229, 0.14)"
            : color,
          borderColor: isDoughnut ? (isDark ? "#0F172A" : "#FFFFFF") : color,
          borderWidth: isDoughnut ? 2 : isLine ? 2.5 : 0,
          borderRadius: isDoughnut || isLine ? 0 : 6,
          fill: isLine,
          tension: isLine ? 0.32 : 0,
          pointRadius: isLine ? 4 : 0,
          pointHoverRadius: isLine ? 6 : 0,
          maxBarThickness: 38,
        };
      });

      const chart = new window.Chart(canvas, {
        type: chartType,
        data: { labels: spec.labels, datasets },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: {
              position: isDoughnut ? "bottom" : "top",
              labels: { color: tickColor, usePointStyle: true, padding: 14 },
            },
          },
          scales: isDoughnut
            ? {}
            : {
                x: { ticks: { color: tickColor }, grid: { display: false } },
                y: {
                  beginAtZero: true,
                  ticks: { color: tickColor, precision: 0 },
                  grid: { color: gridColor },
                },
              },
        },
      });
      if (skeletonEl) skeletonEl.classList.add("hidden");
      chartInstances.push(chart);
    });
  }

  function hidePageLoader() {
    const overlay = document.getElementById("campus-loading-page");
    if (!overlay) return;
    overlay.classList.add("c360-loader-hidden");
  }

  function initLoadingPage() {
    const skipBtn = document.getElementById("campus-loading-skip");
    if (skipBtn) {
      skipBtn.addEventListener("click", hidePageLoader);
    }
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) hidePageLoader();
    });
  }

  window.Campus360 = { showToast, hidePageLoader };

  document.addEventListener("DOMContentLoaded", () => {
    initThemeToggle();
    initSidebar();
    initDropdowns();
    initActionMenus();
    initGlobalSearch();
    initConfirmDialogs();
    initPasswordToggles();
    initLoadingButtons();
    initServerToasts();
    initCharts();
    initLoadingPage();
    if (typeof window.lucide !== "undefined") {
      window.lucide.createIcons();
    }
  });
})();
