/**
 * Personal App Hub Launcher Controller:
 * - Category-grouped & flat sorting, Favorites & Recently Used rows
 * - Grid / List toggle, type-to-launch search (Enter opens first match), "/" shortcut
 * - Drag-and-drop tile reordering (POST /apps/reorder)
 * - Add / Edit App Modal (+ custom icon upload), Browse Global Catalog Modal, Category Manager Modal
 * - Soft Delete with 10s Undo toast, JSON Export & Import
 */

import { apiFetch, updateStoredUser } from "./api.js";
import { logout, requireAuth } from "./auth.js";
import { toggleTheme } from "./theme.js";
import {
  applySiteBranding,
  buildAppIcon,
  clearEl,
  debounce,
  el,
  getStatusBadgeInfo,
  showToast,
  showUndoToast,
} from "./utils.js";

const state = {
  user: null,
  apps: [],
  categories: [],
  search: "",
  categoryId: "all",
  tag: "all",
  status: "all",
  sort: "custom",
  viewMode: "grid",
  dragAppId: null,
};

function getFavoriteApps() {
  return state.apps.filter((a) => a.is_favorite);
}

function getRecentApps() {
  return [...state.apps]
    .filter((a) => a.last_launched_at)
    .sort((a, b) => new Date(b.last_launched_at) - new Date(a.last_launched_at))
    .slice(0, 8);
}

function getCategoryById(catId) {
  return state.categories.find((c) => c.id === catId) || null;
}

function hydrateAppCategories() {
  const catMap = new Map(state.categories.map((c) => [c.id, c]));
  state.apps.forEach((a) => {
    a.category = a.category_id ? catMap.get(a.category_id) || a.category || null : null;
  });
}

async function fetchHubData() {
  const [appsRes, cats] = await Promise.all([
    apiFetch("/apps?page_size=200&sort=position"),
    apiFetch("/categories"),
  ]);
  state.categories = cats || [];
  state.apps = appsRes.items || [];
  hydrateAppCategories();
}

function openIframeModal(appName, url) {
  const modal = document.getElementById("iframe-modal");
  const titleEl = document.getElementById("iframe-modal-title");
  const frameEl = document.getElementById("iframe-modal-frame");
  const extEl = document.getElementById("iframe-external-link");
  if (!modal || !titleEl || !frameEl || !extEl) return;

  titleEl.textContent = appName;
  frameEl.src = url;
  extEl.href = url;
  modal.classList.remove("hidden");
}

function closeIframeModal() {
  const modal = document.getElementById("iframe-modal");
  const frameEl = document.getElementById("iframe-modal-frame");
  if (frameEl) frameEl.src = "about:blank";
  modal?.classList.add("hidden");
}

async function handleLaunch(app) {
  try {
    const res = await apiFetch(`/apps/${app.id}/launch`, { method: "POST" });
    app.launch_count = (app.launch_count || 0) + 1;
    app.last_launched_at = new Date().toISOString();
    renderRecents();

    if (res.open_mode === "iframe") {
      openIframeModal(res.name, res.url);
    } else if (res.open_mode === "same_tab") {
      window.location.href = res.url;
    } else {
      const win = window.open(res.url, "_blank", "noopener,noreferrer");
      if (!win) {
        showToast(`Popup blocked — open ${res.name}: ${res.url}`, "warning");
      }
    }
  } catch (err) {
    showToast(err.message || "Unable to launch app", "error");
  }
}

async function toggleFavorite(app, btnEl) {
  const prev = Boolean(app.is_favorite);
  try {
    if (prev) {
      await apiFetch(`/favorites/${app.id}`, { method: "DELETE" });
      app.is_favorite = false;
      showToast(`Removed ${app.name} from Favorites`, "info");
    } else {
      await apiFetch(`/favorites/${app.id}`, { method: "POST" });
      app.is_favorite = true;
      showToast(`Pinned ${app.name} to Favorites`, "success");
    }
    if (btnEl) {
      btnEl.classList.toggle("active", app.is_favorite);
      btnEl.textContent = app.is_favorite ? "★" : "☆";
      btnEl.setAttribute("aria-pressed", String(app.is_favorite));
    }
    renderFavorites();
  } catch (err) {
    showToast(err.message || "Could not update favorite", "error");
  }
}

