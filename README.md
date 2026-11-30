# Personal App Hub + Hub AI

A privacy-first, single-tenant/multi-user **personal application launcher** built with **FastAPI**, **SQLAlchemy 2.x**, **Alembic**, and **vanilla HTML/CSS/JavaScript (ES modules)**.

There are **no admins, no shared roles, and no groups**. Every registered user owns an isolated, private hub. Each user can add, organize, launch, import/export, and clean up their own apps manually or through the built-in **Hub AI** assistant. One user can never inspect or modify another user's apps, categories, favorites, stats, or chat history (all cross-user lookups return `404`).

---

## Key Features

- **User-Only Auth & Account Ownership**:
  - JWT access + refresh tokens, HTTP-only cookie + Bearer header support, bcrypt password hashing (`passlib`), change/forgot/reset password, and full **Delete My Account** (`DELETE /api/v1/users/me`).
  - Optional demo account (`SEED_DEMO_USER=true`: `demo@apphub.local` / `Demo@123456`).
- **Personal Hub Launcher (`index.html`)**:
  - Category-grouped grid or list view, **Favorites** row, **Recently Used** row, type-to-launch search (`/` to focus, `Enter` opens first match).
  - **Drag-and-drop reordering** persisted per user (`/apps/reorder`, `/categories/reorder`).
  - **Add / Edit App Modal** with emoji/text icons or validated image uploads (`png/jpg/webp/svg` <= 1 MB), open modes (`new_tab`, `same_tab`, `iframe`), tags, and optional per-app health check toggle.
  - **Browse Global Catalog (`known_apps.json`)**: Search 200+ popular curated apps and add with one click (`/catalog?q=`, `POST /catalog/{id}/add`).
  - **JSON Import & Export** (`/hub/export`, `/hub/import`) with duplicate skipping and schema checks.
- **Trash & Recovery (`trash.html`)**:
  - Removing an app moves it to **Trash** (soft delete for 30 days) with a **10-second Undo toast** and one-click **Restore** or **Delete Forever**.
- **Personal Usage Stats (`stats.html`)**:
  - Launch counts, inline SVG 8-week launch chart, Most Used apps, Never Launched apps, and Personal Audit Log (`UI` and `AI` source badges).
- **Hub AI Assistant (`Ctrl/Cmd + J`)**:
  - Tool-calling agent (`Anthropic` SDK via `services/ai/llm_client.py`) plus automatic **offline rule-based fallback** when no `LLM_API_KEY` is configured.
  - **Immediate + 10-min Undo** for non-destructive writes (`add_app`, `add_apps_batch` up to 10 apps, `update_app`, `move_app`, `create_category`), toggleable to confirm-before-apply in **Profile** (`ai_confirm_all`).
  - **Confirmation Required** for destructive removals (`remove_app`, `remove_apps_by_category`).
  - Disambiguation chips when multiple apps match, `"Clean up my hub"` unused/duplicate analysis, SSRF protection (including redirects), rate limiting (20/min, 200/day), and a 200-app per-user cap.

---

## Quick Start (Local Virtual Environment)

### 1. Configure Environment
```bash
cd app-hub
cp .env.example .env
```

