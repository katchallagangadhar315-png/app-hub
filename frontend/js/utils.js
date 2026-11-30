/**
 * Shared DOM, formatting, branding, and notification utilities.
 * All dynamic text uses textContent to stay strictly XSS-safe.
 */

import { resolveBackendAssetUrl } from "./api.js";

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, val] of Object.entries(attrs || {})) {
    if (val === null || val === undefined || val === false) continue;
    if (key === "className") {
      node.className = val;
    } else if (key === "dataset" && typeof val === "object") {
      for (const [dk, dv] of Object.entries(val)) {
        node.dataset[dk] = dv;
      }
    } else if (key === "style" && typeof val === "object") {
      Object.assign(node.style, val);
    } else if (key.startsWith("on") && typeof val === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), val);
    } else if (val === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(val));
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  }
  return node;
}

export function clearEl(node) {
  while (node && node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

export function debounce(fn, ms = 180) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

export function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function showToast(message, type = "info", durationMs = 3600) {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = el("div", {
      id: "toast-container",
      className: "toast-container",
      role: "status",
      "aria-live": "polite",
    });
    document.body.appendChild(container);
  }

  const closeBtn = el(
    "button",
    {
      className: "btn btn-ghost btn-sm",
      type: "button",
      "aria-label": "Dismiss notification",
      onClick: () => toast.remove(),
    },
    "×"
  );

  const toast = el(
    "div",
    { className: `toast toast-${type}` },
    el("span", {}, message),
    closeBtn
  );
  container.appendChild(toast);

  if (durationMs > 0) {
    setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, durationMs);
  }
}

export function showUndoToast(message, onUndo, durationMs = 10000) {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = el("div", {
      id: "toast-container",
      className: "toast-container",
      role: "status",
      "aria-live": "polite",
    });
    document.body.appendChild(container);
  }

  let handled = false;
  const undoBtn = el(
    "button",
    {
      className: "btn btn-secondary btn-sm",
      type: "button",
      onClick: async () => {
        if (handled) return;
        handled = true;
        undoBtn.disabled = true;
        await onUndo();
        if (toast.isConnected) toast.remove();
      },
    },
    "Undo"
  );

  const closeBtn = el(
    "button",
    {
      className: "btn btn-ghost btn-sm",
      type: "button",
      "aria-label": "Dismiss notification",
      onClick: () => toast.remove(),
    },
    "×"
  );

  const toast = el(
    "div",
    { className: "toast toast-info" },
    el("span", {}, message),
    undoBtn,
    closeBtn
  );
  container.appendChild(toast);

  if (durationMs > 0) {
    setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, durationMs);
  }
}

function hexToRgb(hex) {
  const clean = (hex || "").replace("#", "");
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return null;
  const num = parseInt(clean, 16);
  return {
    r: (num >> 16) & 255,
    g: (num >> 8) & 255,
    b: num & 255,
  };
}

function darkenHex(hex, amount = 0.14) {
  const rgb = hexToRgb(hex);
  if (!rgb) return "#4338ca";
  const f = 1 - amount;
  const toHex = (n) => Math.max(0, Math.min(255, Math.round(n * f))).toString(16).padStart(2, "0");
  return `#${toHex(rgb.r)}${toHex(rgb.g)}${toHex(rgb.b)}`;
}

export function applySiteBranding(siteSettings) {
  if (!siteSettings) return;
  const root = document.documentElement;
  if (siteSettings.accent_color) {
    const rgb = hexToRgb(siteSettings.accent_color);
    root.style.setProperty("--accent", siteSettings.accent_color);
    root.style.setProperty("--accent-hover", darkenHex(siteSettings.accent_color));
    if (rgb) {
      root.style.setProperty("--accent-rgb", `${rgb.r}, ${rgb.g}, ${rgb.b}`);
      root.style.setProperty("--accent-soft", `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, 0.12)`);
    }
  }
  const titleEl = document.getElementById("brand-title");
  if (titleEl && siteSettings.site_title) {
    titleEl.textContent = siteSettings.site_title;
  }
  const logoEl = document.getElementById("brand-logo");
  if (logoEl && siteSettings.logo_url) {
    logoEl.setAttribute("src", siteSettings.logo_url);
  }
  if (siteSettings.site_title && !document.title.includes(siteSettings.site_title)) {
    const base = document.title.split("—")[0].trim();
    document.title = base ? `${base} — ${siteSettings.site_title}` : siteSettings.site_title;
  }
}

const TILE_COLORS = ["#4f46e5", "#0ea5e9", "#8b5cf6", "#10b981", "#f59e0b", "#ec4899", "#06b6d4"];

export function pickTileColor(name, categoryColor) {
  if (categoryColor && /^#[0-9a-fA-F]{6}$/.test(categoryColor)) return categoryColor;
  let hash = 0;
  for (let i = 0; i < (name || "").length; i++) {
    hash = name.charCodeAt(i) + ((hash << 5) - hash);
  }
  return TILE_COLORS[Math.abs(hash) % TILE_COLORS.length];
}

export function buildAppIcon(app) {
  const iconVal = (app.icon || "").trim();
  if (
    iconVal.startsWith("data:image/") ||
    iconVal.startsWith("/uploads/") ||
    iconVal.startsWith("http://") ||
    iconVal.startsWith("https://")
  ) {
    const srcUrl = iconVal.startsWith("/uploads/") ? resolveBackendAssetUrl(iconVal) : iconVal;
    const wrapper = el("div", { className: "app-icon" });
    const img = el("img", {
      src: srcUrl,
      alt: `${app.name} icon`,
      loading: "lazy",
    });
    img.addEventListener("error", () => {
      clearEl(wrapper);
      wrapper.classList.add("app-icon-letter");
      wrapper.style.backgroundColor = pickTileColor(app.name, app.category?.color);
      wrapper.textContent = (app.name || "A").slice(0, 2).toUpperCase();
    });
    wrapper.appendChild(img);
    return wrapper;
  }

  if (iconVal && /[^\x00-\x7F]/.test(iconVal)) {
    return el("div", { className: "app-icon", "aria-hidden": "true" }, iconVal);
  }

  const letter = (iconVal || app.name || "A").slice(0, 2).toUpperCase();
  const bg = pickTileColor(app.name, app.category?.color);
  return el(
    "div",
    {
      className: "app-icon app-icon-letter",
      style: { backgroundColor: bg },
      "aria-hidden": "true",
    },
    letter
  );
}

export function getStatusBadgeInfo(app) {
  if (app.health_check_enabled === false) {
    return { label: "Unmonitored", cls: "badge-muted" };
  }
  switch (app.last_health_status) {
    case "up":
    case "online":
      return {
        label: app.last_response_time_ms ? `Online · ${app.last_response_time_ms}ms` : "Online",
        cls: "badge-online",
      };
    case "slow":
      return {
        label: app.last_response_time_ms ? `Slow · ${app.last_response_time_ms}ms` : "Slow",
        cls: "badge-slow",
      };
    case "down":
      return { label: "Down", cls: "badge-down" };
    default:
      return { label: "Checking", cls: "badge-muted" };
  }
}