async function handleDeleteApp(app) {
  try {
    await apiFetch(`/apps/${app.id}`, { method: "DELETE" });
    state.apps = state.apps.filter((a) => a.id !== app.id);
    populateTagFilter();
    renderAllSections();

    showUndoToast(`Moved "${app.name}" to Trash.`, async () => {
      try {
        const restored = await apiFetch(`/apps/${app.id}/restore`, { method: "POST" });
        state.apps.push(restored);
        hydrateAppCategories();
        populateTagFilter();
        renderAllSections();
        showToast(`Restored "${restored.name}".`, "success");
      } catch (err) {
        showToast(err.message || "Could not restore app", "error");
      }
    });
  } catch (err) {
    showToast(err.message || "Could not delete app", "error");
  }
}

async function handleTileDrop(targetApp) {
  if (!state.dragAppId || state.dragAppId === targetApp.id) return;
  const fromIdx = state.apps.findIndex((a) => a.id === state.dragAppId);
  const toIdx = state.apps.findIndex((a) => a.id === targetApp.id);
  if (fromIdx === -1 || toIdx === -1) return;

  const [moved] = state.apps.splice(fromIdx, 1);
  state.apps.splice(toIdx, 0, moved);
  state.apps.forEach((a, idx) => {
    a.position = idx + 1;
  });
  state.sort = "custom";
  const sortSelect = document.getElementById("sort-select");
  if (sortSelect) sortSelect.value = "custom";
  renderAllSections();

  try {
    await apiFetch("/apps/reorder", {
      method: "POST",
      body: { ordered_ids: state.apps.map((a) => a.id) },
    });
  } catch (err) {
    showToast(err.message || "Could not save tile order", "error");
  }
}

function createAppTile(app, { draggable = true } = {}) {
  const badge = getStatusBadgeInfo(app);

  const editBtn = el(
    "button",
    {
      type: "button",
      className: "tile-icon-btn",
      title: `Edit ${app.name}`,
      "aria-label": `Edit ${app.name}`,
      onClick: (e) => {
        e.stopPropagation();
        openAppEditorModal(app);
      },
    },
    "✎"
  );

  const delBtn = el(
    "button",
    {
      type: "button",
      className: "tile-icon-btn danger",
      title: `Move ${app.name} to Trash`,
      "aria-label": `Remove ${app.name}`,
      onClick: (e) => {
        e.stopPropagation();
        handleDeleteApp(app);
      },
    },
    "🗑"
  );

  const favBtn = el(
    "button",
    {
      type: "button",
      className: `fav-btn ${app.is_favorite ? "active" : ""}`,
      title: app.is_favorite ? "Remove from Favorites" : "Pin to Favorites",
      "aria-label": `${app.is_favorite ? "Unfavorite" : "Favorite"} ${app.name}`,
      "aria-pressed": String(Boolean(app.is_favorite)),
      onClick: (e) => {
        e.stopPropagation();
        toggleFavorite(app, favBtn);
      },
    },
    app.is_favorite ? "★" : "☆"
  );

  const tagsWrap = el(
    "div",
    { className: "app-tags" },
    ...(app.tags || []).slice(0, 3).map((t) => el("span", { className: "chip" }, t))
  );

  const statusPill = el(
    "span",
    { className: `badge ${badge.cls}` },
    el("span", { className: "badge-dot", "aria-hidden": "true" }),
    badge.label
  );

  const catObj = app.category || getCategoryById(app.category_id);

  const tile = el(
    "article",
    {
      className: "app-tile",
      tabIndex: "0",
      role: "button",
      draggable: draggable ? "true" : "false",
      "aria-label": `Open ${app.name}`,
      dataset: { appId: String(app.id) },
      onClick: () => handleLaunch(app),
      onKeydown: (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          handleLaunch(app);
        }
      },
    },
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
          el("div", { className: "app-category-label" }, catObj?.name || "Uncategorized")
        )
      ),
      el("div", { className: "tile-actions" }, editBtn, delBtn, favBtn)
    ),
    el("p", { className: "app-desc" }, app.description || app.url),
    el("div", { className: "app-meta" }, statusPill, tagsWrap)
  );

  if (draggable) {
    tile.addEventListener("dragstart", (e) => {
      state.dragAppId = app.id;
      tile.classList.add("dragging");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", String(app.id));
      }
    });
    tile.addEventListener("dragend", () => {
      state.dragAppId = null;
      tile.classList.remove("dragging");
      document.querySelectorAll(".app-tile.drag-over").forEach((elNode) => elNode.classList.remove("drag-over"));
    });
    tile.addEventListener("dragover", (e) => {
      if (state.dragAppId && state.dragAppId !== app.id) {
        e.preventDefault();
        tile.classList.add("drag-over");
      }
    });
    tile.addEventListener("dragleave", () => tile.classList.remove("drag-over"));
    tile.addEventListener("drop", (e) => {
      e.preventDefault();
      tile.classList.remove("drag-over");
      handleTileDrop(app);
    });
  }

  return tile;
}

