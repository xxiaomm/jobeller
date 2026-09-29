from __future__ import annotations

import hashlib
import logging
from typing import Protocol

from fastapi import HTTPException, status
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings

logger = logging.getLogger(__name__)

_FIXED_WINDOW_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return {current, redis.call('TTL', KEYS[1])}
"""


class RateLimiter(Protocol):
    async def check(self, scope: str, identity: str, limit: int, window_seconds: int) -> None: ...

    async def reset(self, scope: str, identity: str) -> None: ...


class RedisRateLimiter:
    def __init__(self, redis_url: str) -> None:
        self.client = Redis.from_url(redis_url, decode_responses=True)

    async def check(self, scope: str, identity: str, limit: int, window_seconds: int) -> None:
        key = self._key(scope, identity)
        try:
            count, ttl = await self.client.eval(
                _FIXED_WINDOW_SCRIPT,
                1,
                key,
                window_seconds,
            )
        except RedisError as exc:
            logger.warning("Rate-limit storage unavailable: %s", exc)
            if settings.is_production:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Authentication service temporarily unavailable",
                ) from exc
            return

        if int(count) > limit:
            retry_after = max(1, int(ttl))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    async def reset(self, scope: str, identity: str) -> None:
        try:
            await self.client.delete(self._key(scope, identity))
        except RedisError as exc:
            logger.warning("Rate-limit storage unavailable during reset: %s", exc)

    @staticmethod
    def _key(scope: str, identity: str) -> str:
        identity_hash = hashlib.sha256(identity.strip().lower().encode()).hexdigest()
        return f"jobeller:rate-limit:{scope}:{identity_hash}"


rate_limiter = RedisRateLimiter(settings.redis_url)


def get_rate_limiter() -> RateLimiter:
    return rate_limiter
