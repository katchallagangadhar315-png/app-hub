"""Pydantic v2 schemas for User and Authentication (no roles)."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field

ThemeType = Literal["system", "light", "dark"]
ViewType = Literal["grid", "list"]


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    name: str
    avatar: str
    theme: ThemeType
    view_mode: ViewType
    ai_confirm_all: bool
    ai_tokens_used_month: int = 0
    created_at: datetime
    updated_at: datetime


class UserMeUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=120)
    avatar: Optional[str] = Field(None, max_length=255)
    theme: Optional[ThemeType] = None
    view_mode: Optional[ViewType] = None
    ai_confirm_all: Optional[bool] = None


class AuthRegisterRequest(BaseModel):
    email: EmailStr
    name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)


class AuthLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserRead


class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=10)
    new_password: str = Field(..., min_length=8, max_length=128)
