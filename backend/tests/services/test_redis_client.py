import asyncio

from app.services.redis_client import create_redis_client


def test_redis_client_uses_configured_url_and_decodes_responses(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://cache:6381/2")
    client = create_redis_client()
    connection_settings = client.connection_pool.connection_kwargs

    try:
        assert connection_settings["host"] == "cache"
        assert connection_settings["port"] == 6381
        assert connection_settings["db"] == 2
        assert connection_settings["decode_responses"] is True
    finally:
        asyncio.run(client.aclose())
