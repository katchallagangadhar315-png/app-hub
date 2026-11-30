"""Security guards for Hub AI: SSRF URL validation, rate limits, injection sanitization, and token caps."""

import ipaddress
import re
import socket
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Deque, Dict, Tuple
from urllib.parse import urlparse

from fastapi import status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import AppError
from app.models.user import User

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata",
    "169.254.169.254",
}

CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    # Block Carrier-Grade NAT (100.64.0.0/10)
    if isinstance(ip_obj, ipaddress.IPv4Address):
        cgnat = ipaddress.ip_network("100.64.0.0/10")
        if ip_obj in cgnat:
            return True
    return False


def validate_safe_url(raw_url: str, *, allow_unresolved_dns: bool = False) -> str:
    """Validate HTTP(S) URL, disallow embedded credentials, and block SSRF IP ranges."""
    candidate = (raw_url or "").strip()
    parsed = urlparse(candidate)

    if parsed.scheme.lower() not in ("http", "https"):
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only http and https URLs are permitted",
            code="unsafe_url_scheme",
        )

    if parsed.username or parsed.password:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Credentials in URLs are not permitted",
            code="unsafe_url_credentials",
        )

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL must contain a valid hostname",
            code="invalid_url",
        )

    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Blocked internal or metadata host: {hostname}",
            code="ssrf_blocked",
        )

    # Check if hostname is already an IP literal
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Blocked private, loopback, or link-local IP address: {hostname}",
                code="ssrf_blocked",
            )
        return candidate

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        if allow_unresolved_dns:
            return candidate
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not resolve hostname: {hostname}",
            code="dns_resolution_failed",
        )

    resolved_any = False
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        ip_str = sockaddr[0].split("%")[0]
        ip_obj = ipaddress.ip_address(ip_str)
        resolved_any = True
        if _is_blocked_ip(ip_obj):
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"URL resolves to a blocked internal IP ({ip_str})",
                code="ssrf_blocked",
            )

    if not resolved_any:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No valid IP addresses found for {hostname}",
            code="dns_resolution_failed",
        )

    return candidate


def sanitize_untrusted_text(text: str, max_len: int = 500) -> str:
    """Strip control characters and truncate untrusted app/web text before passing to LLM."""
    cleaned = CONTROL_CHARS_RE.sub(" ", str(text or ""))
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3] + "..."
    return cleaned


class UserAIRateLimiter:
    """Per-user minute (20/min) and daily (200/day) rate limiter for assistant chat."""

    def __init__(self) -> None:
        self._minute_hits: Dict[int, Deque[float]] = defaultdict(deque)
        self._daily_counts: Dict[Tuple[int, str], int] = defaultdict(int)

    def check_and_record(self, user_id: int) -> int:
        """Enforce limits and return remaining daily quota for the user."""
        now = time.monotonic()
        today_key = (user_id, datetime.now(timezone.utc).date().isoformat())

        bucket = self._minute_hits[user_id]
        while bucket and bucket[0] <= now - 60:
            bucket.popleft()

        if len(bucket) >= settings.AI_RATE_LIMIT_PER_MINUTE:
            raise AppError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Assistant rate limit exceeded ({settings.AI_RATE_LIMIT_PER_MINUTE} messages/minute). Please wait a moment.",
                code="ai_rate_limit",
            )

        if self._daily_counts[today_key] >= settings.AI_DAILY_LIMIT:
            raise AppError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Daily assistant limit reached ({settings.AI_DAILY_LIMIT} messages/day).",
                code="ai_daily_limit",
            )

        bucket.append(now)
        self._daily_counts[today_key] += 1
        return max(0, settings.AI_DAILY_LIMIT - self._daily_counts[today_key])

    def remaining_today(self, user_id: int) -> int:
        today_key = (user_id, datetime.now(timezone.utc).date().isoformat())
        return max(0, settings.AI_DAILY_LIMIT - self._daily_counts[today_key])

    def reset(self) -> None:
        self._minute_hits.clear()
        self._daily_counts.clear()


ai_rate_limiter = UserAIRateLimiter()


def ensure_ai_enabled() -> None:
    """Raise 503 when Hub AI is disabled via environment configuration."""
    if not settings.AI_ENABLED:
        raise AppError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Hub AI is currently disabled by server configuration.",
            code="ai_disabled",
        )


def _sync_month(user: User) -> None:
    current_month = datetime.now(timezone.utc).strftime("%Y-%m")
    if user.ai_token_usage_month != current_month:
        user.ai_token_usage_month = current_month
        user.ai_tokens_used_month = 0


def check_monthly_token_cap(user: User) -> None:
    """Reject LLM calls with a friendly message if the user's monthly token budget is exhausted."""
    _sync_month(user)
    cap = settings.AI_MONTHLY_TOKEN_CAP
    if cap > 0 and (user.ai_tokens_used_month or 0) >= cap:
        raise AppError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Your monthly Hub AI token budget has been reached. You can continue next month or use the hub manually.",
            code="monthly_token_cap_reached",
        )


def record_monthly_tokens(db: Session, user: User, tokens: int) -> None:
    """Increment monthly token counter on the current user."""
    if tokens <= 0:
        return
    _sync_month(user)
    user.ai_tokens_used_month = int(user.ai_tokens_used_month or 0) + int(tokens)
    db.flush()
