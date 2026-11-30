from datetime import datetime, timedelta, timezone
import logging
from urllib.parse import urlsplit

import jwt
import pytest

from app.core.config import settings
from app.core.security import ALGORITHM
from app.main import app
from app.services.email import SMTPEmailSender, get_email_sender
from test_core_flows import verification_token


async def test_signup_and_resend_link_directly_to_frontend(client, email_sender, monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", "https://jobs.example.test/")
    email = "privacy@example.com"
    for route, status_code in (("signup", 201), ("resend-verification", 200)):
        result = await client.post(f"/api/auth/{route}", json={"email": email})
        assert result.status_code == status_code
        link = urlsplit(email_sender.verification_urls[email][-1])
        assert (link.scheme, link.netloc, link.path) == ("https", "jobs.example.test", "/auth/verify-email")
        assert not link.query
        assert link.fragment == f"token={verification_token(email_sender, email)}"


@pytest.mark.parametrize("target", ["/api/auth/verify-email", "/prefix/api/auth/verify-email/"])
def test_access_logs_strip_legacy_verification_query(caplog, monkeypatch, target):
    logger = logging.getLogger("uvicorn.access")
    caplog.set_level(logging.INFO, logger=logger.name)
    # Alembic's logging configuration can disable existing loggers in this process.
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "propagate", False)
    access_format = '%s - "%s %s HTTP/%s" %d'
    logger.addHandler(caplog.handler)
    try:
        logger.info(access_format, "127.0.0.1:1234", "GET", f"{target}?token=private-token", "1.1", 307)
        logger.info(access_format, "127.0.0.1:1234", "GET", "/api/jobs?page=2", "1.1", 200)
    finally:
        logger.removeHandler(caplog.handler)
    assert f"GET {target} HTTP/1.1" in caplog.text
    assert "private-token" not in caplog.text
    assert "/api/jobs?page=2" in caplog.text


@pytest.mark.parametrize("body", [
    '{"token":"private-token","password":"private-password"}',
    '{"token":{"value":"private-token"},"password":"private-password"}',
    '{"token":"private-token","password":"private-password"',
])
async def test_validation_errors_do_not_echo_verification_credentials(client, body, caplog):
    response = await client.post("/api/auth/verify-email", content=body,
                                 headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    for secret in ("private-token", "private-password"):
        assert secret not in response.text
        assert secret not in caplog.text


async def test_expired_verification_link_cannot_set_password(client, email_sender):
    email = "expired@example.com"
    assert (await client.post("/api/auth/signup", json={"email": email})).status_code == 201
    token = verification_token(email_sender, email)
    claims = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    expired = jwt.encode({**claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
                         settings.secret_key, algorithm=ALGORITHM)
    rejected = await client.post("/api/auth/verify-email", json={"token": expired, "password": "Password123!"})
    assert rejected.status_code == 400
    assert expired not in rejected.text
    accepted = await client.post("/api/auth/verify-email", json={"token": token, "password": "Password123!"})
    assert accepted.status_code == 200


async def test_missing_smtp_does_not_log_a_verification_link(client, monkeypatch, caplog):
    monkeypatch.setattr(settings, "smtp_host", "")
    app.dependency_overrides[get_email_sender] = SMTPEmailSender
    response = await client.post("/api/auth/signup", json={"email": "private@example.com"})
    assert response.status_code == 503
    assert "#token=" not in caplog.text
    assert "private@example.com" not in caplog.text


async def test_verification_delivery_errors_do_not_log_exception_contents(client, caplog):
    class FailingSender:
        async def send_verification(self, recipient, verification_url):
            raise RuntimeError(f"private-error: {recipient} {verification_url}")

    app.dependency_overrides[get_email_sender] = FailingSender
    for route in ("signup", "resend-verification"):
        response = await client.post(f"/api/auth/{route}", json={"email": "private@example.com"})
        assert response.status_code == 503
        assert "private-error" not in response.text
    assert "private-error" not in caplog.text
    assert "#token=" not in caplog.text
