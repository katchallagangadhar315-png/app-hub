"""Hub AI assistant endpoints: chat, SSE stream, confirm/reject/undo actions, history, status."""

import json
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import get_current_user, get_db, get_owned_action_or_404
from app.core.security import AppError
from app.models.assistant_action import AssistantAction
from app.models.chat_message import ChatMessage
from app.models.user import User
from app.schemas.assistant import (
    AssistantActionConfirmRequest,
    AssistantActionOutcomeResponse,
    AssistantActionRead,
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantStatusRead,
    ChatMessageRead,
)
from app.services.ai.agent import _iso_utc, run_assistant_turn, serialize_action
from app.services.ai.llm_client import get_llm_client
from app.services.ai.safety import ai_rate_limiter, validate_safe_url
from app.services.ai.tools import execute_action, undo_applied_action
from app.services.audit import log_audit

router = APIRouter(prefix="/assistant", tags=["Hub AI Assistant"])


@router.get("/status", response_model=AssistantStatusRead)
def get_assistant_status(
    current_user: User = Depends(get_current_user),
):
    """Return Hub AI availability, mode (llm/fallback), and personal quota counters (no secrets)."""
    client = get_llm_client()
    provider_ready = client.is_configured()
    return AssistantStatusRead(
        enabled=bool(settings.AI_ENABLED),
        provider_ready=provider_ready,
        mode="llm" if provider_ready else "fallback",
        provider=settings.LLM_PROVIDER,
        daily_remaining=ai_rate_limiter.remaining_today(current_user.id),
        monthly_tokens_used=current_user.ai_tokens_used_month or 0,
        monthly_token_cap=settings.AI_MONTHLY_TOKEN_CAP,
        ai_confirm_all=bool(current_user.ai_confirm_all),
    )