function getFilteredApps() {
  const q = state.search.trim().toLowerCase();
  const list = state.apps.filter((app) => {
    if (state.categoryId !== "all" && String(app.category_id) !== String(state.categoryId)) {
      return false;
    }
    if (state.tag !== "all" && !(app.tags || []).some((t) => t.toLowerCase() === state.tag.toLowerCase())) {
      return false;
    }
    if (state.status !== "all" && app.last_health_status !== state.status) {
      return false;
    }
    if (q) {
      const catName = (app.category || getCategoryById(app.category_id))?.name || "";
      const hay = [app.name, app.url, app.description, catName, ...(app.tags || [])].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (state.sort === "most_used") {
    list.sort((a, b) => (b.launch_count || 0) - (a.launch_count || 0) || a.name.localeCompare(b.name));
  } else if (state.sort === "recently_added") {
    list.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
  } else if (state.sort === "name") {
    list.sort((a, b) => a.name.localeCompare(b.name));
  } else {
    list.sort((a, b) => (a.position || 0) - (b.position || 0) || a.id - b.id);
  }
  return list;
}

function isFilteringActive() {
  return Boolean(state.search.trim()) || state.categoryId !== "all" || state.tag !== "all" || state.status !== "all";
}

function renderFavorites() {
  const section = document.getElementById("favorites-section");
  const container = document.getElementById("favorites-grid");
  const countEl = document.getElementById("favorites-count");
  if (!section || !container) return;

  const favs = getFavoriteApps();
  if (isFilteringActive() || favs.length === 0) {
    section.classList.add("hidden");
    return;
  }

  section.classList.remove("hidden");
  if (countEl) countEl.textContent = `${favs.length}`;
  container.className = state.viewMode === "list" ? "apps-list" : "apps-grid";
  clearEl(container);
  favs.forEach((app) => container.appendChild(createAppTile(app, { draggable: false })));
}

function renderRecents() {
  const section = document.getElementById("recent-section");
  const container = document.getElementById("recent-grid");
  const countEl = document.getElementById("recent-count");
  if (!section || !container) return;

  const recents = getRecentApps();
  if (isFilteringActive() || recents.length === 0) {
    section.classList.add("hidden");
    return;
  }

  section.classList.remove("hidden");
  if (countEl) countEl.textContent = `${recents.length}`;
  container.className = state.viewMode === "list" ? "apps-list" : "apps-grid";
  clearEl(container);
  recents.forEach((app) => container.appendChild(createAppTile(app, { draggable: false })));
}

function renderCatalog() {
  const host = document.getElementById("catalog-container");
  if (!host) return;
  clearEl(host);

  const filtered = getFilteredApps();
  if (filtered.length === 0) {
    const emptyBtn =
      state.apps.length === 0
        ? el(
            "button",
            { type: "button", className: "btn btn-primary", onClick: () => openCatalogModal() },
            "Browse 200+ Apps"
          )
        : el("button", { type: "button", className: "btn btn-secondary", onClick: resetFilters }, "Reset Filters");

    host.appendChild(
      el(
        "div",
        { className: "empty-state" },
        el("div", { className: "empty-state-icon" }, state.apps.length === 0 ? "🚀" : "🔍"),
        el("h3", {}, state.apps.length === 0 ? "Your hub is ready" : "No matching apps"),
        el(
          "p",
          {},
          state.apps.length === 0
            ? "Add your favorite apps manually, pick from the 200+ app catalog, or ask Hub AI (Ctrl+J)!"
            : "Try clearing your search or switching filters."
        ),
        emptyBtn
      )
    );
    return;
  }

  const containerClass = state.viewMode === "list" ? "apps-list" : "apps-grid";
  const isFlat = (state.sort !== "custom" && state.sort !== "name") || isFilteringActive();

  if (isFlat) {
    const grid = el("div", { className: containerClass });
    filtered.forEach((app) => grid.appendChild(createAppTile(app)));
    host.appendChild(
      el(
        "section",
        { className: "section-block" },
        el(
          "div",
          { className: "section-header" },
          el("h2", { className: "section-title" }, "My Apps"),
          el("span", { className: "section-count" }, `${filtered.length}`)
        ),
        grid
      )
    );
    return;
  }

  const groups = new Map();
  state.categories.forEach((c) => groups.set(c.id, { category: c, apps: [] }));
  const uncategorized = [];

  filtered.forEach((app) => {
    if (app.category_id && groups.has(app.category_id)) {
      groups.get(app.category_id).apps.push(app);
    } else {
      uncategorized.push(app);
    }
  });

  for (const { category, apps } of groups.values()) {
    if (apps.length === 0) continue;
    const grid = el("div", { className: containerClass });
    apps.forEach((app) => grid.appendChild(createAppTile(app)));
    host.appendChild(
      el(
        "section",
        { className: "section-block" },
        el(
          "div",
          { className: "section-header" },
          el("span", { className: "pill-dot", style: { backgroundColor: category.color } }),
          el("h2", { className: "section-title" }, category.name),
          el("span", { className: "section-count" }, `${apps.length}`)
        ),
        grid
      )
    );
  }

  if (uncategorized.length > 0) {
    const grid = el("div", { className: containerClass });
    uncategorized.forEach((app) => grid.appendChild(createAppTile(app)));
    host.appendChild(
      el(
        "section",
        { className: "section-block" },
        el(
          "div",
          { className: "section-header" },
          el("h2", { className: "section-title" }, "Other Tools"),
          el("span", { className: "section-count" }, `${uncategorized.length}`)
        ),
        grid
      )
    );
  }
}

function renderAllSections() {
  renderFavorites();
  renderRecents();
  renderCatalog();
}

function renderCategoryPills() {
  const host = document.getElementById("category-pills");
  if (!host) return;
  clearEl(host);

  const makePill = (id, label, color = null) =>
    el(
      "button",
      {
        type: "button",
        className: `pill-btn ${String(state.categoryId) === String(id) ? "active" : ""}`,
        onClick: () => {
          state.categoryId = id;
          renderCategoryPills();
          renderAllSections();
        },
      },
      color ? el("span", { className: "pill-dot", style: { backgroundColor: color } }) : null,
      label
    );

  host.appendChild(makePill("all", "All Apps"));
  state.categories.forEach((cat) => host.appendChild(makePill(cat.id, cat.name, cat.color)));
}

function populateTagFilter() {
  const selectEl = document.getElementById("filter-tag");
  if (!selectEl) return;
  const tags = new Set();
  state.apps.forEach((a) => (a.tags || []).forEach((t) => tags.add(t)));
  clearEl(selectEl);
  selectEl.appendChild(el("option", { value: "all" }, "All Tags"));
  [...tags].sort((a, b) => a.localeCompare(b)).forEach((t) => {
    selectEl.appendChild(el("option", { value: t }, t));
  });
}

function resetFilters() {
  state.search = "";
  state.categoryId = "all";
  state.tag = "all";
  state.status = "all";
  state.sort = "custom";
  const searchInput = document.getElementById("search-input");
  if (searchInput) searchInput.value = "";
  const tagSelect = document.getElementById("filter-tag");
  if (tagSelect) tagSelect.value = "all";
  const statusSelect = document.getElementById("filter-status");
  if (statusSelect) statusSelect.value = "all";
  const sortSelect = document.getElementById("sort-select");
  if (sortSelect) sortSelect.value = "custom";
  renderCategoryPills();
  renderAllSections();
}

async function setViewMode(mode) {
  state.viewMode = mode;
  localStorage.setItem("apphub_view_mode", mode);
  document.getElementById("view-grid-btn")?.classList.toggle("active", mode === "grid");
  document.getElementById("view-list-btn")?.classList.toggle("active", mode === "list");
  renderAllSections();
  try {
    const updated = await apiFetch("/users/me", {
      method: "PATCH",
      body: { view_mode: mode },
    });
    state.user = updated;
    updateStoredUser(updated);
  } catch {
    // Saved locally
  }
}

// ==================== ADD / EDIT APP MODAL ====================

function openAppEditorModal(existingApp = null) {
  const modal = document.getElementById("app-editor-modal");
  const titleEl = document.getElementById("app-editor-title");
  const idEl = document.getElementById("app-edit-id");
  const catSel = document.getElementById("app-edit-category");
  const iconUploadWrap = document.getElementById("app-icon-upload-wrap");
  const fileEl = document.getElementById("app-edit-icon-file");

  clearEl(catSel);
  catSel.appendChild(el("option", { value: "" }, "Uncategorized"));
  state.categories.forEach((c) => catSel.appendChild(el("option", { value: String(c.id) }, c.name)));

  if (fileEl) fileEl.value = "";

  if (existingApp) {
    titleEl.textContent = `Edit ${existingApp.name}`;
    idEl.value = String(existingApp.id);
    document.getElementById("app-edit-name").value = existingApp.name;
    document.getElementById("app-edit-url").value = existingApp.url;
    catSel.value = existingApp.category_id ? String(existingApp.category_id) : "";
    document.getElementById("app-edit-open-mode").value = existingApp.open_mode || "new_tab";
    const iconInput = document.getElementById("app-edit-icon");
    const isUploadedImg = (existingApp.icon || "").startsWith("data:image/");
    iconInput.value = isUploadedImg ? "" : (existingApp.icon || "");
    iconInput.placeholder = isUploadedImg ? "Uploaded image (leave blank to keep)" : "e.g. 💻";
    iconInput.dataset.existingDataIcon = isUploadedImg ? existingApp.icon : "";
    document.getElementById("app-edit-tags").value = (existingApp.tags || []).join(", ");
    document.getElementById("app-edit-desc").value = existingApp.description || "";
    document.getElementById("app-edit-fav").checked = Boolean(existingApp.is_favorite);
    document.getElementById("app-edit-health").checked = existingApp.health_check_enabled !== false;
    iconUploadWrap.classList.remove("hidden");
  } else {
    titleEl.textContent = "Add App to My Hub";
    idEl.value = "";
    document.getElementById("app-editor-form").reset();
    const iconInput = document.getElementById("app-edit-icon");
    iconInput.placeholder = "e.g. 💻";
    iconInput.dataset.existingDataIcon = "";
    document.getElementById("app-edit-health").checked = true;
    iconUploadWrap.classList.remove("hidden");
  }

  modal.classList.remove("hidden");
  document.getElementById("app-edit-name").focus();
}

function closeAppEditorModal() {
  document.getElementById("app-editor-modal")?.classList.add("hidden");
}

function setupAppEditorModal() {
  document.getElementById("open-add-app-btn")?.addEventListener("click", () => openAppEditorModal(null));
  document.getElementById("app-editor-close")?.addEventListener("click", closeAppEditorModal);
  document.getElementById("app-editor-cancel")?.addEventListener("click", closeAppEditorModal);

  document.getElementById("app-editor-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = document.getElementById("app-edit-id").value;
    const catRaw = document.getElementById("app-edit-category").value;
    const tagsRaw = document.getElementById("app-edit-tags").value;
    const iconEl = document.getElementById("app-edit-icon");
    const typedIcon = iconEl.value.trim();
    const resolvedIcon = typedIcon || iconEl.dataset.existingDataIcon || "";
    const payload = {
      name: document.getElementById("app-edit-name").value.trim(),
      url: document.getElementById("app-edit-url").value.trim(),
      category_id: catRaw ? Number(catRaw) : null,
      open_mode: document.getElementById("app-edit-open-mode").value,
      icon: resolvedIcon,
      tags: tagsRaw.split(",").map((t) => t.trim()).filter(Boolean),
      description: document.getElementById("app-edit-desc").value.trim(),
      is_favorite: document.getElementById("app-edit-fav").checked,
      health_check_enabled: document.getElementById("app-edit-health").checked,
    };

    const btn = document.getElementById("app-editor-submit");
    btn.disabled = true;
    try {
      let saved;
      if (editId) {
        saved = await apiFetch(`/apps/${editId}`, { method: "PATCH", body: payload });
      } else {
        saved = await apiFetch("/apps", { method: "POST", body: payload });
      }

      const fileInput = document.getElementById("app-edit-icon-file");
      if (fileInput?.files?.length) {
        const fd = new FormData();
        fd.append("file", fileInput.files[0]);
        saved = await apiFetch(`/apps/${saved.id}/icon`, { method: "POST", body: fd });
      }

      await fetchHubData();
      populateTagFilter();
      renderCategoryPills();
      renderAllSections();
      closeAppEditorModal();
      showToast(editId ? `Updated ${saved.name}` : `Added ${saved.name} to your hub`, "success");
    } catch (err) {
      showToast(err.message || "Could not save app", "error");
    } finally {
      btn.disabled = false;
    }
  });
}

// ==================== GLOBAL CATALOG PICKER ====================

async function loadCatalogPicker() {
  const q = document.getElementById("catalog-search-input")?.value.trim() || "";
  const cat = document.getElementById("catalog-category-filter")?.value || "";
  const host = document.getElementById("catalog-picker-list");
  if (!host) return;

  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (cat) params.set("category", cat);

  try {
    const items = await apiFetch(`/catalog?${params.toString()}`);
    const catSelect = document.getElementById("catalog-category-filter");
    if (catSelect && catSelect.options.length <= 1 && !cat) {
      const uniqueCats = [...new Set(items.map((i) => i.category).filter(Boolean))].sort();
      uniqueCats.forEach((cName) => catSelect.appendChild(el("option", { value: cName }, cName)));
    }

    clearEl(host);
    if (items.length === 0) {
      host.appendChild(el("p", { className: "text-muted" }, "No matching apps in the catalog."));
      return;
    }

    items.slice(0, 60).forEach((item) => {
      const inHub = Boolean(item.already_added ?? item.in_hub);
      const addBtn = el(
        "button",
        {
          type: "button",
          className: `btn btn-sm ${inHub ? "btn-secondary" : "btn-primary"}`,
          disabled: inHub,
          onClick: async () => {
            addBtn.disabled = true;
            try {
              await apiFetch(`/catalog/${item.id}/add`, { method: "POST" });
              addBtn.textContent = "✓ Added";
              addBtn.className = "btn btn-sm btn-secondary";
              await fetchHubData();
              populateTagFilter();
              renderCategoryPills();
              renderAllSections();
              showToast(`Added ${item.name} to your hub`, "success");
            } catch (err) {
              addBtn.disabled = false;
              showToast(err.message || "Could not add app", "error");
            }
          },
        },
        inHub ? "✓ Added" : "+ Add"
      );

      host.appendChild(
        el(
          "div",
          { className: "catalog-picker-item" },
          el(
            "div",
            {},
            el(
              "div",
              { className: "catalog-picker-head" },
              el("span", { style: { fontSize: "1.2rem" } }, item.icon || "🌐"),
              el("span", { className: "catalog-picker-title" }, item.name)
            ),
            el("div", { className: "text-muted", style: { fontSize: "0.73rem", marginTop: "2px" } }, item.category),
            el("p", { className: "catalog-picker-desc", style: { marginTop: "4px" } }, item.description || item.url)
          ),
          addBtn
        )
      );
    });
  } catch (err) {
    showToast(err.message || "Failed to load catalog", "error");
  }
}

function openCatalogModal() {
  document.getElementById("catalog-modal")?.classList.remove("hidden");
  loadCatalogPicker();
  document.getElementById("catalog-search-input")?.focus();
}

function setupCatalogModal() {
  document.getElementById("open-catalog-btn")?.addEventListener("click", openCatalogModal);
  document.getElementById("catalog-modal-close")?.addEventListener("click", () => {
    document.getElementById("catalog-modal")?.classList.add("hidden");
  });
  document.getElementById("catalog-search-input")?.addEventListener("input", debounce(loadCatalogPicker, 180));
  document.getElementById("catalog-category-filter")?.addEventListener("change", loadCatalogPicker);
}

// ==================== CATEGORY MANAGER MODAL ====================

function renderCategoryManager() {
  const listEl = document.getElementById("cat-manage-list");
  if (!listEl) return;
  clearEl(listEl);

  if (state.categories.length === 0) {
    listEl.appendChild(el("p", { className: "text-muted" }, "No categories yet."));
    return;
  }

  state.categories.forEach((cat, idx) => {
    const nameInput = el("input", { className: "form-control", value: cat.name, style: { flex: "1" }, maxlength: "80" });
    const colorInput = el("input", {
      type: "color",
      value: cat.color || "#4f46e5",
      style: { width: "36px", height: "34px", border: "1px solid var(--border-color)", background: "transparent" },
    });

    const saveBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-secondary btn-sm",
        onClick: async () => {
          try {
            await apiFetch(`/categories/${cat.id}`, {
              method: "PATCH",
              body: { name: nameInput.value.trim(), color: colorInput.value },
            });
            await fetchHubData();
            renderCategoryPills();
            renderAllSections();
            renderCategoryManager();
            showToast("Category updated", "success");
          } catch (err) {
            showToast(err.message || "Update failed", "error");
          }
        },
      },
      "Save"
    );

    const upBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-ghost btn-sm",
        disabled: idx === 0,
        title: "Move up",
        onClick: async () => {
          const ids = state.categories.map((c) => c.id);
          [ids[idx - 1], ids[idx]] = [ids[idx], ids[idx - 1]];
          await apiFetch("/categories/reorder", { method: "PUT", body: { ordered_ids: ids } });
          await fetchHubData();
          renderCategoryPills();
          renderAllSections();
          renderCategoryManager();
        },
      },
      "↑"
    );

    const delBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-ghost btn-sm",
        title: "Delete category (apps move to Uncategorized)",
        onClick: async () => {
          try {
            await apiFetch(`/categories/${cat.id}`, { method: "DELETE" });
            await fetchHubData();
            renderCategoryPills();
            renderAllSections();
            renderCategoryManager();
            showToast(`Deleted "${cat.name}"`, "info");
          } catch (err) {
            showToast(err.message || "Delete failed", "error");
          }
        },
      },
      "🗑"
    );

    listEl.appendChild(el("div", { className: "cat-manage-row" }, colorInput, nameInput, upBtn, saveBtn, delBtn));
  });
}

