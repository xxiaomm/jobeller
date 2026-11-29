import asyncio
import logging
from time import monotonic

from app.core.config import settings
from app.db.session import async_session_factory, engine
from app.services.job_alerts import record_job_alert_heartbeat, send_next_job_alert


async def run_worker() -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise SystemExit("SMTP_HOST and SMTP_FROM_EMAIL are required for the job alert worker")

    next_heartbeat = 0.0
    try:
        while True:
            async with async_session_factory() as db:
                if monotonic() >= next_heartbeat:
                    await record_job_alert_heartbeat(db)
                    next_heartbeat = monotonic() + 15
                processed = await send_next_job_alert(db)
            if not processed:
                await asyncio.sleep(settings.job_alert_poll_seconds)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())
