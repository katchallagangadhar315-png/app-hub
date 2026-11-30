"""URL resolution, SSRF-safe HTTP probing, metadata extraction, and duplicate detection."""

import difflib
import json
import re
from functools import lru_cache
from html import unescape
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import AppError
from app.models.app import UserApp
from app.services.ai.safety import sanitize_untrusted_text, validate_safe_url

KNOWN_APPS_PATH = Path(__file__).resolve().parent / "known_apps.json"

TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
META_DESC_RE = re.compile(
    r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
    re.IGNORECASE | re.DOTALL,
)
META_DESC_ALT_RE = re.compile(
    r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']',
    re.IGNORECASE | re.DOTALL,
)


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


@lru_cache
def load_known_apps() -> List[Dict[str, Any]]:
    """Load the curated catalog of popular apps and aliases."""
    with KNOWN_APPS_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def match_known_app(query: str) -> Dict[str, Any]:
    """Match an app name against known_apps.json (exact, alias, or ambiguous)."""
    raw = (query or "").strip()
    if not raw:
        return {"status": "not_found", "candidates": []}

    norm_q = _normalize(raw)
    lower_q = raw.lower()
    catalog = load_known_apps()

    # 1. Exact name or exact alias match
    for item in catalog:
        if item["name"].lower() == lower_q or _normalize(item["name"]) == norm_q:
            return {"status": "exact", "match": item}
        for alias in item.get("aliases", []):
            if alias.lower() == lower_q or _normalize(alias) == norm_q:
                return {"status": "exact", "match": item}

    # 2. Partial substring match -> if 1 match, return exact; if >1, ask clarifying question
    partials: List[Dict[str, Any]] = []
    for item in catalog:
        hay_names = [item["name"], *item.get("aliases", [])]
        if any(lower_q in h.lower() or (norm_q and norm_q in _normalize(h)) for h in hay_names):
            partials.append(item)

    if len(partials) == 1:
        return {"status": "exact", "match": partials[0]}
    if len(partials) > 1:
        return {"status": "ambiguous", "candidates": partials[:5]}

    # 3. Typo tolerance against normalized names/aliases using difflib
    norm_to_item: Dict[str, Dict[str, Any]] = {}
    for item in catalog:
        for candidate_str in [item["name"], *item.get("aliases", [])]:
            nk = _normalize(candidate_str)
            if nk and nk not in norm_to_item:
                norm_to_item[nk] = item

    if norm_q:
        fuzzy_keys = difflib.get_close_matches(norm_q, list(norm_to_item.keys()), n=3, cutoff=0.78)
        deduped: List[Dict[str, Any]] = []
        seen_names = set()
        for fk in fuzzy_keys:
            item = norm_to_item[fk]
            if item["name"] not in seen_names:
                seen_names.add(item["name"])
                deduped.append(item)
        if len(deduped) == 1:
            return {"status": "exact", "match": deduped[0]}
        if len(deduped) > 1:
            return {"status": "ambiguous", "candidates": deduped}

    return {"status": "not_found", "candidates": []}


async def web_lookup_official_url(query: str) -> Dict[str, Any]:
    """Optionally search the web for an official root domain when ENABLE_WEB_LOOKUP=true."""
    if not settings.ENABLE_WEB_LOOKUP:
        return {"status": "disabled", "candidates": []}

    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
            resp = await client.get(
                "https://api.duckduckgo.com/",
                params={"q": query, "format": "json", "no_redirect": "1", "no_html": "1"},
            )
            if resp.status_code != 200:
                return {"status": "not_found", "candidates": []}
            data = resp.json()
    except Exception:
        return {"status": "not_found", "candidates": []}

    candidates: List[Dict[str, str]] = []
    abstract_url = data.get("AbstractURL") or ""
    if abstract_url.startswith(("http://", "https://")):
        parsed = urlparse(abstract_url)
        root_url = f"{parsed.scheme}://{parsed.netloc}"
        candidates.append({"name": data.get("Heading") or query, "url": root_url})

    for topic in data.get("RelatedTopics", [])[:5]:
        if isinstance(topic, dict) and topic.get("FirstURL", "").startswith(("http://", "https://")):
            parsed = urlparse(topic["FirstURL"])
            root_url = f"{parsed.scheme}://{parsed.netloc}"
            if not any(c["url"] == root_url for c in candidates):
                candidates.append({"name": query, "url": root_url})

    if len(candidates) == 1:
        return {"status": "exact", "match": candidates[0]}
    if len(candidates) > 1:
        return {"status": "ambiguous", "candidates": candidates[:4]}
    return {"status": "not_found", "candidates": []}


