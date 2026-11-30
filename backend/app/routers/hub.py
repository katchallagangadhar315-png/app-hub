"""Per-user Hub JSON export and import endpoints with schema and size validation."""

import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.deps import get_current_user, get_db
from app.core.security import AppError
from app.models.app import UserApp
from app.models.category import Category
from app.models.user import User
from app.schemas.app import HubImportPayload, HubImportResult
from app.services.audit import log_audit
from app.services.catalog import (
    create_user_app,
    create_user_category,
    enforce_app_count_cap,
    find_user_app_by_url,
    parse_tags,
)

router = APIRouter(prefix="/hub", tags=["Hub Import/Export"])

MAX_IMPORT_BYTES = 2 * 1024 * 1024


@router.get("/export")
def export_my_hub(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export the current user's categories and active apps as JSON."""
    cats = db.scalars(
        select(Category)
        .where(Category.user_id == current_user.id)
        .order_by(Category.position.asc(), Category.id.asc())
    ).all()
    apps = db.scalars(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
        .order_by(UserApp.position.asc(), UserApp.id.asc())
    ).all()

    payload = {
        "categories": [
            {"name": c.name, "color": c.color, "position": c.position} for c in cats
        ],
        "apps": [
            {
                "name": a.name,
                "url": a.url,
                "description": a.description,
                "icon": a.icon,
                "category": a.category.name if a.category else None,
                "tags": parse_tags(a.tags),
                "open_mode": a.open_mode,
                "position": a.position,
                "is_favorite": a.is_favorite,
                "health_check_enabled": a.health_check_enabled,
            }
            for a in apps
        ],
    }

    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="my_hub_export.json"'},
    )


@router.post("/import", response_model=HubImportResult)
async def import_my_hub(
    request: Request,
    file: Optional[UploadFile] = File(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Import categories and apps into the current user's hub from JSON."""
    if file is not None:
        raw = await file.read()
        if len(raw) == 0 or len(raw) > MAX_IMPORT_BYTES:
            raise AppError(status_code=400, detail="Import file must be under 2 MB", code="file_too_large")
        try:
            raw_obj = json.loads(raw.decode("utf-8-sig"))
        except Exception:
            raise AppError(status_code=400, detail="Invalid JSON file", code="invalid_json")
    else:
        body_bytes = await request.body()
        if len(body_bytes) > MAX_IMPORT_BYTES:
            raise AppError(status_code=400, detail="Import payload must be under 2 MB", code="payload_too_large")
        try:
            raw_obj = json.loads(body_bytes.decode("utf-8"))
        except Exception:
            raise AppError(status_code=400, detail="Invalid JSON payload", code="invalid_json")

    try:
        parsed = HubImportPayload.model_validate(raw_obj)
    except Exception as exc:
        raise AppError(status_code=422, detail=f"Invalid hub export schema: {exc}", code="validation_error")

    enforce_app_count_cap(db, current_user.id, adding=len(parsed.apps))

    existing_cats = {
        c.name.lower(): c
        for c in db.scalars(select(Category).where(Category.user_id == current_user.id)).all()
    }
    created_categories = 0
    for c_item in parsed.categories:
        key = c_item.name.strip().lower()
        if key and key not in existing_cats:
            cat = create_user_category(
                db,
                user=current_user,
                name=c_item.name,
                color=c_item.color,
                position=c_item.position,
                source="ui",
            )
            existing_cats[key] = cat
            created_categories += 1

    created_apps = 0
    skipped_apps = 0
    errors = []

    for idx, a_item in enumerate(parsed.apps, start=1):
        try:
            if find_user_app_by_url(db, current_user.id, a_item.url):
                skipped_apps += 1
                continue

            cat_id = None
            if a_item.category:
                ck = a_item.category.strip().lower()
                if ck not in existing_cats:
                    existing_cats[ck] = create_user_category(
                        db, user=current_user, name=a_item.category, source="ui"
                    )
                    created_categories += 1
                cat_id = existing_cats[ck].id

            create_user_app(
                db,
                user=current_user,
                name=a_item.name,
                url=a_item.url,
                description=a_item.description,
                icon=a_item.icon,
                category_id=cat_id,
                tags=a_item.tags,
                open_mode=a_item.open_mode,
                is_favorite=a_item.is_favorite,
                health_check_enabled=a_item.health_check_enabled,
                source="ui",
            )
            created_apps += 1
        except AppError as exc:
            errors.append(f"App {idx} ({a_item.name}): {exc.detail}")

    log_audit(
        db,
        "hub.import",
        user_id=current_user.id,
        source="ui",
        details={"created_apps": created_apps, "skipped_apps": skipped_apps, "created_categories": created_categories},
    )
    db.commit()
    return HubImportResult(
        created_apps=created_apps,
        skipped_apps=skipped_apps,
        created_categories=created_categories,
        errors=errors,
    )
