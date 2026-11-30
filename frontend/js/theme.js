/**
 * Theme preference manager: supports system, light, and dark modes.
 */

const THEME_STORAGE_KEY = "apphub_theme_pref";
const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");

export function getThemePreference() {
  return localStorage.getItem(THEME_STORAGE_KEY) || "system";
}

export function resolveEffectiveTheme(pref) {
  if (pref === "light" || pref === "dark") return pref;
  return mediaQuery.matches ? "dark" : "light";
}

export function applyTheme(pref = getThemePreference()) {
  const effective = resolveEffectiveTheme(pref);
  document.documentElement.dataset.theme = effective;

  const btn = document.getElementById("theme-toggle-btn");
  if (btn) {
    const icon = effective === "dark" ? "🌙" : "☀️";
    const label = pref === "system" ? `Theme: System (${effective})` : `Theme: ${effective}`;
    btn.textContent = icon;
    btn.title = `${label} — click to toggle`;
    btn.setAttribute("aria-label", `${label}. Toggle theme`);
  }
}

export function setThemePreference(pref) {
  localStorage.setItem(THEME_STORAGE_KEY, pref);
  applyTheme(pref);
}

export function toggleLightDark() {
  const currentEffective = resolveEffectiveTheme(getThemePreference());
  const next = currentEffective === "dark" ? "light" : "dark";
  setThemePreference(next);
  return next;
}

export const toggleTheme = toggleLightDark;

export function initTheme(userPref = null) {
  if (userPref) {
    localStorage.setItem(THEME_STORAGE_KEY, userPref);
  }
  applyTheme(getThemePreference());
  mediaQuery.addEventListener("change", () => {
    if (getThemePreference() === "system") {
      applyTheme("system");
    }
  });
}
