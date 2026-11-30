/**
 * Hub AI Assistant floating drawer widget (User-Only Personal Hub):
 * - Loads markup partial, checks /assistant/status & /assistant/history
 * - Safe textContent-only markdown renderer (no innerHTML)
 * - Immediate "applied" result cards with 10-min Undo, plus confirmation cards for destructive edits
 * - Tappable disambiguation chips when a query matches multiple apps
 * - Ctrl/Cmd + J shortcut, optional Web Speech API voice input
 */

import { apiFetch } from "./api.js";
import { clearEl, el, showToast } from "./utils.js";

const state = {
  open: false,
  conversationId: null,
  status: null,
  busy: false,
  pendingBatchIds: new Set(),
};

function renderSafeMarkdown(text) {
  const container = el("div", { className: "hub-ai-bubble" });
  const lines = String(text || "").split("\n");

  lines.forEach((line, lineIdx) => {
    if (lineIdx > 0) container.appendChild(document.createElement("br"));
    const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^\s)]+\)|https?:\/\/[^\s)]+)/g;
    let lastIdx = 0;
    let match;

    while ((match = tokenRe.exec(line)) !== null) {
      if (match.index > lastIdx) {
        container.appendChild(document.createTextNode(line.slice(lastIdx, match.index)));
      }
      const tok = match[0];
      if (tok.startsWith("**") && tok.endsWith("**")) {
        container.appendChild(el("strong", {}, tok.slice(2, -2)));
      } else if (tok.startsWith("`") && tok.endsWith("`")) {
        container.appendChild(el("code", {}, tok.slice(1, -1)));
      } else if (tok.startsWith("[")) {
        const m = /^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(tok);
        if (m) {
          container.appendChild(
            el("a", { href: m[2], target: "_blank", rel: "noopener noreferrer" }, m[1])
          );
        } else {
          container.appendChild(document.createTextNode(tok));
        }
      } else if (tok.startsWith("http://") || tok.startsWith("https://")) {
        container.appendChild(
          el("a", { href: tok, target: "_blank", rel: "noopener noreferrer" }, tok)
        );
      }
      lastIdx = tokenRe.lastIndex;
    }

    if (lastIdx < line.length) {
      container.appendChild(document.createTextNode(line.slice(lastIdx)));
    }
  });

  return container;
}

function dispatchCatalogUpdate(appId = null) {
  window.dispatchEvent(
    new CustomEvent("apphub:catalog-updated", { detail: { highlightAppId: appId } })
  );
}

function handleClientEvents(events) {
  (events || []).forEach((ev) => {
    if (ev.type === "open_url" && ev.url) {
      window.open(ev.url, "_blank", "noopener,noreferrer");
    } else if (ev.type === "catalog_updated") {
      dispatchCatalogUpdate(ev.highlight_app_id || ev.app_id || null);
    }
  });
}

function isDestructiveType(actionType) {
  return actionType === "remove_app" || actionType === "remove_apps_by_category";
}

