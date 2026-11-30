"""Per-user categories CRUD and drag-and-drop reorder endpoints."""

from typing import List

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, get_owned_category_or_404
from app.core.security import AppError
from app.models.app import UserApp
from app.models.category import Category
from app.models.user import User
from app.schemas.category import CategoryCreate, CategoryRead, CategoryReorderRequest, CategoryUpdate
from app.services.audit import log_audit
from app.services.catalog import create_user_category

router = APIRouter(prefix="/categories", tags=["Categories"])


def _to_category_read(cat: Category, app_count: int) -> CategoryRead:
    return CategoryRead(
        id=cat.id,
        name=cat.name,
        color=cat.color,
        position=cat.position,
        app_count=app_count,
        created_at=cat.created_at,
    )


@router.get("", response_model=List[CategoryRead])
def list_categories(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List current user's categories ordered by position."""
    counts = dict(
        db.execute(
            select(UserApp.category_id, func.count(UserApp.id))
            .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
            .group_by(UserApp.category_id)
        ).all()
    )
    cats = db.scalars(
        select(Category)
        .where(Category.user_id == current_user.id)
        .order_by(Category.position.asc(), Category.id.asc())
    ).all()
    return [_to_category_read(c, counts.get(c.id, 0)) for c in cats]


@router.post("", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
def create_category(
    payload: CategoryCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a category in the current user's hub."""
    cat = create_user_category(
        db,
        user=current_user,
        name=payload.name,
        color=payload.color,
        position=payload.position,
        source="ui",
    )
    db.commit()
    db.refresh(cat)
    return _to_category_read(cat, 0)


@router.put("/reorder", response_model=List[CategoryRead])
def reorder_categories(
    payload: CategoryReorderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Reorder the current user's categories."""
    owned = {
        c.id: c
        for c in db.scalars(select(Category).where(Category.user_id == current_user.id)).all()
    }
    for idx, cid in enumerate(payload.ordered_ids, start=1):
        if cid in owned:
            owned[cid].position = idx

    log_audit(db, "category.reorder", user_id=current_user.id, source="ui", details={"ordered_ids": payload.ordered_ids})
    db.commit()

    counts = dict(
        db.execute(
            select(UserApp.category_id, func.count(UserApp.id))
            .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
            .group_by(UserApp.category_id)
        ).all()
    )
    ordered = db.scalars(
        select(Category)
        .where(Category.user_id == current_user.id)
        .order_by(Category.position.asc(), Category.id.asc())
    ).all()
    return [_to_category_read(c, counts.get(c.id, 0)) for c in ordered]


@router.patch("/{category_id}", response_model=CategoryRead)
def update_category(
    category_id: int,
    payload: CategoryUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update an owned category."""
    cat = get_owned_category_or_404(category_id, current_user, db)
    if payload.name is not None:
        new_name = payload.name.strip()
        dup = db.scalar(
            select(Category).where(
                Category.user_id == current_user.id,
                func.lower(Category.name) == new_name.lower(),
                Category.id != category_id,
            )
        )
        if dup:
            raise AppError(status_code=409, detail="Category name already exists", code="category_conflict")
        cat.name = new_name
    if payload.color is not None:
        cat.color = payload.color
    if payload.position is not None:
        cat.position = payload.position

    log_audit(db, "category.update", user_id=current_user.id, source="ui", details={"category_id": cat.id, "name": cat.name})
    db.commit()
    db.refresh(cat)
    app_count = (
        db.scalar(
            select(func.count(UserApp.id)).where(
                UserApp.user_id == current_user.id,
                UserApp.category_id == cat.id,
                UserApp.deleted_at.is_(None),
            )
        )
        or 0
    )
    return _to_category_read(cat, app_count)


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete an owned category (its apps become uncategorized)."""
    cat = get_owned_category_or_404(category_id, current_user, db)
    name = cat.name
    db.delete(cat)
    log_audit(db, "category.delete", user_id=current_user.id, source="ui", details={"name": name})
    db.commit()