function setupCategoriesModal() {
  document.getElementById("open-categories-btn")?.addEventListener("click", () => {
    renderCategoryManager();
    document.getElementById("categories-modal")?.classList.remove("hidden");
  });
  document.getElementById("categories-modal-close")?.addEventListener("click", () => {
    document.getElementById("categories-modal")?.classList.add("hidden");
  });

  document.getElementById("category-create-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const nameIn = document.getElementById("cat-new-name");
    const colorIn = document.getElementById("cat-new-color");
    try {
      await apiFetch("/categories", {
        method: "POST",
        body: { name: nameIn.value.trim(), color: colorIn.value },
      });
      nameIn.value = "";
      await fetchHubData();
      renderCategoryPills();
      renderAllSections();
      renderCategoryManager();
      showToast("Category created", "success");
    } catch (err) {
      showToast(err.message || "Could not create category", "error");
    }
  });
}

// ==================== EXPORT / IMPORT ====================

function setupExportImport() {
  document.getElementById("export-hub-btn")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/hub/export", {}, { rawResponse: true });
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "my_hub_export.json";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Exported my_hub_export.json", "success");
    } catch (err) {
      showToast(err.message || "Export failed", "error");
    }
  });

  const fileInput = document.getElementById("import-hub-file");
  document.getElementById("import-hub-btn")?.addEventListener("click", () => fileInput?.click());
  fileInput?.addEventListener("change", async () => {
    if (!fileInput.files?.length) return;
    const fd = new FormData();
    fd.append("file", fileInput.files[0]);
    try {
      const res = await apiFetch("/hub/import", { method: "POST", body: fd });
      await fetchHubData();
      populateTagFilter();
      renderCategoryPills();
      renderAllSections();
      showToast(
        `Imported ${res.created_apps} apps (+${res.created_categories} categories), skipped ${res.skipped_apps} duplicates.`,
        "success"
      );
    } catch (err) {
      showToast(err.message || "Import failed", "error");
    } finally {
      fileInput.value = "";
    }
  });
}

