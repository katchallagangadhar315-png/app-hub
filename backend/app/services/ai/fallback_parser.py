"""Rule-based fallback parser used when no LLM_API_KEY is configured."""

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.app import UserApp
from app.models.assistant_action import AssistantAction
from app.models.user import User
from app.services.ai.tools import run_tool_call
from app.services.ai.url_resolver import resolve_app_details


def _split_app_names(raw: str) -> List[str]:
    parts = re.split(r"\s*,\s*|\s+and\s+", raw.strip(), flags=re.IGNORECASE)
    return [p.strip(" .!?'\"") for p in parts if p.strip(" .!?'\"")]


def _extract_disambiguation(out: Dict[str, Any], query_label: str) -> Optional[Dict[str, Any]]:
    if out.get("ambiguous") and out.get("candidates"):
        return {"query": query_label, "candidates": out["candidates"]}
    if out.get("status") == "ambiguous" and out.get("candidates"):
        return {"query": query_label, "candidates": out["candidates"]}
    return None


async def run_fallback_turn(
    db: Session,
    *,
    user: User,
    message: str,
    conversation_id: str,
) -> Tuple[str, List[AssistantAction], List[Dict[str, Any]], List[str], List[Dict[str, Any]]]:
    """Parse common App Hub commands offline without an external LLM.

    Returns (reply_text, created_actions, client_events, tools_invoked, disambiguations).
    """
    text = (message or "").strip()
    lower = text.lower()
    actions: List[AssistantAction] = []
    events: List[Dict[str, Any]] = []
    tools_used: List[str] = []
    disambiguations: List[Dict[str, Any]] = []

    # 1. Favorites query
    if any(p in lower for p in ("my favorite", "show favorite", "list favorite", "my starred")):
        favs = db.scalars(
            select(UserApp)
            .where(UserApp.user_id == user.id, UserApp.is_favorite.is_(True), UserApp.deleted_at.is_(None))
            .order_by(UserApp.name.asc())
        ).all()
        if not favs:
            return (
                "You don't have any favorite apps pinned yet. Say **Favorite Notion** or click ★ on any tile.",
                [],
                [],
                [],
                [],
            )
        lines = "\n".join(f"- **{a.name}** ({a.url})" for a in favs)
        return f"Your favorite apps ({len(favs)}):\n{lines}", [], [], [], []

    # 2. Clean up my hub
    if any(p in lower for p in ("clean up", "cleanup", "unused app", "stale app", "duplicate")):
        tools_used.extend(["search_my_apps", "list_my_categories"])
        apps_out, _, _ = await run_tool_call(
            db, tool_name="search_my_apps", raw_args={"query": ""}, user=user, conversation_id=conversation_id
        )
        all_apps = apps_out.get("apps", [])
        never_used = [a for a in all_apps if (a.get("launch_count") or 0) == 0]
        by_host: Dict[str, List[str]] = {}
        for a in all_apps:
            host = (urlparse(a["url"]).hostname or "").lower().removeprefix("www.")
            if host:
                by_host.setdefault(host, []).append(a["name"])
        dup_hosts = {h: names for h, names in by_host.items() if len(names) > 1}

        parts: List[str] = [f"I scanned your **{len(all_apps)}** active apps:"]
        if never_used:
            preview = ", ".join(f"**{a['name']}**" for a in never_used[:8])
            more = f" (+{len(never_used) - 8} more)" if len(never_used) > 8 else ""
            parts.append(f"- **Never launched ({len(never_used)}):** {preview}{more}")
        else:
            parts.append("- **Never launched:** None — you've used every app in your hub!")

        if dup_hosts:
            host_summary = "; ".join(f"{h}: {', '.join(names)}" for h, names in dup_hosts.items())
            parts.append(f"- **Possible same-domain duplicates:** {host_summary}")

        parts.append('To remove an item safely, ask **"Remove <App Name>"** or **"Remove all apps in <Category>"**.')
        return "\n".join(parts), [], [], tools_used, []

    # 3. Down / health status query
    if any(p in lower for p in ("down", "offline", "unhealthy", "status of", "app status")):
        tools_used.append("get_app_status")
        m_single = re.search(r"status\s+of\s+(.+?)[?!.]*$", text, re.IGNORECASE)
        target = m_single.group(1).strip() if m_single else ""
        out, _, _ = await run_tool_call(
            db, tool_name="get_app_status", raw_args={"name": target}, user=user, conversation_id=conversation_id
        )
        d = _extract_disambiguation(out, target)
        if d:
            disambiguations.append(d)
            opts = ", ".join(f"**{c['name']}**" for c in d["candidates"])
            return f"Multiple apps match '{target}': {opts}. Which one?", [], [], tools_used, disambiguations
        if out.get("error"):
            return out["error"], [], [], tools_used, []
        if target:
            return f"**{out['name']}** health is **{out['health']}**.", [], [], tools_used, []
        if out["down_count"] == 0:
            return "All monitored apps in your hub are healthy (none are down).", [], [], tools_used, []
        lines = "\n".join(f"- **{a['name']}**: {a['health']}" for a in out["apps"])
        return f"Apps currently down ({out['down_count']}):\n{lines}", [], [], tools_used, []

    # 4. List categories
    if "categor" in lower and any(w in lower for w in ("list", "show", "what", "which")):
        tools_used.append("list_my_categories")
        out, _, _ = await run_tool_call(
            db, tool_name="list_my_categories", raw_args={}, user=user, conversation_id=conversation_id
        )
        names = ", ".join(f"**{c['name']}** ({c['app_count']})" for c in out.get("categories", []))
        return f"Your categories: {names or 'None yet'}.", [], [], tools_used, []

    # 5. Remove apps by category
    m_rem_cat = re.match(
        r"^(?:remove|delete|clear)\s+(?:all\s+)?(?:apps\s+)?(?:in|from)\s+(?:the\s+)?(.+?)(?:\s+category)?[.!?]*$",
        text,
        re.IGNORECASE,
    )
    if m_rem_cat and m_rem_cat.group(1).strip().lower() not in ("the hub", "hub", "my hub"):
        cat_name = m_rem_cat.group(1).strip()
        tools_used.append("remove_apps_by_category")
        out, act, evt = await run_tool_call(
            db, tool_name="remove_apps_by_category", raw_args={"category": cat_name}, user=user, conversation_id=conversation_id
        )
        if act:
            actions.append(act)
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], actions, events, tools_used, []
        return f"Please confirm moving {out.get('count', 'those')} app(s) from **{cat_name}** to Trash.", actions, events, tools_used, []

    # 6. Create category [and add X, Y]
    m_cat = re.match(
        r"^(?:create|add|make)\s+(?:a\s+)?category\s+(?:called\s+|named\s+)?([A-Za-z0-9 &_-]+?)(?:\s+and\s+add\s+(.+))?$",
        text,
        re.IGNORECASE,
    )
    if m_cat:
        cat_name = m_cat.group(1).strip(" .!?'\"")
        apps_part = m_cat.group(2)

        tools_used.append("create_category")
        cat_out, cat_act, cat_evt = await run_tool_call(
            db, tool_name="create_category", raw_args={"name": cat_name}, user=user, conversation_id=conversation_id
        )
        if cat_act:
            actions.append(cat_act)
        if cat_evt:
            events.append(cat_evt)

        replies: List[str] = []
        if cat_out.get("already_exists"):
            replies.append(f"Category **{cat_name}** already exists.")
        elif cat_out.get("applied"):
            replies.append(f"Created category **{cat_name}**.")
        else:
            replies.append(f"Prepared confirmation card to create category **{cat_name}**.")

        if apps_part:
            names = _split_app_names(apps_part)
            r_msg, r_acts, r_evts, r_tools, r_disamb = await _handle_add_names(
                db, user=user, names=names, explicit_category=cat_name, conversation_id=conversation_id
            )
            replies.append(r_msg)
            actions.extend(r_acts)
            events.extend(r_evts)
            tools_used.extend(r_tools)
            disambiguations.extend(r_disamb)

        return "\n".join(replies), actions, events, tools_used, disambiguations

    # 7. Add apps: "Add CodeChef" or "Add LeetCode, HackerRank and Codeforces under Coding"
    m_add = re.match(
        r"^add\s+(.+?)(?:\s+(?:under|to|in)\s+(?:the\s+)?([A-Za-z0-9 &_-]+?)(?:\s+category)?)?[.!?]*$",
        text,
        re.IGNORECASE,
    )
    if m_add:
        raw_names = m_add.group(1)
        explicit_cat = m_add.group(2).strip() if m_add.group(2) else None
        names = _split_app_names(raw_names)
        if names:
            return await _handle_add_names(
                db, user=user, names=names, explicit_category=explicit_cat, conversation_id=conversation_id
            )

    # 8. Remove / Delete single app
    m_rem = re.match(
        r"^(?:remove|delete)\s+(.+?)(?:\s+from\s+(?:the\s+|my\s+)?hub)?[.!?]*$",
        text,
        re.IGNORECASE,
    )
    if m_rem:
        app_name = m_rem.group(1).strip()
        tools_used.append("remove_app")
        out, act, evt = await run_tool_call(
            db, tool_name="remove_app", raw_args={"name": app_name}, user=user, conversation_id=conversation_id
        )
        d = _extract_disambiguation(out, app_name)
        if d:
            disambiguations.append(d)
            return f"Multiple apps match '{app_name}'. Choose one below:", actions, events, tools_used, disambiguations
        if act:
            actions.append(act)
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], actions, events, tools_used, []
        return f"Please confirm moving **{app_name}** to Trash.", actions, events, tools_used, []

    # 9. Move app to category
    m_move = re.match(
        r"^move\s+(.+?)\s+to\s+(?:the\s+)?(.+?)(?:\s+category)?[.!?]*$",
        text,
        re.IGNORECASE,
    )
    if m_move:
        app_name, cat_name = m_move.group(1).strip(), m_move.group(2).strip()
        tools_used.append("move_app")
        out, act, evt = await run_tool_call(
            db,
            tool_name="move_app",
            raw_args={"name": app_name, "category": cat_name},
            user=user,
            conversation_id=conversation_id,
        )
        d = _extract_disambiguation(out, app_name)
        if d:
            disambiguations.append(d)
            return f"Multiple apps match '{app_name}'. Choose one below:", actions, events, tools_used, disambiguations
        if act:
            actions.append(act)
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], actions, events, tools_used, []
        if out.get("applied"):
            return f"Moved **{out.get('name', app_name)}** to **{cat_name}**.", actions, events, tools_used, []
        return f"Prepared confirmation to move **{app_name}** to **{cat_name}**.", actions, events, tools_used, []

    # 10. Rename app
    m_ren = re.match(r"^rename\s+(.+?)\s+to\s+(.+?)[.!?]*$", text, re.IGNORECASE)
    if m_ren:
        old_name, new_name = m_ren.group(1).strip(), m_ren.group(2).strip()
        tools_used.append("update_app")
        out, act, evt = await run_tool_call(
            db,
            tool_name="update_app",
            raw_args={"name": old_name, "fields": {"name": new_name}},
            user=user,
            conversation_id=conversation_id,
        )
        d = _extract_disambiguation(out, old_name)
        if d:
            disambiguations.append(d)
            return f"Multiple apps match '{old_name}'. Choose one below:", actions, events, tools_used, disambiguations
        if act:
            actions.append(act)
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], actions, events, tools_used, []
        if out.get("applied"):
            return f"Renamed **{old_name}** to **{new_name}**.", actions, events, tools_used, []
        return f"Prepared confirmation to rename **{old_name}** to **{new_name}**.", actions, events, tools_used, []

    # 11. Favorite / Unfavorite
    m_fav = re.match(r"^(unfavorite|unstar|favorite|star)\s+(.+?)[.!?]*$", text, re.IGNORECASE)
    if m_fav:
        verb, app_name = m_fav.group(1).lower(), m_fav.group(2).strip()
        on = verb in ("favorite", "star")
        tools_used.append("favorite_app")
        out, _, evt = await run_tool_call(
            db, tool_name="favorite_app", raw_args={"name": app_name, "on": on}, user=user, conversation_id=conversation_id
        )
        d = _extract_disambiguation(out, app_name)
        if d:
            disambiguations.append(d)
            return f"Multiple apps match '{app_name}'. Choose one below:", [], [], tools_used, disambiguations
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], [], [], tools_used, []
        verb_done = "Pinned" if on else "Removed"
        prep = "to" if on else "from"
        return f"{verb_done} **{out['app_name']}** {prep} your Favorites.", [], events, tools_used, []

    # 12. Open / Launch app
    m_open = re.match(r"^(?:open|launch|start)\s+(.+?)[.!?]*$", text, re.IGNORECASE)
    if m_open:
        app_name = m_open.group(1).strip()
        tools_used.append("open_app")
        out, _, evt = await run_tool_call(
            db, tool_name="open_app", raw_args={"name": app_name}, user=user, conversation_id=conversation_id
        )
        d = _extract_disambiguation(out, app_name)
        if d:
            disambiguations.append(d)
            return f"Multiple apps match '{app_name}'. Choose one below:", [], [], tools_used, disambiguations
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], [], [], tools_used, []
        return f"Opening **{out['name']}** ({out['url']}).", [], events, tools_used, []

    # 13. Search apps ("What apps do I have for coding?" / "find leetcode" / "search ...")
    m_search = re.search(
        r"(?:apps.*?(?:for|about|in)\s+|search\s+(?:for\s+)?|find\s+)(.+?)[?!.]*$",
        text,
        re.IGNORECASE,
    )
    if m_search or "what apps" in lower or "show apps" in lower:
        q = m_search.group(1).strip() if m_search else ""
        if q.lower() in ("me", "all", "everything", "my hub"):
            q = ""
        tools_used.append("search_my_apps")
        out, _, _ = await run_tool_call(
            db, tool_name="search_my_apps", raw_args={"query": q}, user=user, conversation_id=conversation_id
        )
        items = out.get("apps", [])
        if not items:
            return f"No apps in your hub matched '{q}'.", [], [], tools_used, []
        lines = "\n".join(f"- **{a['name']}** ({a['category']})" for a in items[:12])
        return f"Found {out['count']} matching app(s) in your hub:\n{lines}", [], [], tools_used, []

    return (
        "I'm **Hub AI** (offline fallback mode). Try commands like:\n"
        "- **Add CodeChef** or **Add LeetCode, HackerRank and Codeforces under Coding**\n"
        "- **Create category Finance and add Zerodha and Groww**\n"
        "- **Move GitHub to Coding** / **Rename Drive to Google Drive**\n"
        "- **Favorite Notion** / **Open YouTube** / **Remove Slack from the hub**\n"
        "- **Clean up my hub** / **What apps do I have for coding?**",
        [],
        [],
        [],
        [],
    )


