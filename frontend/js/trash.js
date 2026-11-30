/**
 * Soft-deleted Trash page: list deleted personal apps, Restore or Permanently Delete.
 */

import { apiFetch, updateStoredUser } from "./api.js";
import { loadPublicBranding, logout, requireAuth } from "./auth.js";
import { toggleTheme } from "./theme.js";
import { buildAppIcon, clearEl, el, formatDate, showToast } from "./utils.js";

async function loadTrash() {
  const host = document.getElementById("trash-container");
  if (!host) return;

  try {
    const items = await apiFetch("/apps/trash");
    clearEl(host);

    if (!items || items.length === 0) {
      host.appendChild(
        el(
          "div",
          { className: "empty-state" },
          el("div", { className: "empty-state-icon" }, "🗑️"),
          el("h3", {}, "Trash is empty"),
          el("p", {}, "Apps you remove stay recoverable here for 30 days."),
          el("a", { href: "/", className: "btn btn-secondary" }, "Back to My Hub")
        )
      );
      return;
    }

    const list = el("div", { className: "apps-list" });
    items.forEach((app) => {
      const restoreBtn = el(
        "button",
        {
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: async () => {
            try {
              await apiFetch(`/apps/${app.id}/restore`, { method: "POST" });
              showToast(`Restored ${app.name} to your hub`, "success");
              loadTrash();
            } catch (err) {
              showToast(err.message || "Restore failed", "error");
            }
          },
        },
        "Restore"
      );

      const purgeBtn = el(
        "button",
        {
          type: "button",
          className: "btn btn-ghost btn-sm",
          style: { color: "var(--status-down)" },
          onClick: async () => {
            if (!window.confirm(`Permanently delete "${app.name}"? This cannot be undone.`)) return;
            try {
              await apiFetch(`/apps/${app.id}?permanent=true`, { method: "DELETE" });
              showToast(`Permanently deleted ${app.name}`, "info");
              loadTrash();
            } catch (err) {
              showToast(err.message || "Delete failed", "error");
            }
          },
        },
        "Delete Forever"
      );

      list.appendChild(
        el(
          "div",
          { className: "app-tile" },
          el(
            "div",
            { className: "app-tile-top" },
            el(
              "div",
              { className: "app-identity" },
              buildAppIcon(app),
              el(
                "div",
                { className: "app-title-wrap" },
                el("div", { className: "app-name" }, app.name),
                el("div", { className: "app-category-label" }, `${app.url} · Deleted ${formatDate(app.deleted_at)}`)
              )
            )
          ),
          el("div", { className: "app-meta", style: { gap: "8px" } }, restoreBtn, purgeBtn)
        )
      );
    });
    host.appendChild(list);
  } catch (err) {
    showToast(err.message || "Failed to load Trash", "error");
  }
}

async function init() {
  const user = await requireAuth();
  if (!user) return;
  loadPublicBranding();

  document.getElementById("trash-logout-btn")?.addEventListener("click", logout);
  document.getElementById("theme-toggle-btn")?.addEventListener("click", async () => {
    const next = toggleTheme();
    try {
      const updated = await apiFetch("/users/me", { method: "PATCH", body: { theme: next } });
      updateStoredUser(updated);
    } catch {
      // Saved locally
    }
  });

  await loadTrash();
}

document.addEventListener("DOMContentLoaded", init);
