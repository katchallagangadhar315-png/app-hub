"""Read-only global app catalog (known_apps.json) and one-click add-to-hub endpoint."""

from typing import List, Optional

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, get_owned_app_or_404
from app.core.security import AppError
from app.models.app import UserApp
from app.models.user import User
from app.schemas.app import AppRead, CatalogAddRequest, CatalogItemRead
from app.services.ai.url_resolver import load_known_apps
from app.services.catalog import create_user_app, resolve_or_create_user_category, to_app_read

router = APIRouter(prefix="/catalog", tags=["Global App Catalog"])


@router.get("", response_model=List[CatalogItemRead])
def search_global_catalog(
    q: Optional[str] = Query(None, max_length=100),
    category: Optional[str] = Query(None, max_length=60),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Search the read-only global catalog of ~200 popular apps."""
    existing_urls = {
        u.lower()
        for u in db.scalars(
            select(UserApp.url).where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
        ).all()
    }

    items = load_known_apps()
    query = (q or "").strip().lower()
    cat_filter = (category or "").strip().lower()
    results: List[CatalogItemRead] = []

    for idx, item in enumerate(items, start=1):
        if cat_filter and item.get("category", "").lower() != cat_filter:
            continue
        if query:
            hay = " ".join(
                [
                    item.get("name", ""),
                    item.get("category", ""),
                    item.get("description", ""),
                    *item.get("aliases", []),
                ]
            ).lower()
            if query not in hay:
                continue
        results.append(
            CatalogItemRead(
                id=idx,
                name=item["name"],
                url=item["url"],
                category=item.get("category", "Productivity"),
                aliases=item.get("aliases", []),
                description=item.get("description", ""),
                icon=item.get("icon", ""),
                already_added=item["url"].strip().lower() in existing_urls,
            )
        )
    return results


@router.post("/{catalog_id}/add", response_model=AppRead, status_code=status.HTTP_201_CREATED)
def add_from_catalog(
    catalog_id: int,
    payload: Optional[CatalogAddRequest] = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Add an app from the global catalog into the current user's personal hub."""
    items = load_known_apps()
    if catalog_id < 1 or catalog_id > len(items):
        raise AppError(status_code=404, detail="Catalog entry not found", code="not_found")

    item = items[catalog_id - 1]
    cat_id = payload.category_id if (payload and payload.category_id is not None) else None
    if cat_id is None:
        cat_id = resolve_or_create_user_category(db, current_user, item.get("category", "Productivity"), source="ui")

    app_obj = create_user_app(
        db,
        user=current_user,
        name=item["name"],
        url=item["url"],
        description=item.get("description", ""),
        icon=item.get("icon", ""),
        category_id=cat_id,
        source="ui",
    )
    db.commit()
    app_obj = get_owned_app_or_404(app_obj.id, current_user, db)
    return to_app_read(app_obj)
