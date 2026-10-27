from urllib.parse import urlparse

import pytest
from httpx import AsyncClient

from app.core.security import hash_password, verify_password


@pytest.mark.parametrize("password", [
    "Aa1!short", "Aa1!" + "x" * 13,
    "lowercase1!", "UPPERCASE1!", "NoDigitsHere!", "NoSymbols123",
    "Abcdefg12 ", "Abcdefg12中", "a" * 73, "中" * 25,
])
async def test_signup_rejects_invalid_password_without_creating_account(
    client: AsyncClient, email_sender, password: str,
) -> None:
    email = "policy@example.com"
    rejected = await client.post(
        "/api/auth/signup", json={"email": email, "password": password},
    )
    assert rejected.status_code == 422
    assert "Password must be 10–16 characters" in rejected.json()["detail"][0]["msg"]
    assert email_sender.verification_urls == {}

    # A rejected request must not reserve the email or create an account.
    accepted = await client.post(
        "/api/auth/signup", json={"email": email, "password": "Password123!"},
    )
    assert accepted.status_code == 201


@pytest.mark.parametrize("password", ["Abcdef12!@", "Abcdefghijkl12!@", "Abcdef12!😀"])
async def test_valid_password_can_register_verify_and_login(
    client: AsyncClient, email_sender, password: str,
) -> None:
    email = "valid@example.com"
    signup = await client.post(
        "/api/auth/signup", json={"email": email, "password": password},
    )
    assert signup.status_code == 201
    verification = urlparse(email_sender.verification_urls[email][-1])
    assert (await client.get(f"{verification.path}?{verification.query}")).status_code == 307
    login = await client.post(
        "/api/auth/login", data={"username": email, "password": password},
    )
    assert login.status_code == 200

    for oversized in ["a" * 73, "中" * 25]:
        rejected = await client.post(
            "/api/auth/login", data={"username": email, "password": oversized},
        )
        assert rejected.status_code == 401


def test_password_helpers_preserve_existing_passwords_and_handle_bcrypt_limit() -> None:
    legacy = "password123"
    assert verify_password(legacy, hash_password(legacy))
    boundary_hash = hash_password("a" * 72)
    assert verify_password("a" * 72, boundary_hash)
    assert not verify_password("a" * 73, boundary_hash)
    assert not verify_password("中" * 25, boundary_hash)
    with pytest.raises(ValueError, match="72 UTF-8 bytes"):
        hash_password("a" * 73)
