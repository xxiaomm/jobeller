import asyncio
import logging
from time import monotonic

from asyncpg import PostgresError
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeoutError

from app.core.config import settings
from app.db.session import async_session_factory, engine
from app.services.job_alerts import record_job_alert_heartbeat, send_next_job_alert


logger = logging.getLogger(__name__)
MAX_RETRY_SECONDS = 60
# Transaction conflicts, exhausted connections, and server restart/startup.
RETRYABLE_SQLSTATES = {"40001", "40P01", "55P03", "53300", "57P01", "57P02", "57P03"}


def is_retryable_database_error(exc: Exception) -> bool:
    if isinstance(exc, (OSError, asyncio.TimeoutError, PoolTimeoutError)):
        return True
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    driver_error = exc.orig if isinstance(exc, DBAPIError) else exc
    sqlstate = getattr(driver_error, "sqlstate", None) or ""
    return sqlstate.startswith("08") or sqlstate in RETRYABLE_SQLSTATES


async def run_worker() -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise SystemExit("SMTP_HOST and SMTP_FROM_EMAIL are required for the job alert worker")

    next_heartbeat = 0.0
    retry_seconds = 1
    try:
        while True:
            try:
                async with async_session_factory() as db:
                    if monotonic() >= next_heartbeat:
                        await record_job_alert_heartbeat(db)
                        next_heartbeat = monotonic() + 15
                    processed = await send_next_job_alert(db)
            except (DBAPIError, PostgresError, OSError, asyncio.TimeoutError, PoolTimeoutError) as exc:
                if not is_retryable_database_error(exc):
                    raise
                logger.warning("Job alert worker database operation failed (%s). Retrying in %s seconds.",
                               type(exc).__name__, retry_seconds)
                next_heartbeat = 0.0
                await asyncio.sleep(retry_seconds)
                retry_seconds = min(retry_seconds * 2, MAX_RETRY_SECONDS)
                continue
            retry_seconds = 1
            if not processed:
                await asyncio.sleep(settings.job_alert_poll_seconds)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())
