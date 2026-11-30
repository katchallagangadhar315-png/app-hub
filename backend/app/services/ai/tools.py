"""Pydantic-validated user-scoped Hub AI tool schemas, handlers, confirm & undo execution."""

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.security import AppError
from app.models.app import UserApp
from app.models.assistant_action import AssistantAction
from app.models.category import Category
from app.models.user import User
from app.services.ai.safety import sanitize_untrusted_text, validate_safe_url
from app.services.ai.url_resolver import find_duplicate_app, resolve_app_details
from app.services.audit import log_audit
from app.services.catalog import (
    create_user_app,
    create_user_category,
    enforce_app_count_cap,
    launch_user_app,
    parse_tags,
    resolve_or_create_user_category,
    restore_user_app,
    set_app_favorite,
    snapshot_user_app,
    soft_delete_user_app,
    update_user_app,
)

PENDING_TTL_MINUTES = 10
UNDO_TTL_MINUTES = 10
MAX_BATCH_SIZE = 10


# ==================== TOOL ARGUMENT SCHEMAS ====================


class SearchMyAppsArgs(BaseModel):
    query: str = Field("", max_length=120)


class ListMyCategoriesArgs(BaseModel):
    pass


class GetAppStatusArgs(BaseModel):
    name: str = Field("", max_length=120)


class OpenAppArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class FavoriteAppArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    on: bool = True


class ResolveAppUrlArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class AddAppArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=4, max_length=500)
    category: Optional[str] = Field("Productivity", max_length=80)
    description: Optional[str] = Field("", max_length=1000)
    icon: Optional[str] = Field("", max_length=40)


class BatchAppItem(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: Optional[str] = Field(None, max_length=500)
    category: Optional[str] = Field(None, max_length=80)
    description: Optional[str] = Field("", max_length=1000)
    icon: Optional[str] = Field("", max_length=40)


class AddAppsBatchArgs(BaseModel):
    apps: List[BatchAppItem] = Field(..., min_length=1, max_length=MAX_BATCH_SIZE)


class UpdateAppFields(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    url: Optional[str] = Field(None, min_length=4, max_length=500)
    category: Optional[str] = Field(None, max_length=80)
    description: Optional[str] = Field(None, max_length=1000)
    icon: Optional[str] = Field(None, max_length=40)


class UpdateAppArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    fields: UpdateAppFields


class MoveAppArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    category: str = Field(..., min_length=1, max_length=80)


class CreateCategoryArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    color: str = Field("#4f46e5", pattern=r"^#[0-9a-fA-F]{6}$")


class RemoveAppArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class RemoveAppsByCategoryArgs(BaseModel):
    category: str = Field(..., min_length=1, max_length=80)


TOOL_SPECS = [
    {
        "name": "search_my_apps",
        "description": "Search the current user's personal apps by name, tag, description, or category.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Search query (empty string lists all apps)."}},
            "required": ["query"],
        },
    },
    {
        "name": "list_my_categories",
        "description": "List all categories in the current user's hub with app counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_app_status",
        "description": "Check live health status for one of the user's apps, or pass empty/'all' to list down apps.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "resolve_app_url",
        "description": "Resolve the official verified URL, category, description, and icon for an app name and check duplicates in the user's hub.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "add_app",
        "description": "Add a new app to the user's personal hub (applied immediately with Undo unless user enabled confirmation mode).",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "url": {"type": "string"},
                "category": {"type": "string"},
                "description": {"type": "string"},
                "icon": {"type": "string"},
            },
            "required": ["name", "url"],
        },
    },
    {
        "name": "add_apps_batch",
        "description": f"Add up to {MAX_BATCH_SIZE} apps to the user's personal hub in one call. Missing URLs are resolved via known_apps.",
        "input_schema": {
            "type": "object",
            "properties": {
                "apps": {
                    "type": "array",
                    "maxItems": MAX_BATCH_SIZE,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "url": {"type": "string"},
                            "category": {"type": "string"},
                            "description": {"type": "string"},
                            "icon": {"type": "string"},
                        },
                        "required": ["name"],
                    },
                }
            },
            "required": ["apps"],
        },
    },
    {
        "name": "update_app",
        "description": "Update an existing app owned by the user (rename, edit URL, description, icon, or category).",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "fields": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "url": {"type": "string"},
                        "category": {"type": "string"},
                        "description": {"type": "string"},
                        "icon": {"type": "string"},
                    },
                },
            },
            "required": ["name", "fields"],
        },
    },
    {
        "name": "move_app",
        "description": "Move one of the user's apps to another category (creates the category if missing).",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "category": {"type": "string"},
            },
            "required": ["name", "category"],
        },
    },
    {
        "name": "create_category",
        "description": "Create a new category in the user's personal hub.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "color": {"type": "string", "description": "Hex color e.g. #4f46e5"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "remove_app",
        "description": "Move one of the user's apps to Trash. Destructive: ALWAYS creates a confirmation card first.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "remove_apps_by_category",
        "description": "Move all apps in a given category of the user's hub to Trash. Destructive: ALWAYS creates a confirmation card first.",
        "input_schema": {
            "type": "object",
            "properties": {"category": {"type": "string"}},
            "required": ["category"],
        },
    },
    {
        "name": "favorite_app",
        "description": "Pin (on=true) or unpin (on=false) one of the user's apps in Favorites.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "on": {"type": "boolean"}},
            "required": ["name", "on"],
        },
    },
    {
        "name": "open_app",
        "description": "Launch one of the user's apps and record the launch.",
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
]

