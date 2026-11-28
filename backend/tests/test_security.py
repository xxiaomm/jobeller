from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from fastapi import HTTPException, status
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.api.routes.auth import (
    GOOGLE_TOKEN_URL,
    GOOGLE_USERINFO_URL,
    get_oauth_client,
)
from app.core.config import Settings, settings
from app.core.rate_limit import get_rate_limiter
from app.main import app
from app.services.sessions import REFRESH_COOKIE_NAME
from test_core_flows import verification_token


class MemoryRateLimiter:
    def __init__(self) -> None:
        self.counts: defaultdict[tuple[str, str], int] = defaultdict(int)

    async def check(self, scope: str, identity: str, limit: int, window_seconds: int) -> None:
        key = (scope, identity.lower())
        self.counts[key] += 1
        if self.counts[key] > limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts. Try again later.",
                headers={"Retry-After": str(window_seconds)},
            )

    async def reset(self, scope: str, identity: str) -> None:
        self.counts.pop((scope, identity.lower()), None)


def production_settings(**overrides: str) -> dict[str, str]:
    values = {
        "app_env": "production",
        "secret_key": "s" * 32,
        "scraper_api_key": "a" * 32,
        "google_client_id": "google-client",
        "google_client_secret": "google-secret",
        "google_redirect_uri": "https://api.example.com/api/auth/google/callback",
        "frontend_url": "https://jobs.example.com",
        "backend_url": "https://api.example.com",
        "cors_origins": "https://jobs.example.com",
        "smtp_host": "smtp.example.com",
        "smtp_from_email": "noreply@example.com",
    }
    values.update(overrides)
    return values


def test_production_configuration_rejects_default_or_insecure_values() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY must be changed"):
        Settings(_env_file=None, **production_settings(secret_key="dev-secret-key-change-me"))

    with pytest.raises(ValidationError, match="GOOGLE_REDIRECT_URI must use HTTPS"):
        Settings(
            _env_file=None,
            **production_settings(google_redirect_uri="http://api.example.com/callback"),
        )

    with pytest.raises(ValidationError, match="ACCESS_TOKEN_EXPIRE_MINUTES"):
        Settings(
            _env_file=None,
            **production_settings(access_token_expire_minutes="31"),
        )

    configured = Settings(_env_file=None, **production_settings())
    assert configured.is_production is True


@pytest.mark.asyncio
async def test_legacy_tokens_without_session_version_are_rejected(client: AsyncClient) -> None:
    legacy_token = jwt.encode(
        {
            "sub": "1",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        settings.secret_key,
        algorithm="HS256",
    )
    response = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {legacy_token}"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_google_oauth_state_is_bound_to_one_browser_session(client: AsyncClient) -> None:
    missing_cookie = await client.get(
        "/api/auth/google/callback",
        params={"code": "unused", "state": "not-from-this-browser"},
    )
    assert missing_cookie.status_code == 400

    login = await client.get("/api/auth/google/login")
    assert login.status_code == 307
    assert "httponly" in login.headers["set-cookie"].lower()
    state_value = parse_qs(urlparse(login.headers["location"]).query)["state"][0]

    mismatch = await client.get(
        "/api/auth/google/callback",
        params={"code": "unused", "state": state_value + "tampered"},
    )
    assert mismatch.status_code == 400

    def google_response(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "google-access-token"})
        if str(request.url) == GOOGLE_USERINFO_URL:
            return httpx.Response(
                200,
                json={
                    "sub": "google-user-1",
                    "email": "google@example.com",
                    "email_verified": True,
                    "name": "Google User",
                },
            )
        return httpx.Response(404)

    async def override_oauth_client():
        async with httpx.AsyncClient(transport=httpx.MockTransport(google_response)) as oauth_client:
            yield oauth_client

    app.dependency_overrides[get_oauth_client] = override_oauth_client
    callback = await client.get(
        "/api/auth/google/callback",
        params={"code": "valid-code", "state": state_value},
    )
    assert callback.status_code == 307
    assert callback.headers["location"] == f"{settings.frontend_url}/auth/callback"
    assert "access_token" not in callback.headers["location"]
    assert "httponly" in callback.headers["set-cookie"].lower()

    replay = await client.get(
        "/api/auth/google/callback",
        params={"code": "valid-code", "state": state_value},
    )
    assert replay.status_code == 400


@pytest.mark.asyncio
async def test_google_reclaims_unverified_preregistration_and_removes_password(
    client: AsyncClient,
) -> None:
    signup = await client.post(
        "/api/auth/signup",
        json={"email": "victim@example.com", "password": "Attacker123!"},
    )
    assert signup.status_code == 201

    login_start = await client.get("/api/auth/google/login")
    state_value = parse_qs(urlparse(login_start.headers["location"]).query)["state"][0]

    def google_response(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "google-access-token"})
        if str(request.url) == GOOGLE_USERINFO_URL:
            return httpx.Response(
                200,
                json={
                    "sub": "victim-google-sub",
                    "email": "victim@example.com",
                    "email_verified": True,
                    "name": "Victim",
                },
            )
        return httpx.Response(404)

    async def override_oauth_client():
        async with httpx.AsyncClient(transport=httpx.MockTransport(google_response)) as oauth_client:
            yield oauth_client

    app.dependency_overrides[get_oauth_client] = override_oauth_client
    callback = await client.get(
        "/api/auth/google/callback",
        params={"code": "valid-code", "state": state_value},
    )
    assert callback.status_code == 307
    refreshed = await client.post("/api/auth/refresh")
    assert refreshed.status_code == 200
    google_token = refreshed.json()["access_token"]

    attacker_login = await client.post(
        "/api/auth/login",
        data={"username": "victim@example.com", "password": "Attacker123!"},
    )
    assert attacker_login.status_code == 401

    me = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {google_token}"},
    )
    assert me.status_code == 200
    assert me.json()["google_linked"] is True
    assert me.json()["password_enabled"] is False


