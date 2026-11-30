from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_service_auth
from app.core.boards import Board, get_configured_boards
from app.core.config import settings
from app.db.session import get_db
from app.models.job import JobSnapshot, JobSyncState
from app.models.job_alert import JobAlert, JobAlertHeartbeat
from app.services.job_sync import normalize_database_datetime

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/job-alerts", dependencies=[Depends(require_service_auth)])
async def job_alert_health(
    response: Response,
    db: AsyncSession = Depends(get_db),
    configured_boards: list[Board] = Depends(get_configured_boards),
) -> dict:
    now = datetime.now(timezone.utc)
    recent_cutoff = now - timedelta(seconds=settings.job_alert_failure_window_seconds)
    pending = JobAlert.status == "pending"
    due = and_(pending, JobAlert.next_attempt_at <= now)
    queue = (await db.execute(select(
        func.count().filter(pending).label("pending"),
        func.count().filter(pending, JobAlert.attempts > 0).label("retrying"),
        func.count().filter(due).label("due"),
        func.min(JobAlert.next_attempt_at).filter(due).label("oldest_due_at"),
        func.min(JobAlert.created_at).filter(pending).label("oldest_pending_at"),
        func.min(JobAlert.created_at).filter(pending, JobAlert.attempts > 0).label("oldest_retry_at"),
        func.count().filter(JobAlert.status == "failed", JobAlert.finished_at >= recent_cutoff).label("recent_failed"),
        func.count().filter(JobAlert.status == "failed").label("failed"),
        func.count().filter(JobAlert.status == "sent").label("sent"),
        func.count().filter(JobAlert.status == "cancelled").label("cancelled"),
        func.max(JobAlert.finished_at).filter(JobAlert.status == "sent").label("last_sent_at"),
    ))).mappings().one()
    last_poll = await db.scalar(select(JobAlertHeartbeat.last_polled_at).where(JobAlertHeartbeat.id == 1))

    source_cutoff = now - timedelta(seconds=settings.job_alert_stale_source_seconds)
    source_failures = (
        select(func.count()).select_from(JobSnapshot).where(
            JobSnapshot.source == JobSyncState.source,
            JobSnapshot.source_scope == JobSyncState.source_scope,
            JobSnapshot.status != "applied",
            or_(JobSyncState.latest_snapshot_at.is_(None), JobSnapshot.snapshot_at > JobSyncState.latest_snapshot_at),
        ).correlate(JobSyncState).scalar_subquery()
    )
    board_rows = (await db.execute(select(JobSyncState, source_failures).order_by(
        JobSyncState.source, JobSyncState.source_scope,
    ))).all()
    disabled = {(board.source, board.source_scope) for board, _ in board_rows if board.source_disabled}
    observed = {
        (board.source, board.source_scope): {
            "source": board.source,
            "source_scope": board.source_scope,
            "last_applied_snapshot_at": board.latest_snapshot_at,
            "last_observed_snapshot_at": board.latest_observed_at,
            "unsuccessful_since_last_apply": failures,
            "quarantined": board.candidate_id is not None,
            "awaiting_sync": board.suspended_at is not None,
            "stale": (
                board.latest_observed_at is not None if board.latest_snapshot_at is None
                else normalize_database_datetime(board.latest_snapshot_at) < source_cutoff
            ),
        }
        for board, failures in board_rows
        if (board.source, board.source_scope) not in disabled
    }
    sources = list(observed.values())
    never_applied = []
    for board in configured_boards:
        key = (board.source, board.token)
        entry = observed.get(key)
        if key in disabled or (entry is None and not board.enabled):
            continue
        if entry is None:
            entry = {
                "source": board.source,
                "source_scope": board.token,
                "last_applied_snapshot_at": None,
                "last_observed_snapshot_at": None,
                "unsuccessful_since_last_apply": 0,
                "quarantined": False,
                "awaiting_sync": False,
                "stale": False,
            }
            sources.append(entry)
        entry["company"] = board.company
        if entry["last_applied_snapshot_at"] is None:
            never_applied.append({"source": board.source, "source_scope": board.token, "company": board.company})
    issues = []
    if last_poll is None or normalize_database_datetime(last_poll) < now - timedelta(seconds=settings.job_alert_stale_worker_seconds):
        issues.append("worker_stale")
    oldest_due = queue["oldest_due_at"]
    oldest_retry = queue["oldest_retry_at"]
    overdue_cutoff = now - timedelta(seconds=settings.job_alert_overdue_seconds)
    if oldest_due is not None and normalize_database_datetime(oldest_due) < overdue_cutoff:
        issues.append("queue_overdue")
    if oldest_retry is not None and normalize_database_datetime(oldest_retry) < overdue_cutoff:
        issues.append("delivery_retries_overdue")
    if queue["recent_failed"]:
        issues.append("recent_delivery_failures")
    if not any(entry["last_observed_snapshot_at"] or entry["last_applied_snapshot_at"] for entry in observed.values()):
        issues.append("no_sources_observed")
    if never_applied:
        issues.append("sources_never_applied")
    if any(source["stale"] for source in sources):
        issues.append("sources_stale")
    if any(source["quarantined"] for source in sources):
        issues.append("sources_quarantined")
    if any(source["awaiting_sync"] for source in sources):
        issues.append("sources_awaiting_sync")

    response.headers["Cache-Control"] = "no-store"
    if issues:
        response.status_code = 503
    return {
        "status": "degraded" if issues else "ok",
        "issues": issues,
        "last_worker_poll_at": last_poll,
        "queue": dict(queue),
        "never_applied_sources": never_applied,
        "sources": sources,
    }
