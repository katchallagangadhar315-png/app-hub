"""FastAPI dependencies for DB sessions, authentication, and strict per-user ownership."""

from typing import Generator, Optional

from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.security import AppError, decode_token
from app.db.session import SessionLocal
from app.models.app import UserApp
from app.models.assistant_action import AssistantAction
from app.models.category import Category
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a transactional database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _extract_access_token(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials],
) -> Optional[str]:
    if credentials and credentials.scheme.lower() == "bearer" and credentials.credentials:
        return credentials.credentials
    return request.cookies.get("access_token")


def get_current_user_optional(
    request: Request,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Optional[User]:
    """Return the authenticated User if a valid token is present, else None."""
    token = _extract_access_token(request, credentials)
    if not token:
        return None
    try:
        payload = decode_token(token, expected_type="access")
        user_id = int(payload["sub"])
    except (AppError, KeyError, ValueError):
        return None
    return db.get(User, user_id)


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> User:
    """Require a valid authenticated user."""
    token = _extract_access_token(request, credentials)
    if not token:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            code="not_authenticated",
        )
    payload = decode_token(token, expected_type="access")
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError):
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
            code="invalid_token",
        )

    user = db.get(User, user_id)
    if not user:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            code="user_not_found",
        )
    return user


def get_owned_app_or_404(
    app_id: int,
    user: User,
    db: Session,
    *,
    include_deleted: bool = False,
) -> UserApp:
    """Return UserApp owned by `user`, or raise 404 (never 403) to avoid leaking existence."""
    stmt = select(UserApp).options(selectinload(UserApp.category)).where(
        UserApp.id == app_id,
        UserApp.user_id == user.id,
    )
    if not include_deleted:
        stmt = stmt.where(UserApp.deleted_at.is_(None))
    app_obj = db.scalar(stmt)
    if not app_obj:
        raise AppError(status_code=status.HTTP_404_NOT_FOUND, detail="App not found", code="not_found")
    return app_obj


def get_owned_category_or_404(category_id: int, user: User, db: Session) -> Category:
    """Return Category owned by `user`, or raise 404."""
    cat = db.scalar(
        select(Category).where(Category.id == category_id, Category.user_id == user.id)
    )
    if not cat:
        raise AppError(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found", code="not_found")
    return cat


def get_owned_action_or_404(action_id: int, user: User, db: Session) -> AssistantAction:
    """Return AssistantAction owned by `user`, or raise 404."""
    action = db.scalar(
        select(AssistantAction).where(
            AssistantAction.id == action_id,
            AssistantAction.user_id == user.id,
        )
    )
    if not action:
        raise AppError(status_code=status.HTTP_404_NOT_FOUND, detail="Action not found", code="not_found")
    return action
