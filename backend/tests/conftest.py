from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.boards import get_configured_boards
from app.core.rate_limit import get_rate_limiter
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.services.email import get_email_sender


class NoOpRateLimiter:
    async def check(self, scope: str, identity: str, limit: int, window_seconds: int) -> None:
        return None

    async def reset(self, scope: str, identity: str) -> None:
        return None


class FakeEmailSender:
    def __init__(self) -> None:
        self.verification_urls: dict[str, list[str]] = {}

    async def send_verification(self, recipient: str, verification_url: str) -> None:
        self.verification_urls.setdefault(recipient, []).append(verification_url)


@pytest.fixture
def email_sender() -> FakeEmailSender:
    return FakeEmailSender()


@pytest_asyncio.fixture
async def client(monkeypatch, email_sender: FakeEmailSender) -> AsyncGenerator[AsyncClient, None]:
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-that-is-at-least-32-bytes")
    monkeypatch.setattr(settings, "scraper_api_key", "test-scraper-key-that-is-at-least-32-bytes")
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_rate_limiter] = lambda: NoOpRateLimiter()
    app.dependency_overrides[get_email_sender] = lambda: email_sender
    app.dependency_overrides[get_configured_boards] = lambda: []
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as test_client:
        yield test_client

    app.dependency_overrides.clear()
    await engine.dispose()
