from datetime import datetime
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator


class JobBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    source: str = Field(min_length=1, max_length=50)
    source_scope: str = Field(min_length=1, max_length=255)
    external_id: str = Field(min_length=1, max_length=255)
    company: str = Field(min_length=1, max_length=255)
    title: str
    level: Optional[str] = None
    location: Optional[str] = None
    min_years_experience: Optional[int] = None
    max_years_experience: Optional[int] = None
    education: Optional[str] = None
    employment_type: Optional[str] = None
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    visa_type: Optional[str] = None
    url: str
    description: Optional[str] = None
    posted_at: Optional[datetime] = None
    is_active: bool = True


class JobCreate(JobBase):
    pass


class JobRead(JobBase):
    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    id: int
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime


class JobList(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[JobRead]


class JobSyncRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    source: str = Field(min_length=1, max_length=50)
    source_scope: str = Field(min_length=1, max_length=255)
    company: str = Field(min_length=1, max_length=255)
    snapshot_at: AwareDatetime
    jobs: List[JobCreate]
    allow_empty_snapshot: StrictBool = False
    snapshot_complete: StrictBool
    raw_count: int = Field(ge=0, strict=True)
    http_status: int = Field(ge=0, le=599, strict=True)
    response_hash: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    fetch_id: UUID
    scrape_error: Optional[str] = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_snapshot(self) -> "JobSyncRequest":
        if self.snapshot_complete and not self.jobs and not self.allow_empty_snapshot:
            raise ValueError(
                "Empty snapshot rejected; existing jobs are unchanged. "
                "Set allow_empty_snapshot=true only after confirming the board has no jobs."
            )
        external_ids: set[str] = set()
        for job in self.jobs:
            if job.source != self.source:
                raise ValueError("every job source must match the snapshot source")
            if job.source_scope != self.source_scope:
                raise ValueError("every job source_scope must match the snapshot source_scope")
            if job.company != self.company:
                raise ValueError("every job company must match the snapshot company")
            if job.external_id in external_ids:
                raise ValueError("external_id values must be unique within a snapshot")
            external_ids.add(job.external_id)
        return self


class JobSyncResult(BaseModel):
    status: Literal["applied", "quarantined", "rejected", "superseded"] = "applied"
    snapshot_id: Optional[str] = None
    reason: Optional[str] = None
    created: int
    updated: int
    deactivated: int = 0