async def probe_and_enrich_url(raw_url: str) -> Dict[str, Any]:
    """Validate URL (including SSRF checks on every redirect hop) and extract page metadata."""
    current_url = validate_safe_url(raw_url)
    max_redirects = 3
    final_url = current_url
    title = ""
    description = ""
    reachable = False
    status_code: Optional[int] = None

    headers = {"User-Agent": "EnterpriseAppHub-Resolver/1.0"}
    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=False, headers=headers) as client:
            resp = None
            for _ in range(max_redirects + 1):
                validate_safe_url(current_url)
                resp = await client.get(current_url)
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    next_url = urljoin(current_url, resp.headers["location"])
                    current_url = validate_safe_url(next_url)
                    final_url = current_url
                    continue
                final_url = current_url
                break

            if resp is not None:
                status_code = resp.status_code
                reachable = resp.status_code < 500
                ctype = resp.headers.get("content-type", "").lower()
                if "text/html" in ctype or not ctype:
                    html_snippet = resp.text[:40000]
                    t_match = TITLE_RE.search(html_snippet)
                    if t_match:
                        title = sanitize_untrusted_text(unescape(t_match.group(1)), max_len=120)
                    d_match = META_DESC_RE.search(html_snippet) or META_DESC_ALT_RE.search(html_snippet)
                    if d_match:
                        description = sanitize_untrusted_text(unescape(d_match.group(1)), max_len=280)
    except AppError:
        raise
    except Exception:
        reachable = False

    return {
        "canonical_url": final_url,
        "reachable": reachable,
        "status_code": status_code,
        "page_title": title,
        "page_description": description,
    }


def find_duplicate_app(db: Session, user_id: int, name: str, url: str = "") -> Optional[UserApp]:
    """Check whether an active app with the same name or URL already exists in THIS user's hub."""
    clean_name = (name or "").strip().lower()
    if clean_name:
        by_name = db.scalar(
            select(UserApp).where(
                UserApp.user_id == user_id,
                UserApp.deleted_at.is_(None),
                func.lower(UserApp.name) == clean_name,
            )
        )
        if by_name:
            return by_name

    if url:
        clean_url = url.strip().lower().rstrip("/")
        target_host = (urlparse(clean_url).hostname or "").lower().removeprefix("www.")
        for existing in db.scalars(
            select(UserApp).where(UserApp.user_id == user_id, UserApp.deleted_at.is_(None))
        ).all():
            ex_url = existing.url.strip().lower().rstrip("/")
            if ex_url == clean_url:
                return existing
            ex_host = (urlparse(ex_url).hostname or "").lower().removeprefix("www.")
            if target_host and ex_host == target_host and ex_url == clean_url:
                return existing
    return None


async def resolve_app_details(
    db: Session,
    user_id: int,
    name: str,
    provided_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Full resolution pipeline: known_apps -> optional web lookup -> SSRF/HTTP probe -> per-user duplicate check."""
    known = match_known_app(name)
    matched_item: Optional[Dict[str, Any]] = None

    if provided_url:
        probe = await probe_and_enrich_url(provided_url)
        matched_item = {
            "name": name.strip(),
            "url": probe["canonical_url"],
            "category": "Productivity",
            "description": probe["page_description"] or probe["page_title"] or "",
            "icon": "",
            "reachable": probe["reachable"],
        }
    elif known["status"] == "exact":
        base = known["match"]
        probe = await probe_and_enrich_url(base["url"])
        resolved_url = base["url"]
        if probe["reachable"]:
            base_parsed = urlparse(base["url"])
            canon_parsed = urlparse(probe["canonical_url"])
            # Prefer root domain over geo-locale deep links when known URL was a root domain
            if not base_parsed.path.strip("/") and canon_parsed.path.strip("/"):
                resolved_url = f"{canon_parsed.scheme}://{canon_parsed.netloc}"
            else:
                resolved_url = probe["canonical_url"]
        matched_item = {
            "name": base["name"],
            "url": resolved_url,
            "category": base.get("category", "Productivity"),
            "description": base.get("description") or probe["page_description"] or probe["page_title"] or "",
            "icon": base.get("icon", ""),
            "reachable": probe["reachable"],
        }
    elif known["status"] == "ambiguous":
        return {
            "status": "ambiguous",
            "candidates": [
                {"name": c["name"], "url": c["url"], "category": c.get("category", "")}
                for c in known["candidates"]
            ],
        }
    else:
        web = await web_lookup_official_url(name)
        if web["status"] == "exact":
            base = web["match"]
            probe = await probe_and_enrich_url(base["url"])
            if not probe["reachable"]:
                return {"status": "unreachable", "url": base["url"]}
            matched_item = {
                "name": base.get("name") or name.strip(),
                "url": probe["canonical_url"],
                "category": "Productivity",
                "description": probe["page_description"] or probe["page_title"] or "",
                "icon": "",
                "reachable": True,
            }
        elif web["status"] == "ambiguous":
            return {"status": "ambiguous", "candidates": web["candidates"]}
        else:
            return {"status": "not_found", "query": name}

    dup = find_duplicate_app(db, user_id, matched_item["name"], matched_item["url"])
    return {
        "status": "resolved",
        "app": matched_item,
        "duplicate": {"id": dup.id, "name": dup.name, "url": dup.url} if dup else None,
    }
