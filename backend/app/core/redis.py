"""Redis client helpers for atomic cross-worker rate limits."""

import redis

from app.core.config import get_settings


def get_redis_client() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
