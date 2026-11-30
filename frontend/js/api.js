/**
 * Fetch wrapper with JWT Bearer + HTTP-only cookie support,
 * automatic single-flight token refresh, redirect-loop prevention,
 * and normalized { detail, code } errors.
 */

const ACCESS_KEY = "apphub_access_token";
const REFRESH_KEY = "apphub_refresh_token";
const USER_KEY = "apphub_user";

let refreshPromise = null;
let isRedirectingToLogin = false;

export function getApiBaseUrl() {
  const raw = window.APP_CONFIG?.API_BASE_URL || "/api/v1";
  return raw.replace(/\/+$/, "");
}

export function getBackendOrigin() {
  const base = getApiBaseUrl();
  if (base.startsWith("http://") || base.startsWith("https://")) {
    return base.replace(/\/api\/v1$/, "");
  }
  return "";
}

export function resolveBackendAssetUrl(path) {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  const origin = getBackendOrigin();
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${origin}${normalized}`;
}

export function isDevEnvironment() {
  const host = window.location.hostname;
  return host === "localhost" || host === "127.0.0.1";
}

function devLog(message, ...extra) {
  if (isDevEnvironment()) {
    console.error(message, ...extra);
  }
}

export function isOnLoginPage() {
  const p = window.location.pathname;
  return p.endsWith("/login.html") || p === "/login";
}

export function redirectToLoginOnce() {
  if (isOnLoginPage() || isRedirectingToLogin) return;
  isRedirectingToLogin = true;
  window.location.href = "/login.html";
}

export class ApiError extends Error {
  constructor(message, status = 500, code = "error") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export function getAccessToken() {
  return localStorage.getItem(ACCESS_KEY);
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH_KEY);
}

export function getStoredUser() {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveSession(tokenResponse) {
  if (tokenResponse?.access_token) {
    localStorage.setItem(ACCESS_KEY, tokenResponse.access_token);
  }
  if (tokenResponse?.refresh_token) {
    localStorage.setItem(REFRESH_KEY, tokenResponse.refresh_token);
  }
  if (tokenResponse?.user) {
    localStorage.setItem(USER_KEY, JSON.stringify(tokenResponse.user));
  }
}

export function updateStoredUser(user) {
  if (user) {
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  }
}

export function clearSession() {
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
  localStorage.removeItem(USER_KEY);
}

function buildApiUrl(path) {
  const base = getApiBaseUrl();
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  let cleanPath = path;
  if (cleanPath.startsWith("/api/v1")) {
    cleanPath = cleanPath.slice("/api/v1".length) || "/";
  }
  if (!cleanPath.startsWith("/")) {
    cleanPath = `/${cleanPath}`;
  }
  return `${base}${cleanPath}`;
}

async function attemptRefresh() {
  if (refreshPromise) return refreshPromise;
  const refreshToken = getRefreshToken();

  refreshPromise = (async () => {
    try {
      const res = await fetch(buildApiUrl("/auth/refresh"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(refreshToken ? { refresh_token: refreshToken } : {}),
      });
      if (!res.ok) {
        devLog(`[Auth] Token refresh failed (${res.status})`);
        return false;
      }
      const data = await res.json();
      saveSession(data);
      return true;
    } catch (error) {
      devLog("[Auth] Token refresh network/CORS error:", error);
      return false;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

export async function apiFetch(
  path,
  options = {},
  { skipAuthRedirect = false, _retried = false, rawResponse = false } = {}
) {
  const url = buildApiUrl(path);
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  const token = getAccessToken();

  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const isFormData = options.body instanceof FormData;
  if (
    !isFormData &&
    options.body &&
    typeof options.body === "object" &&
    !(options.body instanceof Blob)
  ) {
    if (!headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    options = { ...options, body: JSON.stringify(options.body) };
  }

  let res;
  try {
    res = await fetch(url, {
      ...options,
      headers,
      credentials: "include",
    });
  } catch (networkErr) {
    devLog(`[API] ${method} ${url} network/CORS failure:`, networkErr);
    throw new ApiError(
      "Could not reach the App Hub backend server. Check your connection or backend CORS/URL settings.",
      0,
      "network_error"
    );
  }

  // Redirect ONLY on 401 after refresh attempt fails
  if (
    res.status === 401 &&
    !_retried &&
    !path.includes("/auth/login") &&
    !path.includes("/auth/refresh") &&
    !path.includes("/auth/register")
  ) {
    const refreshed = await attemptRefresh();
    if (refreshed) {
      return apiFetch(path, options, { skipAuthRedirect, _retried: true, rawResponse });
    }
    clearSession();
    if (!skipAuthRedirect) {
      redirectToLoginOnce();
    }
    throw new ApiError("Session expired. Please sign in again.", 401, "session_expired");
  }

  if (res.status === 401) {
    clearSession();
    if (!skipAuthRedirect) {
      redirectToLoginOnce();
    }
  }

  if (res.status === 204) {
    return null;
  }

  if (rawResponse) {
    if (!res.ok) {
      devLog(`[API] ${method} ${url} failed (${res.status})`);
      throw new ApiError(`Request failed (${res.status})`, res.status, `http_${res.status}`);
    }
    return res;
  }

  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    const data = await res.json();
    if (!res.ok) {
      devLog(`[API] ${method} ${url} failed (${res.status}):`, data?.detail);
      throw new ApiError(
        data?.detail || `Request failed (${res.status})`,
        res.status,
        data?.code || `http_${res.status}`
      );
    }
    return data;
  }

  if (!res.ok) {
    const text = await res.text();
    devLog(`[API] ${method} ${url} failed (${res.status})`);
    throw new ApiError(text || `Request failed (${res.status})`, res.status, `http_${res.status}`);
  }

  return res;
}
