"""Personal stats and personal activity log endpoint (/stats/me)."""

from datetime import datetime, timedelta, timezone
from typing import Dict, List

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models.app import UserApp
from app.models.audit_log import AuditLog
from app.models.launch_log import LaunchLog
from app.models.user import User
from app.schemas.stats import (
    AuditLogRead,
    MostUsedAppStat,
    NeverUsedAppStat,
    PersonalStatsResponse,
    WeeklyLaunchPoint,
)

router = APIRouter(prefix="/stats", tags=["Personal Stats"])


@router.get("/me", response_model=PersonalStatsResponse)
def get_my_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return personal usage metrics, weekly launches, unused apps, and personal audit log."""
    my_apps = db.scalars(
        select(UserApp)
        .where(UserApp.user_id == current_user.id, UserApp.deleted_at.is_(None))
        .order_by(UserApp.launch_count.desc(), UserApp.name.asc())
    ).all()

    total_apps = len(my_apps)
    total_launches = (
        db.scalar(select(func.count(LaunchLog.id)).where(LaunchLog.user_id == current_user.id)) or 0
    )
    favorites_count = sum(1 for a in my_apps if a.is_favorite)

    most_used_apps = [
        MostUsedAppStat(
            app_id=a.id,
            name=a.name,
            icon=a.icon,
            launch_count=a.launch_count,
            last_launched_at=a.last_launched_at,
        )
        for a in my_apps
        if a.launch_count > 0
    ][:10]

    never_used_apps = [
        NeverUsedAppStat(app_id=a.id, name=a.name, icon=a.icon, url=a.url)
        for a in my_apps
        if a.launch_count == 0
    ]

    # Launches per week for the last 8 weeks (Monday-aligned)
    today = datetime.now(timezone.utc).date()
    current_week_start = today - timedelta(days=today.weekday())
    week_starts = [current_week_start - timedelta(weeks=i) for i in range(7, -1, -1)]
    earliest_dt = datetime.combine(week_starts[0], datetime.min.time(), tzinfo=timezone.utc)

    recent_launches = db.scalars(
        select(LaunchLog.launched_at).where(
            LaunchLog.user_id == current_user.id,
            LaunchLog.launched_at >= earliest_dt,
        )
    ).all()

    counts_by_week: Dict[str, int] = {w.isoformat(): 0 for w in week_starts}
    for ts in recent_launches:
        d = ts.date() if isinstance(ts, datetime) else datetime.fromisoformat(str(ts)).date()
        wk = (d - timedelta(days=d.weekday())).isoformat()
        if wk in counts_by_week:
            counts_by_week[wk] += 1

    launches_per_week: List[WeeklyLaunchPoint] = [
        WeeklyLaunchPoint(week_start=w.isoformat(), launches=counts_by_week[w.isoformat()])
        for w in week_starts
    ]

    recent_activity = db.scalars(
        select(AuditLog)
        .where(AuditLog.user_id == current_user.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(40)
    ).all()

    return PersonalStatsResponse(
        total_apps=total_apps,
        total_launches=total_launches,
        favorites_count=favorites_count,
        never_used_count=len(never_used_apps),
        most_used_apps=most_used_apps,
        launches_per_week=launches_per_week,
        never_used_apps=never_used_apps,
        recent_activity=[AuditLogRead.model_validate(a) for a in recent_activity],
    )
