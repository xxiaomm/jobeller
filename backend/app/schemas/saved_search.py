from typing import Annotated, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from app.schemas.job import validate_database_text
from app.schemas.job_filters import SearchTerms


SearchName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(validate_database_text),
]


class SavedSearchFilters(SearchTerms):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=255)
    company: Optional[str] = Field(default=None, max_length=255)
    location: Optional[str] = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def require_term(self) -> "SavedSearchFilters":
        if not (self.title or self.company or self.companies or self.location or self.region or self.workplace_type):
            raise ValueError("Add a title, company, location, region, or work arrangement to save this search")
        return self


class SavedSearchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SearchName
    filters: SavedSearchFilters


class SavedSearchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[SearchName] = None
    filters: Optional[SavedSearchFilters] = None
    is_enabled: Optional[StrictBool] = None

    @model_validator(mode="after")
    def require_change(self) -> "SavedSearchUpdate":
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Provide at least one field to update without null values")
        return self


class SavedSearchRead(SavedSearchCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    is_enabled: bool
