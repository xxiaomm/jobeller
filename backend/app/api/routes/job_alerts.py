from html import escape
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import get_db
from app.models.job_alert import JobAlert
from app.models.saved_search import SavedSearch
from app.services.job_alerts import unsubscribe_alert_id

router = APIRouter(prefix="/api/job-alerts", tags=["job alerts"])


def unsubscribe_page(body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f'<!doctype html><html lang="en"><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>Jobeller email alerts</title><main>{body}</main></html>',
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )


@router.get("/unsubscribe/{token}", response_class=HTMLResponse)
async def confirm_unsubscribe(token: str, db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    alert_id = unsubscribe_alert_id(token)
    alert = await db.get(JobAlert, alert_id) if alert_id else None
    if alert is None:
        return unsubscribe_page("<h1>This unsubscribe link is invalid</h1>", 404)
    if alert.unsubscribed_at is not None:
        return unsubscribe_page("<h1>This link has already been used</h1>")
    return unsubscribe_page(
        '<h1>Unsubscribe from Jobeller email alerts</h1>'
        '<p>This pauses the saved searches that matched the job in this email.</p>'
        '<form method="post">'
        '<button type="submit" name="List-Unsubscribe" value="One-Click">Pause these searches</button>'
        '</form>'
    )


@router.post("/unsubscribe/{token}", response_class=HTMLResponse)
async def unsubscribe(
    token: str,
    one_click: Annotated[str, Form(alias="List-Unsubscribe", pattern="^One-Click$")],
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    alert_id = unsubscribe_alert_id(token)
    if alert_id is None:
        raise HTTPException(status_code=404, detail="Invalid unsubscribe link")
    # Consuming the link and pausing its searches are one operation. A repeated
    # request cannot undo a later explicit resume from the user's account.
    consumed = (await db.execute(update(JobAlert).where(
        JobAlert.id == alert_id, JobAlert.unsubscribed_at.is_(None),
    ).values(unsubscribed_at=func.now()).returning(JobAlert.user_id, JobAlert.search_ids))).one_or_none()
    if consumed is None:
        if not await db.scalar(select(JobAlert.id).where(JobAlert.id == alert_id)):
            raise HTTPException(status_code=404, detail="Invalid unsubscribe link")
        return unsubscribe_page("<h1>This link has already been used</h1>")
    user_id, search_ids = consumed
    await db.execute(update(SavedSearch).where(
        SavedSearch.id.in_(search_ids), SavedSearch.user_id == user_id,
    ).values(is_enabled=False))
    await db.commit()
    manage_url = escape(f"{settings.frontend_url.rstrip('/')}/saved-searches", quote=True)
    return unsubscribe_page(
        '<h1>Matching searches paused</h1>'
        f'<p>You can resume them from <a href="{manage_url}">Saved searches</a>.</p>'
    )
