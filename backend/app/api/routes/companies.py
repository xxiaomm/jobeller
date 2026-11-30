from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.boards import Board, get_configured_boards
from app.db.session import get_db
from app.models.job import Job, JobSyncState
from app.services.job_matching import job_source_suspended
from app.services.job_sync import normalize_database_datetime

router = APIRouter(prefix="/api/companies", tags=["companies"])


class CompanySummary(BaseModel):
    name: str
    open_jobs: int
    last_synced_at: Optional[datetime] = None


@router.get("", response_model=list[CompanySummary])
async def list_companies(
    boards: list[Board] = Depends(get_configured_boards),
    db: AsyncSession = Depends(get_db),
) -> list[CompanySummary]:
    enabled_boards = [board for board in boards if board.enabled]
    if not enabled_boards:
        return []
    names = {board.company.lower() for board in enabled_boards}
    company = func.lower(Job.company)
    counts = dict((await db.execute(select(company, func.count()).where(
        Job.is_active.is_(True), company.in_(names), ~job_source_suspended(),
    ).group_by(company))).all())
    sync_times = {
        (source, scope): normalize_database_datetime(applied_at)
        for source, scope, applied_at in (await db.execute(select(
            JobSyncState.source, JobSyncState.source_scope, JobSyncState.latest_snapshot_at,
        ).where(JobSyncState.latest_snapshot_at.is_not(None), JobSyncState.suspended_at.is_(None)))).all()
    }
    summaries = {}
    for board in enabled_boards:
        key = board.company.lower()
        summary = summaries.setdefault(key, CompanySummary(name=board.company, open_jobs=counts.get(key, 0)))
        synced_at = sync_times.get((board.source, board.token))
        if synced_at is not None and (summary.last_synced_at is None or synced_at > summary.last_synced_at):
            summary.last_synced_at = synced_at
    return [summaries[key] for key in sorted(summaries)]
