from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_service_auth
from app.db.session import get_db
from app.models.job import Job
from app.schemas.job import JobCreate, JobList, JobRead, JobSyncRequest, JobSyncResult
from app.schemas.job_filters import JobListQuery
from app.services.job_matching import job_filter_conditions, job_filter_ordering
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
async def get_job(job_id: int, db: AsyncSession = Depends(get_db)) -> Job:
    job = await db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("", response_model=JobRead, status_code=201)
async def create_job(
    payload: JobCreate,
    _: None = Depends(require_service_auth),
    db: AsyncSession = Depends(get_db),
) -> Job:
    await acquire_sync_lock(db, payload.source, payload.source_scope)
    job = Job(**payload.model_dump())
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/sync", response_model=JobSyncResult)
async def sync_jobs(
    payload: JobSyncRequest,
    _: None = Depends(require_service_auth),
    db: AsyncSession = Depends(get_db),
) -> JobSyncResult:
    return await sync_snapshot(payload, db)