function buildActionCard(action, onBatchChange) {
  const card = el("div", { className: `hub-ai-card ${action.status}`, dataset: { actionId: String(action.id) } });

  const renderCardBody = (editing = false) => {
    clearEl(card);
    card.className = `hub-ai-card ${action.status}`;
    card.appendChild(el("div", { className: "hub-ai-card-title" }, action.summary));

    const p = action.params || {};
    const metaParts = [];
    if (p.url) metaParts.push(p.url);
    if (p.category) metaParts.push(`Category: ${p.category}`);
    if (metaParts.length > 0) {
      card.appendChild(el("div", { className: "hub-ai-card-meta" }, metaParts.join(" · ")));
    }

    if (action.status === "pending") {
      const canEdit = action.type === "add_app" || action.type === "update_app" || action.type === "create_category";
      if (editing && canEdit) {
        const fields = action.type === "update_app" ? (p.fields || {}) : p;
        const nameIn = el("input", { className: "form-control", value: fields.name || p.name || "", placeholder: "Name" });
        const urlIn = action.type !== "create_category"
          ? el("input", { className: "form-control", value: fields.url || "", placeholder: "https://..." })
          : null;
        const catIn = action.type !== "create_category"
          ? el("input", { className: "form-control", value: fields.category || "", placeholder: "Category" })
          : null;

        const saveBtn = el(
          "button",
          {
            type: "button",
            className: "btn btn-primary btn-sm",
            onClick: async () => {
              const overrides = { name: nameIn.value.trim() };
              if (urlIn && urlIn.value.trim()) overrides.url = urlIn.value.trim();
              if (catIn && catIn.value.trim()) overrides.category = catIn.value.trim();
              await confirmAction(action, overrides, renderCardBody, onBatchChange);
            },
          },
          "Save & Confirm"
        );
        const cancelEditBtn = el(
          "button",
          { type: "button", className: "btn btn-secondary btn-sm", onClick: () => renderCardBody(false) },
          "Back"
        );
        card.appendChild(
          el("div", { className: "hub-ai-edit-form" }, nameIn, urlIn, catIn, el("div", { className: "hub-ai-card-actions" }, saveBtn, cancelEditBtn))
        );
        return;
      }

      const confirmBtn = el(
        "button",
        {
          type: "button",
          className: `btn btn-sm ${isDestructiveType(action.type) ? "btn-danger" : "btn-primary"}`,
          onClick: () => confirmAction(action, null, renderCardBody, onBatchChange),
        },
        isDestructiveType(action.type) ? "Confirm Removal" : "Confirm"
      );
      const editBtn = canEdit
        ? el(
            "button",
            { type: "button", className: "btn btn-secondary btn-sm", onClick: () => renderCardBody(true) },
            "Edit"
          )
        : null;
      const cancelBtn = el(
        "button",
        {
          type: "button",
          className: "btn btn-ghost btn-sm",
          onClick: () => rejectAction(action, renderCardBody, onBatchChange),
        },
        "Cancel"
      );
      card.appendChild(el("div", { className: "hub-ai-card-actions" }, confirmBtn, editBtn, cancelBtn));
    } else if (action.status === "applied") {
      const undoAllowed =
        action.undo_expires_at && new Date(action.undo_expires_at).getTime() > Date.now();
      const row = el(
        "div",
        { className: "hub-ai-card-actions" },
        el("span", { className: "badge badge-online" }, "Applied")
      );
      if (undoAllowed) {
        row.appendChild(
          el(
            "button",
            {
              type: "button",
              className: "btn btn-secondary btn-sm",
              onClick: () => undoAction(action, renderCardBody),
            },
            "Undo"
          )
        );
      }
      card.appendChild(row);
    } else {
      card.appendChild(
        el("div", { className: "hub-ai-card-actions" }, el("span", { className: "badge badge-muted" }, action.status))
      );
    }
  };

  renderCardBody(false);
  return card;
}

async function confirmAction(action, overrides, rerender, onBatchChange) {
  try {
    const res = await apiFetch(`/assistant/actions/${action.id}/confirm`, {
      method: "POST",
      body: overrides || undefined,
    });
    Object.assign(action, res.action);
    state.pendingBatchIds.delete(action.id);
    rerender(false);
    if (onBatchChange) onBatchChange();
    appendMessage({ role: "assistant", content: res.message, actions: [] });
    dispatchCatalogUpdate(res.result?.app_id || null);
    showToast(res.message, "success");
  } catch (err) {
    showToast(err.message || "Confirmation failed", "error");
  }
}

async function rejectAction(action, rerender, onBatchChange) {
  try {
    const res = await apiFetch(`/assistant/actions/${action.id}/reject`, { method: "POST" });
    Object.assign(action, res.action);
    state.pendingBatchIds.delete(action.id);
    rerender(false);
    if (onBatchChange) onBatchChange();
  } catch (err) {
    showToast(err.message || "Cancel failed", "error");
  }
}

async function undoAction(action, rerender) {
  try {
    const res = await apiFetch(`/assistant/actions/${action.id}/undo`, { method: "POST" });
    Object.assign(action, res.action);
    rerender(false);
    appendMessage({ role: "assistant", content: res.message, actions: [] });
    dispatchCatalogUpdate(res.result?.app_id || null);
    showToast(res.message, "info");
  } catch (err) {
    showToast(err.message || "Undo failed", "error");
  }
}

