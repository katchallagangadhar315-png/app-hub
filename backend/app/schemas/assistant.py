"""Pydantic v2 schemas for Hub AI Assistant chat, actions, history, and status."""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class AssistantChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    conversation_id: Optional[str] = Field(None, max_length=64)


class AssistantActionRead(BaseModel):
    id: int
    type: str
    params: Dict[str, Any] = {}
    result: Dict[str, Any] = {}
    status: str
    summary: str
    expires_at: Optional[datetime] = None
    undo_expires_at: Optional[datetime] = None


class AssistantChatResponse(BaseModel):
    reply: str
    actions: List[AssistantActionRead] = []
    events: List[Dict[str, Any]] = []
    disambiguations: List[Dict[str, Any]] = []
    conversation_id: str
    mode: Literal["llm", "fallback"]
    notice: Optional[str] = None
    tokens_used: int = 0


class AssistantActionConfirmRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    url: Optional[str] = Field(None, min_length=4, max_length=500)
    category: Optional[str] = Field(None, max_length=80)
    description: Optional[str] = Field(None, max_length=1000)


class AssistantActionOutcomeResponse(BaseModel):
    action: AssistantActionRead
    result: Dict[str, Any] = {}
    message: str


class ChatMessageRead(BaseModel):
    id: int
    conversation_id: str
    role: Literal["user", "assistant"]
    content: str
    actions: List[AssistantActionRead] = []
    created_at: datetime


class AssistantStatusRead(BaseModel):
    enabled: bool
    provider_ready: bool
    mode: Literal["llm", "fallback"]
    provider: str
    daily_remaining: int
    monthly_tokens_used: int
    monthly_token_cap: int
    ai_confirm_all: bool