@pytest.mark.asyncio
async def test_refresh_rotates_cookie_and_logout_revokes_access_token(
    client: AsyncClient,
    email_sender,
) -> None:
    email = "sessions@example.com"
    await client.post(
        "/api/auth/signup",
        json={"email": email, "password": "Password123!"},
    )
    assert (await client.post("/api/auth/verify-email", json={
        "token": verification_token(email_sender, email), "password": "Password123!",
    })).status_code == 200

    login = await client.post(
        "/api/auth/login",
        data={"username": email, "password": "Password123!"},
    )
    assert login.status_code == 200
    original_access_token = login.json()["access_token"]
    access_claims = jwt.decode(
        original_access_token,
        settings.secret_key,
        algorithms=["HS256"],
    )
    assert access_claims["type"] == "access"
    assert access_claims["exp"] - access_claims["iat"] <= 15 * 60
    assert access_claims["sid"]
    original_refresh_token = client.cookies.get(REFRESH_COOKIE_NAME)
    assert original_refresh_token
    cookie_header = login.headers["set-cookie"].lower()
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    assert login.headers["cache-control"] == "no-store"

    refreshed = await client.post("/api/auth/refresh")
    assert refreshed.status_code == 200
    rotated_refresh_token = client.cookies.get(REFRESH_COOKIE_NAME)
    assert rotated_refresh_token
    assert rotated_refresh_token != original_refresh_token

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Cookie": f"{REFRESH_COOKIE_NAME}={original_refresh_token}"},
    ) as replay_client:
        replay = await replay_client.post("/api/auth/refresh")
    assert replay.status_code == 200
    assert replay.cookies.get(REFRESH_COOKIE_NAME) == rotated_refresh_token

    refreshed_access_token = refreshed.json()["access_token"]
    assert (
        await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {refreshed_access_token}"},
        )
    ).status_code == 200

    logged_out = await client.post("/api/auth/logout")
    assert logged_out.status_code == 204
    assert "max-age=0" in logged_out.headers["set-cookie"].lower()
    for access_token in (original_access_token, refreshed_access_token):
        rejected = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert rejected.status_code == 401
    assert (await client.post("/api/auth/refresh")).status_code == 401


@pytest.mark.asyncio
async def test_verified_password_account_requires_explicit_google_link(
    client: AsyncClient,
    email_sender,
) -> None:
    email = "owner@example.com"
    await client.post(
        "/api/auth/signup",
        json={"email": email, "password": "Password123!"},
    )
    assert (await client.post("/api/auth/verify-email", json={
        "token": verification_token(email_sender, email), "password": "Password123!",
    })).status_code == 200
    password_login = await client.post(
        "/api/auth/login",
        data={"username": email, "password": "Password123!"},
    )
    password_token = password_login.json()["access_token"]

    def google_response(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "google-access-token"})
        if str(request.url) == GOOGLE_USERINFO_URL:
            return httpx.Response(
                200,
                json={
                    "sub": "owner-google-sub",
                    "email": email,
                    "email_verified": True,
                    "name": "Owner",
                },
            )
        return httpx.Response(404)

    async def override_oauth_client():
        async with httpx.AsyncClient(transport=httpx.MockTransport(google_response)) as oauth_client:
            yield oauth_client

    app.dependency_overrides[get_oauth_client] = override_oauth_client

    login_start = await client.get("/api/auth/google/login")
    login_state = parse_qs(urlparse(login_start.headers["location"]).query)["state"][0]
    conflict = await client.get(
        "/api/auth/google/callback",
        params={"code": "valid-code", "state": login_state},
    )
    assert conflict.status_code == 307
    assert "oauth_error=account_exists" in conflict.headers["location"]

    link_start = await client.post(
        "/api/auth/google/link",
        headers={"Authorization": f"Bearer {password_token}"},
    )
    assert link_start.status_code == 200
    continue_url = urlparse(link_start.json()["authorization_url"])
    continued = await client.get(f"{continue_url.path}?{continue_url.query}")
    assert continued.status_code == 307
    link_state = parse_qs(urlparse(continued.headers["location"]).query)["state"][0]
    linked = await client.get(
        "/api/auth/google/callback",
        params={"code": "valid-code", "state": link_state},
    )
    assert linked.status_code == 307
    assert linked.headers["location"].endswith("/profile?google_linked=1")

    me = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {password_token}"},
    )
    assert me.json()["google_linked"] is True
    assert me.json()["password_enabled"] is True


@pytest.mark.asyncio
async def test_login_is_rate_limited_by_ip_and_identity(client: AsyncClient, monkeypatch) -> None:
    await client.post(
        "/api/auth/signup",
        json={"email": "limited@example.com", "password": "Password123!"},
    )
    limiter = MemoryRateLimiter()
    app.dependency_overrides[get_rate_limiter] = lambda: limiter
    monkeypatch.setattr(settings, "login_rate_limit", 2)
    monkeypatch.setattr(settings, "login_rate_window_seconds", 60)

    for _ in range(2):
        response = await client.post(
            "/api/auth/login",
            data={"username": "limited@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401

    limited = await client.post(
        "/api/auth/login",
        data={"username": "limited@example.com", "password": "wrong-password"},
    )
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"
