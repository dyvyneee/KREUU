# KREUU Backend Team Todo

## Project Timeline

- **Foundation checkpoint:** 3 December 2026
- **Full backend completion:** 10 December 2026
- Status values: `Not Started`, `In Progress`, `Blocked`, `Complete`
- **Initial product scope:** FastAPI backend, one AI model, Telegram, Slack, and Discord integrations, and PostgreSQL data storage
- **Excluded integration:** WhatsApp is not part of this build because its official bot setup requires phone-number registration

## Technology Terms

- **FastAPI** is the backend framework used to build APIs and receive webhooks.
- FastAPI APIs commonly follow REST conventions, so using REST-style routes is correct.
- **KREUU Core** is the AI collaboration engine; it is separate from the FastAPI backend.
- **PostgreSQL** stores users, groups, conversations, messages, permissions, and settings.
- **Redis** provides caching and temporary conversation state.
- **Celery** handles long-running and asynchronous background tasks.
- **LangGraph** coordinates AI workflows and agents.

## Initial Delivery Priority

Complete these items before lower-priority expansion work:

1. FastAPI application setup and API gateway
2. PostgreSQL database and SQLAlchemy models
3. Authentication, authorisation, and user registration
4. Conversations and message history
5. KREUU Core connection to one AI model
6. Telegram, Slack, and Discord messaging integrations
7. Tests, Docker setup, and final integration review

## How the Team Works

The team should work **simultaneously**, not in a strict one-person-at-a-time sequence.

1. **Phase 1 - Contracts and foundation:** Tee, JPCE, and Promise Dev agree on database fields and API request/response contracts.
2. **Phase 2 - Parallel implementation:** Developers work in separate folders at the same time.
3. **Phase 3 - Integration:** FastAPI routes connect to services, PostgreSQL, KREUU Core, and the Telegram, Slack, and Discord adapters.
4. **Phase 4 - Verification:** Redis/Celery work is completed; Me runs tests and reviews the integrated result.

No developer should wait for another developer to finish completely. Mock data, interfaces, and pull requests can be used until connected code is available.

| Work item | Can start immediately? | Dependency |
|---|---|---|
| Database configuration and connection | Yes | None |
| SQLAlchemy models | Yes | Core table fields and relationship decisions |
| Pydantic schemas | Yes | API request and response contract |
| Authentication/registration service | Yes | Authentication and password-security rules |
| FastAPI routes | Yes | Route paths and request/response contract |
| KREUU Core AI workflow | Yes | One selected AI provider and model interface |
| Telegram integration | Yes | Telegram Bot API and webhook requirements |
| Slack integration | Yes | Slack Bolt for Python and event configuration |
| Discord integration | Yes | Discord bot, application, and interaction requirements |
| Redis and Celery support | Yes | Environment configuration and task definitions |
| Testing and code review | Yes | Test cases, endpoints, and feature branches |

## Team Assignments

| Developer | Main folder(s) | Responsibilities | Due 3 December | Due 10 December | Status |
|---|---|---|---|---|---|
| Tee | `app/core/`, `app/db/`, `app/models/`, `app/api/auth/` | Technical lead for core configuration, PostgreSQL/SQLAlchemy setup, and the registration foundation | Complete PostgreSQL configuration, database sessions, core settings, and the user/registration contract | Finish core configuration, database integration, password security, registration validation, and migrations | [ ] Not Started |
| JPCE | `app/core/ai/`, `app/core/langgraph/` | Build the KREUU Core AI orchestrator and connect it to one initial AI model | Create LangGraph workflow scaffolding and the model router interface | Complete AI orchestration, agent interface, response generation, and selected-model integration | [ ] Not Started |
| Promise Dev | `app/schemas/`, `app/models/` | Create Pydantic API schemas and SQLAlchemy data structures | Add user, registration, login, conversation, message, and shared response schemas | Finish request/response validation and align all schema fields with database models | [ ] Not Started |
| Uncle T | `app/api/` | Build the FastAPI API gateway and core route modules | Implement health, registration/login, and user routes | Complete conversation, message, webhook, permission, and standard error handling | [ ] Not Started |
| Express | `app/services/`, `app/integrations/telegram/`, `app/integrations/slack/`, `app/integrations/discord/` | Implement business logic and external messaging adapters | Create shared service interfaces and integrate the Telegram, Slack, and Discord adapters | Complete message normalisation, routing, retries, timeout handling, and integration tests | [ ] Not Started |
| Beryl | `app/services/`, `app/db/` | Implement Redis/Celery support and background data operations | Add Redis/Celery configuration and a basic asynchronous task pattern | Complete caching, temporary conversation state, background tasks, and data-service tests | [~] In Progress (Redis/Celery foundation done; caching, state, and data-service tests remain) |
| Me | `app/main.py`, tests, Docker, reviews | Coordinate application startup, integration, test coverage, release readiness, and code review | Run database/health smoke tests and confirm all FastAPI folders use agreed contracts | Run the complete test suite, Docker verification, integration tests, pull-request review, and release preparation | [ ] Not Started |

## Shared Rules

- Work only in your assigned folder unless the team lead approves a cross-folder change.
- Create or update a short README or docstring for new modules.
- Do not commit `.env`, credentials, virtual environments, or secrets.
- Add tests for every new route, model, service, or integration.
- Open a pull request for work completed by 3 December and by 10 December.
- Use clear pull request names such as `feature: registration endpoint`.
- Report blockers in the team channel on the same day they are found.
- A task is complete only when code, tests, and documentation are finished.

## Daily Completion Checklist

- [ ] Code implements the assigned task
- [ ] Folder boundaries are respected
- [ ] Tests pass locally
- [ ] No secrets or environment files are committed
- [ ] API responses and errors are consistent
- [ ] Pull request is linked in the team tracker
- [ ] Blockers and dependencies are reported

## Folder Guide

| Folder | Purpose |
|---|---|
| `app/core/` | Application configuration and shared infrastructure |
| `app/core/ai/` | AI model routing and response generation |
| `app/core/langgraph/` | LangGraph AI workflows and agent coordination |
| `app/db/` | PostgreSQL engine, sessions, migrations, and database setup |
| `app/models/` | SQLAlchemy database entities |
| `app/schemas/` | Pydantic request and response models |
| `app/api/` | FastAPI API gateway and route definitions |
| `app/services/` | Authentication, conversations, permissions, and reusable workflows |
| `app/integrations/telegram/` | Telegram Bot API adapter, webhooks, and message normalisation |
| `app/integrations/slack/` | Slack Bolt integration, events, and message normalisation |
| `app/integrations/discord/` | Discord bot, interactions, webhooks, and message normalisation |
| `app/main.py` | FastAPI application entry point |