### 2. Create Virtual Environment & Install Dependencies
```bash
cd backend
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Apply Database Migrations & Start Server
```bash
alembic upgrade head
uvicorn app.main:app --reload
```

Open **http://localhost:8000** (OpenAPI docs at **http://localhost:8000/docs**).

---

## Docker Setup

```bash
cd app-hub
cp .env.example .env
docker compose up --build -d
```

- Serves the app on **http://localhost:8000** using Gunicorn + Uvicorn workers.
- Runs `alembic upgrade head` automatically on startup and persists SQLite data + uploaded icons in Docker volumes.

---

## Deploy on Render

App Hub deploys as **one Render Web Service** (FastAPI serves both `/api/v1` and `frontend/` on the same origin, eliminating CORS and cross-site cookie issues) paired with a managed **Render PostgreSQL** database via `render.yaml`.

> **Design Note — Uploads on Ephemeral Disk:** Because Render web service filesystems are ephemeral across deploys/restarts, uploaded custom app icons (`POST /api/v1/apps/{id}/icon`, max 1 MB) are validated and stored directly in the database as base64 `data:image/...` URIs inside `user_apps.icon` (`TEXT`), requiring no Render Persistent Disk add-on.

### Blueprint Deployment Steps (Click-by-Click)
1. Push your repository to GitHub (ensuring `render.yaml`, `backend/`, `frontend/`, `.python-version` are committed, and `.env` / `*.db` remain excluded by `.gitignore`).
2. Open the **Render Dashboard** → click **New +** → **Blueprint**.
3. Connect and select your GitHub repository.
4. When prompted for unsynced variables, enter your **`LLM_API_KEY`** (and optionally set `LLM_MODEL`, e.g. `claude-sonnet-4-20250514`; leave `LLM_API_KEY` empty to run Hub AI in offline fallback mode).
5. Click **Apply** to provision the `apphub-db` PostgreSQL database and `apphub` Python web service (or switch `render.yaml` to `runtime: docker` using the root `Dockerfile`).

### Production Environment Variables
| Variable | Purpose |
| --- | --- |
| `ENVIRONMENT` | Set to `production`; enforces a non-default `SECRET_KEY` (>= 32 chars), HSTS headers, and disables Swagger `/docs` unless `ENABLE_DOCS=true` |
| `SECRET_KEY` | JWT signing key (auto-generated by `render.yaml` via `generateValue: true`) |
| `DATABASE_URL` | Managed PostgreSQL URL from `apphub-db`; `postgres://` URLs are automatically normalized to `postgresql+psycopg2://` |
| `COOKIE_SECURE` | Set to `"true"` in production HTTPS so auth cookies carry `Secure; HttpOnly; SameSite=Lax` |
| `ENABLE_DOCS` | Optional (`false` in production); set `true` only if you want `/docs` & `/redoc` enabled |
| `CORS_ORIGINS` | Optional comma-separated origins (leave empty for same-origin single-service Render deploys) |
| `AI_ENABLED` | `"true"` / `"false"` global toggle for Hub AI |
| `LLM_PROVIDER` | AI SDK provider (`anthropic`) |
| `LLM_MODEL` | Model ID (e.g. `claude-sonnet-4-20250514`) |
| `LLM_API_KEY` | Provider API key (`sync: false`, entered securely in Render Dashboard) |
| `ENABLE_WEB_LOOKUP` | `"false"` by default; enable to look up unknown app domains externally |
| `AI_DAILY_LIMIT` | Per-user daily AI message cap (default `200`) |

### Operations: Logs, Manual Redeploy, and Migrations
- **View Logs:** Open your `apphub` service in Render Dashboard → **Logs** (all FastAPI/Gunicorn logs stream directly to `stdout`).
- **Manual Redeploy:** Render Dashboard → `apphub` service → **Manual Deploy** → **Deploy latest commit** (or **Clear build cache & deploy**).
- **Run a Migration Manually:** `render.yaml` runs `cd backend && alembic upgrade head` before starting Gunicorn in `startCommand` (so it works on Render's Free tier, which does not support `preDeployCommand`). On paid Render plans, you can move `cd backend && alembic upgrade head` to `preDeployCommand`. To run manually: Render Dashboard → `apphub` → **Shell** → run `cd backend && alembic upgrade head`.

### Troubleshooting
| Issue | Cause | Fix |
| --- | --- | --- |
| Port binding error / deploy timeout | Server didn't bind `0.0.0.0:$PORT` | Ensure `startCommand` uses `-b 0.0.0.0:$PORT` and `healthCheckPath: /api/v1/health` |
| `ModuleNotFoundError: No module named 'app'` | Running Gunicorn outside `backend/` | Keep `cd backend && gunicorn app.main:app ...` so Python resolves `app/` |
| DB connection or `NoSuchModuleError: postgres` | Render passes `postgres://` scheme instead of `postgresql+psycopg2://` | Handled automatically by `normalize_database_url` in `core/config.py` and `alembic/env.py`; ensure `psycopg2-binary` is in `requirements.txt` |
| `relation "users" does not exist` | Alembic migrations were not applied | Check `preDeployCommand` logs or prepend `cd backend && alembic upgrade head &&` to `startCommand` |
| `404` on `/api/...` or HTML returned | Requests hitting wrong static origin or router order broken | Use same-origin `API_BASE_URL: "/api/v1"` (`frontend/js/config.js`) and keep `/api/{rest}` registered before `/` `StaticFiles` |
| Login redirect loop | Transient error wiped session or invalid/mismatching cookies | Single-origin removes CORS/cookie mismatch; `api.js` redirects only on confirmed `401` after refresh fails |
| Slow first request on Free Tier | Free Render web services spin down after 15 min idle | Wait 30–50s on cold wake, or upgrade to a Starter/paid instance |

> **Free-Tier Notice:** Render **free web services sleep after 15 minutes of inactivity**, and **free PostgreSQL databases may expire after Render's free-tier retention window** (currently 30 days on free Postgres — always check Render's current free-tier limits and upgrade to paid plans + backups for production workloads).

