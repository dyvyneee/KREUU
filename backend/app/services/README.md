# KREUU Services (`app/services/`)

**Owner:** Express (shared service interfaces, auth, conversation/context/permission managers, message routing, resilience) & Beryl (Redis/Celery persistence & async workers).

## Module Overview

| File | Architecture Component (PDF 2 & PDF 3) | Purpose |
|---|---|---|
| `interfaces.py` | Shared Service Contracts | Canonical `Protocol` interfaces (`AuthServiceProtocol`, `ConversationStoreProtocol`, `PermissionServiceProtocol`, `AICoreProtocol`, `PlatformAdapterProtocol`, `HTTPClientProtocol`) and Pydantic DTOs (`InboundMessage`, `OutboundMessage`, `WebhookOutcome`, `RoutingResult`). |
| `auth_service.py` | Authentication & Authorisation | Concrete `AuthService` with `scrypt` password hashing, HS256 JWT-compatible bearer tokens, and pluggable `UserRepositoryProtocol` (`InMemoryUserRepository` default). |
| `conversation_service.py` | Conversation Manager & Permission Manager | `ConversationManager` (`InMemoryConversationStore`) for isolated groups, memberships, message history, edit/delete tombstoning, dedupe, and per-group locks; `PermissionManager` (`GroupPermissionService`) for private-group access, AI toggle, admin roles, sender blocklist, and action allowlists. |
| `context_service.py` | Context Manager | `ContextManager` combining keyword-relevant older group messages with the recent chronological window, strictly scoped per `(platform, group_id)` and bounded by a character budget. |
| `resilience.py` | Retries & Timeout Handling | `RetryPolicy`, `TimeoutConfig`, and `execute_with_retry()` combining per-attempt timeouts with exponential backoff, jitter, and HTTP `Retry-After` respect. |
| `router_service.py` | Message Normalisation & Routing | `MessageRouterService` orchestrating webhook verification -> normalisation -> dedupe -> permissions -> context -> `KreuuCore.handle()` -> chunked platform reply delivery. |
| `exceptions.py` | Standard Error Hierarchy | Typed domain exceptions separating permanent errors (`WebhookVerificationError`, `NormalisationError`, `PermissionDeniedError`, `AuthenticationError`) from retryable upstream faults (`UpstreamTimeoutError`, `RateLimitError`, retryable `DeliveryError`). |
