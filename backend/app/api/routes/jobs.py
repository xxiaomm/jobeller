from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_service_auth
from app.db.session import get_db
from app.models.job import Job, JobSyncState
from app.schemas.job import JobCreate, JobList, JobRead, JobSyncRequest, JobSyncResult

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


async def acquire_sync_lock(db: AsyncSession, source: str, source_scope: str) -> None:
    """Serialize snapshots for one source scope for the life of this transaction."""
    if db.get_bind().dialect.name == "postgresql":
        lock_key = f"{len(source)}:{source}{source_scope}"
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0)))
        )


def normalize_database_datetime(value: datetime) -> datetime:
    # SQLite drops timezone metadata in tests; PostgreSQL preserves it in production.
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


@router.get("", response_model=JobList)
async def list_jobs(
    db: AsyncSession = Depends(get_db),
    title: Optional[str] = Query(None, description="Fuzzy match on job title"),
    company: Optional[str] = Query(None, description="Fuzzy match on company name"),
    level: Optional[str] = None,
    location: Optional[str] = Query(None, description="Fuzzy match on location"),
    min_years: Optional[int] = Query(None, description="Job's minimum required years <= this value"),
    max_years: Optional[int] = Query(None, description="Job's maximum required years >= this value"),
    education: Optional[str] = None,
    min_salary: Optional[int] = Query(None, description="Job's max salary >= this value"),
    visa_type: Optional[str] = None,
    posted_after: Optional[datetime] = None,
    posted_before: Optional[datetime] = None,
    is_active: Optional[bool] = True,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> JobList:
    filters = []
    if title:
        filters.append(Job.title.ilike(f"%{title}%"))
    if company:
        filters.append(Job.company.ilike(f"%{company}%"))
    if level:
        filters.append(Job.level == level)
    if location:
        filters.append(Job.location.ilike(f"%{location}%"))
    if min_years is not None:
        filters.append(Job.min_years_experience <= min_years)
    if max_years is not None:
        filters.append(Job.max_years_experience >= max_years)
    if education:
        filters.append(Job.education == education)
    if min_salary is not None:
        filters.append(Job.salary_max >= min_salary)
    if visa_type:
        filters.append(Job.visa_type == visa_type)
    if posted_after:
        filters.append(Job.posted_at >= posted_after)
    if posted_before:
        filters.append(Job.posted_at <= posted_before)
    if is_active is not None:
        filters.append(Job.is_active == is_active)

    count_stmt = select(func.count()).select_from(Job).where(*filters)
    total = (await db.execute(count_stmt)).scalar_one()

    stmt = (
        select(Job)
        .where(*filters)
        .order_by(Job.posted_at.desc().nullslast(), Job.id.desc())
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
    await acquire_sync_lock(db, payload.source, payload.source_scope)

    sync_state = await db.get(JobSyncState, (payload.source, payload.source_scope))
    if sync_state is not None and payload.snapshot_at < normalize_database_datetime(
        sync_state.latest_snapshot_at
    ):
        raise HTTPException(
            status_code=409,
            detail="Snapshot is older than the latest accepted snapshot for this source scope",
        )

    external_ids = [job.external_id for job in payload.jobs]
    if external_ids:
        existing_jobs_stmt = select(Job).where(
            Job.source == payload.source,
            Job.source_scope == payload.source_scope,
            Job.external_id.in_(external_ids),
        )
        existing_jobs = {
            job.external_id: job for job in (await db.execute(existing_jobs_stmt)).scalars().all()
        }
    else:
        existing_jobs = {}
    now = datetime.now(timezone.utc)
    content_fields = set(JobCreate.model_fields) - {
        "source", "source_scope", "external_id", "is_active",
    }
    changed_external_ids = []

    if payload.jobs:
        values = []
        for item in payload.jobs:
            data = item.model_dump()
            if data["posted_at"] is not None:
                data["posted_at"] = normalize_database_datetime(data["posted_at"]).astimezone(timezone.utc)
            existing = existing_jobs.get(item.external_id)
            if existing is not None:
                existing_data = {field: getattr(existing, field) for field in content_fields}
                if existing_data["posted_at"] is not None:
                    existing_data["posted_at"] = normalize_database_datetime(existing_data["posted_at"])
                if not existing.is_active or any(
                    existing_data[field] != data[field] for field in content_fields
                ):
                    changed_external_ids.append(item.external_id)
            data.update(is_active=True, last_seen_at=now, updated_at=now)
            values.append(data)

        if db.get_bind().dialect.name == "postgresql":
            insert_stmt = postgresql_insert(Job).values(values)
        else:
            insert_stmt = sqlite_insert(Job).values(values)

        excluded = insert_stmt.excluded
        update_fields = {
            field: getattr(excluded, field)
            for field in JobCreate.model_fields
            if field != "is_active"
        }
        # Every sighting refreshes last_seen_at; only content changes or reactivation
        # advance updated_at. Explicitly preserve it to bypass the model's onupdate.
        update_fields.update(
            is_active=True,
            last_seen_at=now,
            updated_at=case(
                (Job.external_id.in_(changed_external_ids), now), else_=Job.updated_at,
            ) if changed_external_ids else Job.updated_at,
        )
        await db.execute(
            insert_stmt.on_conflict_do_update(
                index_elements=[Job.source, Job.source_scope, Job.external_id],
                set_=update_fields,
            )
        )

    created = len(set(external_ids) - existing_jobs.keys())
    updated_count = len(changed_external_ids)

    stale_stmt = select(Job).where(
        Job.source == payload.source,
        Job.source_scope == payload.source_scope,
        Job.is_active.is_(True),
    )
    if external_ids:
        stale_stmt = stale_stmt.where(Job.external_id.not_in(external_ids))
    stale_ids = (await db.execute(stale_stmt.with_only_columns(Job.id))).scalars().all()
    if stale_ids:
        await db.execute(
            update(Job)
            .where(Job.id.in_(stale_ids))
            .values(is_active=False, updated_at=now)
        )

    if sync_state is None:
        db.add(
            JobSyncState(
                source=payload.source,
                source_scope=payload.source_scope,
                latest_snapshot_at=payload.snapshot_at,
            )
        )
    else:
        sync_state.latest_snapshot_at = payload.snapshot_at

    await db.commit()
    return JobSyncResult(created=created, updated=updated_count, deactivated=len(stale_ids))