TOOL_MODELS = {
    "search_my_apps": SearchMyAppsArgs,
    "list_my_categories": ListMyCategoriesArgs,
    "get_app_status": GetAppStatusArgs,
    "resolve_app_url": ResolveAppUrlArgs,
    "add_app": AddAppArgs,
    "add_apps_batch": AddAppsBatchArgs,
    "update_app": UpdateAppArgs,
    "move_app": MoveAppArgs,
    "create_category": CreateCategoryArgs,
    "remove_app": RemoveAppArgs,
    "remove_apps_by_category": RemoveAppsByCategoryArgs,
    "favorite_app": FavoriteAppArgs,
    "open_app": OpenAppArgs,
}


# ==================== INTERNAL USER-SCOPED HELPERS ====================


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _user_active_apps(db: Session, user_id: int) -> List[UserApp]:
    return db.scalars(
        select(UserApp)
        .options(selectinload(UserApp.category))
        .where(UserApp.user_id == user_id, UserApp.deleted_at.is_(None))
        .order_by(UserApp.position.asc(), UserApp.id.asc())
    ).all()


def _match_user_app(db: Session, user_id: int, query: str) -> Tuple[Optional[UserApp], List[UserApp]]:
    """Find an owned active app by exact or substring name, surfacing ambiguous matches."""
    q = (query or "").strip().lower()
    if not q:
        return None, []
    apps = _user_active_apps(db, user_id)
    for app_obj in apps:
        if app_obj.name.strip().lower() == q:
            return app_obj, []

    partials = [a for a in apps if q in a.name.strip().lower()]
    if len(partials) == 1:
        return partials[0], []
    if len(partials) > 1:
        return None, partials[:5]
    return None, []


def _create_action(
    db: Session,
    *,
    user: User,
    conversation_id: str,
    action_type: str,
    params: Dict[str, Any],
    summary: str,
    before_state: Optional[Dict[str, Any]] = None,
    status_value: str = "pending",
    result: Optional[Dict[str, Any]] = None,
) -> AssistantAction:
    now = _utcnow()
    undo_exp = now + timedelta(minutes=UNDO_TTL_MINUTES) if status_value == "applied" else None
    act = AssistantAction(
        user_id=user.id,
        conversation_id=conversation_id,
        type=action_type,
        params_json=json.dumps(params, default=str),
        status=status_value,
        before_state_json=json.dumps(before_state, default=str) if before_state is not None else None,
        result_json=json.dumps(result, default=str) if result is not None else None,
        summary=summary,
        expires_at=now + timedelta(minutes=PENDING_TTL_MINUTES),
        undo_expires_at=undo_exp,
    )
    db.add(act)
    db.flush()
    return act


