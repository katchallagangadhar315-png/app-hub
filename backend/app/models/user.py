"""User ORM model for private personal hubs (no roles)."""

from datetime import datetime
from typing import TYPE_CHECKING, List

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utcnow

if TYPE_CHECKING:
    from app.models.app import UserApp
    from app.models.assistant_action import AssistantAction
    from app.models.audit_log import AuditLog
    from app.models.category import Category
    from app.models.chat_message import ChatMessage
    from app.models.launch_log import LaunchLog


class User(Base):
    """Registered user owning an isolated personal App Hub."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar: Mapped[str] = mapped_column(String(255), default="👤", nullable=False)
    theme: Mapped[str] = mapped_column(String(20), default="system", nullable=False)
    view_mode: Mapped[str] = mapped_column(String(20), default="grid", nullable=False)
    ai_confirm_all: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ai_tokens_used_month: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ai_token_usage_month: Mapped[str] = mapped_column(String(7), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    apps: Mapped[List["UserApp"]] = relationship(
        "UserApp", back_populates="user", cascade="all, delete-orphan"
    )
    categories: Mapped[List["Category"]] = relationship(
        "Category", back_populates="user", cascade="all, delete-orphan"
    )
    launch_logs: Mapped[List["LaunchLog"]] = relationship(
        "LaunchLog", back_populates="user", cascade="all, delete-orphan"
    )
    assistant_actions: Mapped[List["AssistantAction"]] = relationship(
        "AssistantAction", back_populates="user", cascade="all, delete-orphan"
    )
    chat_messages: Mapped[List["ChatMessage"]] = relationship(
        "ChatMessage", back_populates="user", cascade="all, delete-orphan"
    )
    audit_logs: Mapped[List["AuditLog"]] = relationship(
        "AuditLog", back_populates="user", cascade="all, delete-orphan"
    )
