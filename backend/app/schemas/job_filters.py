from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.job import validate_database_text


class SearchTerms(BaseModel):
    title: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None

    @field_validator("title", "company", "location", mode="before")
    @classmethod
    def normalize_term(cls, value):
        if isinstance(value, str):
            return validate_database_text(value).strip() or None
        return value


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
