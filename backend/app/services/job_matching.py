import re

from sqlalchemy import and_, case, exists, func, or_
from sqlalchemy.sql.elements import ColumnElement

from app.models.job import Job, JobSyncState
from app.schemas.job_filters import JobFilters


EUROPE_CODES = tuple(
    "AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FR GB GR HR HU IE IS IT LI LT LU LV MC MD ME "
    "MK MT NL NO PL PT RO RS SE SI SK SM UA VA XK".split()
)
REGION_CODES = {"us": ("US",), "ca": ("CA",), "europe": EUROPE_CODES, "cn": ("CN",)}
REGION_LOCATION_TERMS = {
    "us": (
        r"united states|usa|u[.]s[.]?a[.]?|us|california|san francisco|los angeles|new york|"
        r"seattle|boston|chicago|austin|denver|washington dc|美国"
    ),
    "ca": r"canada|canadian|ontario|qu[eé]bec|british columbia|alberta|toronto|vancouver|montr[eé]al|ottawa|加拿大",
    "europe": (
        r"europe|european union|eu|uk|united kingdom|england|scotland|wales|ireland|germany|france|"
        r"netherlands|spain|italy|portugal|switzerland|austria|belgium|denmark|finland|norway|sweden|"
        r"poland|czechia|czech republic|greece|romania|hungary|ukraine|iceland|luxembourg|estonia|"
        r"latvia|lithuania|croatia|slovakia|slovenia|bulgaria|serbia|malta|cyprus|albania|"
        r"andorra|belarus|bosnia|liechtenstein|moldova|monaco|montenegro|north macedonia|san marino|"
        r"vatican city|kosovo|london|berlin|paris|amsterdam|dublin|madrid|barcelona|欧洲"
    ),
    "cn": r"china|mainland china|prc|beijing|shanghai|shenzhen|guangzhou|hangzhou|chengdu|中国|北京|上海|深圳|广州",
}


def location_contains(terms: str) -> ColumnElement[bool]:
    # Match location words, not fragments such as "us" in "Australia".
    return func.lower(func.coalesce(Job.location, "")).regexp_match(f"(^|[^a-z0-9])({terms})([^a-z0-9]|$)")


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
    if filters.region:
        conditions.append(or_(
            Job.country_code.in_(REGION_CODES[filters.region]),
            and_(Job.country_code.is_(None), location_contains(REGION_LOCATION_TERMS[filters.region])),
        ))
    if filters.workplace_type:
        workplace_type = func.coalesce(Job.workplace_type, case(
            (location_contains("hybrid"), "hybrid"),
            (location_contains("on[- ]?site|in[- ]office"), "on-site"),
            (and_(location_contains("remote"), ~location_contains("not remote|no remote")), "remote"),
        ))
        conditions.append(workplace_type == filters.workplace_type)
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
