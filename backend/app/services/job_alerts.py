from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from hashlib import sha256
from hmac import compare_digest, new as hmac_new
import logging
import re
import smtplib
from typing import Optional
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.job import Job
from app.models.job_alert import JobAlert, JobAlertHeartbeat
from app.models.saved_search import SavedSearch
from app.models.user import User
from app.schemas.job_filters import JobFilters
from app.services.email import send_smtp_email
from app.services.job_matching import job_filter_conditions

logger = logging.getLogger(__name__)


async def enqueue_job_alerts(db: AsyncSession, job_ids: list[int]) -> None:
    if not job_ids:
        return
    searches = (await db.scalars(
        select(SavedSearch).join(User, User.id == SavedSearch.user_id)
        .where(SavedSearch.is_enabled.is_(True), User.is_active.is_(True), User.email_verified_at.is_not(None))
    )).all()
    by_filters = defaultdict(list)
    for search in searches:
        by_filters[search.filters_key].append(search)

    matches = defaultdict(list)
    for same_filters in by_filters.values():
        matched_ids = (await db.scalars(select(Job.id).where(
            Job.id.in_(job_ids), *job_filter_conditions(JobFilters.model_validate(same_filters[0].filters)),
        ))).all()
        for search in same_filters:
            for job_id in matched_ids:
                matches[search.user_id, job_id].append(search.id)

    insert = postgresql_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = insert(JobAlert).on_conflict_do_nothing(index_elements=[JobAlert.user_id, JobAlert.job_id])
    if matches:
        await db.execute(stmt, [
            {"id": uuid4().hex, "user_id": user_id, "job_id": job_id, "search_ids": sorted(search_ids)}
            for (user_id, job_id), search_ids in matches.items()
        ])


def unsubscribe_token(alert_id: str) -> str:
    signature = hmac_new(settings.secret_key.encode(), f"job-alert-unsubscribe:{alert_id}".encode(), sha256)
    return f"{alert_id}.{signature.hexdigest()}"


def unsubscribe_alert_id(token: str) -> Optional[str]:
    if not re.fullmatch(r"[0-9a-f]{32}\.[0-9a-f]{64}", token):
        return None
    alert_id, _ = token.split(".")
    return alert_id if compare_digest(unsubscribe_token(alert_id), token) else None


def alert_email(alert: JobAlert, job: Job, recipient: str) -> EmailMessage:
    backend_url = settings.backend_url.rstrip("/")
    frontend_url = settings.frontend_url.rstrip("/")
    unsubscribe_url = f"{backend_url}/api/job-alerts/unsubscribe/{unsubscribe_token(alert.id)}"
    # The long ASCII unsubscribe URI must survive serialization as a single URI.
    message = EmailMessage(policy=SMTP.clone(max_line_length=998))
    message["Subject"] = f"New job match: {' '.join(job.title.split())} at {' '.join(job.company.split())}"
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message["Message-ID"] = f"<job-alert-{alert.id}@{urlsplit(frontend_url).hostname}>"
    created_at = alert.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    message["Date"] = format_datetime(created_at)
    message["List-Unsubscribe"] = f"<{unsubscribe_url}>"
    if backend_url.startswith("https://"):
        message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    location = f"\nLocation: {job.location}" if job.location else ""
    message.set_content(
        f"A new job matched your saved searches.\n\n{job.title}\n{job.company}{location}\n\n"
        f"View job: {frontend_url}/jobs/{job.id}\n\n"
        f"Unsubscribe from the searches that matched this job: {unsubscribe_url}\n"
        f"Manage saved searches: {frontend_url}/saved-searches\n"
    )
    return message


async def send_next_job_alert(
    db: AsyncSession,
    send: Callable[[EmailMessage], Awaitable[None]] = send_smtp_email,
) -> bool:
    # Keep one delivery locked through SMTP and commit. Concurrent workers skip it,
    # and a process crash automatically releases an unfinished delivery for retry.
    async with db.begin():
        alert = await db.scalar(select(JobAlert).where(
            JobAlert.status == "pending", JobAlert.next_attempt_at <= func.now(),
        ).order_by(JobAlert.next_attempt_at, JobAlert.id).limit(1).with_for_update(skip_locked=True))
        if alert is None:
            return False

        recipient = await db.scalar(select(User.email).where(
            User.id == alert.user_id, User.is_active.is_(True), User.email_verified_at.is_not(None),
        ))
        filters = (await db.scalars(select(SavedSearch.filters).where(
            SavedSearch.id.in_(alert.search_ids), SavedSearch.user_id == alert.user_id,
            SavedSearch.is_enabled.is_(True),
        ))).all()
        conditions = []
        for criteria in filters:
            try:
                conditions.append(and_(*job_filter_conditions(JobFilters.model_validate(criteria))))
            except ValidationError:
                logger.warning("Job alert %s has an invalid saved search filter", alert.id)
        if filters and not conditions:
            alert.status = "failed"
            alert.finished_at = datetime.now(timezone.utc)
            alert.last_error = "Invalid saved search filters"
            return True

        job = None
        if recipient and conditions:
            job = await db.scalar(select(Job).where(Job.id == alert.job_id, or_(*conditions)))
        if job is None:
            alert.status = "cancelled"
            alert.finished_at = datetime.now(timezone.utc)
            return True

        try:
            message = alert_email(alert, job, recipient)
        except ValueError:
            alert.status = "failed"
            alert.finished_at = datetime.now(timezone.utc)
            alert.last_error = "Invalid email data"
            logger.warning("Job alert %s has invalid email data", alert.id)
            return True

        alert.attempts += 1
        try:
            await send(message)
        except (OSError, smtplib.SMTPException) as exc:
            now = datetime.now(timezone.utc)
            alert.last_error = type(exc).__name__
            if isinstance(exc, smtplib.SMTPResponseException):
                alert.last_error += f" ({exc.smtp_code})"
            if alert.attempts >= settings.job_alert_max_attempts:
                alert.status = "failed"
                alert.finished_at = now
            else:
                delay = min(60 * 2 ** (alert.attempts - 1), 3600)
                alert.next_attempt_at = now + timedelta(seconds=delay)
            logger.warning("Job alert %s attempt %s: %s (%s)", alert.id, alert.attempts, alert.last_error, alert.status)
        else:
            alert.status = "sent"
            alert.finished_at = datetime.now(timezone.utc)
            alert.last_error = None
        return True


async def record_job_alert_heartbeat(db: AsyncSession) -> None:
    insert = postgresql_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = insert(JobAlertHeartbeat).values(id=1, last_polled_at=func.now())
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[JobAlertHeartbeat.id], set_={"last_polled_at": func.now()},
    ))
    await db.commit()