// ==================== NAVIGATION & BOOTSTRAP ====================

function setupKeyboardNavigation() {
  const searchInput = document.getElementById("search-input");

  searchInput?.addEventListener(
    "input",
    debounce((e) => {
      state.search = e.target.value;
      renderAllSections();
    }, 100)
  );

  searchInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      const first = getFilteredApps()[0];
      if (first) handleLaunch(first);
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeAppEditorModal();
      closeIframeModal();
      document.getElementById("catalog-modal")?.classList.add("hidden");
      document.getElementById("categories-modal")?.classList.add("hidden");
      document.getElementById("nav-user-menu")?.classList.add("hidden");
      return;
    }
    const activeTag = document.activeElement?.tagName;
    if (e.key === "/" && activeTag !== "INPUT" && activeTag !== "TEXTAREA" && activeTag !== "SELECT") {
      e.preventDefault();
      searchInput?.focus();
    }
  });
}

function setupNavControls() {
  const userBtn = document.getElementById("nav-user-btn");
  const userMenu = document.getElementById("nav-user-menu");

  userBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isHidden = userMenu.classList.toggle("hidden");
    userBtn.setAttribute("aria-expanded", String(!isHidden));
  });

  document.addEventListener("click", () => {
    userMenu?.classList.add("hidden");
    userBtn?.setAttribute("aria-expanded", "false");
  });

  document.getElementById("nav-logout-btn")?.addEventListener("click", logout);

  document.getElementById("theme-toggle-btn")?.addEventListener("click", async () => {
    const next = toggleTheme();
    try {
      const updated = await apiFetch("/users/me", { method: "PATCH", body: { theme: next } });
      updateStoredUser(updated);
    } catch {
      // Theme saved in localStorage
    }
  });

  document.getElementById("filter-tag")?.addEventListener("change", (e) => {
    state.tag = e.target.value;
    renderAllSections();
  });

  document.getElementById("filter-status")?.addEventListener("change", (e) => {
    state.status = e.target.value;
    renderAllSections();
  });

  document.getElementById("sort-select")?.addEventListener("change", (e) => {
    state.sort = e.target.value;
    renderAllSections();
  });

  document.getElementById("view-grid-btn")?.addEventListener("click", () => setViewMode("grid"));
  document.getElementById("view-list-btn")?.addEventListener("click", () => setViewMode("list"));
  document.getElementById("iframe-modal-close")?.addEventListener("click", closeIframeModal);
}

