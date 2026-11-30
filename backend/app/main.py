"""FastAPI application entrypoint, middleware, error handlers, and router registration."""

import asyncio
import logging
import sys
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings
from app.core.deps import get_db
from app.core.security import AppError
from app.db.base import Base
from app.db.seed import seed_database
from app.db.session import SessionLocal, engine
from app.routers import apps, assistant, auth, catalog, categories, favorites, hub, stats, users

# Structured logging setup
logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}',
    stream=sys.stdout,
)
for noisy_logger in ("httpcore", "httpx", "hpack", "urllib3", "passlib", "multipart"):
    logging.getLogger(noisy_logger).setLevel(logging.WARNING)
logger = logging.getLogger("app_hub")


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add defensive security headers to every HTTP response."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
            response.headers["Cache-Control"] = "no-cache"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize DB schema/seed and manage background health monitor lifecycle."""
    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    if settings.ENVIRONMENT.lower() != "test":
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    bg_task = None
    if settings.ENVIRONMENT.lower() != "test":
        try:
            from app.services.health_check import health_check_loop

            bg_task = asyncio.create_task(health_check_loop())
        except ImportError:
            pass

    logger.info("Enterprise App Hub started (env=%s)", settings.ENVIRONMENT)
    yield

    if bg_task:
        bg_task.cancel()
        try:
            await bg_task
        except asyncio.CancelledError:
            pass
    logger.info("Enterprise App Hub stopped")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
    lifespan=lifespan,
)

# Middleware
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# Consistent error responses: { "detail": "...", "code": "..." }
@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": str(exc.detail), "code": f"http_{exc.status_code}"},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    loc = ".".join(str(x) for x in first.get("loc", []) if x != "body")
    msg = first.get("msg", "Validation failed")
    detail = f"{loc}: {msg}" if loc else msg
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": detail, "code": "validation_error"},
    )


@app.get("/api/v1/health", tags=["System"])
def api_health(db: Session = Depends(get_db)):
    """Public health endpoint verifying database connectivity."""
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "detail": "Database unavailable"},
        )
    return {"status": "ok"}


# Register API v1 routers
API_PREFIX = "/api/v1"
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(users.router, prefix=API_PREFIX)
app.include_router(apps.router, prefix=API_PREFIX)
app.include_router(catalog.router, prefix=API_PREFIX)
app.include_router(categories.router, prefix=API_PREFIX)
app.include_router(favorites.router, prefix=API_PREFIX)
app.include_router(hub.router, prefix=API_PREFIX)
app.include_router(stats.router, prefix=API_PREFIX)
app.include_router(assistant.router, prefix=API_PREFIX)


@app.api_route(
    "/api/{rest_of_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
def api_not_found(rest_of_path: str):
    """Ensure any unmatched /api/* route always returns JSON 404 rather than HTML."""
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Not Found", "code": "http_404"},
    )

# Uploaded app icons
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(settings.UPLOAD_DIR)), name="uploads")

# Frontend static files (clean routes + static assets)
if settings.FRONTEND_DIR.exists():

    @app.get("/", include_in_schema=False)
    def serve_index():
        return FileResponse(settings.FRONTEND_DIR / "index.html")

    @app.get("/login", include_in_schema=False)
    def serve_login():
        return FileResponse(settings.FRONTEND_DIR / "login.html")

    @app.get("/register", include_in_schema=False)
    def serve_register():
        return FileResponse(settings.FRONTEND_DIR / "register.html")

    @app.get("/profile", include_in_schema=False)
    def serve_profile():
        return FileResponse(settings.FRONTEND_DIR / "profile.html")

    @app.get("/stats", include_in_schema=False)
    def serve_stats():
        return FileResponse(settings.FRONTEND_DIR / "stats.html")

    @app.get("/trash", include_in_schema=False)
    def serve_trash():
        return FileResponse(settings.FRONTEND_DIR / "trash.html")

    app.mount("/", StaticFiles(directory=str(settings.FRONTEND_DIR), html=True), name="frontend")
