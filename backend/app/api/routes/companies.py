from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, tuple_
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
    if not boards:
        return []
    board_keys = [(board.source, board.token) for board in boards]
    states = {
        (state.source, state.source_scope): state
        for state in await db.scalars(select(JobSyncState).where(
            tuple_(JobSyncState.source, JobSyncState.source_scope).in_(board_keys)
        ))
    }
    enabled_boards = []
    for board in boards:
        state = states.get((board.source, board.token))
        enabled = board.enabled if state is None else not state.source_disabled
        if enabled:
            enabled_boards.append(board)
    if not enabled_boards:
        return []
    names = {board.company.lower() for board in enabled_boards}
    company = func.lower(Job.company)
    counts = dict((await db.execute(select(company, func.count()).where(
        Job.is_active.is_(True), company.in_(names), ~job_source_suspended(),
    ).group_by(company))).all())
    summaries = {}
    for board in enabled_boards:
        key = board.company.lower()
        summary = summaries.setdefault(key, CompanySummary(name=board.company, open_jobs=counts.get(key, 0)))
        state = states.get((board.source, board.token))
        if state is not None and state.latest_snapshot_at is not None and state.suspended_at is None:
            synced_at = normalize_database_datetime(state.latest_snapshot_at)
            if summary.last_synced_at is None or synced_at > summary.last_synced_at:
                summary.last_synced_at = synced_at
    return [summaries[key] for key in sorted(summaries)]
