"""Provider-agnostic LLM client wrapper (default: Anthropic SDK)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.config import settings


@dataclass
class ToolCall:
    id: str
    name: str
    input: Dict[str, Any]


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    raw_content: List[Dict[str, Any]] = field(default_factory=list)


class LLMClient(ABC):
    """Abstract provider interface for tool-calling chat models."""

    @abstractmethod
    def is_configured(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def create_message(
        self,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        raise NotImplementedError


class AnthropicLLMClient(LLMClient):
    """Anthropic Messages API client supporting tool calling."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None) -> None:
        self.api_key = (api_key if api_key is not None else settings.LLM_API_KEY).strip()
        self.model = (model if model is not None else settings.LLM_MODEL).strip() or "claude-sonnet-4-20250514"

    def is_configured(self) -> bool:
        return bool(self.api_key)

    async def create_message(
        self,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> LLMResponse:
        import anthropic

        client = anthropic.AsyncAnthropic(api_key=self.api_key)
        resp = await client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=system_prompt,
            messages=messages,
            tools=tools,
        )

        text_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        raw_blocks: List[Dict[str, Any]] = []

        for block in resp.content:
            btype = getattr(block, "type", None)
            if btype == "text":
                text_parts.append(block.text)
                raw_blocks.append({"type": "text", "text": block.text})
            elif btype == "tool_use":
                tc = ToolCall(id=block.id, name=block.name, input=dict(block.input or {}))
                tool_calls.append(tc)
                raw_blocks.append(
                    {"type": "tool_use", "id": block.id, "name": block.name, "input": tc.input}
                )

        usage = getattr(resp, "usage", None)
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            raw_content=raw_blocks,
        )


def get_llm_client() -> LLMClient:
    """Return configured LLM provider client (defaults to Anthropic)."""
    provider = (settings.LLM_PROVIDER or "anthropic").lower().strip()
    if provider == "anthropic":
        return AnthropicLLMClient()
    # Future providers can be plugged in here while preserving the same interface
    return AnthropicLLMClient()
