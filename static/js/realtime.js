/**
 * Campus360 Real-Time In-App Notification Client & Safe Legacy Service Worker Cleanup.
 */
(function () {
  function retireLegacyServiceWorkers() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.getRegistrations()
        .then((registrations) => Promise.all(registrations.map((reg) => reg.unregister())))
        .catch(() => {});
    }
    if ("caches" in window) {
      caches.keys()
        .then((keys) => Promise.all(keys.filter((k) => k.startsWith("campus360-")).map((k) => caches.delete(k))))
        .catch(() => {});
    }
  }

  function updateBellBadge(count) {
    const btn = document.getElementById("campus-notif-btn");
    if (!btn) return;
    let badge = btn.querySelector("[data-unread-badge]");
    const num = Number(count || 0);
    if (num <= 0) {
      if (badge) badge.remove();
      return;
    }
    if (!badge) {
      badge = document.createElement("span");
      badge.setAttribute("data-unread-badge", "true");
      badge.className =
        "absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[#EF4444] px-1 text-[10px] font-bold text-white";
      btn.appendChild(badge);
    }
    badge.textContent = String(num);
  }

  function prependNotificationToDropdown(notif) {
    const menu = document.getElementById("campus-notif-menu");
    if (!menu || !notif) return;
    const list = menu.querySelector("[data-notif-list]");
    if (!list) return;

    const empty = list.querySelector("[data-notif-empty]");
    if (empty) empty.remove();

    const row = document.createElement("div");
    row.className = "flex items-start justify-between gap-2 px-4 py-3 bg-indigo-50/40 dark:bg-indigo-500/5";
    const info = document.createElement("div");
    info.className = "min-w-0 flex-1";

    const title = document.createElement("p");
    title.className = "truncate text-xs font-semibold text-slate-900 dark:text-white";
    title.textContent = notif.title || "Notification";

    const msg = document.createElement("p");
    msg.className = "mt-0.5 line-clamp-2 text-[11px] text-slate-500 dark:text-slate-400";
    msg.textContent = notif.message || "";

    const ts = document.createElement("p");
    ts.className = "mt-1 text-[10px] text-slate-400";
    ts.textContent = "Just now";

    info.appendChild(title);
    info.appendChild(msg);
    info.appendChild(ts);
    row.appendChild(info);
    list.prepend(row);
  }

  function showLiveToast(notif) {
    if (window.Campus360 && typeof window.Campus360.showToast === "function") {
      window.Campus360.showToast(notif.title || "New Campus360 Notification", "info");
    }
  }

  function connectNotificationSocket() {
    const notifBtn = document.getElementById("campus-notif-btn");
    if (!notifBtn || !("WebSocket" in window)) return;

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/ws/notifications/`;
    let reconnectDelay = 3000;

    function openSocket() {
      let socket;
      try {
        socket = new WebSocket(wsUrl);
      } catch (_e) {
        return;
      }
      socket.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (typeof data.unread_count === "number") {
            updateBellBadge(data.unread_count);
          }
          if (data.type === "notification.new" && data.notification) {
            prependNotificationToDropdown(data.notification);
            showLiveToast(data.notification);
          }
        } catch (_err) {
          // ignore malformed messages
        }
      };
      socket.onopen = () => {
        reconnectDelay = 3000;
      };
      socket.onclose = (ev) => {
        if (ev.code === 4401 || ev.code === 4403) return;
        setTimeout(openSocket, reconnectDelay);
        reconnectDelay = Math.min(30000, reconnectDelay * 2);
      };
    }

    openSocket();
  }

  document.addEventListener("DOMContentLoaded", () => {
    retireLegacyServiceWorkers();
    connectNotificationSocket();
  });
})();
