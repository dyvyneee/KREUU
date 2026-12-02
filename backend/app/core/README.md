# KREUU Core (`app/core/ai/` and `app/core/langgraph/`)

Owner: JPCE. The AI engine: it takes a message from any platform adapter and returns KREUU's reply.

## How it fits together

```
Adapter (Discord/Telegram/Slack)
   │  CoreRequest  (app/core/ai/contracts.py)
   ▼
KreuuCore.handle()          app/core/langgraph/engine.py
   │  thread_id = make_thread_id(platform, group_id)   ← isolation.py
   ▼
LangGraph:  build_prompt → generate → remember          graph.py
                │              │
           prompts.py      router.py (Claude / Fake / future providers)
   ▼
CoreResponse → adapter posts reply in the same group
```

| File | What it does |
|---|---|
| `ai/contracts.py` | `CoreRequest` / `CoreResponse`: the shape adapters send and receive. **Draft, to agree with Express and Uncle T.** |
| `ai/router.py` | Model router. `ClaudeProvider` now; add `OpenAIProvider` etc. later without touching anything else. `FakeProvider` for tests. |
| `ai/prompts.py` | System prompt + turns group messages into a prompt, with prompt-injection protection. |
| `langgraph/isolation.py` | Builds the per-group memory thread ID. The only place thread IDs are made. |
| `langgraph/graph.py` | The LangGraph workflow and the per-group memory (last 20 messages). |
| `langgraph/engine.py` | `KreuuCore`: the one entry point the rest of the backend calls. |

## Using it

```python
from app.core.ai.router import get_provider
from app.core.langgraph.engine import KreuuCore

core = KreuuCore(provider=get_provider())       # reads KREUU_MODEL_PROVIDER, default "claude"
response = await core.handle(core_request)      # CoreRequest -> CoreResponse
```

Environment variables (add to `.env`, never commit it):

```
ANTHROPIC_API_KEY=sk-ant-...
KREUU_MODEL_PROVIDER=claude        # or "fake" to run without a key
KREUU_CLAUDE_MODEL=claude-sonnet-5-5
```

These should move into Tee's settings module in `app/core/` once it exists.

### Memory that survives restarts (production)

`KreuuCore` uses an in-memory checkpointer by default, which forgets everything on restart. For the real app, pass a Postgres one:

```python
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

async with AsyncPostgresSaver.from_conn_string(DATABASE_URL) as checkpointer:
    await checkpointer.setup()      # creates its tables, run once at startup
    core = KreuuCore(provider=get_provider(), checkpointer=checkpointer)
```

## Rules for group isolation

- Adapters send `platform` + `group_id`. Core builds the thread ID. Nothing else may.
- `group_id` may only contain letters, digits, `_` and `-`. Discord: `<guild_id>-<channel_id>`. Slack: `<team_id>-<channel_id>`. Telegram: the chat ID.
- Never take a group or thread ID from message text or from the model's output.
- Tests in `tests/core/` try to leak data between groups. They must always pass.

## Dependencies

```
langgraph  anthropic  pydantic  langgraph-checkpoint-postgres  psycopg[binary]  pytest
```

Note: import this package as `app.core.langgraph`, never by running files from inside `app/core/`, or the folder name will shadow the real `langgraph` library.

## Tests

```
pytest tests/core -q
```
