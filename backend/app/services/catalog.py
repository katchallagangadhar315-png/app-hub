"""Shared per-user catalog, category, favorite, trash, and launch operations.

Reused across REST routers and Hub AI tools so validation, duplicate checks,
app-count caps, and personal audit logging live in one place.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.security import AppError
from app.models.app import UserApp
from app.models.category import Category
from app.models.launch_log import LaunchLog
from app.models.user import User
from app.schemas.app import AppRead
from app.services.ai.safety import validate_safe_url
from app.services.audit import log_audit


def parse_tags(raw: str) -> List[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def serialize_tags(tags: List[str]) -> str:
    cleaned: List[str] = []
    seen: Set[str] = set()
    for t in tags:
        val = str(t).strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            cleaned.append(val)
    return ",".join(cleaned)


def to_app_read(app_obj: UserApp) -> AppRead:
    return AppRead(
        id=app_obj.id,
        name=app_obj.name,
        url=app_obj.url,
        description=app_obj.description,
        icon=app_obj.icon,
        category_id=app_obj.category_id,
        category=app_obj.category,
        tags=parse_tags(app_obj.tags),
        open_mode=app_obj.open_mode,
        position=app_obj.position,
        is_favorite=app_obj.is_favorite,
        launch_count=app_obj.launch_count,
        last_launched_at=app_obj.last_launched_at,
        health_check_enabled=app_obj.health_check_enabled,
        last_health_status=app_obj.last_health_status,
        last_response_time_ms=app_obj.last_response_time_ms,
        last_checked_at=app_obj.last_checked_at,
        deleted_at=app_obj.deleted_at,
        created_at=app_obj.created_at,
        updated_at=app_obj.updated_at,
    )


def enforce_app_count_cap(db: Session, user_id: int, adding: int = 1) -> None:
    """Prevent flooding a single user's hub beyond MAX_APPS_PER_USER."""
    count = (
        db.scalar(
            select(func.count(UserApp.id)).where(
                UserApp.user_id == user_id,
                UserApp.deleted_at.is_(None),
            )
        )
        or 0
    )
    if count + adding > settings.MAX_APPS_PER_USER:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"App limit reached ({settings.MAX_APPS_PER_USER} apps max per hub).",
            code="app_limit_reached",
        )


