import re

from sqlalchemy import case, exists, func
from sqlalchemy.sql.elements import ColumnElement

from app.models.job import Job, JobSyncState
from app.schemas.job_filters import JobFilters


def title_search_terms(keyword: str) -> tuple[list[str], bool]:
    words = list(dict.fromkeys(word for word in re.split(r"[\s/,()\-–—]+", keyword.lower()) if word))
    # In an AI/ML search, Engineer signals a preference for engineering roles.
    prefer_engineer = "engineer" in words and ("ai" in words or "ml" in words)
    return [word for word in words if not (prefer_engineer and word == "engineer")], prefer_engineer


def title_contains_word(word: str) -> ColumnElement[bool]:
    return func.lower(Job.title).regexp_match(rf"(^|\W|_)({re.escape(word)})(\W|_|$)")


def job_filter_ordering(filters: JobFilters) -> list[ColumnElement]:
    order = []
    if filters.title and title_search_terms(filters.title)[1]:
        order.append(case((title_contains_word("engineer"), 1), else_=0).desc())
    return [*order, Job.posted_at.desc().nullslast(), Job.id.desc()]


def job_source_suspended() -> ColumnElement[bool]:
    return exists().where(
        JobSyncState.source == Job.source,
        JobSyncState.source_scope == Job.source_scope,
        JobSyncState.suspended_at.is_not(None),
    )


def job_filter_conditions(filters: JobFilters) -> list[ColumnElement[bool]]:
    conditions = [~job_source_suspended()]
    if filters.title:
        words, _ = title_search_terms(filters.title)
        if words:
            conditions.extend(title_contains_word(word) for word in words)
        else:
            conditions.append(Job.title.icontains(filters.title, autoescape=True))
    if filters.company:
        conditions.append(Job.company.icontains(filters.company, autoescape=True))
    if filters.companies:
        conditions.append(func.lower(Job.company).in_([name.lower() for name in filters.companies]))
    if filters.location:
        conditions.append(Job.location.icontains(filters.location, autoescape=True))
    if filters.level:
        conditions.append(Job.level == filters.level)
    if filters.education:
        conditions.append(Job.education == filters.education)
    if filters.visa_type:
        conditions.append(Job.visa_type == filters.visa_type)
    if filters.min_years is not None:
        conditions.append(Job.min_years_experience <= filters.min_years)
    if filters.max_years is not None:
        conditions.append(Job.max_years_experience >= filters.max_years)
    if filters.min_salary is not None:
        conditions.append(Job.salary_max >= filters.min_salary)
    if filters.posted_after:
        conditions.append(Job.posted_at >= filters.posted_after)
    if filters.posted_before:
        conditions.append(Job.posted_at <= filters.posted_before)
    if filters.is_active is not None:
        conditions.append(Job.is_active == filters.is_active)
    return conditions
