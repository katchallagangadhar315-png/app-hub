"""UserApp ORM model scoped per user with soft-delete and unique URL constraint."""

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utcnow

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.launch_log import LaunchLog
    from app.models.user import User


class UserApp(Base):
    """Application entry belonging exclusively to a single user."""

    __tablename__ = "user_apps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    icon: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tags: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    open_mode: Mapped[str] = mapped_column(String(20), default="new_tab", nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    launch_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_launched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    health_check_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_health_status: Mapped[str] = mapped_column(String(20), default="unknown", nullable=False)
    last_response_time_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    user: Mapped["User"] = relationship("User", back_populates="apps")
    category: Mapped[Optional["Category"]] = relationship("Category", back_populates="apps")
    launch_logs: Mapped[List["LaunchLog"]] = relationship(
        "LaunchLog", back_populates="user_app", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index(
            "uq_user_app_lower_url",
            user_id,
            func.lower(url),
            unique=True,
            sqlite_where=deleted_at.is_(None),
            postgresql_where=deleted_at.is_(None),
        ),
    )
