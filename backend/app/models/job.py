from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Float, Integer, JSON, String, Text, UniqueConstraint, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "source_scope",
            "external_id",
            name="uq_job_source_scope_external_id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    source: Mapped[str] = mapped_column(String(50), index=True)
    source_scope: Mapped[str] = mapped_column(String(255))
    external_id: Mapped[str] = mapped_column(String(255))

    company: Mapped[str] = mapped_column(String(255), index=True)
    title: Mapped[str] = mapped_column(String(255), index=True)
    level: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    location: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)
    country_code: Mapped[Optional[str]] = mapped_column(String(2))
    workplace_type: Mapped[Optional[str]] = mapped_column(String(7))

    min_years_experience: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    max_years_experience: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    education: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    employment_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    salary_min: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    salary_max: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    visa_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)

    url: Mapped[str] = mapped_column(String(1024))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class JobSyncState(Base):
    __tablename__ = "job_sync_states"
    __table_args__ = (
        CheckConstraint("NOT source_disabled OR suspended_at IS NOT NULL", name="ck_job_source_disabled_is_suspended"),
    )

    source: Mapped[str] = mapped_column(String(50), primary_key=True)
    source_scope: Mapped[str] = mapped_column(String(255), primary_key=True)
    latest_snapshot_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    latest_observed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    suspended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    source_disabled: Mapped[bool] = mapped_column(Boolean, server_default=false())
    board_policy_revision: Mapped[Optional[int]] = mapped_column(BigInteger)
    baseline_count: Mapped[Optional[int]] = mapped_column(Integer)
    candidate_id: Mapped[Optional[str]] = mapped_column(String(36))
    candidate_first_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    candidate_first_snapshot_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    drop_threshold: Mapped[Optional[float]] = mapped_column(Float)
    confirmation_interval_seconds: Mapped[Optional[int]] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class JobSnapshot(Base):
    __tablename__ = "job_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source: Mapped[str] = mapped_column(String(50), index=True)
    source_scope: Mapped[str] = mapped_column(String(255), index=True)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    raw_count: Mapped[int] = mapped_column(Integer)
    http_status: Mapped[int] = mapped_column(Integer)
    response_hash: Mapped[Optional[str]] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    approval_reason: Mapped[Optional[str]] = mapped_column(Text)
