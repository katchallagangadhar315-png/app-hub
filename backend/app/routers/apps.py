"""Per-user apps CRUD, drag-and-drop reorder, launch, trash/restore, icon upload, health check."""

import base64
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.deps import get_current_user, get_db, get_owned_app_or_404
from app.core.security import AppError
from app.models.app import UserApp
from app.models.category import Category
from app.models.user import User
from app.schemas.app import (
    AppCreate,
    AppLaunchResponse,
    AppRead,
    AppReorderRequest,
    AppUpdate,
    PaginatedApps,
)
from app.services.audit import log_audit
from app.services.catalog import (
    create_user_app,
    launch_user_app,
    purge_expired_trash,
    restore_user_app,
    soft_delete_user_app,
    to_app_read,
    update_user_app,
)
from app.services.health_check import check_app_health

router = APIRouter(prefix="/apps", tags=["Apps"])

ALLOWED_ICON_EXTENSIONS = {".png", ".jpg", ".jpeg", ".svg", ".webp"}


@router.get("", response_model=PaginatedApps)
def list_my_apps(
    search: Optional[str] = Query(None, max_length=120),
    category_id: Optional[int] = Query(None),
    tag: Optional[str] = Query(None, max_length=60),
    status_filter: Optional[str] = Query(None, alias="status"),
    sort: str = Query("position", pattern=r"^(position|name|most_used|recently_added)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=250),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List only the current user's non-deleted apps."""
    stmt = (
        select(UserApp)
        .options(selectinload(UserApp.category))
        .outerjoin(Category, UserApp.category_id == Category.id)
        .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
    )

    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                UserApp.name.ilike(pattern),
                UserApp.description.ilike(pattern),
                UserApp.tags.ilike(pattern),
                Category.name.ilike(pattern),
            )
        )
    if category_id is not None:
        stmt = stmt.where(UserApp.category_id == category_id)
    if tag:
        stmt = stmt.where(UserApp.tags.ilike(f"%{tag.strip()}%"))
    if status_filter:
        stmt = stmt.where(UserApp.last_health_status == status_filter)

    if sort == "name":
        stmt = stmt.order_by(func.lower(UserApp.name).asc())
    elif sort == "most_used":
        stmt = stmt.order_by(UserApp.launch_count.desc(), func.lower(UserApp.name).asc())
    elif sort == "recently_added":
        stmt = stmt.order_by(UserApp.created_at.desc())
    else:
        stmt = stmt.order_by(UserApp.position.asc(), UserApp.id.asc())

    all_apps = db.scalars(stmt).all()
    total = len(all_apps)
    start = (page - 1) * page_size
    paged = [to_app_read(a) for a in all_apps[start : start + page_size]]
    return PaginatedApps(items=paged, total=total, page=page, page_size=page_size)


@router.get("/trash", response_model=List[AppRead])
def list_trash(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List soft-deleted apps in the user's Trash (auto-purging >30-day items)."""
    purge_expired_trash(db, current_user.id)
    db.commit()
    trashed = db.scalars(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_not(None))
        .order_by(UserApp.deleted_at.desc())
    ).all()
    return [to_app_read(a) for a in trashed]


