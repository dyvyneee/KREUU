import json
from typing import Any

from app.services.redis_client import redis_client


def _validate_key(key: str) -> str:
    if not key.strip():
        raise ValueError("Cache key must not be empty")
    return key.strip()


async def get_cached_json(key: str) -> Any | None:
    value = await redis_client.get(_validate_key(key))
    if value is None:
        return None
    return json.loads(value)


async def set_cached_json(key: str, value: Any, ttl_seconds: int) -> None:
    if ttl_seconds <= 0:
        raise ValueError("Cache TTL must be greater than zero")
    serialized = json.dumps(value)
    await redis_client.set(_validate_key(key), serialized, ex=ttl_seconds)


async def delete_cached_value(key: str) -> bool:
    return bool(await redis_client.delete(_validate_key(key)))
