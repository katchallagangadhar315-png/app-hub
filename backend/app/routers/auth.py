"""Authentication router: register, login, refresh, logout, password reset, public config."""

import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import get_current_user, get_current_user_optional, get_db
from app.core.security import (
    AppError,
    create_access_token,
    create_refresh_token,
    create_reset_token,
    decode_token,
    enforce_auth_rate_limit,
    hash_password,
    verify_password,
)
from app.db.seed import seed_starter_categories_for_user
from app.models.user import User
from app.schemas.user import (
    AuthLoginRequest,
    AuthRegisterRequest,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    RefreshRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserRead,
)
from app.services.audit import log_audit

router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = logging.getLogger("app_hub.auth")


def _set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    samesite_mode = settings.COOKIE_SAMESITE.lower()
    secure_flag = settings.COOKIE_SECURE or settings.is_production or (samesite_mode == "none")
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        samesite=samesite_mode,
        secure=secure_flag,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        samesite=samesite_mode,
        secure=secure_flag,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path="/api/v1/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    samesite_mode = settings.COOKIE_SAMESITE.lower()
    secure_flag = settings.COOKIE_SECURE or settings.is_production or (samesite_mode == "none")
    response.delete_cookie("access_token", path="/", samesite=samesite_mode, secure=secure_flag)
    response.delete_cookie("refresh_token", path="/api/v1/auth", samesite=samesite_mode, secure=secure_flag)


@router.get("/config")
def get_public_auth_config():
    """Public portal metadata sourced from .env (no secrets)."""
    return {
        "app_name": settings.APP_NAME,
        "allow_registration": settings.ALLOW_SELF_REGISTRATION,
        "allow_self_registration": settings.ALLOW_SELF_REGISTRATION,
        "ai_enabled": settings.AI_ENABLED,
        "seed_demo_hint": settings.SEED_DEMO_USER,
    }


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def register(
    payload: AuthRegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """Register a new equal user with a private personal hub."""
    if not settings.ALLOW_SELF_REGISTRATION:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-registration is currently disabled",
            code="registration_disabled",
        )

    email = payload.email.lower().strip()
    existing = db.scalar(select(User).where(User.email == email))
    if existing:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
            code="email_already_registered",
        )

    user = User(
        email=email,
        name=payload.name.strip(),
        password_hash=hash_password(payload.password),
        avatar="👤",
    )
    db.add(user)
    db.flush()
    seed_starter_categories_for_user(db, user.id)

    log_audit(db, "user.register", user_id=user.id, source="ui", details={"email": user.email})
    db.commit()
    db.refresh(user)

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    _set_auth_cookies(response, access_token, refresh_token)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=UserRead.model_validate(user),
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def login(
    payload: AuthLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """Authenticate user and issue JWT tokens + HTTP-only cookies."""
    email = payload.email.lower().strip()
    user = db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(payload.password, user.password_hash):
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            code="invalid_credentials",
        )

    log_audit(db, "user.login", user_id=user.id, source="ui")
    db.commit()

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    _set_auth_cookies(response, access_token, refresh_token)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user=UserRead.model_validate(user),
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
def refresh_tokens(
    request: Request,
    response: Response,
    payload: Optional[RefreshRequest] = Body(default=None),
    db: Session = Depends(get_db),
):
    """Issue a new access/refresh token pair from a valid refresh token."""
    raw_token = (payload.refresh_token if payload else None) or request.cookies.get("refresh_token")
    if not raw_token:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing",
            code="refresh_token_missing",
        )

    decoded = decode_token(raw_token, expected_type="refresh")
    try:
        user_id = int(decoded["sub"])
    except (KeyError, ValueError):
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
            code="invalid_token",
        )

    user = db.get(User, user_id)
    if not user:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            code="user_not_found",
        )

    access_token = create_access_token(user.id)
    new_refresh_token = create_refresh_token(user.id)
    _set_auth_cookies(response, access_token, new_refresh_token)

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        user=UserRead.model_validate(user),
    )


@router.post("/logout")
def logout(
    response: Response,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """Clear auth cookies and record logout."""
    if current_user:
        log_audit(db, "user.logout", user_id=current_user.id, source="ui")
        db.commit()
    clear_auth_cookies(response)
    return {"message": "Logged out successfully"}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Change current user's password."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
            code="incorrect_password",
        )
    current_user.password_hash = hash_password(payload.new_password)
    log_audit(db, "user.change_password", user_id=current_user.id, source="ui")
    db.commit()
    return {"message": "Password updated successfully"}


@router.post("/forgot-password", dependencies=[Depends(enforce_auth_rate_limit)])
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Generate a password reset token and log the reset link to the server console."""
    email = payload.email.lower().strip()
    user = db.scalar(select(User).where(User.email == email))
    if user:
        token = create_reset_token(user.id, user.email)
        base_url = str(request.base_url).rstrip("/")
        reset_link = f"{base_url}/login.html?reset_token={token}"
        logger.warning("PASSWORD RESET LINK for %s: %s", user.email, reset_link)
        print(f"[APP HUB PASSWORD RESET] {user.email} -> {reset_link}", flush=True)
        log_audit(db, "user.forgot_password", user_id=user.id, source="ui")
        db.commit()

    return {
        "message": "If an account exists for that email, a password reset link has been generated (check server console logs)."
    }


@router.post("/reset-password", dependencies=[Depends(enforce_auth_rate_limit)])
def reset_password(
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
):
    """Reset a user's password using a valid password reset token."""
    decoded = decode_token(payload.token, expected_type="reset")
    try:
        user_id = int(decoded["sub"])
    except (KeyError, ValueError):
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset token",
            code="invalid_token",
        )

    user = db.get(User, user_id)
    if not user:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
            code="user_not_found",
        )

    user.password_hash = hash_password(payload.new_password)
    log_audit(db, "user.reset_password", user_id=user.id, source="ui")
    db.commit()
    return {"message": "Password has been reset successfully. You may now sign in."}