async def _handle_add_names(
    db: Session,
    *,
    user: User,
    names: List[str],
    explicit_category: Optional[str],
    conversation_id: str,
) -> Tuple[str, List[AssistantAction], List[Dict[str, Any]], List[str], List[Dict[str, Any]]]:
    actions: List[AssistantAction] = []
    events: List[Dict[str, Any]] = []
    tools_used: List[str] = []
    disambiguations: List[Dict[str, Any]] = []

    if len(names) == 1:
        app_name = names[0]
        tools_used.append("resolve_app_url")
        resolved = await resolve_app_details(db, user.id, app_name)
        st = resolved.get("status")
        if st == "ambiguous":
            disambiguations.append({"query": app_name, "candidates": resolved.get("candidates", [])})
            opts = ", ".join(f"**{c['name']}**" for c in resolved.get("candidates", []))
            return f"Multiple matches found for '{app_name}': {opts}. Pick one below:", actions, events, tools_used, disambiguations
        if st in ("not_found", "unreachable"):
            return (
                f"I couldn't find a verified official URL for **{app_name}**. Please include the full `https://` URL.",
                actions,
                events,
                tools_used,
                [],
            )
        if resolved.get("duplicate"):
            dup = resolved["duplicate"]
            return f"**{dup['name']}** is already in your hub ({dup['url']}).", actions, events, tools_used, []

        app_info = resolved["app"]
        cat = explicit_category or app_info.get("category") or "Productivity"
        tools_used.append("add_app")
        out, act, evt = await run_tool_call(
            db,
            tool_name="add_app",
            raw_args={
                "name": app_info["name"],
                "url": app_info["url"],
                "category": cat,
                "description": app_info.get("description", ""),
                "icon": app_info.get("icon", ""),
            },
            user=user,
            conversation_id=conversation_id,
        )
        if act:
            actions.append(act)
        if evt:
            events.append(evt)
        if out.get("error"):
            return out["error"], actions, events, tools_used, []
        if out.get("applied"):
            return f"Added **{app_info['name']}** ({app_info['url']}) to **{cat}**.", actions, events, tools_used, []
        return f"Prepared confirmation to add **{app_info['name']}** -> {app_info['url']} under **{cat}**.", actions, events, tools_used, []

    # Batch add (>1)
    tools_used.append("add_apps_batch")
    batch_payload = [{"name": n, "category": explicit_category} for n in names[:10]]
    out, act, evt = await run_tool_call(
        db,
        tool_name="add_apps_batch",
        raw_args={"apps": batch_payload},
        user=user,
        conversation_id=conversation_id,
    )
    if act:
        actions.append(act)
    if evt:
        events.append(evt)
    for amb in out.get("ambiguous", []):
        disambiguations.append(amb)

    if out.get("error"):
        return out["error"], actions, events, tools_used, disambiguations

    msgs: List[str] = []
    if out.get("applied"):
        added_names = ", ".join(f"**{a['name']}**" for a in out.get("added", []))
        msgs.append(f"Added {len(out.get('added', []))} apps to your hub: {added_names}.")
    elif out.get("pending_confirmation"):
        msgs.append(f"Prepared confirmation: {out['summary']}.")
    if out.get("skipped_duplicates"):
        msgs.append(f"Skipped already-present apps: {', '.join(str(x) for x in out['skipped_duplicates'])}.")
    if out.get("unresolved"):
        msgs.append(f"Could not resolve URLs for: {', '.join(out['unresolved'])}.")
    if disambiguations:
        msgs.append("Choose which exact app you meant from the suggestions below.")
    return " ".join(msgs) or "Done.", actions, events, tools_used, disambiguations