@router.post("/reorder", response_model=List[AppRead])
def reorder_apps(
    payload: AppReorderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Persist drag-and-drop ordering of the user's apps."""
    owned = {
        a.id: a
        for a in db.scalars(
            select(UserApp).where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
        ).all()
    }
    for idx, aid in enumerate(payload.ordered_ids, start=1):
        if aid in owned:
            owned[aid].position = idx

    log_audit(db, "app.reorder", user_id=current_user.id, source="ui", details={"count": len(payload.ordered_ids)})
    db.commit()

    ordered = db.scalars(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
        .order_by(UserApp.position.asc(), UserApp.id.asc())
    ).all()
    return [to_app_read(a) for a in ordered]


@router.post("", response_model=AppRead, status_code=status.HTTP_201_CREATED)
def create_app(
    payload: AppCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Add a new app to the current user's personal hub."""
    app_obj = create_user_app(
        db,
        user=current_user,
        name=payload.name,
        url=payload.url,
        description=payload.description,
        icon=payload.icon,
        category_id=payload.category_id,
        tags=payload.tags,
        open_mode=payload.open_mode,
        health_check_enabled=payload.health_check_enabled,
        source="ui",
    )
    db.commit()
    app_obj = get_owned_app_or_404(app_obj.id, current_user, db)
    return to_app_read(app_obj)


@router.get("/{app_id}", response_model=AppRead)
def get_app(
    app_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieve a single app owned by the current user (404 otherwise)."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    return to_app_read(app_obj)


@router.patch("/{app_id}", response_model=AppRead)
def update_app(
    app_id: int,
    payload: AppUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update an app owned by the current user (404 otherwise)."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    update_user_app(
        db,
        user=current_user,
        app_obj=app_obj,
        updates=payload.model_dump(exclude_unset=True),
        source="ui",
    )
    db.commit()
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    return to_app_read(app_obj)


@router.delete("/{app_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_app(
    app_id: int,
    permanent: bool = Query(False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Soft-delete an app to Trash (or permanently delete when permanent=true)."""
    app_obj = get_owned_app_or_404(app_id, current_user, db, include_deleted=permanent)
    if permanent:
        if app_obj.icon.startswith("/uploads/"):
            old_file = settings.UPLOAD_DIR / Path(app_obj.icon).name
            if old_file.exists():
                old_file.unlink(missing_ok=True)
        name = app_obj.name
        db.delete(app_obj)
        log_audit(db, "app.purge", user_id=current_user.id, source="ui", details={"app_id": app_id, "name": name})
    else:
        soft_delete_user_app(db, user=current_user, app_obj=app_obj, source="ui")
    db.commit()


@router.post("/{app_id}/restore", response_model=AppRead)
def restore_app(
    app_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Restore a soft-deleted app from Trash."""
    app_obj = get_owned_app_or_404(app_id, current_user, db, include_deleted=True)
    if app_obj.deleted_at is None:
        return to_app_read(app_obj)
    restore_user_app(db, user=current_user, app_obj=app_obj, source="ui")
    db.commit()
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    return to_app_read(app_obj)


@router.post("/{app_id}/launch", response_model=AppLaunchResponse)
def launch_app(
    app_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Log launch for an owned app and return its URL."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    res = launch_user_app(db, user=current_user, app_obj=app_obj)
    db.commit()
    return AppLaunchResponse(**res)


def _validate_image_bytes(ext: str, data: bytes) -> bool:
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext == ".svg":
        text = data.lstrip()[:256].decode("utf-8", errors="ignore").lower()
        return "<svg" in text and "<script" not in data.decode("utf-8", errors="ignore").lower()
    return False


MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}


@router.post("/{app_id}/icon", response_model=AppRead)
async def upload_app_icon(
    app_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload a validated icon (png/jpg/svg/webp, max 1 MB) stored in DB as a data URI."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_ICON_EXTENSIONS:
        raise AppError(
            status_code=400,
            detail="Invalid icon type. Allowed: png, jpg, svg, webp",
            code="invalid_file_type",
        )
    data = await file.read()
    if len(data) == 0 or len(data) > settings.MAX_UPLOAD_SIZE_BYTES:
        raise AppError(status_code=400, detail="Icon file must be between 1 byte and 1 MB", code="file_too_large")
    if not _validate_image_bytes(ext, data):
        raise AppError(status_code=400, detail="Uploaded file failed image validation", code="invalid_image_content")

    mime = MIME_BY_EXT[ext]
    b64 = base64.b64encode(data).decode("ascii")
    app_obj.icon = f"data:{mime};base64,{b64}"
    log_audit(db, "app.upload_icon", user_id=current_user.id, source="ui", details={"app_id": app_obj.id, "bytes": len(data)})
    db.commit()
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    return to_app_read(app_obj)


@router.post("/{app_id}/health-check", response_model=AppRead)
async def trigger_health_check(
    app_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Run an immediate SSRF-safe health check on an owned app."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    _, status_str, elapsed_ms = await check_app_health(app_obj.id, app_obj.url)
    app_obj.last_health_status = status_str
    app_obj.last_response_time_ms = elapsed_ms
    app_obj.last_checked_at = datetime.now(timezone.utc)
    db.commit()
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    return to_app_read(app_obj)
