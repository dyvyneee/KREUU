"""Typed domain exceptions for KREUU services and messaging integrations.

Keeping errors structured lets FastAPI route handlers (Uncle T) map service
failures consistently to HTTP status codes and lets retry policies distinguish
transient upstream faults from permanent client/configuration errors.
"""

from __future__ import annotations


class KreuuServiceError(Exception):
    """Base exception for all KREUU service and integration errors."""

    retryable: bool = False

    def __init__(self, message: str, *, code: str = "service_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class UnsupportedPlatformError(KreuuServiceError):
    """Raised when an unknown or unsupported messaging platform is requested."""

    def __init__(self, platform: str) -> None:
        super().__init__(
            f"Unsupported messaging platform: {platform!r}",
            code="unsupported_platform",
        )
        self.platform = platform


class AdapterError(KreuuServiceError):
    """Base exception for external messaging adapter failures."""

    def __init__(
        self,
        message: str,
        *,
        platform: str,
        code: str = "adapter_error",
    ) -> None:
        super().__init__(message, code=code)
        self.platform = platform


class WebhookVerificationError(AdapterError):
    """Raised when an incoming webhook signature or secret token is invalid."""

    def __init__(self, message: str, *, platform: str) -> None:
        super().__init__(message, platform=platform, code="webhook_verification_failed")


class NormalisationError(AdapterError):
    """Raised when an incoming platform payload cannot be normalised safely."""

    def __init__(self, message: str, *, platform: str) -> None:
        super().__init__(message, platform=platform, code="normalisation_failed")


class PermissionDeniedError(KreuuServiceError):
    """Raised when KREUU is disabled or unauthorised for a group or sender."""

    def __init__(self, message: str, *, platform: str, group_id: str) -> None:
        super().__init__(message, code="permission_denied")
        self.platform = platform
        self.group_id = group_id


class UpstreamTimeoutError(KreuuServiceError):
    """Raised when an AI provider or platform API call exceeds its timeout."""

    retryable: bool = True

    def __init__(self, message: str, *, operation: str, timeout_seconds: float) -> None:
        super().__init__(message, code="upstream_timeout")
        self.operation = operation
        self.timeout_seconds = timeout_seconds


class RateLimitError(KreuuServiceError):
    """Raised when an upstream API responds with HTTP 429 Too Many Requests."""

    retryable: bool = True

    def __init__(
        self,
        message: str,
        *,
        platform: str,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, code=f"{platform}_rate_limited")
        self.platform = platform
        self.retry_after = retry_after


class ReplyDeliveryError(KreuuServiceError):
    """A reply was generated but could not be delivered, even after retries.

    Never retried as a whole job: part of the reply may already be posted, and
    regenerating it would post a different answer. `__cause__` holds the
    adapter's original error (`DeliveryError`, `RateLimitError`, ...).
    """

    retryable = False

    def __init__(self, message: str, *, platform: str, group_id: str) -> None:
        super().__init__(message, code="reply_delivery_failed")
        self.platform = platform
        self.group_id = group_id


class DeliveryError(AdapterError):
    """Raised when sending an outbound message back to a platform fails."""

    def __init__(
        self,
        message: str,
        *,
        platform: str,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message, platform=platform, code="delivery_failed")
        self.status_code = status_code
        self.retryable = retryable