function appendMessage(msg) {
  const list = document.getElementById("hub-ai-messages");
  if (!list) return;

  const wrapper = el("div", { className: `hub-ai-msg hub-ai-msg-${msg.role}` });
  wrapper.appendChild(renderSafeMarkdown(msg.content));

  const disambigs = msg.disambiguations || [];
  if (disambigs.length > 0) {
    disambigs.forEach((group) => {
      const chipsWrap = el("div", { className: "hub-ai-disambig-list" });
      (group.candidates || []).forEach((cand) => {
        const label = cand.category ? `${cand.name} (${cand.category})` : cand.name;
        chipsWrap.appendChild(
          el(
            "button",
            {
              type: "button",
              className: "hub-ai-disambig-chip",
              onClick: () => {
                // Prefix "Add" if candidate carries a catalog category/url not yet in hub
                const cmd = cand.id ? cand.name : `Add ${cand.name}`;
                sendMessage(cmd);
              },
            },
            label
          )
        );
      });
      wrapper.appendChild(
        el(
          "div",
          { className: "hub-ai-disambig" },
          el("div", { className: "hub-ai-disambig-label" }, "Did you mean:"),
          chipsWrap
        )
      );
    });
  }

  const actions = msg.actions || [];
  if (actions.length > 0) {
    const cardsHost = el("div", { className: "hub-ai-cards" });
    const pendingList = actions.filter((a) => a.status === "pending");
    pendingList.forEach((a) => state.pendingBatchIds.add(a.id));

    let batchBar = null;
    const refreshBatchBar = () => {
      if (!batchBar) return;
      const remaining = pendingList.filter((a) => a.status === "pending");
      if (remaining.length >= 2) {
        batchBar.classList.remove("hidden");
        batchBar.firstChild.textContent = `Confirm all (${remaining.length})`;
      } else {
        batchBar.classList.add("hidden");
      }
    };

    actions.forEach((act) => {
      cardsHost.appendChild(buildActionCard(act, refreshBatchBar));
    });

    if (pendingList.length >= 2) {
      const confirmAllBtn = el(
        "button",
        {
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: async () => {
            confirmAllBtn.disabled = true;
            for (const act of pendingList) {
              if (act.status !== "pending") continue;
              try {
                const res = await apiFetch(`/assistant/actions/${act.id}/confirm`, { method: "POST" });
                Object.assign(act, res.action);
              } catch (err) {
                showToast(err.message || `Failed on ${act.summary}`, "error");
              }
            }
            clearEl(cardsHost);
            actions.forEach((act) => cardsHost.appendChild(buildActionCard(act, null)));
            dispatchCatalogUpdate(null);
            showToast("All actions confirmed", "success");
          },
        },
        `Confirm all (${pendingList.length})`
      );
      batchBar = el("div", { className: "hub-ai-batch-bar" }, confirmAllBtn);
      cardsHost.appendChild(batchBar);
    }

    wrapper.appendChild(cardsHost);
  }

  list.appendChild(wrapper);
  list.scrollTop = list.scrollHeight;
}

function showTypingIndicator() {
  const list = document.getElementById("hub-ai-messages");
  if (!list) return null;
  const node = el(
    "div",
    { id: "hub-ai-typing", className: "hub-ai-typing", "aria-label": "Hub AI is thinking" },
    el("span", { className: "hub-ai-dot" }),
    el("span", { className: "hub-ai-dot" }),
    el("span", { className: "hub-ai-dot" })
  );
  list.appendChild(node);
  list.scrollTop = list.scrollHeight;
  return node;
}

async function sendMessage(rawText) {
  const text = (rawText || "").trim();
  if (!text || state.busy) return;

  const input = document.getElementById("hub-ai-input");
  const sendBtn = document.getElementById("hub-ai-send-btn");
  state.busy = true;
  if (input) input.value = "";
  if (sendBtn) sendBtn.disabled = true;

  appendMessage({ role: "user", content: text, actions: [] });
  const typing = showTypingIndicator();

  try {
    const res = await apiFetch("/assistant/chat", {
      method: "POST",
      body: { message: text, conversation_id: state.conversationId },
    });
    typing?.remove();
    state.conversationId = res.conversation_id;
    updateNoticeFromStatus(res.mode, res.notice);
    appendMessage({
      role: "assistant",
      content: res.reply,
      actions: res.actions || [],
      disambiguations: res.disambiguations || [],
    });
    handleClientEvents(res.events);
  } catch (err) {
    typing?.remove();
    appendMessage({
      role: "assistant",
      content: `Error: ${err.message || "Could not process request."}`,
      actions: [],
    });
  } finally {
    state.busy = false;
    if (sendBtn) sendBtn.disabled = false;
    input?.focus();
  }
}

