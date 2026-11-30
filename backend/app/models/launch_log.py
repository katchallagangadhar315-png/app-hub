"""LaunchLog ORM model scoped to a user and user_app."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utcnow

if TYPE_CHECKING:
    from app.models.app import UserApp
    from app.models.user import User


class LaunchLog(Base):
    """Tracks personal app launch events for recents and personal stats."""

    __tablename__ = "launch_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user_apps.id", ondelete="CASCADE"), nullable=False, index=True
    )
    launched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )

    user: Mapped["User"] = relationship("User", back_populates="launch_logs")
    user_app: Mapped["UserApp"] = relationship("UserApp", back_populates="launch_logs")
