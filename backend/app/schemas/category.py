"""Pydantic v2 schemas for per-user Category."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class CategoryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    color: str = Field("#4f46e5", pattern=r"^#[0-9a-fA-F]{6}$")
    position: int = 0


class CategoryUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    color: Optional[str] = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    position: Optional[int] = None


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    color: str
    position: int
    app_count: int = 0
    created_at: datetime


class CategoryReorderRequest(BaseModel):
    ordered_ids: List[int] = Field(..., min_length=1)