---

## Optional Demo Account

When `SEED_DEMO_USER=true` in `.env` (enabled by default in development `.env.example`), startup seeds one starter user with 4 categories and 8 example apps:
- **Email:** `demo@apphub.local`
- **Password:** `Demo@123456`

Set `SEED_DEMO_USER=false` in production and change `SECRET_KEY` in `.env`.

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `APP_NAME` | `Personal App Hub` | App title shown in browser & public config |
| `ENVIRONMENT` | `development` | `development`, `production`, or `test` |
| `DEBUG` | `true` | Verbose server logs |
| `SECRET_KEY` | *(required, >= 16 chars)* | JWT signing secret |
| `DATABASE_URL` | `sqlite:///./app_hub.db` | SQLAlchemy DB URL (`postgresql://...` supported) |
| `ALLOW_SELF_REGISTRATION` | `true` | Allow new user signups at `/register.html` |
| `SEED_DEMO_USER` | `false` | Seed `demo@apphub.local` when DB has 0 users |
| `AI_ENABLED` | `true` | Global Hub AI enable/disable switch |
| `LLM_PROVIDER` | `anthropic` | LLM provider (`anthropic`) |
| `LLM_API_KEY` | *(empty)* | API key; if blank, Hub AI runs in offline fallback mode |
| `LLM_MODEL` | `claude-sonnet-4-20250514` | LLM model name |
| `ENABLE_WEB_LOOKUP` | `false` | Optional web URL lookup when missing from `known_apps.json` |
| `AI_RATE_LIMIT_PER_MINUTE` | `20` | Max AI requests per user per minute |
| `AI_DAILY_LIMIT` | `200` | Max AI requests per user per day |
| `AI_MONTHLY_TOKEN_CAP` | `1000000` | Monthly LLM token cap per user |

---

## Example Hub AI Prompts

- `"Add CodeChef"`
- `"Add LeetCode, HackerRank and Codeforces under Coding"`
- `"Create category Finance and add Zerodha and Groww"`
- `"Move GitHub to Coding"` / `"Rename Drive to Google Drive"`
- `"Favorite Notion"` / `"Open YouTube"`
- `"Remove Slack from the hub"` / `"Remove all apps in Coding"`
- `"Clean up my hub"` / `"What apps do I have for coding?"`

---

## Security Notes

- Every user-owned lookup routes through `get_owned_app_or_404`, `get_owned_category_or_404`, or `get_owned_action_or_404`, returning `404` for other users' IDs.
- All manually entered and AI-resolved URLs pass scheme, credential, DNS, and private/loopback/link-local/metadata IP SSRF checks on the initial URL and across redirect hops.
- Fetched metadata and LLM outputs are treated as untrusted data and rendered safely via `textContent` DOM nodes (never `innerHTML`).

---

## Running Tests

```bash
cd app-hub/backend
pytest -v
```
