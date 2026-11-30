"""Hub AI orchestrator running the tool-calling loop (max 6 iterations) or fallback parser."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import AppError
from app.models.assistant_action import AssistantAction
from app.models.category import Category
from app.models.chat_message import ChatMessage
from app.models.user import User
from app.services.ai.fallback_parser import run_fallback_turn
from app.services.ai.llm_client import LLMClient, get_llm_client
from app.services.ai.prompts import build_system_prompt
from app.services.ai.safety import (
    ai_rate_limiter,
    check_monthly_token_cap,
    ensure_ai_enabled,
    record_monthly_tokens,
    sanitize_untrusted_text,
)
from app.services.ai.tools import TOOL_SPECS, run_tool_call
from app.services.audit import log_audit

MAX_TOOL_ITERATIONS = 6
MAX_MESSAGE_LENGTH = 1000


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _parse_json_obj(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def serialize_action(action: AssistantAction) -> Dict[str, Any]:
    return {
        "id": action.id,
        "type": action.type,
        "params": _parse_json_obj(action.params_json),
        "result": _parse_json_obj(action.result_json),
        "status": action.status,
        "summary": action.summary,
        "expires_at": _iso_utc(action.expires_at),
        "undo_expires_at": _iso_utc(action.undo_expires_at),
    }


async def run_assistant_turn(
    db: Session,
    *,
    user: User,
    message: str,
    conversation_id: Optional[str] = None,
    llm_client: Optional[LLMClient] = None,
) -> Dict[str, Any]:
    """Process one user message through Hub AI and persist user-scoped history + audit log."""
    ensure_ai_enabled()

    clean_msg = (message or "").strip()
    if not clean_msg:
        raise AppError(status_code=400, detail="Message cannot be empty", code="empty_message")
    if len(clean_msg) > MAX_MESSAGE_LENGTH:
        raise AppError(
            status_code=400,
            detail=f"Message exceeds {MAX_MESSAGE_LENGTH} character limit",
            code="message_too_long",
        )

    ai_rate_limiter.check_and_record(user.id)

    conv_id = (conversation_id or "").strip() or uuid.uuid4().hex
    client = llm_client or get_llm_client()
    mode = "llm" if client.is_configured() else "fallback"
    notice: Optional[str] = None

    actions: List[AssistantAction] = []
    events: List[Dict[str, Any]] = []
    disambiguations: List[Dict[str, Any]] = []
    tools_invoked: List[str] = []
    tokens_used = 0
    reply = ""

    if mode == "llm":
        check_monthly_token_cap(user)

        categories = [
            c.name
            for c in db.scalars(
                select(Category).where(Category.user_id == user.id).order_by(Category.position.asc())
            ).all()
        ]
        system_prompt = build_system_prompt(
            user_name=user.name,
            categories=categories,
            ai_confirm_all=bool(user.ai_confirm_all),
        )

        # Load last 8 turns strictly for this user + conversation
        prior = db.scalars(
            select(ChatMessage)
            .where(ChatMessage.user_id == user.id, ChatMessage.conversation_id == conv_id)
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(8)
        ).all()
        llm_messages: List[Dict[str, Any]] = [{"role": m.role, "content": m.content} for m in reversed(prior)]
        llm_messages.append({"role": "user", "content": clean_msg})

        for _ in range(MAX_TOOL_ITERATIONS):
            resp = await client.create_message(
                system_prompt=system_prompt,
                messages=llm_messages,
                tools=TOOL_SPECS,
            )
            tokens_used += resp.input_tokens + resp.output_tokens

            if not resp.tool_calls:
                reply = resp.text or "Done."
                break

            llm_messages.append({"role": "assistant", "content": resp.raw_content})
            tool_result_blocks: List[Dict[str, Any]] = []

            for tc in resp.tool_calls:
                tools_invoked.append(tc.name)
                out, created_act, evt = await run_tool_call(
                    db,
                    tool_name=tc.name,
                    raw_args=tc.input,
                    user=user,
                    conversation_id=conv_id,
                )
                if created_act:
                    actions.append(created_act)
                if evt:
                    events.append(evt)
                if (out.get("ambiguous") or out.get("status") == "ambiguous") and out.get("candidates"):
                    disambiguations.append({"query": tc.input.get("name", ""), "candidates": out["candidates"]})
                for amb in out.get("ambiguous", []) if isinstance(out.get("ambiguous"), list) else []:
                    if amb.get("candidates"):
                        disambiguations.append(amb)

                tool_result_blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tc.id,
                        "content": json.dumps({"untrusted_data": out}, default=str),
                    }
                )

            llm_messages.append({"role": "user", "content": tool_result_blocks})
        else:
            reply = "I reached the maximum number of steps for this request. Review the cards below or rephrase cleanly."

        if tokens_used > 0:
            record_monthly_tokens(db, user, tokens_used)
    else:
        notice = "No LLM API key configured — running in offline rule-based mode."
        reply, actions, events, tools_invoked, disambiguations = await run_fallback_turn(
            db,
            user=user,
            message=clean_msg,
            conversation_id=conv_id,
        )

    serialized_actions = [serialize_action(a) for a in actions]

    db.add(
        ChatMessage(
            user_id=user.id,
            conversation_id=conv_id,
            role="user",
            content=clean_msg,
            actions_json="[]",
            tokens_used=0,
        )
    )
    db.add(
        ChatMessage(
            user_id=user.id,
            conversation_id=conv_id,
            role="assistant",
            content=reply,
            actions_json=json.dumps([a["id"] for a in serialized_actions]),
            tokens_used=tokens_used,
        )
    )

    log_audit(
        db,
        "ai.chat",
        user_id=user.id,
        source="ai",
        details={
            "conversation_id": conv_id,
            "prompt": sanitize_untrusted_text(clean_msg, 240),
            "tools": tools_invoked,
            "mode": mode,
            "tokens_used": tokens_used,
        },
    )
    db.commit()

    return {
        "reply": reply,
        "actions": serialized_actions,
        "events": events,
        "disambiguations": disambiguations,
        "conversation_id": conv_id,
        "mode": mode,
        "notice": notice,
        "tokens_used": tokens_used,
    }
