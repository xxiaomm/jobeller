from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_service_auth
from app.core.boards import is_source_disabled
from app.db.session import get_db
from app.models.job import Job, JobSyncState
from app.schemas.job import JobCreate, JobList, JobRead, JobSyncRequest, JobSyncResult
from app.schemas.job_filters import JobListQuery
from app.services.job_matching import job_filter_conditions, job_filter_ordering, job_source_suspended
from app.services.job_sync import acquire_sync_lock, sync_snapshot

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("", response_model=JobList)
async def list_jobs(
    query: Annotated[JobListQuery, Query()],
    db: AsyncSession = Depends(get_db),
) -> JobList:
    filters = job_filter_conditions(query)
    page, page_size = query.page, query.page_size
    count_stmt = select(func.count()).select_from(Job).where(*filters)
    total = (await db.execute(count_stmt)).scalar_one()

    stmt = (
        select(Job)
        .where(*filters)
        .order_by(*job_filter_ordering(query))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    jobs = (await db.execute(stmt)).scalars().all()

    return JobList(total=total, page=page, page_size=page_size, items=jobs)


@router.get("/{job_id}", response_model=JobRead)
async def get_job(job_id: int, db: AsyncSession = Depends(get_db)) -> JobRead:
    result = (await db.execute(select(Job, job_source_suspended()).where(Job.id == job_id))).one_or_none()
    if result is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobRead.from_job(*result)


@router.post("", response_model=JobRead, status_code=201)
async def create_job(
    payload: JobCreate,
    _: None = Depends(require_service_auth),
    db: AsyncSession = Depends(get_db),
) -> JobRead:
    await acquire_sync_lock(db, payload.source, payload.source_scope)
    if is_source_disabled(payload.source, payload.source_scope):
        raise HTTPException(status_code=409, detail="Job source is disabled")
    job = Job(**payload.model_dump())
    db.add(job)
    state = await db.get(JobSyncState, (payload.source, payload.source_scope))
    source_suspended = state is not None and state.suspended_at is not None
    await db.commit()
    await db.refresh(job)
    return JobRead.from_job(job, source_suspended)


@router.post("/sync", response_model=JobSyncResult)
async def sync_jobs(
    payload: JobSyncRequest,
    _: None = Depends(require_service_auth),
    db: AsyncSession = Depends(get_db),
) -> JobSyncResult:
    return await sync_snapshot(payload, db)
