"""Pydantic v2 schemas for personal usage stats and personal activity log."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class MostUsedAppStat(BaseModel):
    app_id: int
    name: str
    icon: str
    launch_count: int
    last_launched_at: Optional[datetime] = None


class WeeklyLaunchPoint(BaseModel):
    week_start: str
    launches: int


class NeverUsedAppStat(BaseModel):
    app_id: int
    name: str
    icon: str
    url: str


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    source: str
    details_json: str
    created_at: datetime


class PersonalStatsResponse(BaseModel):
    total_apps: int
    total_launches: int
    favorites_count: int
    never_used_count: int
    most_used_apps: List[MostUsedAppStat]
    launches_per_week: List[WeeklyLaunchPoint]
    never_used_apps: List[NeverUsedAppStat]
    recent_activity: List[AuditLogRead]
