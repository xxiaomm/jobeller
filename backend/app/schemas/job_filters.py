from datetime import datetime
from typing import Annotated, Optional

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, field_validator

from app.schemas.job import validate_database_text
from app.schemas.job_location import JobRegion, WorkplaceType


CompanyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
                        AfterValidator(validate_database_text)]


class SearchTerms(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    company: Optional[str] = None
    companies: Optional[list[CompanyName]] = Field(default=None, max_length=20)
    location: Optional[str] = None
    region: Optional[JobRegion] = None
    workplace_type: Optional[WorkplaceType] = None

    @field_validator("title", "company", "location", mode="before")
    @classmethod
    def normalize_term(cls, value):
        if isinstance(value, str):
            return validate_database_text(value).strip() or None
        return value


    @field_validator("companies")
    @classmethod
    def normalize_companies(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if not value:
            return None
        by_name = {name.lower(): name for name in value}
        return [by_name[key] for key in sorted(by_name)]


class JobFilters(SearchTerms):
    level: Optional[str] = None
    min_years: Optional[int] = Field(default=None, description="Job's minimum required years <= this value")
    max_years: Optional[int] = Field(default=None, description="Job's maximum required years >= this value")
    education: Optional[str] = None
    min_salary: Optional[int] = Field(default=None, description="Job's max salary >= this value")
    visa_type: Optional[str] = None
    posted_after: Optional[datetime] = None
    posted_before: Optional[datetime] = None
    is_active: Optional[bool] = True


class JobListQuery(JobFilters):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
