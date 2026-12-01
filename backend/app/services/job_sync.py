from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.boards import Board
from app.core.config import settings
from app.models.job import Job, JobSnapshot, JobSyncState
from app.models.job_alert import JobAlert
from app.schemas.job import JobCreate, JobSyncRequest, JobSyncResult
from app.services.job_alerts import enqueue_job_alerts


MAX_SNAPSHOT_FUTURE_SKEW = timedelta(minutes=5)
# A multi-row upsert binds every field for every row. Leave room for the
# conflict-update parameters under the database driver's statement limit.
SYNC_BATCH_SIZE = 500


async def acquire_database_lock(db: AsyncSession, lock_key: str) -> None:
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0)))
        )


async def acquire_sync_lock(db: AsyncSession, source: str, source_scope: str) -> None:
    """Serialize snapshots for one source scope for the life of this transaction."""
    await acquire_database_lock(db, f"{len(source)}:{source}{source_scope}")


def normalize_database_datetime(value: datetime) -> datetime:
    # SQLite drops timezone metadata in tests; PostgreSQL preserves it in production.
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def apply_jobs(payload: JobSyncRequest, state: JobSyncState, db: AsyncSession) -> JobSyncResult:
    scope = (Job.source == payload.source, Job.source_scope == payload.source_scope)
    incoming_ids = {job.external_id for job in payload.jobs}
    insert = postgresql_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    now = datetime.now(timezone.utc)
    content_fields = set(JobCreate.model_fields) - {
        "source", "source_scope", "external_id", "is_active",
    }
    created = 0
    updated_count = 0
    alert_job_ids = []

    for offset in range(0, len(payload.jobs), SYNC_BATCH_SIZE):
        batch = payload.jobs[offset:offset + SYNC_BATCH_SIZE]
        batch_ids = {item.external_id for item in batch}
        existing_jobs = {
            job.external_id: job for job in await db.scalars(
                select(Job).where(*scope, Job.external_id.in_(batch_ids))
            )
        }
        new_external_ids = batch_ids - existing_jobs.keys()
        changed_external_ids = []
        values = []
        for item in batch:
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

        insert_stmt = insert(Job).values(values)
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
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=[Job.source, Job.source_scope, Job.external_id],
            set_=update_fields,
        )
        # Only an accepted snapshot establishes the baseline. Rejected or
        # quarantined attempts may already have created a state row.
        if new_external_ids and state.latest_snapshot_at is not None:
            written = await db.execute(stmt.returning(Job.id, Job.external_id))
            alert_job_ids.extend(job_id for job_id, external_id in written if external_id in new_external_ids)
        else:
            await db.execute(stmt)
        created += len(new_external_ids)
        updated_count += len(changed_external_ids)

    # Compare against the full snapshot only after all upserts succeed.
    active_jobs = await db.execute(
        select(Job.id, Job.external_id).where(*scope, Job.is_active.is_(True))
    )
    stale_ids = [job_id for job_id, external_id in active_jobs if external_id not in incoming_ids]
    for offset in range(0, len(stale_ids), SYNC_BATCH_SIZE):
        await db.execute(
            update(Job)
            .where(Job.id.in_(stale_ids[offset:offset + SYNC_BATCH_SIZE]))
            .values(is_active=False, updated_at=now)
        )

    for offset in range(0, len(alert_job_ids), SYNC_BATCH_SIZE):
        await enqueue_job_alerts(db, alert_job_ids[offset:offset + SYNC_BATCH_SIZE])

    return JobSyncResult(created=created, updated=updated_count, deactivated=len(stale_ids))


def clear_candidate(state: JobSyncState) -> None:
    state.candidate_id = None
    state.candidate_first_seen_at = None
    state.candidate_first_snapshot_at = None


async def supersede_candidate(state: JobSyncState, db: AsyncSession) -> None:
    if state.candidate_id:
        previous = await db.get(JobSnapshot, state.candidate_id)
        if previous is not None and previous.status == "quarantined":
            previous.status = "superseded"
            previous.result = {**previous.result, "status": "superseded"}
    clear_candidate(state)


