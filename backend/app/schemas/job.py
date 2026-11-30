from datetime import datetime, timezone
from typing import Annotated, List, Literal, Optional, TYPE_CHECKING
from uuid import UUID

from pydantic import (
    AnyHttpUrl, AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, TypeAdapter,
    field_validator, model_validator,
)

from app.schemas.job_location import WorkplaceType

if TYPE_CHECKING:
    from app.models.job import Job


NonNegativeDbInteger = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]
JOB_URL = TypeAdapter(AnyHttpUrl)


def validate_database_text(value):
    if isinstance(value, str) and "\x00" in value:
        raise ValueError("must not contain null characters")
    return value


class JobBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    source: str
    source_scope: str
    external_id: str
    company: str
    title: str
    level: Optional[str] = None
    location: Optional[str] = None
    country_code: Optional[str] = None
    workplace_type: Optional[WorkplaceType] = None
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
    # Write-only constraints: historic rows must still be readable via JobRead.
    source: str = Field(min_length=1, max_length=50)
    source_scope: str = Field(min_length=1, max_length=255)
    external_id: str = Field(min_length=1, max_length=255)
    company: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    level: Optional[str] = Field(default=None, max_length=50)
    location: Optional[str] = Field(default=None, max_length=2048)
    country_code: Optional[str] = Field(default=None, pattern=r"^[A-Z]{2}$")
    education: Optional[str] = Field(default=None, max_length=50)
    employment_type: Optional[str] = Field(default=None, max_length=50)
    visa_type: Optional[str] = Field(default=None, max_length=50)
    min_years_experience: Optional[NonNegativeDbInteger] = None
    max_years_experience: Optional[NonNegativeDbInteger] = None
    salary_min: Optional[NonNegativeDbInteger] = None
    salary_max: Optional[NonNegativeDbInteger] = None
    url: str = Field(min_length=1, max_length=1024)
    is_active: StrictBool = True

    @field_validator("*", mode="before")
    @classmethod
    def reject_null_characters(cls, value):
        return validate_database_text(value)

    @field_validator("level", "location", "education", "employment_type", "visa_type")
    @classmethod
    def normalize_optional_text(cls, value: Optional[str]) -> Optional[str]:
        return value or None

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        # Persist an ordinary string, not a Pydantic URL object. Check the final
        # length too: IDN/percent encoding can expand a Unicode URL beyond 1024.
        normalized = str(JOB_URL.validate_python(value))
        if len(normalized) > 1024:
            raise ValueError("URL must not exceed 1024 characters after normalization")
        return normalized

    @field_validator("posted_at")
    @classmethod
    def normalize_posted_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_ranges(self) -> "JobCreate":
        if self.salary_min is not None and self.salary_max is not None and self.salary_min > self.salary_max:
            raise ValueError("salary_min must not exceed salary_max")
        if (
            self.min_years_experience is not None and self.max_years_experience is not None
            and self.min_years_experience > self.max_years_experience
        ):
            raise ValueError("min_years_experience must not exceed max_years_experience")
        return self


class JobRead(JobBase):
    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    id: int
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime
    source_suspended: bool = False

    @classmethod
    def from_job(cls, job: "Job", source_suspended: bool) -> "JobRead":
        return cls.model_validate(job).model_copy(update={"source_suspended": source_suspended})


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

    @field_validator("*", mode="before")
    @classmethod
    def reject_null_characters(cls, value):
        return validate_database_text(value)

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
