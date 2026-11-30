import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from asyncpg import CannotConnectNowError, UndefinedTableError
from sqlalchemy.exc import DBAPIError

from app.commands import job_alerts


@pytest.fixture
def worker(monkeypatch):
    sessions = []
    closed = []

    @asynccontextmanager
    async def session_factory():
        session = object()
        sessions.append(session)
        try:
            yield session
        finally:
            closed.append(session)

    async def sleep(seconds):
        assert sessions == closed  # Backoff never holds a database session.

    pause = AsyncMock(side_effect=sleep)
    heartbeat = AsyncMock()
    process = AsyncMock()
    dispose = AsyncMock()
    monkeypatch.setattr(job_alerts.settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(job_alerts.settings, "smtp_from_email", "alerts@example.test")
    monkeypatch.setattr(job_alerts, "async_session_factory", session_factory)
    monkeypatch.setattr(job_alerts, "record_job_alert_heartbeat", heartbeat)
    monkeypatch.setattr(job_alerts, "send_next_job_alert", process)
    monkeypatch.setattr(job_alerts, "asyncio", SimpleNamespace(sleep=pause, TimeoutError=asyncio.TimeoutError))
    monkeypatch.setattr(job_alerts, "engine", SimpleNamespace(dispose=dispose))
    return heartbeat, process, pause, dispose


async def test_worker_recovers_from_heartbeat_and_queue_failures(worker):
    heartbeat, process, pause, dispose = worker
    heartbeat.side_effect = [CannotConnectNowError()] * 8 + [None] * 4
    disconnect = DBAPIError(None, None, OSError(), connection_invalidated=True)
    process.side_effect = [True, disconnect, True, asyncio.CancelledError()]

    with pytest.raises(asyncio.CancelledError):
        await job_alerts.run_worker()

    assert [call.args[0] for call in pause.await_args_list] == [1, 2, 4, 8, 16, 32, 60, 60, 1]
    assert heartbeat.await_count == 10
    assert process.await_count == 4
    assert len({call.args[0] for call in process.await_args_list}) == 4
    dispose.assert_awaited_once()


async def test_worker_surfaces_permanent_database_errors(worker):
    heartbeat, process, pause, dispose = worker
    error = DBAPIError(None, None, UndefinedTableError())
    process.side_effect = error

    with pytest.raises(DBAPIError) as raised:
        await job_alerts.run_worker()

    assert raised.value is error
    pause.assert_not_awaited()
    dispose.assert_awaited_once()
