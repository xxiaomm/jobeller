from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.job import Job
from app.services.job_matching import job_source_suspended

router = APIRouter(prefix="/api/companies", tags=["companies"])


class CompanyOption(BaseModel):
    name: str
    open_jobs: int


@router.get("/options", response_model=list[CompanyOption])
async def company_options(
    q: str = Query(default="", max_length=255), db: AsyncSession = Depends(get_db),
) -> list[CompanyOption]:
    term = q.strip()
    if "\x00" in term:
        return []
    company_key = func.lower(Job.company)
    open_jobs = func.count().filter(Job.is_active.is_(True))
    stmt = (
        select(func.min(Job.company).label("name"), open_jobs.label("open_jobs"))
        .where(~job_source_suspended())
        .group_by(company_key)
    )
    if term:
        stmt = stmt.where(company_key.contains(term.lower(), autoescape=True)).order_by(case(
            (company_key == term.lower(), 0),
            (company_key.startswith(term.lower(), autoescape=True), 1),
            else_=2,
        ))
    else:
        stmt = stmt.having(open_jobs > 0)
    rows = await db.execute(stmt.order_by(open_jobs.desc(), company_key).limit(12 if term else 8))
    return [CompanyOption(name=name, open_jobs=count) for name, count in rows]
