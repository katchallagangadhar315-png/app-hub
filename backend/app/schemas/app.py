"""Pydantic v2 schemas for UserApp, global catalog, ordering, and Hub JSON import/export."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

OpenModeType = Literal["new_tab", "same_tab", "iframe"]


class CategoryRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    color: str


def _validate_http_url(v: str) -> str:
    v = v.strip()
    if not (v.startswith("http://") or v.startswith("https://")):
        raise ValueError("URL must start with http:// or https://")
    AnyHttpUrl(v)
    return v


class AppCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=4, max_length=500)
    description: str = Field("", max_length=2000)
    icon: str = Field("", max_length=1_500_000)
    category_id: Optional[int] = None
    tags: List[str] = []
    open_mode: OpenModeType = "new_tab"
    health_check_enabled: bool = True

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class AppUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    url: Optional[str] = Field(None, min_length=4, max_length=500)
    description: Optional[str] = Field(None, max_length=2000)
    icon: Optional[str] = Field(None, max_length=1_500_000)
    category_id: Optional[int] = None
    tags: Optional[List[str]] = None
    open_mode: Optional[OpenModeType] = None
    position: Optional[int] = None
    is_favorite: Optional[bool] = None
    health_check_enabled: Optional[bool] = None

    @field_validator("url")
    @classmethod
    def check_url(cls, v: Optional[str]) -> Optional[str]:
        return _validate_http_url(v) if v is not None else v


class AppRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    url: str
    description: str
    icon: str
    category_id: Optional[int]
    category: Optional[CategoryRef] = None
    tags: List[str] = []
    open_mode: OpenModeType
    position: int
    is_favorite: bool
    launch_count: int
    last_launched_at: Optional[datetime] = None
    health_check_enabled: bool
    last_health_status: str
    last_response_time_ms: Optional[int] = None
    last_checked_at: Optional[datetime] = None
    deleted_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class PaginatedApps(BaseModel):
    items: List[AppRead]
    total: int
    page: int
    page_size: int


class AppLaunchResponse(BaseModel):
    app_id: int
    name: str
    url: str
    open_mode: OpenModeType


class AppReorderRequest(BaseModel):
    ordered_ids: List[int] = Field(..., min_length=1)


class CatalogItemRead(BaseModel):
    id: int
    name: str
    url: str
    category: str
    aliases: List[str] = []
    description: str = ""
    icon: str = ""
    already_added: bool = False


class CatalogAddRequest(BaseModel):
    category_id: Optional[int] = None


class HubExportCategory(BaseModel):
    name: str
    color: str = "#4f46e5"
    position: int = 0


class HubExportApp(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=4, max_length=500)
    description: str = Field("", max_length=2000)
    icon: str = Field("", max_length=1_500_000)
    category: Optional[str] = Field(None, max_length=80)
    tags: List[str] = []
    open_mode: OpenModeType = "new_tab"
    position: int = 0
    is_favorite: bool = False
    health_check_enabled: bool = True

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class HubImportPayload(BaseModel):
    categories: List[HubExportCategory] = []
    apps: List[HubExportApp] = Field(..., max_length=200)


class HubImportResult(BaseModel):
    created_apps: int
    skipped_apps: int
    created_categories: int
    errors: List[str] = []
