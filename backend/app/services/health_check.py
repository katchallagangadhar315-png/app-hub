"""SSRF-safe background asyncio health monitor for each user's enabled app URLs."""

import asyncio
import logging
import ssl
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import AppError
from app.db.session import SessionLocal
from app.models.app import UserApp
from app.services.ai.safety import validate_safe_url

logger = logging.getLogger("app_hub.health")

SLOW_THRESHOLD_MS = 1500


async def check_app_health(
    app_id: int,
    url: str,
    client: httpx.AsyncClient | None = None,
) -> tuple[int, str, int | None]:
    """Probe a single public app URL (blocking SSRF targets) and return (app_id, status, ms)."""
    try:
        safe_url = validate_safe_url(url)
    except AppError:
        return app_id, "down", None

    start = time.perf_counter()
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=5.0, follow_redirects=False)
    try:
        try:
            resp = await client.head(safe_url)
            if resp.status_code == 405:
                resp = await client.get(safe_url)
        except httpx.HTTPError:
            resp = await client.get(safe_url)

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        if resp.status_code < 400 or resp.status_code in (401, 403):
            status_str = "slow" if elapsed_ms >= SLOW_THRESHOLD_MS else "online"
        else:
            status_str = "down"
        return app_id, status_str, elapsed_ms
    except Exception:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return app_id, "down", elapsed_ms
    finally:
        if owns_client:
            await client.aclose()


async def run_health_checks_once(db: Session | None = None) -> int:
    """Check all active UserApps with health_check_enabled=True and persist status."""
    own_session = db is None
    read_db = db if db is not None else SessionLocal()
    try:
        targets = [
            (a.id, a.url)
            for a in read_db.scalars(
                select(UserApp).where(
                    UserApp.health_check_enabled.is_(True),
                    UserApp.deleted_at.is_(None),
                )
            ).all()
        ]
    finally:
        if own_session:
            read_db.close()

    if not targets:
        return 0

    semaphore = asyncio.Semaphore(5)
    ssl_ctx = await asyncio.to_thread(ssl.create_default_context)

    async with httpx.AsyncClient(timeout=5.0, follow_redirects=False, verify=ssl_ctx) as client:

        async def _guarded_check(target_id: int, target_url: str):
            async with semaphore:
                return await check_app_health(target_id, target_url, client=client)

        results = await asyncio.gather(*[_guarded_check(aid, aurl) for aid, aurl in targets])

    now = datetime.now(timezone.utc)
    write_db = db if db is not None else SessionLocal()
    try:
        app_map = {
            a.id: a
            for a in write_db.scalars(
                select(UserApp).where(UserApp.id.in_([r[0] for r in results]))
            ).all()
        }
        for app_id, status_str, elapsed_ms in results:
            app_obj = app_map.get(app_id)
            if not app_obj:
                continue
            app_obj.last_health_status = status_str
            app_obj.last_response_time_ms = elapsed_ms
            app_obj.last_checked_at = now
        write_db.commit()
        logger.info("Completed health checks for %d user apps", len(results))
        return len(results)
    except Exception as exc:
        logger.exception("Error during health check sweep: %s", exc)
        write_db.rollback()
        return 0
    finally:
        if own_session:
            write_db.close()


async def health_check_loop() -> None:
    """Periodic background loop polling enabled app endpoints."""
    await asyncio.sleep(10)
    while True:
        await run_health_checks_once()
        await asyncio.sleep(max(1, settings.HEALTH_CHECK_INTERVAL_MINUTES) * 60)
