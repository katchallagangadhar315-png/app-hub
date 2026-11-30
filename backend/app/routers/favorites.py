"""Per-user favorites and recently launched apps endpoints."""

from typing import List

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.deps import get_current_user, get_db, get_owned_app_or_404
from app.models.app import UserApp
from app.models.launch_log import LaunchLog
from app.models.user import User
from app.schemas.app import AppRead
from app.services.catalog import set_app_favorite, to_app_read

router = APIRouter(prefix="/favorites", tags=["Favorites"])


class FavoriteTogglePayload(BaseModel):
    app_id: int


@router.get("", response_model=List[AppRead])
def list_favorites(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the current user's favorite apps."""
    apps = db.scalars(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(
            UserApp.user_id == current_user.id,
            UserApp.is_favorite.is_(True),
            UserApp.deleted_at.is_(None),
        )
        .order_by(UserApp.position.asc(), UserApp.id.asc())
    ).all()
    return [to_app_read(a) for a in apps]


@router.get("/recent", response_model=List[AppRead])
def list_recent_apps(
    limit: int = Query(8, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the last N distinct recently launched apps owned by the user."""
    logs = db.scalars(
        select(LaunchLog)
        .where(LaunchLog.user_id == current_user.id)
        .order_by(LaunchLog.launched_at.desc(), LaunchLog.id.desc())
        .limit(100)
    ).all()

    seen_ids: List[int] = []
    for entry in logs:
        if entry.user_app_id not in seen_ids:
            seen_ids.append(entry.user_app_id)
        if len(seen_ids) >= limit:
            break
    if not seen_ids:
        return []

    apps = db.scalars(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(
            UserApp.user_id == current_user.id,
            UserApp.id.in_(seen_ids),
            UserApp.deleted_at.is_(None),
        )
    ).all()
    app_map = {a.id: a for a in apps}
    return [to_app_read(app_map[aid]) for aid in seen_ids if aid in app_map]


@router.post("/{app_id}", response_model=AppRead, status_code=status.HTTP_201_CREATED)
def add_favorite_by_path(
    app_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Pin an owned app to Favorites by path ID (404 if not owned)."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    set_app_favorite(db, user=current_user, app_obj=app_obj, on=True, source="ui")
    db.commit()
    db.refresh(app_obj)
    return to_app_read(app_obj)


@router.post("", response_model=AppRead, status_code=status.HTTP_201_CREATED)
def add_favorite(
    payload: FavoriteTogglePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Pin an owned app to Favorites (404 if not owned)."""
    app_obj = get_owned_app_or_404(payload.app_id, current_user, db)
    set_app_favorite(db, user=current_user, app_obj=app_obj, on=True, source="ui")
    db.commit()
    db.refresh(app_obj)
    return to_app_read(app_obj)


@router.delete("/{app_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_favorite_by_path(
    app_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Unpin an owned app from Favorites (404 if not owned)."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    set_app_favorite(db, user=current_user, app_obj=app_obj, on=False, source="ui")
    db.commit()


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def remove_favorite_by_query(
    app_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Unpin an owned app from Favorites via query parameter."""
    app_obj = get_owned_app_or_404(app_id, current_user, db)
    set_app_favorite(db, user=current_user, app_obj=app_obj, on=False, source="ui")
    db.commit()
