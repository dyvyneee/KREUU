import os

from dotenv import dotenv_values
from redis.asyncio import Redis

DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def get_redis_url() -> str:
    redis_url = os.environ.get("REDIS_URL")
    if redis_url is None:
        redis_url = dotenv_values(".env").get("REDIS_URL")
    if redis_url is None:
        return DEFAULT_REDIS_URL
    if not redis_url.strip():
        raise ValueError("REDIS_URL must not be empty")
    return redis_url.strip()


def create_redis_client(redis_url: str | None = None) -> Redis:
    if redis_url is None:
        redis_url = get_redis_url()
    if not redis_url.strip():
        raise ValueError("Redis URL must not be empty")
    return Redis.from_url(
        redis_url.strip(),
        decode_responses=True,
    )


REDIS_URL = get_redis_url()
redis_client = create_redis_client(REDIS_URL)
