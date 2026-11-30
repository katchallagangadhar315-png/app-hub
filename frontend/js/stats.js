/**
 * Personal Stats page controller: summary KPIs, SVG weekly bar chart, most used, never used, and audit log.
 */

import { apiFetch, updateStoredUser } from "./api.js";
import { loadPublicBranding, logout, requireAuth } from "./auth.js";
import { toggleTheme } from "./theme.js";
import { clearEl, el, formatDate, showToast } from "./utils.js";

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}, textContent = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (textContent !== null) node.textContent = String(textContent);
  return node;
}

function renderSummary(data) {
  const host = document.getElementById("stats-summary");
  if (!host) return;
  clearEl(host);

  const metrics = [
    { label: "Total Apps", value: data.total_apps },
    { label: "Total Launches", value: data.total_launches },
    { label: "Favorites", value: data.favorites_count },
    { label: "Never Launched", value: (data.never_used_apps || []).length },
  ];

  metrics.forEach((m) => {
    host.appendChild(
      el(
        "div",
        { className: "card", style: { padding: "16px 18px" } },
        el("div", { className: "text-muted", style: { fontSize: "0.8rem", fontWeight: "600" } }, m.label),
        el("div", { style: { fontSize: "1.75rem", fontWeight: "800", marginTop: "4px" } }, String(m.value))
      )
    );
  });
}

function renderWeeklySvg(points) {
  const host = document.getElementById("weekly-chart-host");
  if (!host) return;
  clearEl(host);

  if (!points || points.length === 0) {
    host.appendChild(el("p", { className: "text-muted" }, "No launch data yet."));
    return;
  }

  const maxCount = Math.max(1, ...points.map((p) => p.launches || 0));
  const width = 480;
  const height = 180;
  const barGap = 14;
  const padX = 16;
  const barWidth = (width - padX * 2 - barGap * (points.length - 1)) / points.length;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "stats-chart-svg",
    role: "img",
    "aria-label": "Launches per week bar chart",
  });

  points.forEach((pt, idx) => {
    const val = pt.launches || 0;
    const barH = Math.max(4, Math.round((val / maxCount) * 118));
    const x = padX + idx * (barWidth + barGap);
    const y = 142 - barH;
    svg.appendChild(
      svgEl("rect", {
        x: x.toFixed(1),
        y: String(y),
        width: barWidth.toFixed(1),
        height: String(barH),
        rx: "6",
        fill: "var(--accent)",
        opacity: val > 0 ? "0.9" : "0.22",
      })
    );
    svg.appendChild(
      svgEl(
        "text",
        {
          x: (x + barWidth / 2).toFixed(1),
          y: String(y - 6),
          "text-anchor": "middle",
          "font-size": "11",
          fill: "var(--text-secondary)",
        },
        val
      )
    );
    svg.appendChild(
      svgEl(
        "text",
        {
          x: (x + barWidth / 2).toFixed(1),
          y: "164",
          "text-anchor": "middle",
          "font-size": "10",
          fill: "var(--text-muted)",
        },
        pt.week_start.slice(5)
      )
    );
  });

  host.appendChild(svg);
}

function renderMostUsed(apps) {
  const host = document.getElementById("most-used-host");
  if (!host) return;
  clearEl(host);

  if (!apps || apps.length === 0) {
    host.appendChild(el("p", { className: "text-muted" }, "Launch apps from your hub to see your most used tools here."));
    return;
  }

  const list = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
  apps.forEach((a) => {
    list.appendChild(
      el(
        "div",
        {
          style: {
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            padding: "8px 10px",
            borderRadius: "var(--radius-md)",
            background: "var(--bg-surface-subtle)",
          },
        },
        el("span", { style: { fontWeight: "600" } }, `${a.icon ? a.icon + " " : ""}${a.name}`),
        el("span", { className: "badge badge-online" }, `${a.launch_count} launches`)
      )
    );
  });
  host.appendChild(list);
}

function renderNeverUsed(apps) {
  const host = document.getElementById("never-used-host");
  if (!host) return;
  clearEl(host);

  if (!apps || apps.length === 0) {
    host.appendChild(el("p", { className: "text-muted" }, "Great! Every active app in your hub has been used at least once."));
    return;
  }

  const list = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
  apps.forEach((a) => {
    list.appendChild(
      el(
        "div",
        {
          style: {
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            padding: "8px 10px",
            borderRadius: "var(--radius-md)",
            background: "var(--bg-surface-subtle)",
            gap: "10px",
          },
        },
        el("span", { style: { fontWeight: "600" } }, `${a.icon ? a.icon + " " : ""}${a.name}`),
        el("span", { className: "text-muted", style: { fontSize: "0.76rem", overflow: "hidden", textOverflow: "ellipsis" } }, a.url)
      )
    );
  });
  host.appendChild(list);
}

function renderAuditLogs(logs) {
  const host = document.getElementById("audit-log-host");
  if (!host) return;
  clearEl(host);

  if (!logs || logs.length === 0) {
    host.appendChild(el("p", { className: "text-muted" }, "No recorded actions yet."));
    return;
  }

  const list = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
  logs.forEach((entry) => {
    const isAi = entry.source === "ai";
    list.appendChild(
      el(
        "div",
        {
          style: {
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            padding: "8px 10px",
            border: "1px solid var(--border-color)",
            borderRadius: "var(--radius-md)",
            gap: "10px",
          },
        },
        el(
          "div",
          {},
          el("div", { style: { fontWeight: "600", fontSize: "0.86rem" } }, entry.action),
          el("div", { className: "text-muted", style: { fontSize: "0.74rem" } }, formatDate(entry.created_at))
        ),
        el("span", { className: `badge ${isAi ? "badge-online" : "badge-muted"}` }, isAi ? "AI" : "UI")
      )
    );
  });
  host.appendChild(list);
}

async function init() {
  const user = await requireAuth();
  if (!user) return;
  loadPublicBranding();

  document.getElementById("stats-logout-btn")?.addEventListener("click", logout);
  document.getElementById("theme-toggle-btn")?.addEventListener("click", async () => {
    const next = toggleTheme();
    try {
      const updated = await apiFetch("/users/me", { method: "PATCH", body: { theme: next } });
      updateStoredUser(updated);
    } catch {
      // Saved locally
    }
  });

  try {
    const stats = await apiFetch("/stats/me");
    renderSummary(stats);
    renderWeeklySvg(stats.launches_per_week);
    renderMostUsed(stats.most_used_apps);
    renderNeverUsed(stats.never_used_apps);
    renderAuditLogs(stats.recent_activity);
  } catch (err) {
    showToast(err.message || "Failed to load personal stats", "error");
  }
}

document.addEventListener("DOMContentLoaded", init);