def purge_expired_trash(db: Session, user_id: int) -> None:
    """Permanently delete soft-deleted apps older than TRASH_RETENTION_DAYS."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.TRASH_RETENTION_DAYS)
    expired = db.scalars(
        select(UserApp).where(
            UserApp.user_id == user_id,
            UserApp.deleted_at.is_not(None),
            UserApp.deleted_at < cutoff,
        )
    ).all()
    for item in expired:
        db.delete(item)
    if expired:
        db.flush()


def find_user_app_by_url(db: Session, user_id: int, url: str) -> Optional[UserApp]:
    clean_url = url.strip().lower()
    return db.scalar(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(
            UserApp.user_id == user_id,
            UserApp.deleted_at.is_(None),
            func.lower(UserApp.url) == clean_url,
        )
    )


def create_user_category(
    db: Session,
    *,
    user: User,
    name: str,
    color: str = "#4f46e5",
    position: int = 0,
    source: str = "ui",
) -> Category:
    clean_name = name.strip()
    existing = db.scalar(
        select(Category).where(Category.user_id == user.id, func.lower(Category.name) == clean_name.lower())
    )
    if existing:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            detail="A category with this name already exists in your hub",
            code="category_conflict",
        )

    max_pos = (
        db.scalar(select(func.coalesce(func.max(Category.position), 0)).where(Category.user_id == user.id))
        or 0
    )
    resolved_pos = position if position > 0 else max_pos + 1

    cat = Category(user_id=user.id, name=clean_name, color=color, position=resolved_pos)
    db.add(cat)
    db.flush()

    log_audit(
        db,
        "category.create",
        user_id=user.id,
        source=source,
        details={"category_id": cat.id, "name": cat.name, "color": cat.color},
    )
    return cat


def resolve_or_create_user_category(
    db: Session,
    user: User,
    category_name: Optional[str],
    *,
    source: str = "ui",
) -> Optional[int]:
    if not category_name:
        return None
    clean = category_name.strip()
    if not clean:
        return None
    existing = db.scalar(
        select(Category).where(Category.user_id == user.id, func.lower(Category.name) == clean.lower())
    )
    if existing:
        return existing.id
    cat = create_user_category(db, user=user, name=clean, source=source)
    return cat.id


def create_user_app(
    db: Session,
    *,
    user: User,
    name: str,
    url: str,
    description: str = "",
    icon: str = "",
    category_id: Optional[int] = None,
    tags: Optional[List[str]] = None,
    open_mode: str = "new_tab",
    is_favorite: bool = False,
    health_check_enabled: bool = True,
    source: str = "ui",
) -> UserApp:
    enforce_app_count_cap(db, user.id, adding=1)

    clean_name = name.strip()
    clean_url = validate_safe_url(url.strip(), allow_unresolved_dns=True)

    if find_user_app_by_url(db, user.id, clean_url):
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            detail="An app with this URL already exists in your hub",
            code="duplicate_url",
        )

    if category_id is not None:
        cat = db.scalar(select(Category).where(Category.id == category_id, Category.user_id == user.id))
        if not cat:
            raise AppError(status_code=404, detail="Category not found", code="not_found")

    max_pos = (
        db.scalar(
            select(func.coalesce(func.max(UserApp.position), 0)).where(
                UserApp.user_id == user.id, UserApp.deleted_at.is_(None)
            )
        )
        or 0
    )

    resolved_icon = icon.strip() if icon and icon.strip() else clean_name[:2].upper()

    app_obj = UserApp(
        user_id=user.id,
        name=clean_name,
        url=clean_url,
        description=description.strip(),
        icon=resolved_icon,
        category_id=category_id,
        tags=serialize_tags(tags or []),
        open_mode=open_mode,
        position=max_pos + 1,
        is_favorite=is_favorite,
        health_check_enabled=health_check_enabled,
    )
    db.add(app_obj)
    db.flush()

    log_audit(
        db,
        "app.create",
        user_id=user.id,
        source=source,
        details={"app_id": app_obj.id, "name": app_obj.name, "url": app_obj.url},
    )
    return app_obj


def snapshot_user_app(app_obj: UserApp) -> Dict[str, Any]:
    return {
        "id": app_obj.id,
        "name": app_obj.name,
        "url": app_obj.url,
        "description": app_obj.description,
        "icon": app_obj.icon,
        "category_id": app_obj.category_id,
        "tags": parse_tags(app_obj.tags),
        "open_mode": app_obj.open_mode,
        "position": app_obj.position,
        "is_favorite": app_obj.is_favorite,
        "health_check_enabled": app_obj.health_check_enabled,
        "deleted_at": app_obj.deleted_at.isoformat() if app_obj.deleted_at else None,
    }


def update_user_app(
    db: Session,
    *,
    user: User,
    app_obj: UserApp,
    updates: Dict[str, Any],
    source: str = "ui",
) -> UserApp:
    if "url" in updates and updates["url"] is not None:
        new_url = validate_safe_url(str(updates["url"]).strip(), allow_unresolved_dns=True)
        dup = db.scalar(
            select(UserApp).where(
                UserApp.user_id == user.id,
                UserApp.deleted_at.is_(None),
                UserApp.id != app_obj.id,
                func.lower(UserApp.url) == new_url.lower(),
            )
        )
        if dup:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another app in your hub already uses this URL",
                code="duplicate_url",
            )
        app_obj.url = new_url

    if "name" in updates and updates["name"] is not None:
        app_obj.name = str(updates["name"]).strip()
    if "description" in updates and updates["description"] is not None:
        app_obj.description = str(updates["description"]).strip()
    if "icon" in updates and updates["icon"] is not None:
        app_obj.icon = str(updates["icon"]).strip() or app_obj.name[:2].upper()
    if "category_id" in updates:
        cat_id = updates["category_id"]
        if cat_id is not None:
            cat = db.scalar(select(Category).where(Category.id == cat_id, Category.user_id == user.id))
            if not cat:
                raise AppError(status_code=404, detail="Category not found", code="not_found")
        app_obj.category_id = cat_id
    if "tags" in updates and updates["tags"] is not None:
        app_obj.tags = serialize_tags(updates["tags"])
    if "open_mode" in updates and updates["open_mode"] is not None:
        app_obj.open_mode = updates["open_mode"]
    if "position" in updates and updates["position"] is not None:
        app_obj.position = int(updates["position"])
    if "is_favorite" in updates and updates["is_favorite"] is not None:
        app_obj.is_favorite = bool(updates["is_favorite"])
    if "health_check_enabled" in updates and updates["health_check_enabled"] is not None:
        app_obj.health_check_enabled = bool(updates["health_check_enabled"])

    log_audit(
        db,
        "app.update",
        user_id=user.id,
        source=source,
        details={"app_id": app_obj.id, "name": app_obj.name, "fields": list(updates.keys())},
    )
    return app_obj


def soft_delete_user_app(
    db: Session,
    *,
    user: User,
    app_obj: UserApp,
    source: str = "ui",
) -> None:
    app_obj.deleted_at = datetime.now(timezone.utc)
    log_audit(
        db,
        "app.delete",
        user_id=user.id,
        source=source,
        details={"app_id": app_obj.id, "name": app_obj.name, "soft_delete": True},
    )


def restore_user_app(
    db: Session,
    *,
    user: User,
    app_obj: UserApp,
    source: str = "ui",
) -> UserApp:
    # Ensure restoring does not violate active (user_id, lower(url)) uniqueness
    conflict = find_user_app_by_url(db, user.id, app_obj.url)
    if conflict and conflict.id != app_obj.id:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active app with this URL already exists in your hub",
            code="duplicate_url",
        )
    app_obj.deleted_at = None
    log_audit(
        db,
        "app.restore",
        user_id=user.id,
        source=source,
        details={"app_id": app_obj.id, "name": app_obj.name},
    )
    return app_obj


def launch_user_app(db: Session, *, user: User, app_obj: UserApp) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    app_obj.launch_count = (app_obj.launch_count or 0) + 1
    app_obj.last_launched_at = now
    db.add(LaunchLog(user_id=user.id, user_app_id=app_obj.id, launched_at=now))
    return {
        "app_id": app_obj.id,
        "name": app_obj.name,
        "url": app_obj.url,
        "open_mode": app_obj.open_mode,
    }


def set_app_favorite(
    db: Session,
    *,
    user: User,
    app_obj: UserApp,
    on: bool,
    source: str = "ui",
) -> UserApp:
    app_obj.is_favorite = bool(on)
    log_audit(
        db,
        "app.favorite" if on else "app.unfavorite",
        user_id=user.id,
        source=source,
        details={"app_id": app_obj.id, "name": app_obj.name},
    )
    return app_obj