function updateNoticeFromStatus(mode, explicitNotice = null) {
  const badge = document.getElementById("hub-ai-mode-badge");
  const noticeEl = document.getElementById("hub-ai-notice");
  if (badge) {
    if (state.status && !state.status.enabled) {
      badge.textContent = "Disabled";
      badge.className = "badge badge-down";
    } else if (mode === "llm") {
      badge.textContent = "AI Ready";
      badge.className = "badge badge-online";
    } else {
      badge.textContent = "Fallback Mode";
      badge.className = "badge badge-slow";
    }
  }
  if (noticeEl) {
    if (state.status && !state.status.enabled) {
      noticeEl.textContent = "Hub AI is currently disabled by server configuration.";
      noticeEl.classList.remove("hidden");
    } else if (explicitNotice) {
      noticeEl.textContent = explicitNotice;
      noticeEl.classList.remove("hidden");
    } else if (mode === "fallback") {
      noticeEl.textContent = "No LLM API key configured — running in offline rule-based mode.";
      noticeEl.classList.remove("hidden");
    } else {
      noticeEl.classList.add("hidden");
    }
  }
}

function setDrawerOpen(isOpen) {
  state.open = isOpen;
  const drawer = document.getElementById("hub-ai-drawer");
  const fab = document.getElementById("hub-ai-fab");
  if (!drawer || !fab) return;
  drawer.classList.toggle("hidden", !isOpen);
  fab.classList.toggle("hidden", isOpen);
  if (isOpen) {
    document.getElementById("hub-ai-input")?.focus();
  }
}

function setupVoiceInput() {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const micBtn = document.getElementById("hub-ai-mic-btn");
  const input = document.getElementById("hub-ai-input");
  if (!SpeechRec || !micBtn || !input) return;

  micBtn.classList.remove("hidden");
  micBtn.addEventListener("click", () => {
    const rec = new SpeechRec();
    rec.lang = "en-US";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    micBtn.disabled = true;
    rec.onresult = (ev) => {
      const transcript = ev.results?.[0]?.[0]?.transcript || "";
      if (transcript) {
        input.value = transcript;
        input.focus();
      }
    };
    rec.onerror = () => showToast("Voice recognition could not capture audio", "warning");
    rec.onend = () => {
      micBtn.disabled = false;
    };
    rec.start();
  });
}

async function initAssistantWidget() {
  try {
    const res = await fetch("/components/assistant.html");
    if (!res.ok) return;
    const html = await res.text();
    const doc = new DOMParser().parseFromString(html, "text/html");
    const root = doc.getElementById("hub-ai-root");
    if (!root) return;
    document.body.appendChild(document.adoptNode(root));
  } catch {
    return;
  }

  document.getElementById("hub-ai-fab")?.addEventListener("click", () => setDrawerOpen(true));
  document.getElementById("hub-ai-close-btn")?.addEventListener("click", () => setDrawerOpen(false));

  document.getElementById("hub-ai-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const input = document.getElementById("hub-ai-input");
    sendMessage(input?.value || "");
  });

  document.querySelectorAll(".hub-ai-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prompt = chip.dataset.prompt || "";
      if (prompt === "Add an app") {
        const input = document.getElementById("hub-ai-input");
        if (input) {
          input.value = "Add ";
          input.focus();
        }
      } else {
        sendMessage(prompt);
      }
    });
  });

  document.getElementById("hub-ai-clear-btn")?.addEventListener("click", async () => {
    try {
      await apiFetch("/assistant/history", { method: "DELETE" });
      state.conversationId = null;
      const list = document.getElementById("hub-ai-messages");
      clearEl(list);
      appendMessage({
        role: "assistant",
        content: "Chat history cleared. How can I help organize your personal hub?",
        actions: [],
      });
    } catch (err) {
      showToast(err.message || "Could not clear history", "error");
    }
  });

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") {
      e.preventDefault();
      setDrawerOpen(!state.open);
    } else if (e.key === "Escape" && state.open) {
      setDrawerOpen(false);
    }
  });

  setupVoiceInput();

  try {
    const [statusData, history] = await Promise.all([
      apiFetch("/assistant/status", {}, { skipAuthRedirect: true }),
      apiFetch("/assistant/history", {}, { skipAuthRedirect: true }),
    ]);
    state.status = statusData;
    updateNoticeFromStatus(statusData.mode);
    if (!statusData.enabled) {
      document.getElementById("hub-ai-input").disabled = true;
      document.getElementById("hub-ai-send-btn").disabled = true;
    }

    if (history && history.length > 0) {
      state.conversationId = history[history.length - 1].conversation_id;
      history.forEach((m) => appendMessage(m));
    } else {
      appendMessage({
        role: "assistant",
        content: "Hi! I'm **Hub AI**. Ask me to add, organize, favorite, launch, or clean up apps in your personal hub.",
        actions: [],
      });
    }
  } catch {
    // Ignore when unauthenticated
  }
}

document.addEventListener("DOMContentLoaded", initAssistantWidget);
