/**
 * Authentication helpers and page controllers for login.html and register.html.
 */

import {
  ApiError,
  apiFetch,
  clearSession,
  isDevEnvironment,
  redirectToLoginOnce,
  saveSession,
} from "./api.js";
import { initTheme } from "./theme.js";
import { applySiteBranding, el, showToast } from "./utils.js";

const DEFAULT_PUBLIC_CONFIG = {
  app_name: "Personal App Hub",
  allow_self_registration: true,
};

export async function loadPublicBranding() {
  try {
    const cfg = await apiFetch("/auth/config", {}, { skipAuthRedirect: true });
    const merged = { ...DEFAULT_PUBLIC_CONFIG, ...(cfg || {}) };
    applySiteBranding({
      site_title: merged.app_name,
      accent_color: "#4f46e5",
    });
    return merged;
  } catch (err) {
    if (isDevEnvironment()) {
      console.warn("[Auth] Failed to load /auth/config, using defaults:", err?.message || err);
    }
    applySiteBranding({
      site_title: DEFAULT_PUBLIC_CONFIG.app_name,
      accent_color: "#4f46e5",
    });
    return { ...DEFAULT_PUBLIC_CONFIG };
  }
}

function showConnectionBanner(message) {
  const overlay = document.getElementById("auth-loading-overlay");
  if (overlay) overlay.classList.add("hidden");

  let banner = document.getElementById("api-error-banner");
  if (!banner) {
    const main = document.querySelector("main") || document.body;
    banner = el(
      "div",
      { id: "api-error-banner", className: "alert-box alert-error", role: "alert", style: { marginBottom: "16px" } },
      el("strong", {}, "Connection error: "),
      el("span", {}, `${message} `),
      el(
        "button",
        {
          type: "button",
          className: "btn btn-secondary btn-sm",
          style: { marginLeft: "10px" },
          onClick: () => window.location.reload(),
        },
        "Retry"
      )
    );
    main.prepend(banner);
  }
  showToast(message, "error");
}

export async function requireAuth() {
  const overlay = document.getElementById("auth-loading-overlay");
  try {
    const user = await apiFetch("/users/me");
    initTheme(user.theme);
    if (overlay) overlay.classList.add("hidden");
    return user;
  } catch (err) {
    if (overlay) overlay.classList.add("hidden");
    // Redirect ONLY on confirmed 401 (after refresh failure). Never redirect on 404/500/CORS/network errors.
    if (err instanceof ApiError && err.status === 401) {
      clearSession();
      redirectToLoginOnce();
      return null;
    }
    showConnectionBanner(
      err?.message || "Unable to verify session with the App Hub backend API."
    );
    return null;
  }
}

export async function logout() {
  try {
    await apiFetch("/auth/logout", { method: "POST" }, { skipAuthRedirect: true });
  } catch {
    // Ignore errors during logout
  }
  clearSession();
  redirectToLoginOnce();
}

function showAlert(container, message, type = "error") {
  if (!container) return;
  container.textContent = message;
  container.className = `alert-box alert-${type}`;
  container.classList.remove("hidden");
}

function initLoginPage() {
  const loginForm = document.getElementById("login-form");
  const forgotForm = document.getElementById("forgot-form");
  const resetForm = document.getElementById("reset-form");
  const alertBox = document.getElementById("auth-alert");

  const showForgotBtn = document.getElementById("show-forgot-btn");
  const backToLoginBtn = document.getElementById("back-to-login-btn");
  const backFromResetBtn = document.getElementById("back-from-reset-btn");

  const switchMode = (mode) => {
    loginForm.classList.toggle("hidden", mode !== "login");
    forgotForm.classList.toggle("hidden", mode !== "forgot");
    resetForm.classList.toggle("hidden", mode !== "reset");
    alertBox.classList.add("hidden");
  };

  const params = new URLSearchParams(window.location.search);
  const resetTokenParam = params.get("reset_token");
  if (resetTokenParam) {
    document.getElementById("reset-token").value = resetTokenParam;
    switchMode("reset");
  }

  showForgotBtn?.addEventListener("click", (e) => {
    e.preventDefault();
    switchMode("forgot");
  });
  backToLoginBtn?.addEventListener("click", (e) => {
    e.preventDefault();
    switchMode("login");
  });
  backFromResetBtn?.addEventListener("click", (e) => {
    e.preventDefault();
    switchMode("login");
  });

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    alertBox.classList.add("hidden");
    const submitBtn = loginForm.querySelector('button[type="submit"]');
    submitBtn.disabled = true;

    try {
      const data = await apiFetch(
        "/auth/login",
        {
          method: "POST",
          body: {
            email: document.getElementById("login-email").value.trim(),
            password: document.getElementById("login-password").value,
          },
        },
        { skipAuthRedirect: true }
      );
      saveSession(data);
      window.location.href = "/";
    } catch (err) {
      showAlert(alertBox, err.message || "Sign in failed");
    } finally {
      submitBtn.disabled = false;
    }
  });

  forgotForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    alertBox.classList.add("hidden");
    const submitBtn = forgotForm.querySelector('button[type="submit"]');
    submitBtn.disabled = true;

    try {
      const res = await apiFetch(
        "/auth/forgot-password",
        {
          method: "POST",
          body: { email: document.getElementById("forgot-email").value.trim() },
        },
        { skipAuthRedirect: true }
      );
      showAlert(alertBox, res.message, "info");
      switchMode("reset");
    } catch (err) {
      showAlert(alertBox, err.message || "Could not process request");
    } finally {
      submitBtn.disabled = false;
    }
  });

  resetForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    alertBox.classList.add("hidden");
    const submitBtn = resetForm.querySelector('button[type="submit"]');
    submitBtn.disabled = true;

    try {
      const res = await apiFetch(
        "/auth/reset-password",
        {
          method: "POST",
          body: {
            token: document.getElementById("reset-token").value.trim(),
            new_password: document.getElementById("reset-password").value,
          },
        },
        { skipAuthRedirect: true }
      );
      showToast(res.message, "success");
      switchMode("login");
      showAlert(alertBox, res.message, "info");
    } catch (err) {
      showAlert(alertBox, err.message || "Password reset failed");
    } finally {
      submitBtn.disabled = false;
    }
  });
}

async function initRegisterPage(siteConfig) {
  const form = document.getElementById("register-form");
  const alertBox = document.getElementById("auth-alert");

  if (siteConfig && (siteConfig.allow_self_registration === false || siteConfig.allow_registration === false)) {
    showAlert(alertBox, "New account registration is currently disabled on this server.", "info");
    form.querySelectorAll("input, button").forEach((elNode) => (elNode.disabled = true));
    return;
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    alertBox.classList.add("hidden");
    const password = document.getElementById("reg-password").value;
    const confirm = document.getElementById("reg-confirm").value;
    if (password !== confirm) {
      showAlert(alertBox, "Passwords do not match");
      return;
    }

    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;

    try {
      const data = await apiFetch(
        "/auth/register",
        {
          method: "POST",
          body: {
            name: document.getElementById("reg-name").value.trim(),
            email: document.getElementById("reg-email").value.trim(),
            password,
          },
        },
        { skipAuthRedirect: true }
      );
      saveSession(data);
      window.location.href = "/";
    } catch (err) {
      showAlert(alertBox, err.message || "Registration failed");
    } finally {
      submitBtn.disabled = false;
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  const page = document.body.dataset.page;
  if (page !== "login" && page !== "register") return;

  initTheme();
  const siteSettings = await loadPublicBranding();

  if (page === "login") {
    initLoginPage();
  } else if (page === "register") {
    await initRegisterPage(siteSettings);
  }
});