def _parse_json(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


# ==================== ACTION EXECUTION & UNDO ====================


def execute_action(
    db: Session,
    *,
    action: AssistantAction,
    actor: User,
    is_confirm: bool = True,
) -> Dict[str, Any]:
    """Execute a pending or newly created non-destructive AssistantAction with strict ownership."""
    if action.user_id != actor.id:
        raise AppError(status_code=404, detail="Action not found", code="not_found")
    if is_confirm and action.status != "pending":
        raise AppError(status_code=400, detail=f"Action is already {action.status}", code="invalid_action_state")

    now = _utcnow()
    expires = action.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if is_confirm and now > expires:
        action.status = "expired"
        db.commit()
        raise AppError(status_code=400, detail="Confirmation window expired", code="action_expired")

    params = _parse_json(action.params_json)
    outcome: Dict[str, Any] = {}

    if action.type == "add_app":
        safe_url = validate_safe_url(params["url"])
        dup = find_duplicate_app(db, actor.id, params["name"], safe_url)
        if dup:
            raise AppError(status_code=409, detail=f"'{dup.name}' already exists in your hub", code="duplicate_app")
        enforce_app_count_cap(db, actor.id, adding=1)
        cat_id = resolve_or_create_user_category(db, actor, params.get("category"), source="ai")
        app_obj = create_user_app(
            db,
            user=actor,
            name=params["name"],
            url=safe_url,
            description=params.get("description", ""),
            icon=params.get("icon", ""),
            category_id=cat_id,
            source="ai",
        )
        outcome = {"app_id": app_obj.id, "name": app_obj.name, "url": app_obj.url, "category": params.get("category") or "Uncategorized"}

    elif action.type == "add_apps_batch":
        items = params.get("items", [])
        enforce_app_count_cap(db, actor.id, adding=len(items))
        created_items: List[Dict[str, Any]] = []
        skipped_items: List[str] = []
        for item in items:
            safe_url = validate_safe_url(item["url"])
            dup = find_duplicate_app(db, actor.id, item["name"], safe_url)
            if dup:
                skipped_items.append(item["name"])
                continue
            cat_id = resolve_or_create_user_category(db, actor, item.get("category"), source="ai")
            app_obj = create_user_app(
                db,
                user=actor,
                name=item["name"],
                url=safe_url,
                description=item.get("description", ""),
                icon=item.get("icon", ""),
                category_id=cat_id,
                source="ai",
            )
            created_items.append({"app_id": app_obj.id, "name": app_obj.name, "url": app_obj.url, "category": item.get("category") or "Productivity"})
        outcome = {"added": created_items, "skipped_duplicates": skipped_items, "app_ids": [c["app_id"] for c in created_items]}

    elif action.type in ("update_app", "move_app"):
        before = _parse_json(action.before_state_json)
        app_id = before.get("id")
        app_obj = db.scalar(select(UserApp).where(UserApp.id == app_id, UserApp.user_id == actor.id, UserApp.deleted_at.is_(None)))
        if not app_obj:
            raise AppError(status_code=404, detail="Target app no longer exists", code="not_found")
        if not before:
            action.before_state_json = json.dumps(snapshot_user_app(app_obj))
        fields = dict(params.get("fields", {}))
        if action.type == "move_app" and params.get("category"):
            fields["category"] = params["category"]
        if "category" in fields:
            cat_val = fields.pop("category")
            fields["category_id"] = resolve_or_create_user_category(db, actor, cat_val, source="ai")
        if "url" in fields and fields["url"]:
            fields["url"] = validate_safe_url(fields["url"])
        app_obj = update_user_app(db, user=actor, app_obj=app_obj, updates=fields, source="ai")
        outcome = {"app_id": app_obj.id, "name": app_obj.name, "url": app_obj.url}

    elif action.type == "create_category":
        cat_name = params["name"].strip()
        existing = db.scalar(
            select(Category).where(Category.user_id == actor.id, func.lower(Category.name) == cat_name.lower())
        )
        if existing:
            outcome = {"category_id": existing.id, "name": existing.name, "already_existed": True}
        else:
            cat = create_user_category(db, user=actor, name=cat_name, color=params.get("color", "#4f46e5"), source="ai")
            outcome = {"category_id": cat.id, "name": cat.name, "already_existed": False}

    elif action.type == "remove_app":
        before = _parse_json(action.before_state_json)
        app_id = before.get("id")
        app_obj = db.scalar(select(UserApp).where(UserApp.id == app_id, UserApp.user_id == actor.id, UserApp.deleted_at.is_(None)))
        if not app_obj:
            raise AppError(status_code=404, detail="Target app was already removed", code="not_found")
        action.before_state_json = json.dumps(snapshot_user_app(app_obj))
        soft_delete_user_app(db, user=actor, app_obj=app_obj, source="ai")
        outcome = {"app_id": app_obj.id, "name": app_obj.name}

    elif action.type == "remove_apps_by_category":
        before = _parse_json(action.before_state_json)
        target_ids = [item["id"] for item in before.get("apps", [])]
        apps = db.scalars(
            select(UserApp).where(
                UserApp.user_id == actor.id,
                UserApp.id.in_(target_ids),
                UserApp.deleted_at.is_(None),
            )
        ).all()
        if not apps:
            raise AppError(status_code=404, detail="No active apps left to remove in that category", code="not_found")
        snapshots = [snapshot_user_app(a) for a in apps]
        for a in apps:
            soft_delete_user_app(db, user=actor, app_obj=a, source="ai")
        action.before_state_json = json.dumps({"category": params.get("category"), "apps": snapshots})
        outcome = {"removed_count": len(apps), "names": [a.name for a in apps], "category": params.get("category")}

    else:
        raise AppError(status_code=400, detail=f"Unsupported action type: {action.type}", code="unsupported_action")

    action.status = "applied"
    action.result_json = json.dumps(outcome, default=str)
    action.undo_expires_at = now + timedelta(minutes=UNDO_TTL_MINUTES)

    log_audit(
        db,
        f"ai.action_{action.type}",
        user_id=actor.id,
        source="ai",
        details={"action_id": action.id, "type": action.type, "outcome": outcome},
    )
    db.commit()
    return outcome


def undo_applied_action(
    db: Session,
    *,
    action: AssistantAction,
    actor: User,
) -> Dict[str, Any]:
    """Undo a previously applied AssistantAction within its 10-minute Undo window."""
    if action.user_id != actor.id:
        raise AppError(status_code=404, detail="Action not found", code="not_found")
    if action.status != "applied":
        raise AppError(status_code=400, detail="Only applied actions can be undone", code="invalid_action_state")

    now = _utcnow()
    undo_exp = action.undo_expires_at
    if undo_exp and undo_exp.tzinfo is None:
        undo_exp = undo_exp.replace(tzinfo=timezone.utc)
    if undo_exp and now > undo_exp:
        raise AppError(
            status_code=400,
            detail=f"Undo window ({UNDO_TTL_MINUTES} minutes) has expired",
            code="undo_expired",
        )

    result = _parse_json(action.result_json)
    before = _parse_json(action.before_state_json)
    outcome: Dict[str, Any] = {}

    if action.type == "add_app":
        app_id = result.get("app_id")
        app_obj = db.scalar(select(UserApp).where(UserApp.id == app_id, UserApp.user_id == actor.id))
        if app_obj and app_obj.deleted_at is None:
            soft_delete_user_app(db, user=actor, app_obj=app_obj, source="ai")
        outcome = {"undone": "removed_added_app", "app_id": app_id}

    elif action.type == "add_apps_batch":
        app_ids = result.get("app_ids", [])
        apps = db.scalars(
            select(UserApp).where(UserApp.user_id == actor.id, UserApp.id.in_(app_ids), UserApp.deleted_at.is_(None))
        ).all()
        for a in apps:
            soft_delete_user_app(db, user=actor, app_obj=a, source="ai")
        outcome = {"undone": "removed_batch_apps", "count": len(apps), "app_ids": app_ids}

    elif action.type == "remove_app":
        app_id = result.get("app_id") or before.get("id")
        app_obj = db.scalar(select(UserApp).where(UserApp.id == app_id, UserApp.user_id == actor.id))
        if not app_obj:
            raise AppError(status_code=404, detail="App cannot be restored", code="not_found")
        restore_user_app(db, user=actor, app_obj=app_obj, source="ai")
        outcome = {"undone": "restored_app", "app_id": app_obj.id, "name": app_obj.name}

    elif action.type == "remove_apps_by_category":
        restored: List[str] = []
        for snap in before.get("apps", []):
            app_obj = db.scalar(select(UserApp).where(UserApp.id == snap["id"], UserApp.user_id == actor.id))
            if app_obj and app_obj.deleted_at is not None:
                restore_user_app(db, user=actor, app_obj=app_obj, source="ai")
                restored.append(app_obj.name)
        outcome = {"undone": "restored_batch", "count": len(restored), "names": restored}

    elif action.type in ("update_app", "move_app"):
        app_id = before.get("id")
        app_obj = db.scalar(select(UserApp).where(UserApp.id == app_id, UserApp.user_id == actor.id))
        if not app_obj or not before:
            raise AppError(status_code=400, detail="Missing previous state snapshot", code="cannot_undo")
        update_user_app(
            db,
            user=actor,
            app_obj=app_obj,
            updates={
                "name": before["name"],
                "url": before["url"],
                "description": before["description"],
                "icon": before["icon"],
                "category_id": before["category_id"],
            },
            source="ai",
        )
        outcome = {"undone": "reverted_app", "app_id": app_obj.id, "name": app_obj.name}

    elif action.type == "create_category":
        cat_id = result.get("category_id")
        if cat_id and not result.get("already_existed"):
            cat = db.scalar(select(Category).where(Category.id == cat_id, Category.user_id == actor.id))
            if cat:
                for a in db.scalars(select(UserApp).where(UserApp.user_id == actor.id, UserApp.category_id == cat.id)).all():
                    a.category_id = None
                db.delete(cat)
                log_audit(db, "category.undo_delete", user_id=actor.id, source="ai", details={"name": cat.name})
        outcome = {"undone": "deleted_category", "category_id": cat_id}

    else:
        raise AppError(status_code=400, detail="This action cannot be undone", code="cannot_undo")

    action.status = "undone"
    db.commit()
    return outcome


# ==================== RUNTIME TOOL DISPATCHER ====================


async def run_tool_call(
    db: Session,
    *,
    tool_name: str,
    raw_args: Dict[str, Any],
    user: User,
    conversation_id: str,
) -> Tuple[Dict[str, Any], Optional[AssistantAction], Optional[Dict[str, Any]]]:
    """Validate and execute one user-scoped AI tool call.

    Returns (tool_output_dict, action_or_none, client_event_or_none).
    """
    model_cls = TOOL_MODELS.get(tool_name)
    if not model_cls:
        return {"error": f"Unknown tool '{tool_name}'"}, None, None

    try:
        args = model_cls.model_validate(raw_args or {})
    except Exception as exc:
        return {"error": f"Invalid arguments for {tool_name}: {exc}"}, None, None

    # 1. search_my_apps
    if tool_name == "search_my_apps":
        q = args.query.strip().lower()
        apps = _user_active_apps(db, user.id)
        matches = []
        for a in apps:
            cat_name = a.category.name if a.category else "Uncategorized"
            hay = f"{a.name} {a.description} {a.tags} {cat_name}".lower()
            if not q or q in hay:
                matches.append(
                    {
                        "id": a.id,
                        "name": sanitize_untrusted_text(a.name, 100),
                        "url": a.url,
                        "category": sanitize_untrusted_text(cat_name, 60),
                        "description": sanitize_untrusted_text(a.description, 160),
                        "is_favorite": a.is_favorite,
                        "launch_count": a.launch_count,
                        "health": a.last_health_status,
                        "tags": parse_tags(a.tags)[:4],
                    }
                )
        return {"count": len(matches), "apps": matches[:40]}, None, None

    # 2. list_my_categories
    if tool_name == "list_my_categories":
        cats = db.scalars(
            select(Category).where(Category.user_id == user.id).order_by(Category.position.asc(), Category.id.asc())
        ).all()
        counts = dict(
            db.execute(
                select(UserApp.category_id, func.count(UserApp.id))
                .where(UserApp.user_id == user.id, UserApp.deleted_at.is_(None))
                .group_by(UserApp.category_id)
            ).all()
        )
        return {
            "categories": [
                {
                    "id": c.id,
                    "name": sanitize_untrusted_text(c.name, 80),
                    "color": c.color,
                    "app_count": counts.get(c.id, 0),
                }
                for c in cats
            ]
        }, None, None

    # 3. get_app_status
    if tool_name == "get_app_status":
        q = args.name.strip().lower()
        apps = _user_active_apps(db, user.id)
        if not q or q == "all":
            down = [
                {
                    "id": a.id,
                    "name": sanitize_untrusted_text(a.name, 100),
                    "health": a.last_health_status,
                    "response_time_ms": a.last_response_time_ms,
                }
                for a in apps
                if a.health_check_enabled and a.last_health_status == "down"
            ]
            return {"down_count": len(down), "apps": down}, None, None

        found, ambiguous = _match_user_app(db, user.id, args.name)
        if ambiguous:
            return {
                "ambiguous": True,
                "candidates": [{"id": a.id, "name": a.name, "url": a.url} for a in ambiguous],
            }, None, None
        if not found:
            return {"error": f"No app named '{args.name}' was found in your hub."}, None, None
        return {
            "id": found.id,
            "name": sanitize_untrusted_text(found.name, 100),
            "health": found.last_health_status if found.health_check_enabled else "disabled",
            "response_time_ms": found.last_response_time_ms,
        }, None, None

    # 4. open_app
    if tool_name == "open_app":
        found, ambiguous = _match_user_app(db, user.id, args.name)
        if ambiguous:
            return {
                "ambiguous": True,
                "candidates": [{"id": a.id, "name": a.name, "url": a.url} for a in ambiguous],
            }, None, None
        if not found:
            return {"error": f"No app matching '{args.name}' was found in your hub."}, None, None
        launch_info = launch_user_app(db, user=user, app_obj=found)
        db.commit()
        return (
            {"launched": True, "id": found.id, "name": found.name, "url": launch_info["url"]},
            None,
            {"type": "open_url", "url": launch_info["url"], "app_name": found.name},
        )

    # 5. favorite_app
    if tool_name == "favorite_app":
        found, ambiguous = _match_user_app(db, user.id, args.name)
        if ambiguous:
            return {
                "ambiguous": True,
                "candidates": [{"id": a.id, "name": a.name, "url": a.url} for a in ambiguous],
            }, None, None
        if not found:
            return {"error": f"No app named '{args.name}' was found in your hub."}, None, None
        set_app_favorite(db, user=user, app_obj=found, on=args.on, source="ai")
        db.commit()
        return (
            {"app_id": found.id, "app_name": found.name, "is_favorite": args.on},
            None,
            {"type": "catalog_updated", "app_id": found.id},
        )

    # 6. resolve_app_url
    if tool_name == "resolve_app_url":
        try:
            resolved = await resolve_app_details(db, user.id, args.name)
        except AppError as exc:
            return {"error": exc.detail, "code": exc.code}, None, None
        return resolved, None, None

    # 7. add_app
    if tool_name == "add_app":
        try:
            safe_url = validate_safe_url(args.url)
        except AppError as exc:
            return {"error": exc.detail, "code": exc.code}, None, None

        dup = find_duplicate_app(db, user.id, args.name, safe_url)
        if dup:
            return {"duplicate": {"id": dup.id, "name": dup.name, "url": dup.url}}, None, None

        try:
            enforce_app_count_cap(db, user.id, adding=1)
        except AppError as exc:
            return {"error": exc.detail, "code": exc.code}, None, None

        params = {
            "name": args.name.strip(),
            "url": safe_url,
            "category": (args.category or "Productivity").strip(),
            "description": (args.description or "").strip(),
            "icon": (args.icon or "").strip(),
        }
        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="add_app",
            params=params,
            summary=f"Add {params['name']} -> {params['url']} ({params['category']})",
            status_value="pending",
        )
        if user.ai_confirm_all:
            db.commit()
            return {"pending_confirmation": True, "action_id": action.id, "summary": action.summary}, action, None

        res = execute_action(db, action=action, actor=user, is_confirm=False)
        return (
            {"applied": True, **res},
            action,
            {"type": "catalog_updated", "app_id": res.get("app_id"), "highlight_app_id": res.get("app_id")},
        )

    # 8. add_apps_batch
    if tool_name == "add_apps_batch":
        if len(args.apps) > MAX_BATCH_SIZE:
            return {"error": f"You can add at most {MAX_BATCH_SIZE} apps per batch."}, None, None

        resolved_items: List[Dict[str, Any]] = []
        skipped_duplicates: List[Dict[str, Any]] = []
        unresolved: List[str] = []
        ambiguous_items: List[Dict[str, Any]] = []

        for item in args.apps:
            if item.url:
                try:
                    safe_url = validate_safe_url(item.url)
                except AppError:
                    unresolved.append(item.name)
                    continue
                dup = find_duplicate_app(db, user.id, item.name, safe_url)
                if dup:
                    skipped_duplicates.append({"name": dup.name, "url": dup.url})
                    continue
                resolved_items.append(
                    {
                        "name": item.name.strip(),
                        "url": safe_url,
                        "category": (item.category or "Productivity").strip(),
                        "description": (item.description or "").strip(),
                        "icon": (item.icon or "").strip(),
                    }
                )
            else:
                res = await resolve_app_details(db, user.id, item.name)
                st = res.get("status")
                if st == "ambiguous":
                    ambiguous_items.append({"query": item.name, "candidates": res.get("candidates", [])})
                    continue
                if st != "resolved":
                    unresolved.append(item.name)
                    continue
                if res.get("duplicate"):
                    skipped_duplicates.append(res["duplicate"])
                    continue
                app_info = res["app"]
                resolved_items.append(
                    {
                        "name": app_info["name"],
                        "url": app_info["url"],
                        "category": (item.category or app_info.get("category") or "Productivity").strip(),
                        "description": (item.description or app_info.get("description") or "").strip(),
                        "icon": (item.icon or app_info.get("icon") or "").strip(),
                    }
                )

        if not resolved_items:
            return {
                "added": [],
                "skipped_duplicates": skipped_duplicates,
                "unresolved": unresolved,
                "ambiguous": ambiguous_items,
            }, None, None

        try:
            enforce_app_count_cap(db, user.id, adding=len(resolved_items))
        except AppError as exc:
            return {"error": exc.detail, "code": exc.code}, None, None

        names_preview = ", ".join(i["name"] for i in resolved_items[:5])
        if len(resolved_items) > 5:
            names_preview += f" (+{len(resolved_items) - 5} more)"

        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="add_apps_batch",
            params={"items": resolved_items},
            summary=f"Add {len(resolved_items)} apps: {names_preview}",
            status_value="pending",
        )
        if user.ai_confirm_all:
            db.commit()
            return {
                "pending_confirmation": True,
                "action_id": action.id,
                "summary": action.summary,
                "skipped_duplicates": skipped_duplicates,
                "unresolved": unresolved,
                "ambiguous": ambiguous_items,
            }, action, None

        res = execute_action(db, action=action, actor=user, is_confirm=False)
        res["unresolved"] = unresolved
        res["ambiguous"] = ambiguous_items
        return (
            {"applied": True, **res},
            action,
            {"type": "catalog_updated", "app_ids": res.get("app_ids", [])},
        )

    # 9. update_app
    if tool_name == "update_app":
        found, ambiguous = _match_user_app(db, user.id, args.name)
        if ambiguous:
            return {
                "ambiguous": True,
                "candidates": [{"id": a.id, "name": a.name, "url": a.url} for a in ambiguous],
            }, None, None
        if not found:
            return {"error": f"No active app named '{args.name}' was found in your hub."}, None, None

        fields_dict = args.fields.model_dump(exclude_none=True)
        if "url" in fields_dict:
            try:
                fields_dict["url"] = validate_safe_url(fields_dict["url"])
            except AppError as exc:
                return {"error": exc.detail, "code": exc.code}, None, None

        desc_parts = [f"{k}={v}" for k, v in fields_dict.items()]
        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="update_app",
            params={"name": found.name, "fields": fields_dict},
            before_state=snapshot_user_app(found),
            summary=f"Update {found.name}: {', '.join(desc_parts)}",
            status_value="pending",
        )
        if user.ai_confirm_all:
            db.commit()
            return {"pending_confirmation": True, "action_id": action.id, "summary": action.summary}, action, None

        res = execute_action(db, action=action, actor=user, is_confirm=False)
        return (
            {"applied": True, **res},
            action,
            {"type": "catalog_updated", "app_id": found.id, "highlight_app_id": found.id},
        )

    # 10. move_app
    if tool_name == "move_app":
        found, ambiguous = _match_user_app(db, user.id, args.name)
        if ambiguous:
            return {
                "ambiguous": True,
                "candidates": [{"id": a.id, "name": a.name, "url": a.url} for a in ambiguous],
            }, None, None
        if not found:
            return {"error": f"No active app named '{args.name}' was found in your hub."}, None, None

        cat_name = args.category.strip()
        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="move_app",
            params={"name": found.name, "category": cat_name},
            before_state=snapshot_user_app(found),
            summary=f"Move {found.name} to category '{cat_name}'",
            status_value="pending",
        )
        if user.ai_confirm_all:
            db.commit()
            return {"pending_confirmation": True, "action_id": action.id, "summary": action.summary}, action, None

        res = execute_action(db, action=action, actor=user, is_confirm=False)
        return (
            {"applied": True, **res, "category": cat_name},
            action,
            {"type": "catalog_updated", "app_id": found.id, "highlight_app_id": found.id},
        )

    # 11. create_category
    if tool_name == "create_category":
        cat_name = args.name.strip()
        existing = db.scalar(
            select(Category).where(Category.user_id == user.id, func.lower(Category.name) == cat_name.lower())
        )
        if existing:
            return {"already_exists": True, "category": {"id": existing.id, "name": existing.name}}, None, None
        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="create_category",
            params={"name": cat_name, "color": args.color},
            summary=f"Create category '{cat_name}' ({args.color})",
            status_value="pending",
        )
        if user.ai_confirm_all:
            db.commit()
            return {"pending_confirmation": True, "action_id": action.id, "summary": action.summary}, action, None

        res = execute_action(db, action=action, actor=user, is_confirm=False)
        return {"applied": True, **res}, action, {"type": "catalog_updated"}

    # 12. remove_app (ALWAYS pending confirmation)
    if tool_name == "remove_app":
        found, ambiguous = _match_user_app(db, user.id, args.name)
        if ambiguous:
            return {
                "ambiguous": True,
                "candidates": [{"id": a.id, "name": a.name, "url": a.url} for a in ambiguous],
            }, None, None
        if not found:
            return {"error": f"No active app named '{args.name}' was found in your hub."}, None, None

        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="remove_app",
            params={"name": found.name, "url": found.url},
            before_state=snapshot_user_app(found),
            summary=f"Move '{found.name}' ({found.url}) to Trash",
            status_value="pending",
        )
        db.commit()
        return {"pending_confirmation": True, "action_id": action.id, "summary": action.summary}, action, None

    # 13. remove_apps_by_category (ALWAYS pending confirmation)
    if tool_name == "remove_apps_by_category":
        cat_q = args.category.strip().lower()
        cat = db.scalar(
            select(Category).where(Category.user_id == user.id, func.lower(Category.name) == cat_q)
        )
        if not cat:
            return {"error": f"You don't have a category named '{args.category}'."}, None, None
        apps = db.scalars(
            select(UserApp).where(
                UserApp.user_id == user.id,
                UserApp.category_id == cat.id,
                UserApp.deleted_at.is_(None),
            )
        ).all()
        if not apps:
            return {"error": f"Category '{cat.name}' has no active apps to remove."}, None, None

        action = _create_action(
            db,
            user=user,
            conversation_id=conversation_id,
            action_type="remove_apps_by_category",
            params={"category": cat.name, "count": len(apps)},
            before_state={"category": cat.name, "apps": [snapshot_user_app(a) for a in apps]},
            summary=f"Move {len(apps)} app(s) in '{cat.name}' to Trash ({', '.join(a.name for a in apps[:4])}{'...' if len(apps) > 4 else ''})",
            status_value="pending",
        )
        db.commit()
        return {"pending_confirmation": True, "action_id": action.id, "summary": action.summary, "count": len(apps)}, action, None

    return {"error": f"Unhandled tool '{tool_name}'"}, None, None