async function init() {
  const user = await requireAuth();
  if (!user) return;
  state.user = user;
  state.viewMode = localStorage.getItem("apphub_view_mode") || user.view_mode || "grid";

  document.getElementById("nav-user-avatar").textContent = user.avatar || "🙂";
  document.getElementById("nav-user-name").textContent = user.name;
  document.getElementById("view-grid-btn")?.classList.toggle("active", state.viewMode === "grid");
  document.getElementById("view-list-btn")?.classList.toggle("active", state.viewMode === "list");

  try {
    const cfg = await apiFetch("/auth/config", {}, { skipAuthRedirect: true });
    applySiteBranding({ site_title: cfg.app_name || "Personal App Hub", accent_color: "#4f46e5" });
  } catch {
    // Ignore optional branding fetch failure
  }

  setupNavControls();
  setupKeyboardNavigation();
  setupAppEditorModal();
  setupCatalogModal();
  setupCategoriesModal();
  setupExportImport();

  try {
    await fetchHubData();
    renderCategoryPills();
    populateTagFilter();
    renderAllSections();
  } catch (err) {
    showToast(err.message || "Failed to load your hub", "error");
  }

  window.addEventListener("apphub:catalog-updated", async (event) => {
    try {
      await fetchHubData();
      renderCategoryPills();
      populateTagFilter();
      renderAllSections();
      const highlightId = event?.detail?.highlightAppId;
      if (highlightId) {
        const tile = document.querySelector(`.app-tile[data-app-id="${highlightId}"]`);
        if (tile) {
          tile.classList.add("tile-highlight");
          tile.scrollIntoView({ behavior: "smooth", block: "nearest" });
          setTimeout(() => tile.classList.remove("tile-highlight"), 2500);
        }
      }
    } catch {
      // Ignore transient refresh failure
    }
  });
}

document.addEventListener("DOMContentLoaded", init);
