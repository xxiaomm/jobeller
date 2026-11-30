from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from jobeller_boards import BoardManifestError

from app.api.routes import auth, companies, company_options, favorites, health, job_alerts, jobs, saved_searches
from app.core.access_log import VERIFICATION_API_PATH, SensitiveAccessLogFilter
from app.core.boards import get_configured_boards
from app.core.config import settings
from app.db.session import async_session_factory
from app.schemas.auth import PASSWORD_REQUIREMENTS
from app.services.job_sync import apply_job_source_policy


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        boards = get_configured_boards()
    except BoardManifestError as exc:
        raise RuntimeError(f"Cannot start backend: {exc}") from None
    revision = settings.job_board_policy_revision
    if boards and (revision is not None or any(not board.enabled for board in boards)):
        async with async_session_factory() as db:
            await apply_job_source_policy(db, boards, revision)
    yield


app = FastAPI(title="Jobell API", lifespan=lifespan)
logging.getLogger("uvicorn.access").addFilter(SensitiveAccessLogFilter())


@app.exception_handler(RequestValidationError)
async def handle_request_validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.rstrip("/").endswith(VERIFICATION_API_PATH):
        # Validation errors may contain submitted values or fragments of raw JSON.
        password_error = any(tuple(error["loc"]) == ("body", "password") for error in exc.errors())
        message = PASSWORD_REQUIREMENTS if password_error else "Invalid email verification request"
        return JSONResponse(
            status_code=422,
            content={"detail": [{"msg": message}]},
            headers={"Cache-Control": "no-store"},
        )
    return await request_validation_exception_handler(request, exc)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(jobs.router)
app.include_router(auth.router)
app.include_router(favorites.router)
app.include_router(saved_searches.router)
app.include_router(job_alerts.router)
app.include_router(company_options.router)
app.include_router(companies.router)
