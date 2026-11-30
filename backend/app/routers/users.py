"""Personal user profile endpoints: get, update, and delete my account."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models.user import User
from app.routers.auth import clear_auth_cookies
from app.schemas.user import UserMeUpdate, UserRead
from app.services.audit import log_audit

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=UserRead)
def get_me(current_user: User = Depends(get_current_user)):
    """Return the authenticated user's profile."""
    return current_user


@router.patch("/me", response_model=UserRead)
def update_me(
    payload: UserMeUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update the authenticated user's profile preferences."""
    if payload.name is not None:
        current_user.name = payload.name.strip()
    if payload.avatar is not None:
        current_user.avatar = payload.avatar.strip()
    if payload.theme is not None:
        current_user.theme = payload.theme
    if payload.view_mode is not None:
        current_user.view_mode = payload.view_mode
    if payload.ai_confirm_all is not None:
        current_user.ai_confirm_all = payload.ai_confirm_all

    log_audit(db, "user.update_profile", user_id=current_user.id, source="ui")
    db.commit()
    db.refresh(current_user)
    return current_user


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Permanently delete the authenticated user and cascade-delete all their hub data."""
    db.delete(current_user)
    db.commit()
    clear_auth_cookies(response)
