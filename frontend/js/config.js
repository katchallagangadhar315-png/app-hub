/**
 * Frontend runtime configuration (NO secrets here).
 *
 * Defaults to same-origin "/api/v1" when FastAPI serves the frontend directly
 * (recommended single-service setup on Render and local Uvicorn/Gunicorn).
 *
 * For split local/static hosting, set window.APP_CONFIG = { API_BASE_URL: "https://your-api.example.com/api/v1" }
 * before this script loads.
 */
(function initAppConfig(global) {
  const existing = global.APP_CONFIG || {};
  global.APP_CONFIG = {
    API_BASE_URL: (existing.API_BASE_URL || "/api/v1").replace(/\/+$/, ""),
  };
})(window);
