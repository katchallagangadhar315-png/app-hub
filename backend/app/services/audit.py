"""Per-user personal audit logging helper."""

import json
import logging
from typing import Any

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog

logger = logging.getLogger("app_hub.audit")


def log_audit(
    db: Session,
    action: str,
    *,
    user_id: int,
    source: str = "ui",
    details: Any = None,
) -> AuditLog:
    """Record a personal activity event scoped to a single user."""
    if details is None:
        details_str = "{}"
    elif isinstance(details, (dict, list)):
        details_str = json.dumps(details, default=str)
    else:
        details_str = json.dumps({"info": str(details)})

    entry = AuditLog(
        user_id=user_id,
        action=action,
        source="ai" if source in ("ai", "ai_assistant") else "ui",
        details_json=details_str,
    )
    db.add(entry)
    logger.info("audit user_id=%s source=%s action=%s", user_id, entry.source, action)
    return entry
