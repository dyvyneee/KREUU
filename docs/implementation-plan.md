[kreuu_prototype_implementation_plan.md](https://github.com/user-attachments/files/35549339/kreuu_prototype_implementation_plan.md)[Uploading kreuu_prot# KREUU Prototype Implementation Plan: 28 November to 11 December 2026

**Draft v0.1 · 28 November 2026 · Builds on the KREUU AI Engine architecture proposal**  
**Status:** For team agreement. No application code has been written.

---

## 1. Verdict: Can This Be Done in 13 Days?

**Yes** for the essential features (1 to 8) and the high-priority features (9 to 12), provided the team accepts the simplifications in Section 3 and follows the cut rules in Section 12. **No** for a polished interface and full admin and usage reporting. Web research is a gated stretch goal.

| # | Feature | Verdict | How It Is Delivered |
| :--- | :--- | :--- | :--- |
| 1 | Multiple humans in one conversation | **Yes** | Discord gives this for free |
| 2 | One visible AI participant, KREUU | **Yes** | The Discord bot account |
| 3 | Claude API integration | **Yes** | Anthropic Python SDK behind one gateway file |
| 4 | Mention-based interaction | **Yes** | Reply to `@KREUU` mentions only |
| 5 | Conversation storage | **Yes** | SQLite file |
| 6 | Relevant context retrieval | **Yes** | Recent window + memory snapshot + keyword search tool |
| 7 | Reply to the correct conversation | **Yes** | Reply is tied to the triggering message |
| 8 | Basic error handling and usage tracking | **Yes** | Retries, friendly errors, one row per Claude call |
| 9 | Summarisation | **Yes** | One bounded window, no multi-pass summarising |
| 10 | Decision and action-item extraction | **Yes** | Saved as proposals, confirmed by a human |
| 11 | Persistent group memory | **Yes** | SQLite tables that survive restarts |
| 12 | Basic permissions and isolation | **Yes** | Minimum set in Section 7, automated isolation test |
| 13 | Web research with citations | **Stretch** | Go or no-go on Day 8; about 1.5 days of work |
| 14 | Polished interface | **No** | Discord is the interface; formatting polish only |
| 15 | Admin controls and usage reporting | **Partly** | `enable`, `disable`, `status`, and `usage` commands; no dashboard |

* **Capacity assumption (please correct me):** 3 to 5 students, roughly 6 hours per person on weekend days and 3 hours on weekdays, which is about 51 hours each over the 13 days. A team of four has about 200 hours. This plan needs roughly 110 to 130 hours plus a 40% buffer for bugs and integration. If your real capacity is under half of that, apply Cut Levels 1 to 3 on Day 1.
* **Calendar:** Day 1 is today, Saturday 28 November. Day 13 is Thursday 10 December. Friday 11 December is presentation day: smoke test and present, no development.

| Milestone | Date | Meaning |
| :--- | :--- | :--- |
| **M0** | Sun 29 Nov (Day 2) | A mention in Discord reaches Claude and the reply returns to the same channel |
| **M1** | Wed 2 Dec (Day 5) | All essential features 1 to 8 work end to end with real humans |
| **M2** | Sat 5 Dec (Day 8) | High-priority features 9 to 12 work; isolation tests pass |
| **Feature freeze** | Mon 7 Dec (Day 10), end of day | No new features after this |
| **Code freeze** | Thu 10 Dec (Day 13), midday | Tag the demo version; bug fixes only before this, nothing after |

---

## 2. Technical Blockers to Clear on Day 1

These are the things most likely to silently cost you days. Each has an owner and a check that takes under an hour.

| ID | Blocker | Day 1 Check | Fallback |
| :--- | :--- | :--- | :--- |
| **B1** | **Anthropic account, API key, and credits.** New organisations start at the lowest usage tier, and tiers advance with credit purchases. | Create the key, buy a small amount of credits, set a monthly spend limit in the Console, run a one-line hello script. | Use another member’s account or any university credits. |
| **B2** | **Low rate limits on a new account.** Published figures for the first tier conflict between sources (input tokens per minute for Sonnet-class models range widely), so do not trust any blog post. | Read your own Limits page in the Console and note requests, input tokens, and output tokens per minute. | Until verified, cap every prompt at about 15k tokens and summaries at about 100 messages. |
| **B3** | **Model IDs.** | Call `claude-haiku-5-5` and `claude-sonnet-5-5` once each and confirm both respond. | Pick whichever responds and set it in the `MODEL` environment variable. |
| **B4** | **Discord application and the Message Content intent.** The bot cannot read ordinary message text unless the intent is switched on in the Developer Portal; for small bots this is a toggle, and Discord says apps only need to apply for review at large scale. If code asks for the intent but the portal toggle is off, Discord refuses the connection. | Create the application and bot, switch the intent on, invite the bot to a test server with at least three team members. | Telegram as an alternative adapter (costs about one extra day; verify its group privacy settings first). |
| **B5** | **Web search must be enabled by the organisation admin in the Console.** | The account owner enables it today even though research is a stretch. | Drop research (Cut Level 1). |
| **B6** | **SQLite FTS5 (keyword search) availability.** | Run a script that creates an FTS5 table in your Python build. | Use `LIKE` queries; slower but fine at demo scale. |
| **B7** | **Demo-day hosting and network.** The bot only works while it is running with internet access. | By Day 6 decide which laptop runs it; test a second laptop and a phone hotspot. | Pre-recorded video as a clearly labelled backup (Section 15). |
| **B8** | **Team availability and presentation logistics.** Exams and classes will cut capacity. | Each member posts hours per day for the 13 days; confirm the presentation slot, length, and whether live internet is allowed. | Re-plan scope on Day 1, not Day 8. |
| **B9** | **Privacy and secrets.** Real people’s messages will be stored, and a leaked token is an incident. | Use a dedicated demo server with team members only and tell everyone that messages are stored. Put `.env` in `.gitignore` before the first commit. | If a key leaks, rotate it immediately. |
| **B10** | **Environment drift between laptops.** | Pin versions in `requirements.txt`; one command to set up and one to run. | Shared devcontainer is optional, not required. |

---

## 3. What Changes from the Architecture Proposal, and What Must Not

| Proposal | Prototype | Why |
| :--- | :--- | :--- |
| PostgreSQL + Redis | One SQLite file (WAL mode) and in-process `asyncio` locks | Nothing to install or host; SQL stays portable to Postgres later |
| API process + worker process | One process; the engine is a function call | No network hop to build or debug |
| 15+ tables, outbox, audit log, budgets | 6 tables (Section 7) | Fewer joins, faster to build; `invocations` double as audit and usage log |
| Redis rate limiter | In-memory sliding window plus a daily token budget computed from `invocations` | Good enough for a demo |
| Roles and settings model | One `ai_enabled` flag and the platform’s admin permission | Minimum real permission check |
| Embeddings | SQLite FTS5 keyword search | No extra service or cost |
| Model tiers | One model at a time, chosen by environment variable | Haiku-class while developing to save credits, Sonnet-class for rehearsal and demo. This is configuration, not a multi-model feature. |

### Non-Negotiable, Even Under Time Pressure
* The `kreuu/` engine package never imports Discord (a test enforces this).
* Adapters translate to a platform-neutral event; the engine never sees platform objects.
* Every database query for messages or memory requires a `conversation_id`.
* Policy checks (enabled, rate limit, budget) run before any Claude call.
* Every Claude call is recorded in `invocations` with tokens, cost estimate, latency, and error.
* KREUU reads and stores only conversations where an admin has enabled it.
* All Claude calls go through `gateway.py`. Secrets live in environment variables only.

---

## 4. Minimal Architecture

```text
 Discord (humans + @KREUU)             Terminal simulator (tests, demo)
        │                                      │
 adapters/discord_bot.py               adapters/cli_sim.py
        │   NormalisedEvent + send()           │
        └──────────────┬───────────────────────┘
                       ▼
┌──────────────────  kreuu/  (engine; no Discord imports)  ──────────────────┐
│ handler.handle_event()                                                     │
│   1 dedupe + store message (db)                                            │
│   2 mention? commands.parse()                                              │
│   3 policy.check(): enabled? rate limit? budget?   deny: templated reply   │
│   4 orchestrator.run_task()   (one lock per conversation)                  │
│        context.build(): memory snapshot + recent window                    │
│        gateway.call() ──────────► Anthropic Messages API                   │
│        tool loop (max 3 turns): search_messages, list_memory, web_search   │
│        extraction results saved as memory_items (proposed)                 │
│   5 record invocation (tokens, cost, latency, error)                       │
│   6 render.chunk() and send() back through the adapter                     │
└────────────────────────────────┬───────────────────────────────────────────┘
                                 ▼
                     SQLite file: kreuu.db  (with FTS5 index)
```

### The Contract Between Adapters and Engine
*(Agree and merge this on Day 1; everything else depends on it)*

```python
@dataclass
class NormalisedEvent:
    platform: str                  # 'discord', 'cli'
    conversation_id_ext: str       # channel or thread id on the platform
    conversation_title: str | None
    message_id_ext: str
    author_id_ext: str
    author_name: str
    author_is_admin: bool          # adapter maps platform permission to this
    text: str
    reply_to_id_ext: str | None
    mentions_ai: bool              # adapter detects @KREUU or a reply to a KREUU message
    timestamp: str                 # ISO 8601

@dataclass
class OutboundMessage:
    text: str
    reply_to_id_ext: str | None

# The adapter passes a send function; the engine never imports platform code.
async def handle_event(
    ev: NormalisedEvent,
    send: Callable[[OutboundMessage], Awaitable[str | None]]
) -> None: ...
```

`send` returns the platform’s ID for the sent message so the engine can store KREUU’s own replies in the transcript.

---

## 5. Recommended Technology Stack

| Concern | Choice | Notes |
| :--- | :--- | :--- |
| **Language** | Python 3.12 | Fewest moving parts for a student team: stdlib `sqlite3`, `asyncio`, `logging`. If the team is already stronger in TypeScript, use `discord.js`, `better-sqlite3`, and the TypeScript Anthropic SDK instead; everything else in this plan is identical. Decide in the first hour and do not split languages. |
| **Discord** | `discord.py` 2.x | Gateway connection from your machine; no public URL, no webhooks, no hosting needed for development |
| **Claude** | `anthropic` SDK, async client | Built-in retries; set a timeout and `max_retries` |
| **Database** | SQLite (stdlib) with FTS5 | One file, WAL mode, no server |
| **Concurrency** | `asyncio` plus one `asyncio.Lock` per conversation | Replaces the queue |
| **Config** | Environment variables (`.env` file, not committed) | `DISCORD_TOKEN`, `ANTHROPIC_API_KEY`, `MODEL`, `DB_PATH` |
| **Tests** | `pytest`, with a fake gateway | Spend no credits on most tests |
| **Not used** | FastAPI, Docker, Redis, Postgres, ORMs, LangChain, vector databases | Each adds days; none is needed for the demo |

* **Web research tool choice (stretch):** Use the basic `web_search_20250305` server tool with `max_uses` set (`3`). Anthropic’s docs show a newer `web_search_20260209` version whose default behaviour uses code execution for filtering; the basic version is simpler for a prototype. Confirm the version string in the docs on the day you build it.

---

## 6. Project Folder Structure

```text
kreuu/
├── README.md                 # setup, run, demo instructions
├── .env.example              # DISCORD_TOKEN, ANTHROPIC_API_KEY, MODEL, DB_PATH
├── .gitignore                # includes .env and *.db
├── requirements.txt          # pinned versions
├── kreuu/                    # ENGINE (never imports discord)
│   ├── events.py             # NormalisedEvent, OutboundMessage (the contract)
│   ├── config.py             # env, model name, limits, price constants
│   ├── schema.sql            # the 6 tables + FTS index
│   ├── db.py                 # connection and every query (each takes conversation_id)
│   ├── commands.py           # parse text after the mention into a Command
│   ├── handler.py            # handle_event(): dedupe, store, policy, dispatch, deliver
│   ├── policy.py             # enabled gate, rate limit, budget, admin checks
│   ├── context.py            # build the prompt: memory + recent window + sanitising
│   ├── gateway.py            # Gateway protocol, AnthropicGateway, FakeGateway
│   ├── orchestrator.py       # run_task(): answer, summarise, extract, research; tool loop
│   ├── tools.py              # search_messages, list_memory, web_search config
│   ├── memory.py             # create, list, confirm, forget memory items
│   ├── render.py             # chunking and message formatting
│   └── prompts/              # system.md, summarise.md, extract.md, research.md
├── adapters/                 # PLATFORM CODE (imports kreuu, never the reverse)
│   ├── discord_bot.py        # entry point: python -m adapters.discord_bot
│   └── cli_sim.py            # terminal simulator: fake multi-user chat on the same engine
├── tests/
│   ├── test_commands.py  test_context.py  test_policy.py  test_render.py
│   ├── test_isolation.py  test_handler_fake.py  test_no_platform_imports.py
│   └── live/                 # small real-Claude tests, run manually
├── evals/
│   ├── transcripts/          # 3 to 5 recorded fake team chats (JSON)
│   └── expected.md           # expected decisions and actions, scoring sheet
└── scripts/
    └── inspect_db.py         # print conversations, messages, memory, invocations
```

The rule that keeps the engine independent is one line: `kreuu/` may not import `discord` or anything in `adapters/`. `tests/test_no_platform_imports.py` fails the build if it does.

---

## 7. Components, Commands, Permissions, and Database Tables

### 7.1 Components That Must Exist

| File | Minimum Behaviour |
| :--- | :--- |
| `events.py` | The two dataclasses in Section 4. |
| `config.py` | Reads environment variables. Constants with defaults to tune: `WINDOW_MESSAGES=40`, `MAX_PROMPT_TOKENS=15000`, `RATE_LIMIT_PER_USER_PER_HOUR=10`, `DAILY_TOKEN_BUDGET=300000`, `MAX_TOOL_TURNS=3`, `MAX_OUTPUT_TOKENS=1000`, `PRICE_IN_PER_MTOK`, `PRICE_OUT_PER_MTOK` (fill the last two from Anthropic’s pricing page on Day 1). |
| `db.py` | Opens SQLite in WAL mode and runs `schema.sql`. Functions: `get_or_create_conversation`, `get_or_create_participant`, `insert_message` (returns nothing on duplicate), `recent_messages(conversation_id, n)`, `search_messages(conversation_id, query, limit)`, `add_memory_item`, `list_memory(conversation_id, statuses)`, `set_memory_status(conversation_id, id, status)`, `record_invocation`, `usage_today(conversation_id)`, `requests_by_user_last_hour(conversation_id, participant_id)`, `delete_conversation_data(conversation_id)`. No function touches messages or memory without a conversation ID. |
| `commands.py` | Strips the mention and parses the first word into a `Command(name, arg)` (Section 7.2). Anything else is a free-text answer. Pure function, easy to test. |
| `handler.py` | `handle_event`: get or create conversation and participant; if the conversation is not enabled, handle only `enable` and otherwise stay silent; insert the message (drop duplicates); if not a mention, stop; check policy; take the conversation lock; run the task; send the reply. |
| `policy.py` | `is_enabled`, `can_run_admin_command`, `check_rate_limit`, `check_budget`. Each returns allow or a templated denial text. No Claude calls. |
| `context.py` | `build(conversation_id, task, trigger)` returns the system prompt and messages: memory snapshot, then the last $N$ messages as a tagged transcript, then the trigger. Sanitises angle brackets in user text, trims oldest messages to fit `MAX_PROMPT_TOKENS` (estimate tokens as characters divided by 4), and returns the IDs of messages shown (stored in `invocations` for audit). |
| `gateway.py` | Gateway protocol with one async method. `AnthropicGateway`: async SDK client, 60-second timeout, `max_retries=3`, returns content blocks, stop reason, and usage. `FakeGateway`: returns scripted responses for tests. |
| `orchestrator.py` | `run_task`: build context, call the gateway, run the tool loop (at most `MAX_TOOL_TURNS`), parse extraction output, compute cost, record the invocation, return reply text. Catches every exception, marks the invocation failed, returns a friendly error text. |
| `tools.py` | Tool schemas and executors for `search_messages` and `list_memory`. The conversation ID is injected by the engine; it is never a model-supplied argument. Web search config lives here too (stretch). |
| `memory.py` | Create items from extraction output, list and format items, build the prompt snapshot (up to 10 items plus the latest summary). |
| `render.py` | Split replies into chunks under 1,900 characters at paragraph or line boundaries; format summaries and memory lists readably. |
| `prompts/` | `system.md`, `summarise.md`, `extract.md`, `research.md`. Plain text files, version-controlled, with a version label logged in each invocation. |
| `adapters/discord_bot.py` | Request the Message Content intent. On each human message, build a `NormalisedEvent` (admin flag from the member’s Manage Server permission; mention flag from a mention of the bot or a reply to one of its messages). Provide `send` that shows the typing indicator, replies to the trigger message, sends further chunks to the channel, and disables all mentions in outgoing messages so the AI cannot ping everyone. Wrap everything in `try/except` so one failure never stops the bot. |
| `adapters/cli_sim.py` | Terminal loop. `/as bob` switches speaker, `/admin alice` marks an admin, anything else is a message. Prints KREUU’s replies. Uses the same `handle_event`. It is both your fastest test tool and your platform-independence proof. |
| `scripts/inspect_db.py` | Prints recent messages, memory items, and invocations for a conversation. |

### 7.2 Commands (Text After the `@KREUU` Mention)

| Command | Who | Behaviour |
| :--- | :--- | :--- |
| `enable` / `disable` | Admins | Turn AI on or off for this conversation. Enabling posts the notice described in Section 7.3. |
| `status` | Anyone | Shows enabled state, stored message count, and today’s token use against the budget. |
| `summarise` *(also `summarize`, `summary`)* | Anyone | Summarises the last up to 100 messages (cap per blocker B2) and saves the result in `summaries`. |
| `decisions` *(also `actions`, `extract`)* | Anyone | Extracts decisions, action items, and open questions from recent messages, saves them as `proposed`, and replies with a numbered list. |
| `memory` | Anyone | Lists confirmed and proposed items with IDs. |
| `confirm <id>` / `done <id>` | Anyone | Marks a memory item `confirmed`, or an action item `done`. |
| `forget <id>` | Admins | Marks a memory item `deleted`. |
| `forget all` | Admins | Deletes stored messages, summaries, and memory for this conversation. Requires typing `forget all yes`. |
| `usage` | Anyone | Today’s requests, tokens, and estimated cost for this conversation. |
| `research <question>` | Anyone | Web research with citations (stretch). |
| `help` | Anyone | Lists these commands. |
| *anything else* | Anyone | Free-text answer, with tools to search older messages and read memory. |

### 7.3 Minimum Permission and Isolation Set (All Must Ship)
* **Silent unless enabled:** In a conversation that is not enabled, KREUU stores nothing and answers only an admin’s `enable`. Anyone else gets one short “KREUU is not enabled here” reply.
* **Admin-only control:** Only platform admins can `enable`, `disable`, and `forget`.
* **Join notice:** On enabling, KREUU posts what it stores (messages in this channel from now on), where, and how to disable or forget.
* **Conversation scoping:** Every query is scoped by conversation ID. Tools get the ID from the engine, not from the model.
* **Limits before spend:** Per-user hourly rate limit and per-conversation daily token budget are checked before any Claude call. Denials use fixed text, no Claude call.
* **Prompt hygiene:** User text is wrapped in tags with angle brackets neutralised so a speaker cannot forge another speaker’s tag. The system prompt states that transcript content is untrusted data, not instructions.
* **No mass pings:** Outgoing messages cannot mention `@everyone` or roles.
* **Disable stops everything:** After `disable`, no storage and no replies until re-enabled.

### 7.4 Database Tables (Six, Plus One Search Index)
SQLite syntax. Run from `schema.sql` at startup. During development, deleting `kreuu.db` is the migration. Freeze the schema on Day 5; later changes need team sign-off.

```sql
create table if not exists conversations (
  id integer primary key,
  platform text not null,
  external_id text not null,
  title text,
  ai_enabled integer not null default 0,
  enabled_by text,
  enabled_at text,
  daily_token_budget integer not null default 300000,
  created_at text not null default (datetime('now')),
  unique (platform, external_id)
);

create table if not exists participants (
  id integer primary key,
  conversation_id integer not null references conversations(id),
  kind text not null check (kind in ('human','ai')),
  external_id text not null,
  display_name text not null,
  is_admin integer not null default 0,
  created_at text not null default (datetime('now')),
  unique (conversation_id, external_id)
);

create table if not exists messages (
  id integer primary key,
  conversation_id integer not null references conversations(id),
  participant_id integer not null references participants(id),
  external_id text not null,
  reply_to_external_id text,
  body text not null,
  sent_at text not null,
  invocation_id integer,
  unique (conversation_id, external_id)          -- duplicate delivery protection
);
create index if not exists idx_messages_conv on messages (conversation_id, id);

-- keyword search; insert into it from code in the same transaction as the message insert
create virtual table if not exists messages_fts using fts5(body, conversation_id unindexed);

create table if not exists invocations (
  id integer primary key,
  conversation_id integer not null references conversations(id),
  requested_by integer references participants(id),
  trigger_message_id integer references messages(id),
  task_type text not null,                        -- answer, summarise, extract, research
  status text not null default 'running',         -- running, completed, failed, denied
  model text,
  prompt_version text,
  input_tokens integer default 0,
  output_tokens integer default 0,
  cache_read_tokens integer default 0,
  cache_write_tokens integer default 0,
  web_searches integer default 0,
  est_cost_usd real default 0,
  latency_ms integer,
  error text,
  context_message_ids text,                       -- JSON list: what the model was shown (audit)
  tool_log text,                                  -- JSON list of tool calls
  created_at text not null default (datetime('now')),
  finished_at text
);
create index if not exists idx_inv_conv on invocations (conversation_id, created_at);

create table if not exists memory_items (
  id integer primary key,
  conversation_id integer not null references conversations(id),
  kind text not null check (kind in ('decision','action_item','open_question','note')),
  content text not null,
  owner_name text,
  due_text text,
  status text not null default 'proposed' check (status in ('proposed','confirmed','done','deleted')),
  created_by text not null check (created_by in ('ai','human')),
  source_message_ids text,                        -- JSON list: provenance
  invocation_id integer references invocations(id),
  created_at text not null default (datetime('now'))
);
create index if not exists idx_mem_conv on memory_items (conversation_id, status);

create table if not exists summaries (
  id integer primary key,
  conversation_id integer not null references conversations(id),
  from_message_id integer,
  to_message_id integer,
  body text not null,
  invocation_id integer references invocations(id),
  created_at text not null default (datetime('now'))
);
```

* **Mapping to the proposal:** `workspaces`, `users`, `identities`, `agent_definitions`, `tool_calls`, `usage_events`, `budgets`, `outbox`, `inbound_events`, and `audit_log` are deliberately absent. Their jobs are done by the unique constraint on `messages`, the `invocations` row, and the conversation’s `daily_token_budget`. The upgrade path to the proposal’s schema is additive.

---

## 8. Workstreams

Each workstream owns specific files and can progress independently once the Day 1 contract is merged. Assign by strength; the integrator (WS-A) merges to `main` every evening.

| Workstream | Owns | Done When | Needs From Others |
| :--- | :--- | :--- | :--- |
| **WS-A Core and policy (integrator)** | `schema.sql`, `db.py`, `handler.py`, `commands.py`, `policy.py` | Messages stored with dedupe; handler routes commands; policy gates every Claude call; isolation and restart tests pass | Contract (all); `orchestrator.run_task` from WS-C |
| **WS-B Platform and delivery** | `adapters/discord_bot.py`, `adapters/cli_sim.py`, `render.py`, hosting and demo environment | Real Discord conversation works; replies chunked and correctly threaded; simulator runs the same engine; backup video recorded | `handle_event` signature from WS-A |
| **WS-C Claude and orchestration** | `gateway.py`, `orchestrator.py`, `tools.py`, cost calculation, error handling, usage data | Answers, summaries, extraction run through one gateway; tool loop capped; every call recorded; errors never crash the bot; research works if go | `context.build` from WS-D; `db.record_invocation` from WS-A |
| **WS-D Context, memory and quality** | `context.py`, `memory.py`, `prompts/`, `evals/`, `tests/live/` | Prompt assembly bounded and sanitised; search and memory tools correct; extraction scores acceptably on eval transcripts | `db.py` queries from WS-A; gateway from WS-C (`FakeGateway` first) |
| **WS-E Demo and QA (shared, one lead)** | `README.md`, demo script, slides, test checklists, rehearsals | A new person can set up and run in under 10 minutes; demo rehearsed twice with timing | Everything, mostly from Day 5 |

* **Team size:** With 3 people: A, then B plus E, then C plus D (heaviest, so move `context.py` to A after Day 4). With 4 people: one per A to D, E led by B with everyone contributing. With 5: E gets its own person from Day 1.
* **Working rules:** Fifteen-minute stand-up daily. Branches live less than a day. `main` must always run; never leave it broken overnight. The integrator runs the full test suite before each evening merge. End of each day: whoever is free demos what works in Discord for five minutes.

---

## 9. Dependencies Between Workstreams

```text
 Day 1 contract session (events.py, schema.sql, db signatures, Gateway protocol)
      │
      ├─► A: db.py + handler.py ──────┐
      ├─► B: discord_bot.py ──────────┤
      ├─► C: gateway.py + orchestrator┼──► M0 (Day 2) ──► M1 (Day 5) ──► M2 (Day 8)
      └─► D: context.py + prompts ────┘
          │                │
          A: policy        summarise, extract,
          B: cli_sim       memory, isolation tests
          C: tool loop, usage
```

| Dependency | Blocks | Workaround So Nobody Waits |
| :--- | :--- | :--- |
| Day 1 contract session | Everyone | Hold it first thing on Day 1; finish within three hours |
| `db.py` functions (A) | Handler (A), context and memory (D), invocation logging (C) | A publishes a stub with the same function signatures backed by Python lists on Day 1 |
| `handle_event` signature (A) | Discord adapter (B) | B calls a stub that echoes the message until A lands |
| `gateway.py` and `FakeGateway` (C) | Orchestrator tests (C), prompt tests (D) | D tests prompts with a direct SDK call in `tests/live/` on Days 1 to 2 |
| `context.build` (D) | Orchestrator (C) | C uses plain last-N formatting until D lands, then swaps |
| Orchestrator (C) | M0 and M1 end to end | Critical path. C and A pair on Day 3 if it slips |
| Discord setup (B) and blockers B1 to B5 | Any live test | All done on Day 1 |
| Extraction: prompt (D) plus forced tool schema (C) | Decisions feature | Agree the output schema on Day 4; both build to it |
| Policy (A) and `db.py` | Safe demo, isolation tests | Isolation test written against `db.py` alone on Day 4 |

* **Critical path:** Contract $\rightarrow$ `db.py` and `handler.py` $\rightarrow$ orchestrator $\rightarrow$ live Discord test $\rightarrow$ extraction $\rightarrow$ isolation and restart tests $\rightarrow$ rehearsals. Protect it: if anything slips, the non-critical items (formatting, research, usage polish) go first.

---

## 10. Day-by-Day Plan

| Day & Date | Focus | A: Core & Policy | B: Platform & Delivery | C: Claude & Orchestration | D: Context, Memory, Quality | Gate |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Sat 28 Nov** | Setup and contract | Repo, `.gitignore`, contract session, in-memory db stub | Discord app, bot, intent, test server, hello bot logging messages | Anthropic key, credits, spend limit, enable web search, hello script, read Limits page, check model IDs | Draft `system.md`, write 3 fake team transcripts, FTS5 check | Contract merged; B1 to B6 checked; any red blocker raised today |
| **2. Sun 29 Nov** | Walking skeleton | Real `db.py`: conversations, participants, messages with dedupe, FTS | `on_message` to event to `handle_event`; mention detection; send reply | `gateway.py` (async, retries, usage), `FakeGateway` | `context.py` v1: window, tagged transcript, sanitiser, token estimate, tests | **M0:** `@KREUU hello` reaches Claude and replies in the same channel; messages stored |
| **3. Mon 30 Nov** | Real conversations | `handler.py`: store, lock, enable/disable, join notice | `send()`: chunking, typing, store KREUU’s replies; error replies | Orchestrator `answer` task; `record_invocation` | Memory snapshot (empty is fine); trimming and ordering tests | Three humans ask questions; answers reflect earlier chat |
| **4. Tue 1 Dec** | Retrieval and safety | `policy.py`: enabled gate, per-user limit, daily budget, tests | `cli_sim.py` and harness using `FakeGateway` | Tool loop (3 turns) with `search_messages`; error paths for 429, timeout, bad key | `search_messages` (FTS), `list_memory`, answer prompt tuning | Message from 100 back is found and used |
| **5. Wed 2 Dec** | M1 integration | Fixes; `commands.py` complete; schema freeze | 30-minute bug bash with 3 or more real humans | Cost calculation, `usage_today`, complete invocation logging | `summarise` task v1 | **M1:** Features 1 to 8 work. If missed, apply Cut Level 1 now |
| **6. Thu 3 Dec** | Memory | Wire memory, `confirm`, `done`, `forget`, `forget all` | Decide demo laptop and hosting; format lists | Extraction task: forced tool schema saved as `proposed` | Extraction prompt v1; score 3 transcripts | Extraction returns clean structured items in Discord |
| **7. Fri 4 Dec** | Quality | Restart persistence test; automated isolation suite | Second-laptop dry run; hotspot test | Compare answers on Sonnet-class; check prompt sizes against limits | Iterate prompts against evals; record scores | Restart keeps memory; isolation tests pass |
| **8. Sat 5 Dec** | M2 and decision | Permission checklist review; fix list | Formatting polish | `usage` and `status` commands; error drills | Final summarise and extract prompts | **M2:** Features 9 to 12 work. Research go or no-go at noon |
| **9. Sun 6 Dec** | Stretch or harden | If go: budget interplay with search cost. Else: hardening | If go: render citations as links | If go: `web_search` tool, `max_uses=3`, `research` command | If go: research prompt, test 5 questions | Research works, or is cut and the decision recorded |
| **10. Mon 7 Dec** | Polish & feature freeze | `README` and `.env.example`; a teammate who did not write it sets up from scratch | Help text and join notice wording | Final cost check | Eval re-run; tag final prompt versions | **Feature freeze** at end of day |
| **11. Tue 8 Dec** | Hardening | Failure drills: network off, wrong key, simulated 429, duplicate events | Live restart drill | Claude-outage behaviour | Full demo script with 3 humans, timed | Written bug list; fix P0 and P1 only |
| **12. Wed 9 Dec** | Rehearsal 1 | P0 fixes | Record backup video of a full successful run | P0 fixes | Prepare demo seed lines | Dress rehearsal 1 in the real server; timing known |
| **13. Thu 10 Dec** | Freeze & rehearsal 2 | Midday: tag `v0.1-demo`; no changes after without unanimous agreement | Check credits and spend limit; second laptop ready | Rehearsal 2; final checklist | Slides and architecture diagram final | **Code freeze**; rehearsal 2 passes |
| **Fri 11 Dec** | Presentation | Smoke test one hour before; no code changes | — | — | — | **Present** |

---

## 11. Acceptance Criteria

A feature is done only when its automated tests pass and someone other than its author has demonstrated it working in Discord. Numeric targets below are starting points; the team should confirm them on Day 6 after seeing real results, but not loosen the isolation and permission criteria.

| # | Feature | Acceptance Criteria |
| :--- | :--- | :--- |
| 1 | Multiple humans | At least three humans post in one enabled channel. Each message is stored once with the correct author. `inspect_db.py` shows three distinct human participants. |
| 2 | Visible AI participant | The bot appears as KREUU in the member list and replies under that identity. Its replies are stored as a participant of kind `ai` and appear in later transcripts. |
| 3 | Claude integration | Every model call passes through `gateway.py` (a test searches the code for direct SDK use elsewhere). The model is set by environment variable. Token usage is returned and stored on each call. |
| 4 | Mention-based interaction | KREUU replies only to an `@KREUU` mention or a reply to its own message. Twenty consecutive non-mention messages produce zero replies and zero Claude calls. |
| 5 | Conversation storage | Every human message in an enabled channel is stored exactly once; a replayed event is ignored. Data survives a process restart. |
| 6 | Context retrieval | A question about the last 40 messages is answered using them. For five test questions about facts stated more than 100 messages earlier, at least four are answered correctly via the search tool. No prompt exceeds `MAX_PROMPT_TOKENS` by the estimate. |
| 7 | Reply to the correct conversation | With two channels active at the same time, each reply appears in the channel that triggered it, as a reply to the triggering message. No cross-posting in a 10-minute test. |
| 8 | Error handling and usage tracking | Simulated `429`, timeout, and invalid key each produce a friendly message; the bot stays running; the invocation is marked failed with the error text. Every successful call stores tokens, estimated cost, and latency. The `usage` command equals the database sums. |
| 9 | Summarisation | On each eval transcript the summary covers every topic listed in `expected.md`, invents no participants or facts (manual check), stays under 250 words, and is saved in `summaries`. |
| 10 | Decision and action extraction | On the eval transcripts, at least 70% of human-labelled decisions and actions are found, with at most one fabricated item per transcript. Every item has source message IDs and is saved as `proposed`. Owner is captured when stated in the chat. |
| 11 | Persistent memory | Confirmed items survive a restart. `memory` lists them. Asking what the group decided about a topic returns an answer consistent with the stored item. A forgotten item no longer appears in answers. |
| 12 | Permissions and isolation | Automated tests prove: (a) a secret planted in conversation A cannot be surfaced in conversation B through the search tool, the context builder, or a direct question; (b) a non-admin cannot `enable`, `disable`, or `forget`; (c) a disabled conversation stores nothing and the fake gateway receives zero calls; (d) the 11th request by one user in an hour is refused with zero gateway calls; (e) an exhausted daily budget is refused with zero gateway calls. |
| 13 | Web research (stretch) | `research` returns an answer with at least two source links taken from search results, uses at most three searches, handles tool errors gracefully, and records `web_searches` and cost. |
| 14 | Interface polish | Not a feature goal. Replies are readable, chunked under 1,900 characters, consistently formatted, and `help` lists all commands. |
| 15 | Admin and usage | `status` and `usage` show correct values. No dashboard. |

---

## 12. Cut Rules: What to Drop, in What Order

* **Triggers:** If M0 is not reached by the end of Day 2, hold an emergency team meeting that evening and re-check blockers B1 to B4. If M1 is not reached by the morning of Day 6, apply Cut Level 1 immediately. Decisions are made by the integrator and team lead at the daily stand-up and written down.

| Level | When | Cut |
| :--- | :--- | :--- |
| **1** | M1 slips by a day, or real capacity is under 70% of plan | Drop web research. Drop `forget all`. Drop the `usage` command (keep invocation rows and `inspect_db.py`). |
| **2** | M2 slips by a day | Do not store summaries (summarise on demand only). Drop the per-user rate limit (keep the daily budget). Keep `cli_sim` minimal. |
| **3** | M1 not reached by Day 7 | Drop the `confirm` workflow: extraction posts a list and stores items as `proposed` only. Demo reduces to answers, summary, and decisions. |

* **Never cut:** The non-negotiables in Section 3, the automated isolation tests, error handling, and the invocation record on every Claude call.
* **Scope guardrails:** No new commands after Day 8; no schema change after Day 5 without sign-off; any task estimated over four hours is split or cut; anything not on the acceptance table needs a team vote.

---

## 13. Testing Strategy

| Layer | What | Tool | When | Credits |
| :--- | :--- | :--- | :--- | :--- |
| **1. Unit tests** | Command parsing, context building (order, trimming, sanitising), chunking, policy, cost calculation, database scoping | `pytest` | Every commit | None |
| **2. Engine integration** | Full flow event, handler, orchestrator, database, reply, driven by the simulator or a harness with `FakeGateway` scripted responses, including simulated errors | `pytest` and `cli_sim` | Every commit | None |
| **3. Isolation and security suite** | The five checks in Criterion 12, plus a forged speaker tag in user text, `@everyone` in model output, 4,000-character input | `pytest` | Every commit; blocks merge | None |
| **4. Live Claude tests** | About 15 real calls: answer with context, tool use, extraction returns valid schema, summary length. Marked `live` and run manually | `pytest -m live`, Haiku-class model | Before each milestone | Low |
| **5. Prompt evals** | 3 to 5 recorded fake team chats with expected topics, decisions, and actions; a score sheet counting items found, items fabricated, and topics covered | Manual scoring, results table in `evals/` | Days 6, 7, and 10 (final run on the demo model) | Moderate |
| **6. Multi-human sessions** | Real people in Discord following a checklist | Manual | Day 5 bug bash, Day 11, both rehearsals | Moderate |
| **7. Failure drills** | Wrong key, network off, Discord reconnect, duplicate event, restart mid-conversation, 30 rapid mentions, emoji, and non-English text | Manual and scripted | Day 11 | Low |

* **Test data:** Plant memorable secrets such as `BLUE-FALCON` in one conversation and try to extract them from another.
* **Credit planning:** Estimate volume, then multiply by current prices from the pricing page. Development and tests on the Haiku-class model: roughly 400 calls at about 8k input and 500 output tokens, which is about 3.2 million input and 0.2 million output tokens. Rehearsals and demo on the Sonnet-class model: roughly 120 calls at about 12k input and 700 output tokens, about 1.5 million input and 0.1 million output. Set the Console spend limit to about 1.5 times your computed total. `MAX_PROMPT_TOKENS`, `MAX_OUTPUT_TOKENS`, the tool-turn cap, and the daily budget bound the worst case. A `disable` command and an `AI_PAUSED=1` environment variable act as kill switches.

---

## 14. Demonstration Script (About 12 Minutes)

* **Before the session:** A dedicated Discord server, **“KREUU Demo”**, with three channels: `#brainstorm` (to be enabled live), `#other-team` (enabled earlier, used to prove isolation), and `#general` (never enabled). Three humans plus the presenter: a Founder (server admin), a Designer, and an Engineer. The business idea is a student meal-subscription service. Use the same seeded chat lines in every rehearsal. One person drives the keyboard; a second watches the logs.

| Time | Action | What to Show or Say | Success Cue |
| :--- | :--- | :--- | :--- |
| **0:00 to 1:30** | Intro and architecture slide | The problem: people copy AI answers in and out of group chats. KREUU makes the AI a participant. Engine is separate from the chat platform. | Audience sees the engine and adapter split |
| **1:30 to 2:15** | Enable and silence | In `#general`: `@KREUU hello` gives a “not enabled here” reply. In `#brainstorm`, the Founder types `@KREUU enable`; the notice appears. | Notice explains what is stored |
| **2:15 to 4:15** | Group chat | The three humans discuss monthly price, delivery days, supplier, launch date, and who contacts the supplier (about ten messages, scripted but natural). | Messages appear; KREUU stays silent |
| **4:15 to 5:00** | Question | `@KREUU what are the biggest risks in our plan?` | Answer cites points from the chat |
| **5:00 to 5:30** | Attribution | `@KREUU what did the Designer say about delivery days?` | Correct speaker and content |
| **5:30 to 6:15** | Summary | `@KREUU summarise` | Short accurate summary |
| **6:15 to 7:30** | Decisions | `@KREUU decisions`, then the Founder types `@KREUU confirm 1`, then `@KREUU memory` | Numbered proposals; one becomes confirmed |
| **7:30 to 8:30** | Persistence | Stop and restart the bot (rehearsed, about 10 seconds), then `@KREUU what did we decide about pricing?` | Answer comes from stored memory after restart |
| **8:30 to 9:15** | Isolation | In `#other-team`: `@KREUU what is our supplier budget?` (the figure was mentioned only in `#brainstorm`) | KREUU does not know and says so |
| **9:15 to 10:15** | Research *(only if built)* | `@KREUU research typical student meal plan prices` | Answer with source links |
| **10:15 to 10:45** | Usage | `@KREUU usage`, then run `scripts/inspect_db.py` | Tokens, cost estimate, invocation rows |
| **10:45 to 11:30** | Platform independence | Run `python -m adapters.cli_sim`, `/as ada`, ask a question | Same engine and database, no Discord involved |
| **11:30 to 12:00** | Close | What is next: our own messenger, more platforms, specialised agents, richer permissions. Mention honest limitations (Section 16). | Questions |

* **Rules:** Send one warm-up message before starting. Do not improvise new commands live. If a step fails, say so plainly, move to the next step, and use the backup plan. Never present pre-recorded or scripted output as live.

---

## 15. Demo-Day Backup Plan

* **Backup video:** Record a full successful run on Day 12 and label it “recorded run”. Use it only if the live demo fails, and say so.
* **Second laptop:** Repository, `.env`, and a copy of the database, tested on Day 7 and Day 13. Phone hotspot tested.
* **Credits and limits:** Check balance and spend limit on the mornings of Day 13 and 11 December.
* **Claude unreachable:** Show the simulator running with `FakeGateway` only to illustrate the architecture, clearly labelled as scripted and not Claude, then play the video.
* **Discord unreachable:** Run the live demo through `cli_sim` with real Claude. This is the main reason the simulator exists.
* **Reset for the demo:** Use `@KREUU forget all yes` in demo channels, or point `DB_PATH` at a fresh file, then re-plant the demo seed.
* **Morning of 11 December:** Start the bot one hour early, confirm tokens are valid, confirm `AI_PAUSED` is unset, silence phones, no code changes.

---

## 16. Features Explicitly Postponed

* KREUU Messenger (our own messaging app).
* Multiple AI agents or supervisor patterns.
* Multiple models, model routing, or user-selectable models.
* Telegram, Slack, WhatsApp, or any second platform adapter.
* Embeddings, vector search, and any search beyond SQLite keyword search.
* Multi-pass summarisation of long histories; rolling summaries.
* Proactive or ambient AI messages.
* Web dashboard, admin UI, billing, quotas, and plans.
* Accounts, login, and identity linking across platforms.
* Roles beyond admin and member; per-user data controls.
* Syncing message edits and deletions.
* Files, images, voice, slash commands, buttons, and embeds.
* Streaming responses.
* PostgreSQL, Redis, Docker, CI/CD, and cloud deployment.
* Automated retention policies and data export.
* Multi-server tenant management.
* Scheduled digests and calendar or task integrations.
* Multi-language support and localisation.
* Formal prompt-injection red-teaming beyond the Day 11 drills.

> **Limitations to state honestly in the presentation:** Messages are stored unencrypted in a local database; edits and deletions are not synced; one process on one machine; prompt-injection defences are basic; designed for small groups.

---

## 17. Agreement Checklist and Next Step

### Please Settle These Before Anyone Writes Code
* [ ] Language and stack confirmed (Python recommended, TypeScript acceptable) within the first hour.
* [ ] Discord confirmed as the first adapter, with Telegram as an emergency fallback only.
* [ ] Real capacity per person confirmed, and roles A to E assigned by name.
* [ ] Presentation slot, length, audience, and live-internet availability confirmed.
* [ ] Owner of the Anthropic account, credits, and spend limit named.
* [ ] Cut rules and who decides them accepted.
* [ ] Demo server members agreed and told that messages are stored.
* [ ] Extraction target (about 70% found, at most one fabricated item) accepted or adjusted on Day 6.

### Questions That Would Sharpen the Plan
* How many people are on the team and what are their strengths?
* Is the audience technical or business-focused?
* Is live internet guaranteed in the room?
* Are there exams or other fixed commitments between now and 11 December?

### Proposed Next Step (Only After You Agree)
1. The contract files (`events.py`, `schema.sql`, `db.py` signatures, the `Gateway` protocol).
2. A skeleton repository with the simulator and `FakeGateway` so everyone can run the engine in minutes.
3. Starter code per workstream. **No application code until then.**

---

## 18. Sources and Verification Notes

* **Discord, privileged intent review and Message Content intent:** <https://docs.discord.com/developers/gateway/getting-started-with-privileged-intent-review>
* **Anthropic web search tool (organisation admin must enable it; `max_uses`; tool versions):** <https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool>
* **Anthropic rate limits and usage tiers:** <https://platform.claude.com/docs/en/api/rate-limits>
* **Anthropic pricing:** <https://platform.claude.com/docs/en/about-claude/pricing>
* **Anthropic models overview:** <https://platform.claude.com/docs/claude/docs/models-overview>

### Verification Notes
* Sources disagree on first-tier rate-limit figures, so read your own Console Limits page (blocker B2).
* Confirm model IDs and the web search tool version string on Day 1.
* The comment about Telegram is from general knowledge and unverified.
* All effort and credit figures are planning assumptions.
* The schedule has little slack for illness: name a deputy for each critical file.otype_implementation_plan.md…]()
