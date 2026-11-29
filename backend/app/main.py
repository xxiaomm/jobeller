from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import auth, favorites, health, job_alerts, jobs, saved_searches
from app.core.config import settings

app = FastAPI(title="Jobell API")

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