async def apply_job_source_policy(db: AsyncSession, boards: list[Board], revision: Optional[int]) -> None:
    for board in sorted(boards, key=lambda board: (board.source, board.token)):
        if revision is None and board.enabled:
            continue
        await acquire_sync_lock(db, board.source, board.token)
        state = await db.get(JobSyncState, (board.source, board.token))
        if state is None:
            state = JobSyncState(source=board.source, source_scope=board.token)
            db.add(state)
        elif state.board_policy_revision is not None and (revision is None or revision <= state.board_policy_revision):
            continue
        state.board_policy_revision = revision
        disabled = not board.enabled
        if bool(state.source_disabled) == disabled:
            continue
        state.source_disabled = disabled
        state.suspended_at = datetime.now(timezone.utc)
        await supersede_candidate(state, db)
        if not board.enabled:
            await db.execute(update(JobAlert).where(
                JobAlert.status == "pending",
                JobAlert.job_id.in_(select(Job.id).where(Job.source == board.source, Job.source_scope == board.token)),
            ).values(status="cancelled", finished_at=func.now(), last_error="Job source disabled"))
    await db.commit()


def snapshot_ids(payload: dict) -> set[str]:
    return {job["external_id"] for job in payload["jobs"]}


async def sync_snapshot(payload: JobSyncRequest, db: AsyncSession) -> JobSyncResult:
    await acquire_sync_lock(db, payload.source, payload.source_scope)
    snapshot_id = str(payload.fetch_id)
    # fetch_id is globally unique. Cross-scope reuse must return 409, not race an insert.
    await acquire_database_lock(db, f"fetch:{snapshot_id}")
    serialized = payload.model_dump(mode="json")
    previous = await db.get(JobSnapshot, snapshot_id)
    if previous is not None:
        if previous.payload != serialized:
            # Existing audit rows predate URL/UTC normalization. Identical retries
            # must still be idempotent after the write-validation upgrade.
            try:
                normalized_previous = JobSyncRequest.model_validate(previous.payload).model_dump(mode="json")
            except ValueError:
                normalized_previous = None
            if normalized_previous != serialized:
                raise HTTPException(409, "fetch_id was already used for a different snapshot")
        return JobSyncResult(**previous.result)

    now = datetime.now(timezone.utc)
    if payload.snapshot_at - now > MAX_SNAPSHOT_FUTURE_SKEW:
        raise HTTPException(422, "snapshot_at is more than 5 minutes ahead of server time")

    state = await db.get(JobSyncState, (payload.source, payload.source_scope))
    if state is None:
        state = JobSyncState(source=payload.source, source_scope=payload.source_scope)
        db.add(state)
    if state.source_disabled:
        raise HTTPException(409, "Job source is disabled")
    if state.suspended_at is not None and payload.snapshot_at <= normalize_database_datetime(state.suspended_at):
        raise HTTPException(409, "Snapshot must be captured after the source was re-enabled")
    for latest in (state.latest_snapshot_at, state.latest_observed_at):
        if latest is not None and payload.snapshot_at < normalize_database_datetime(latest):
            raise HTTPException(409, "Snapshot is older than the latest observed snapshot for this source scope")

    record = JobSnapshot(
        id=snapshot_id, source=payload.source, source_scope=payload.source_scope,
        snapshot_at=payload.snapshot_at, received_at=now, payload=serialized,
        raw_count=payload.raw_count, http_status=payload.http_status,
        response_hash=payload.response_hash, status="rejected", result={},
    )
    db.add(record)
    state.latest_observed_at = payload.snapshot_at
    reason = None
    if not payload.snapshot_complete or payload.scrape_error:
        reason = payload.scrape_error or "Scraper did not complete the snapshot"
    elif not 200 <= payload.http_status < 300:
        reason = "Upstream HTTP response was not successful"
    elif payload.raw_count != len(payload.jobs):
        reason = "Raw job count does not match submitted job count"
    elif not payload.response_hash:
        reason = "Complete snapshots require an upstream response hash"

    if reason is not None:
        await supersede_candidate(state, db)
        result = JobSyncResult(status="rejected", snapshot_id=snapshot_id, reason=reason,
                               created=0, updated=0, deactivated=0)
    else:
        active_ids = set((await db.execute(select(Job.external_id).where(
            Job.source == payload.source, Job.source_scope == payload.source_scope,
            Job.is_active.is_(True),
        ))).scalars().all())
        incoming_ids = {job.external_id for job in payload.jobs}
        baseline = state.baseline_count if state.baseline_count is not None else len(active_ids)
        if state.baseline_count is None:
            state.baseline_count = baseline
        threshold = state.drop_threshold if state.drop_threshold is not None else settings.sync_drop_threshold
        interval = state.confirmation_interval_seconds or settings.sync_confirmation_interval_seconds
        drop_ratio = max(0, baseline - len(incoming_ids)) / baseline if baseline else 0
        missing_ratio = len(active_ids - incoming_ids) / len(active_ids) if active_ids else 0
        if incoming_ids:
            suspicious = max(drop_ratio, missing_ratio) > threshold
        else:
            # Confirm zero before closing jobs or establishing a new baseline.
            suspicious = not payload.allow_empty_snapshot and (
                bool(active_ids) or state.latest_snapshot_at is None or state.suspended_at is not None
            )
        confirmed = False
        if suspicious:
            candidate = await db.get(JobSnapshot, state.candidate_id) if state.candidate_id else None
            same_candidate = (
                candidate is not None and candidate.status == "quarantined"
                and snapshot_ids(candidate.payload) == incoming_ids
                and state.candidate_first_seen_at is not None
                and state.candidate_first_snapshot_at is not None
                and (now - normalize_database_datetime(state.candidate_first_seen_at)).total_seconds() <= interval * 3
            )
            if same_candidate:
                # Both fetch timestamps and backend arrival times must span a full cycle.
                confirmed = (
                    payload.snapshot_at > normalize_database_datetime(candidate.snapshot_at)
                    and (payload.snapshot_at - normalize_database_datetime(state.candidate_first_snapshot_at)).total_seconds() >= interval
                    and (now - normalize_database_datetime(state.candidate_first_seen_at)).total_seconds() >= interval
                )
            first_seen = state.candidate_first_seen_at if same_candidate else now
            first_snapshot = state.candidate_first_snapshot_at if same_candidate else payload.snapshot_at
            await supersede_candidate(state, db)
            if not confirmed:
                state.candidate_id = snapshot_id
                state.candidate_first_seen_at = first_seen
                state.candidate_first_snapshot_at = first_snapshot
                summary = (
                    f"Suspicious snapshot: baseline={baseline}, received={len(incoming_ids)}, "
                    f"drop={drop_ratio:.1%}, missing={missing_ratio:.1%}"
                    if incoming_ids else "Empty snapshot"
                )
                reason = f"{summary}; awaiting independent confirmation"
                result = JobSyncResult(status="quarantined", snapshot_id=snapshot_id, reason=reason,
                                       created=0, updated=0, deactivated=0)
        else:
            await supersede_candidate(state, db)

        if not suspicious or confirmed:
            state.suspended_at = None
            result = await apply_jobs(payload, state, db)
            result.snapshot_id = snapshot_id
            state.baseline_count = len(incoming_ids)
            state.latest_snapshot_at = payload.snapshot_at

    record.status = result.status
    record.reason = result.reason
    record.result = result.model_dump()
    await db.commit()
    return result


