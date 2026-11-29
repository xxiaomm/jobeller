from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class JobAlert(Base):
    __tablename__ = "job_alerts"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_job_alert_user_job"),
        Index("ix_job_alert_status_next_attempt", "status", "next_attempt_at"),
        Index("ix_job_alert_status_finished", "status", "finished_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    search_ids: Mapped[list[int]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[Optional[str]] = mapped_column(String(100))
    unsubscribed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class JobAlertHeartbeat(Base):
    __tablename__ = "job_alert_heartbeat"

    id: Mapped[int] = mapped_column(primary_key=True)
    last_polled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
