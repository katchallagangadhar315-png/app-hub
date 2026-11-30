/**
 * User Profile, AI confirmation preference, password update, and account deletion controller.
 */

import { apiFetch, clearSession, updateStoredUser } from "./api.js";
import { loadPublicBranding, logout, requireAuth } from "./auth.js";
import { applyTheme, toggleTheme } from "./theme.js";
import { clearEl, el, showToast } from "./utils.js";

const AVATARS = ["🙂", "🧑‍💻", "👩‍🚀", "🦊", "🐼", "🚀", "🦉", "🎨", "⚡", "🛡️"];

function renderAvatarChoices(currentAvatar) {
  const picker = document.getElementById("avatar-picker");
  const avatarInput = document.getElementById("profile-avatar");
  clearEl(picker);

  AVATARS.forEach((emoji) => {
    const btn = el(
      "button",
      {
        type: "button",
        className: `avatar-choice ${currentAvatar === emoji ? "active" : ""}`,
        onClick: () => {
          avatarInput.value = emoji;
          renderAvatarChoices(emoji);
        },
      },
      emoji
    );
    picker.appendChild(btn);
  });
}

async function init() {
  const user = await requireAuth();
  if (!user) return;
  loadPublicBranding();

  document.getElementById("profile-email").value = user.email;
  document.getElementById("profile-name").value = user.name;
  document.getElementById("profile-avatar").value = user.avatar || "🙂";
  document.getElementById("profile-theme").value = user.theme || "light";
  document.getElementById("profile-view").value = user.view_mode || "grid";
  document.getElementById("profile-ai-confirm-all").checked = Boolean(user.ai_confirm_all);
  renderAvatarChoices(user.avatar || "🙂");

  document.getElementById("profile-logout-btn")?.addEventListener("click", logout);

  document.getElementById("theme-toggle-btn")?.addEventListener("click", async () => {
    const next = toggleTheme();
    document.getElementById("profile-theme").value = next;
    try {
      const updated = await apiFetch("/users/me", { method: "PATCH", body: { theme: next } });
      updateStoredUser(updated);
    } catch {
      // Saved locally
    }
  });

  document.getElementById("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const updated = await apiFetch("/users/me", {
        method: "PATCH",
        body: {
          name: document.getElementById("profile-name").value.trim(),
          avatar: document.getElementById("profile-avatar").value.trim() || "🙂",
          theme: document.getElementById("profile-theme").value,
          view_mode: document.getElementById("profile-view").value,
          ai_confirm_all: document.getElementById("profile-ai-confirm-all").checked,
        },
      });
      updateStoredUser(updated);
      applyTheme(updated.theme);
      localStorage.setItem("apphub_view_mode", updated.view_mode);
      showToast("Preferences saved", "success");
    } catch (err) {
      showToast(err.message || "Could not save profile", "error");
    }
  });

  document.getElementById("password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/auth/change-password", {
        method: "POST",
        body: {
          current_password: document.getElementById("pw-current").value,
          new_password: document.getElementById("pw-new").value,
        },
      });
      document.getElementById("password-form").reset();
      showToast(res.message || "Password updated", "success");
    } catch (err) {
      showToast(err.message || "Could not update password", "error");
    }
  });

  document.getElementById("delete-account-btn")?.addEventListener("click", async () => {
    const confirmed = window.confirm(
      "Permanently delete your account and all apps, categories, stats, and chat history? This cannot be undone."
    );
    if (!confirmed) return;
    try {
      await apiFetch("/users/me", { method: "DELETE" });
      clearSession();
      window.location.href = "/register.html";
    } catch (err) {
      showToast(err.message || "Failed to delete account", "error");
    }
  });
}

document.addEventListener("DOMContentLoaded", init);