@router.post("/chat", response_model=AssistantChatResponse)
async def assistant_chat(
    payload: AssistantChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Process a user prompt via Hub AI tool-calling or fallback parser."""
    result = await run_assistant_turn(
        db,
        user=current_user,
        message=payload.message,
        conversation_id=payload.conversation_id,
    )
    return AssistantChatResponse(**result)


@router.post("/chat/stream")
async def assistant_chat_stream(
    payload: AssistantChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Server-Sent Events streaming wrapper around Hub AI chat."""
    result = await run_assistant_turn(
        db,
        user=current_user,
        message=payload.message,
        conversation_id=payload.conversation_id,
    )

    async def _event_gen():
        reply_text = result["reply"]
        chunk_size = 24
        for idx in range(0, len(reply_text), chunk_size):
            chunk = reply_text[idx : idx + chunk_size]
            yield f"event: delta\ndata: {json.dumps({'text': chunk})}\n\n"
        yield f"event: done\ndata: {json.dumps(result, default=str)}\n\n"

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@router.post("/actions/{action_id}/confirm", response_model=AssistantActionOutcomeResponse)
def confirm_assistant_action(
    action_id: int,
    payload: AssistantActionConfirmRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Confirm and execute a pending Hub AI action owned by the current user."""
    action = get_owned_action_or_404(action_id, current_user, db)
    if payload is not None:
        params = json.loads(action.params_json or "{}")
        if action.type == "add_app":
            if payload.name is not None:
                params["name"] = payload.name.strip()
            if payload.url is not None:
                params["url"] = validate_safe_url(payload.url)
            if payload.category is not None:
                params["category"] = payload.category.strip()
            if payload.description is not None:
                params["description"] = payload.description.strip()
            action.summary = f"Add {params['name']} -> {params['url']} ({params.get('category', 'Productivity')})"
        elif action.type == "update_app":
            fields = params.setdefault("fields", {})
            if payload.name is not None:
                fields["name"] = payload.name.strip()
            if payload.url is not None:
                fields["url"] = validate_safe_url(payload.url)
            if payload.category is not None:
                fields["category"] = payload.category.strip()
            if payload.description is not None:
                fields["description"] = payload.description.strip()
        elif action.type == "create_category" and payload.name is not None:
            params["name"] = payload.name.strip()
        action.params_json = json.dumps(params)
        db.flush()

    res = execute_action(db, action=action, actor=current_user, is_confirm=True)

    msg = "Action confirmed."
    if action.type == "add_app":
        msg = f"Added {res.get('name')} to {res.get('category') or 'hub'}."
    elif action.type == "add_apps_batch":
        msg = f"Added {len(res.get('added', []))} apps to your hub."
    elif action.type == "remove_app":
        msg = f"Moved {res.get('name')} to Trash."
    elif action.type == "remove_apps_by_category":
        msg = f"Moved {res.get('removed_count', 0)} apps in '{res.get('category')}' to Trash."
    elif action.type == "update_app":
        msg = f"Updated {res.get('name')}."
    elif action.type == "move_app":
        msg = f"Moved {res.get('name')}."
    elif action.type == "create_category":
        msg = f"Created category {res.get('name')}."

    return AssistantActionOutcomeResponse(
        action=AssistantActionRead(**serialize_action(action)),
        result=res,
        message=msg,
    )


@router.post("/actions/{action_id}/reject", response_model=AssistantActionOutcomeResponse)
def reject_assistant_action(
    action_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cancel/reject a pending Hub AI action owned by the current user."""
    action = get_owned_action_or_404(action_id, current_user, db)
    if action.status != "pending":
        raise AppError(status_code=400, detail=f"Action is already {action.status}", code="invalid_action_state")
    action.status = "rejected"
    log_audit(
        db,
        "ai.action_reject",
        user_id=current_user.id,
        source="ai",
        details={"action_id": action.id, "summary": action.summary},
    )
    db.commit()
    return AssistantActionOutcomeResponse(
        action=AssistantActionRead(**serialize_action(action)),
        result={},
        message="Cancelled action.",
    )


@router.post("/actions/{action_id}/undo", response_model=AssistantActionOutcomeResponse)
def undo_assistant_action(
    action_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Undo a previously applied Hub AI action within 10 minutes."""
    action = get_owned_action_or_404(action_id, current_user, db)
    res = undo_applied_action(db, action=action, actor=current_user)
    return AssistantActionOutcomeResponse(
        action=AssistantActionRead(**serialize_action(action)),
        result=res,
        message="Reverted the action successfully.",
    )


@router.get("/history", response_model=List[ChatMessageRead])
def get_assistant_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the last 50 Hub AI chat messages for the current user."""
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == current_user.id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(50)
    ).all()
    rows = list(reversed(rows))

    all_action_ids: List[int] = []
    for r in rows:
        try:
            all_action_ids.extend(json.loads(r.actions_json or "[]"))
        except Exception:
            pass

    action_map: Dict[int, Dict[str, Any]] = {}
    if all_action_ids:
        acts = db.scalars(
            select(AssistantAction).where(
                AssistantAction.user_id == current_user.id,
                AssistantAction.id.in_(all_action_ids),
            )
        ).all()
        action_map = {a.id: serialize_action(a) for a in acts}

    results: List[ChatMessageRead] = []
    for r in rows:
        try:
            aids = json.loads(r.actions_json or "[]")
        except Exception:
            aids = []
        hydrated_actions = [AssistantActionRead(**action_map[aid]) for aid in aids if aid in action_map]
        results.append(
            ChatMessageRead(
                id=r.id,
                conversation_id=r.conversation_id,
                role=r.role,
                content=r.content,
                actions=hydrated_actions,
                created_at=_iso_utc(r.created_at) or r.created_at,
            )
        )
    return results


@router.delete("/history", status_code=status.HTTP_204_NO_CONTENT)
def clear_assistant_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Clear Hub AI chat history for the current user."""
    db.execute(delete(ChatMessage).where(ChatMessage.user_id == current_user.id))
    db.commit()
