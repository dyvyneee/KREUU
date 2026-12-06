"""Shared base utilities and HTTP clients for KREUU Connect messaging adapters."""

from __future__ import annotations

import asyncio
import json as json_lib
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Mapping

from app.core.ai.contracts import Platform
from app.services.exceptions import (
    DeliveryError,
    NormalisationError,
    RateLimitError,
    UpstreamTimeoutError,
)
from app.services.interfaces import HTTPClientProtocol, HTTPResponse

_SAFE_ID_CHARS = re.compile(r"[^A-Za-z0-9_-]+")


def get_header(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive HTTP header lookup."""
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def parse_retry_after(
    headers: Mapping[str, str],
    body: dict[str, Any] | str | None = None,
) -> float | None:
    """Extract a retry delay in seconds from HTTP headers or a JSON error body."""
    raw = get_header(headers, "Retry-After")
    if raw is not None:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    if isinstance(body, dict):
        # Discord returns top-level `retry_after`; Telegram nests `parameters.retry_after`.
        candidate = body.get("retry_after")
        if candidate is None and isinstance(body.get("parameters"), dict):
            candidate = body["parameters"].get("retry_after")
        if candidate is not None:
            try:
                return max(0.0, float(candidate))
            except (TypeError, ValueError):
                pass
    return None


def sanitise_group_segment(value: str, *, platform: str, field_name: str) -> str:
    """Ensure an ID segment contains only characters allowed by KREUU Core isolation."""
    cleaned = _SAFE_ID_CHARS.sub("", str(value).strip())
    if not cleaned:
        raise NormalisationError(
            f"Missing or invalid {field_name} for {platform} payload",
            platform=platform,
        )
    return cleaned


def chunk_message(text: str, max_length: int) -> list[str]:
    """Split a long reply into platform-safe chunks without dropping content.

    Prefers splitting on paragraph breaks (`\\n\\n`), then single newlines,
    then spaces, falling back to a hard split only for unbroken tokens longer
    than `max_length`.
    """
    if max_length < 1:
        raise ValueError("max_length must be >= 1")
    content = text.strip()
    if not content:
        return []
    if len(content) <= max_length:
        return [content]

    chunks: list[str] = []
    remaining = content

    while remaining:
        if len(remaining) <= max_length:
            chunks.append(remaining)
            break

        window = remaining[:max_length]
        split_at = -1
        for sep in ("\n\n", "\n", " "):
            idx = window.rfind(sep)
            if idx > 0:
                split_at = idx
                break

        if split_at == -1:
            chunks.append(remaining[:max_length])
            remaining = remaining[max_length:].lstrip()
        else:
            chunk = remaining[:split_at].rstrip()
            if chunk:
                chunks.append(chunk)
            remaining = remaining[split_at:].lstrip()

    return chunks


class DefaultAsyncHTTPClient:
    """Production async HTTP JSON client.

    Uses `httpx.AsyncClient` when installed (included transitively via
    `anthropic` in `requirements.txt`), and falls back cleanly to Python's
    stdlib `urllib.request` in a worker thread when `httpx` is unavailable.
    """

    async def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
    ) -> HTTPResponse:
        try:
            import httpx  # type: ignore[import-not-found]
        except ImportError:
            return await asyncio.to_thread(
                self._post_json_stdlib,
                url,
                json,
                dict(headers or {}),
                timeout,
            )

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, json=json, headers=dict(headers or {}))
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                f"HTTP POST to {url} timed out after {timeout}s",
                operation=f"http_post:{url}",
                timeout_seconds=timeout,
            ) from exc
        except httpx.HTTPError as exc:
            raise ConnectionError(f"HTTP POST to {url} failed: {exc}") from exc

        parsed_body: dict[str, Any] | str | None
        try:
            parsed_body = resp.json()
        except ValueError:
            parsed_body = resp.text

        return HTTPResponse(
            status_code=resp.status_code,
            body=parsed_body,
            headers=dict(resp.headers),
        )

    async def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
    ) -> HTTPResponse:
        try:
            import httpx  # type: ignore[import-not-found]
        except ImportError:
            query = urllib.parse.urlencode(dict(params or {}))
            full_url = f"{url}?{query}" if query else url
            return await asyncio.to_thread(
                self._get_json_stdlib, full_url, dict(headers or {}), timeout
            )

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url, params=dict(params or {}), headers=dict(headers or {}))
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                f"HTTP GET to {url} timed out after {timeout}s",
                operation=f"http_get:{url}",
                timeout_seconds=timeout,
            ) from exc
        except httpx.HTTPError as exc:
            raise ConnectionError(f"HTTP GET to {url} failed: {exc}") from exc

        try:
            parsed_body: dict[str, Any] | str | None = resp.json()
        except ValueError:
            parsed_body = resp.text
        return HTTPResponse(status_code=resp.status_code, body=parsed_body, headers=dict(resp.headers))

    @staticmethod
    def _get_json_stdlib(url: str, headers: dict[str, str], timeout: float) -> HTTPResponse:
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
                resp_headers = dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            resp_headers = dict(exc.headers.items()) if exc.headers else {}
        except (TimeoutError, urllib.error.URLError) as exc:
            raise ConnectionError(f"HTTP GET to {url} failed: {exc}") from exc
        try:
            parsed_body: dict[str, Any] | str | None = json_lib.loads(raw) if raw else None
        except ValueError:
            parsed_body = raw
        return HTTPResponse(status_code=status, body=parsed_body, headers=resp_headers)

    @staticmethod
    def _post_json_stdlib(
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> HTTPResponse:
        data = json_lib.dumps(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/json", **headers}
        request = urllib.request.Request(
            url,
            data=data,
            headers=req_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
                resp_headers = dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            resp_headers = dict(exc.headers.items()) if exc.headers else {}
        except TimeoutError as exc:
            raise UpstreamTimeoutError(
                f"HTTP POST to {url} timed out after {timeout}s",
                operation=f"http_post:{url}",
                timeout_seconds=timeout,
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise UpstreamTimeoutError(
                    f"HTTP POST to {url} timed out after {timeout}s",
                    operation=f"http_post:{url}",
                    timeout_seconds=timeout,
                ) from exc
            raise ConnectionError(f"HTTP POST to {url} failed: {exc}") from exc

        parsed_body: dict[str, Any] | str | None
        try:
            parsed_body = json_lib.loads(raw) if raw else None
        except ValueError:
            parsed_body = raw

        return HTTPResponse(
            status_code=status,
            body=parsed_body,
            headers=resp_headers,
        )


@dataclass
class RecordedHTTPCall:
    """Captures one outbound HTTP POST made against `FakeHTTPClient`."""

    url: str
    json: dict[str, Any]
    headers: dict[str, str]
    timeout: float


@dataclass
class FakeHTTPClient:
    """Offline HTTP client for unit/integration tests and local development."""

    responses: list[HTTPResponse | Exception] = field(default_factory=list)
    default_response: HTTPResponse = field(
        default_factory=lambda: HTTPResponse(status_code=200, body={"ok": True})
    )
    calls: list[RecordedHTTPCall] = field(default_factory=list)

    async def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
    ) -> HTTPResponse:
        self.calls.append(
            RecordedHTTPCall(
                url=url,
                json=dict(json),
                headers=dict(headers or {}),
                timeout=timeout,
            )
        )
        if self.responses:
            nxt = self.responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        return self.default_response

    # GET requests are recorded and answered separately so tests that inspect
    # `calls` (outbound posts) are not affected by lookups such as `users.info`.
    get_responses: list[HTTPResponse | Exception] = field(default_factory=list)
    default_get_response: HTTPResponse = field(
        default_factory=lambda: HTTPResponse(status_code=200, body={"ok": False, "error": "not_mocked"})
    )
    get_calls: list[RecordedHTTPCall] = field(default_factory=list)

    async def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 10.0,
    ) -> HTTPResponse:
        self.get_calls.append(
            RecordedHTTPCall(
                url=url,
                json=dict(params or {}),
                headers=dict(headers or {}),
                timeout=timeout,
            )
        )
        if self.get_responses:
            nxt = self.get_responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        return self.default_get_response


class BasePlatformAdapter:
    """Shared helper mixin for Telegram, Slack, and Discord adapters."""

    platform: Platform
    max_message_length: int

    def __init__(
        self,
        *,
        http_client: HTTPClientProtocol | None = None,
        request_timeout: float = 10.0,
    ) -> None:
        self._http: HTTPClientProtocol = http_client or DefaultAsyncHTTPClient()
        self._request_timeout = request_timeout
        # delivery_id -> external IDs of chunks already delivered for that reply.
        self._delivery_progress: OrderedDict[str, list[str]] = OrderedDict()
        self._max_tracked_deliveries = 1000

    async def _deliver_chunks(
        self,
        delivery_id: str,
        chunks: list[str],
        send_chunk: Callable[[int, str], Awaitable[str | None]],
    ) -> list[str]:
        """Send `chunks` in order, resuming after the last chunk already delivered.

        If chunk N fails, the router retries the whole `send_message` call with the
        same `delivery_id`; chunks 0..N-1 are skipped instead of being posted again.
        Returns the external message IDs of every delivered chunk.
        """
        progress = self._delivery_progress.get(delivery_id)
        if progress is None:
            progress = []
            self._delivery_progress[delivery_id] = progress
            while len(self._delivery_progress) > self._max_tracked_deliveries:
                self._delivery_progress.popitem(last=False)

        for index in range(len(progress), len(chunks)):
            external_id = await send_chunk(index, chunks[index])
            progress.append(external_id or "")

        self._delivery_progress.pop(delivery_id, None)
        return [external_id for external_id in progress if external_id]

    async def _post_json_checked(
        self,
        url: str,
        *,
        payload: dict[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> HTTPResponse:
        """Execute a POST and translate HTTP errors into typed KREUU exceptions."""
        response = await self._http.post_json(
            url,
            json=payload,
            headers=headers,
            timeout=self._request_timeout,
        )

        if response.status_code == 429:
            retry_after = parse_retry_after(response.headers, response.body)
            raise RateLimitError(
                f"{self.platform} rate limited request (HTTP 429)",
                platform=self.platform,
                retry_after=retry_after,
            )

        if response.status_code >= 500:
            raise DeliveryError(
                f"{self.platform} returned server error HTTP {response.status_code}",
                platform=self.platform,
                status_code=response.status_code,
                retryable=True,
            )

        if not response.is_success:
            raise DeliveryError(
                f"{self.platform} rejected request with HTTP {response.status_code}: {response.body}",
                platform=self.platform,
                status_code=response.status_code,
                retryable=False,
            )

        return response