async def approve_snapshot(snapshot_id: str, reason: str, db: AsyncSession) -> JobSyncResult:
    if not reason.strip():
        raise ValueError("An approval reason is required")
    snapshot = await db.get(JobSnapshot, snapshot_id)
    if snapshot is None:
        raise ValueError("Snapshot not found")
    await acquire_sync_lock(db, snapshot.source, snapshot.source_scope)
    # Re-read after obtaining the scope lock; a waiting approval may have become stale.
    await db.refresh(snapshot)
    state = await db.get(JobSyncState, (snapshot.source, snapshot.source_scope))
    if state is not None:
        await db.refresh(state)
    if state is None or state.candidate_id != snapshot.id or snapshot.status != "quarantined":
        raise ValueError("Only the current quarantined snapshot can be approved")
    if state.source_disabled:
        raise ValueError("Job source is disabled")
    interval = state.confirmation_interval_seconds or settings.sync_confirmation_interval_seconds
    if (datetime.now(timezone.utc) - normalize_database_datetime(snapshot.received_at)).total_seconds() > interval * 3:
        raise ValueError("Snapshot evidence has expired; fetch a fresh snapshot before approval")
    for latest in (state.latest_snapshot_at, state.latest_observed_at):
        if latest is not None and normalize_database_datetime(latest) > normalize_database_datetime(snapshot.snapshot_at):
            raise ValueError("Snapshot has been superseded by newer data")
    payload = JobSyncRequest.model_validate(snapshot.payload)
    state.suspended_at = None
    result = await apply_jobs(payload, state, db)
    result.snapshot_id = snapshot.id
    snapshot.status = "applied"
    snapshot.result = result.model_dump()
    snapshot.approved_at = datetime.now(timezone.utc)
    snapshot.approval_reason = reason.strip()
    clear_candidate(state)
    state.baseline_count = len(payload.jobs)
    state.latest_snapshot_at = payload.snapshot_at
    await db.commit()
    return result
