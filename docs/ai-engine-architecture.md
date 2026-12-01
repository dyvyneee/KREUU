[kreuu_ai_engine_architecture_and_technical_proposal.md](https://github.com/user-attachments/files/35549305/kreuu_ai_engine_architecture_and_technical_proposal.md)[Uploading kreuu# KREUU AI Engine: Architecture and Technical Proposal

**Draft v0.1 · 28 November 2026 · Prepared for the KREUU development team**  
**Status:** Proposal for review. Nothing has been built.

---

## 1. Executive Summary

KREUU’s AI engine should be one platform-independent backend service (**“KREUU Core”**) that speaks only in its own canonical events and objects. Discord, the future KREUU Messenger, and any later connector are thin adapters: they translate native messages into those objects and render responses back out. Claude is reached through the Anthropic Messages API, wrapped in a single internal gateway module.

### Core Recommendations
* **Modular monolith, not microservices:** One codebase, two processes (API and worker), PostgreSQL and Redis. Module boundaries are enforced in code so they can be split out later.
* **One visible AI participant, one orchestrator loop:** “Agents” are configuration records (system prompt, model tier, tool allowlist, limits), not separate services. This gives a multi-agent foundation without multi-agent complexity.
* **No agent framework in the MVP:** A plain tool-use loop on the official Anthropic SDK is small, debuggable, and easy to meter.
* **Context is assembled, not dumped:** Stable instructions, group memory, and a recent-message window go into the prompt; Claude pulls older messages through tools when it needs them.
* **Group memory is a real database with provenance:** Decisions, action items, open questions, and summaries are rows linked to the messages they came from, proposed by the AI and confirmable by humans.
* **Permissions are enforced in code, not in prompts:** Retrieval functions filter by conversation and policy before anything reaches the model.
* **Cost controls are designed in from day one:** Mention-only triggering, per-user and per-group budgets, capped tool loops, prompt caching, and a cheaper model for light tasks.
* **Settle the privacy posture before writing code:** Whether KREUU reads every message or only what is mentioned, and whether Messenger will promise end-to-end encryption, shapes the entire design (Section 14).

---

## 2. Assumptions

* A small team (2 to 4 engineers) comfortable with TypeScript or Python, targeting a first demo in roughly 6 to 8 weeks.
* Discord is the first external platform, as in the product brief.
* KREUU uses its own Anthropic API account and key. End users never supply keys (bring-your-own-key can come later).
* MVP groups are small (under about 50 humans) and text-only. No voice, image, or file analysis in v1.
* The engine stores conversation messages itself and treats that store as the system of record for AI context, rather than re-reading platform history on every call. It is faster, cheaper, and platform-independent.
* English-first. Claude handles other languages, but prompts, templates, and evaluations are English in v1.
* KREUU Messenger does not exist yet, so Core defines the contract and Messenger later becomes “just another adapter”.
* The AI sees only conversations it has been explicitly added to, and only from the moment it was added unless an admin grants more.

---

## 3. Proposed System Architecture

```text
 EXTERNAL / CLIENT SIDE                      KREUU CORE (platform-independent)
┌────────────────┐  native events  ┌─────────────────────────────────────────┐
│ Discord adapter│ ──────────────▶ │ 1. Message Handler                      │
│ (later: Slack, │                 │    normalise, dedupe, store,            │
│ Telegram, ...) │                 │    detect trigger, enqueue              │
├────────────────┤                 └───────────────┬─────────────────────────┘
│ KREUU Messenger│                                 ▼  job queue (Redis)
│ (later)        │                 ┌─────────────────────────────────────────┐
└───────▲────────┘                 │ 2. Orchestrator (Agent/Task Manager)    │
        │                          │    policy → budget → task → agent       │
        │                          └──┬───────────┬──────────────┬───────────┘
        │                             ▼           ▼              ▼
        │                      Context Manager  Group Memory  Tool Manager
        │                             └───────────┼──────────────┘
        │                                         ▼
        │                          ┌──────────────────────────┐  HTTPS  ┌───────────┐
        │                          │ 3. AI Gateway            │ ──────▶ │ Anthropic │
        │                          │ model tier, caching,     │ ◀────── │ Claude API│
        │                          │ retries, usage logging   │         └───────────┘
        │                          └────────────┬─────────────┘
        │   rendered, chunked reply             ▼
        └─────────────────────── 4. Response Manager (outbox + per-platform renderers)

Cross-cutting: Permissions and Policy · Usage and Budgets · Audit log · Observability
Storage: PostgreSQL (messages, memory, config, usage) · Redis (queues, rate limits, locks)
```

### Design Principles
* **One canonical model:** Core only knows `Workspace`, `Conversation`, `Participant` (human or AI), `Message`, `Invocation`, and `MemoryItem`. It never imports a Discord type.
* **Adapters are dumb:** They authenticate with the platform, translate, deliver, and report errors. No AI logic, no business rules.
* **Every AI call is a recorded `Invocation`:** Includes inputs, tool calls, token usage, cost estimate, latency, and outcome. This is your debugging, billing, and audit trail.
* **Policy before model:** Permission, rate-limit, and budget checks run before any tokens are spent.
* **Idempotent everywhere:** Platforms redeliver events and networks fail. Dedupe on ingest and on outbound delivery.

---

## 4. Data Flow: From a Group Message to Claude and Back

**Example:** Someone types `@KREUU what did we decide about pricing?` in a Discord channel.

1. **Adapter receives the event** (for Discord, a gateway message event). It maps it to a `NormalisedMessage`: platform, platform message ID, channel ID, author ID, text, reply-to, mentions, timestamp.
2. **Message Handler ingests it.** It dedupes on `(platform, platform message ID)`, resolves or creates the conversation and participant, and stores the message if the conversation’s policy allows storage.
3. **Trigger detection.** Is KREUU mentioned, replied to, or invoked by command? If not, stop. No model call is made for ordinary chatter.
4. **Policy gate.** Is AI enabled here? May this sender invoke it? Is the sender or group over its rate limit or budget? If denied, send a short templated message (no LLM) or stay silent.
5. **Enqueue.** Create an `ai_invocations` row (`status: queued`) and push a job. The adapter shows a typing indicator.
6. **Worker picks up the job** and takes a per-conversation lock so only one invocation runs per conversation at a time.
7. **Orchestrator selects the task and agent.** A command maps to a fixed task; otherwise the general KREUU agent runs. The tool allowlist is the agent’s tools intersected with the conversation’s policy.
8. **Context Manager builds the prompt** within a token budget: system prompt, group rules, memory snapshot, recent window, trigger message.
9. **AI Gateway calls Claude.** If Claude requests a client tool (for example `search_messages`), the Tool Manager runs it with permission checks and returns the result. Server-side tools such as web search run on Anthropic’s side. The loop repeats up to a hard turn limit.
10. **Final answer** (with citations if research was used) becomes a platform-neutral `Response`. Token usage, cache hits, search count, and estimated cost are recorded.
11. **Post-processing.** Any memory proposals are saved as `proposed`. The AI’s reply is stored as a `Message` from the KREUU participant. The Response Manager renders it for the target platform (chunking, markdown dialect) and writes it to the outbox.
12. **Adapter delivers the message**, marks it delivered, and retries with backoff on failure. The invocation is marked completed with latency.

* **Failure paths:** Claude `429` or `5xx`: retry with backoff, then post a friendly “try again” message. Budget exceeded: templated notice. Tool failure: the error is returned to Claude as a tool result so it can recover. Delivery failure: the outbox retries.
* **Latency expectations (planning assumptions):** A simple answer takes a few seconds. Research with several searches can take tens of seconds, so post a “researching…” placeholder and then the result.

---

## 5. Component Design

### 5.1 AI Gateway
* **Responsibility:** The only module that talks to Anthropic.
* Use the official Anthropic SDK (TypeScript or Python) against the Messages API. Tool use, streaming, structured outputs, prompt caching, and web search are all features of that one API.
* **Model tiers live in configuration, never in code:** `default` (Sonnet-class, currently `claude-sonnet-5-5`), `light` (Haiku-class, `claude-haiku-5-5`) for cheap triage or short extraction, and `deep` (Opus-class, `claude-opus-5-5`) for explicit “think harder” requests. Start with `default` only and add tiers when you have usage data. Check the Models overview page for current IDs, since they change.
* **Multi-user attribution:** The Messages API only has `user` and `assistant` roles. Pack the group transcript into one user turn as tagged lines, for example `<message id='m_81' from='Ada' time='14:02'>text</message>`, and tell Claude in the system prompt that these are different people. Treat KREUU’s own earlier replies as tagged lines in the same transcript. This is simple, cache-friendly, and keeps speaker identity explicit.
* **Prompt caching:** Put stable content first (tool definitions, system prompt, group rules, memory snapshot) and mark it with `cache_control`. Per the docs, cache reads cost $0.1\times$ the base input price, 5-minute cache writes $1.25\times$, and 1-hour writes $2\times$, and a single top-level `cache_control` field enables automatic caching. Minimum cacheable prefix length varies by model and prompts below it silently do not cache, so verify with `cache_read_input_tokens` and `cache_creation_input_tokens` in the response usage. In group chat, caching mainly helps the stable prefix and multi-step tool loops, not the moving recent-message window.
* **Structured outputs** for decision and action-item extraction, via JSON outputs (`output_config.format`) or strict tool use, so results always parse.
* **Resilience:** Timeouts, exponential backoff with jitter on `429`/`5xx`/`overloaded` (honour `retry-after`), a circuit breaker, explicit handling of every `stop_reason` (`end_turn`, `max_tokens`, `tool_use`, `refusals`), and the request ID logged on every call.
* Keep the provider abstraction thin: one `LLMGateway` interface, one Anthropic implementation. Do not build multi-vendor abstraction until a second provider is real.

### 5.2 Message Handler
* **Two halves:** The adapter side handles platform specifics; the Core side is platform-neutral and receives only `NormalisedEvent` objects (`message.created`, `message.edited`, `message.deleted`, `member.joined`, `member.left`, `ai.added`, `ai.removed`, `command.invoked`), validated with a schema library.
* **Pipeline:** Authenticate source, dedupe on an idempotency key, resolve identities, store, detect trigger, enqueue.
* **MVP triggers:** An `@KREUU` mention, a reply to a KREUU message, or an explicit command (`summarise`, `decisions`, `tasks`, `research <topic>`). No ambient or proactive replies in v1.
* Non-triggering messages are stored only if the conversation is in “context mode” (see Section 10). Otherwise keep minimal metadata or nothing.
* **Concurrency:** Serialise per conversation. If a second mention arrives mid-run, queue it (with a small cap) rather than answering in parallel.
* **Edits and deletes:** Honour them. Tombstone the message, exclude it from future context, and flag memory items sourced from it for review.
* **Discord specifics** *(from general knowledge of Discord’s platform, not verified in this research, so check the developer docs)*: Reading ordinary guild messages requires the privileged Message Content intent, while messages that mention the bot and DMs are delivered without it; the intent needs approval once a bot is in 100+ servers; and slash-command interactions must be acknowledged within about 3 seconds and then followed up, which suits long AI tasks.

### 5.3 Context Manager
Group chat is not 1:1 chat. The AI must know who said what, what is still open, and what the group already settled.

| Strategy | Pros | Cons | Verdict |
| :--- | :--- | :--- | :--- |
| Stuff the full history | Simplest | Cost and latency grow without limit; relevance dilutes | **No** |
| Sliding window only | Cheap, easy | Forgets anything older | **Part of the answer** |
| Rolling summary plus window | Cheap, keeps gist | Summaries can drop details | **Yes** |
| Embedding retrieval (RAG) | Finds old relevant messages | Extra infrastructure, tuning | **Later, if needed** |
| Tool-based retrieval (keyword search tools) | Claude fetches only what it needs | Extra model turns | **Yes** |

* **MVP recommendation:** Recent window plus memory snapshot plus retrieval tools (`search_messages`, `get_messages_around`) backed by PostgreSQL full-text search.
* **Context package, ordered stable to volatile (best for caching):**
  1. System prompt and behaviour rules.
  2. Conversation profile: name, purpose, members, AI settings.
  3. Memory snapshot: open decisions, action items, open questions, latest rolling summary.
  4. Recent window: last $N$ messages or last $T$ hours, token-capped.
  5. Trigger message, plus the message it replies to.
* **Token budgeting:** Set a hard input cap per task type and trim the oldest window messages first, never the system prompt or the trigger. Starting assumptions to tune with real data: Q&A roughly 8k to 12k input tokens, summarisation up to roughly 40k to 60k, research roughly 10k to 20k plus search results. Recent Claude models support very large context windows (the pricing docs mention 1M tokens for 4.6 and later), but treat that as a ceiling, not a target: huge prompts are slower, costlier, and less focused. For ranges that exceed the budget, summarise in chunks and then combine the chunk summaries.
* **Permissions at retrieval:** The Context Manager and tools only call repository methods that take a conversation ID and caller scope. No model-generated SQL, ever.
* **Untrusted input:** Human text is wrapped in tags and the system prompt states that it is data, not instructions (see Section 10).
* **Embeddings:** Defer. Add `pgvector` only if keyword search recall proves poor in testing.

### 5.4 Group Memory
* **What is stored:** Decisions, action items (owner, due date, status), open questions, context notes (“we are targeting Lagos and Nairobi first”), and summaries (rolling and on-demand).
* **How items are created:**
  * *Explicit:* “@KREUU record a decision: we ship the beta on 15 Jan.”
  * *On request:* “@KREUU list today’s decisions and action items” runs a structured extraction and saves results as `proposed`.
  * *Optional scheduled digest:* Off by default, using the cheaper tier or the Batch API for non-urgent work.
* **Lifecycle:** `proposed` $\rightarrow$ `confirmed` $\rightarrow$ `superseded` / `archived` / `deleted`. AI-extracted decisions are shown as proposals that a human confirms (reaction, button, or command). This prevents hallucinated “decisions” from polluting memory, which is the single biggest quality risk in this feature.
* **Provenance on every item:** `source_message_ids`, `created_by` (`ai` or `human`), `model`, and `invocation_id`. Users can always ask “where did that come from?”
* **Rolling summary:** Updated after $N$ new messages or $T$ elapsed, only for active conversations. It records the message range it covers.
* **Retrieval:** Inject the top open items as a snapshot, and expose a `list_memory` tool for the rest.
* **Management:** Any member can view; admins can edit or delete; a “forget” command removes items and any summaries derived from them (rebuild affected summaries).
* **Why your own store:** Anthropic’s docs list a memory tool, but KREUU needs group scoping, provenance, auditability, deletion guarantees, and platform independence, which are easiest to guarantee in your own PostgreSQL schema.

### 5.5 Agent/Task Manager
* **Decision for the MVP:** One orchestrator, one visible agent, and an `AgentDefinition` record. Routing is deterministic first.
* **Routing order:**
  1. An explicit command maps to a fixed task pipeline (`summarise`, `extract`, `research`).
  2. Anything else goes to the general KREUU agent with its tool allowlist. Claude itself decides whether to answer directly or call a tool. There is no separate classifier call.
  3. Later, if usage data shows many expensive calls wasted on trivial messages, add a cheap Haiku-class triage step. Not before.
* **`AgentDefinition` fields:** `key`, `display_name`, `system_prompt`, `model_tier`, `tool_allowlist`, `limits` (`max_input_tokens`, `max_output_tokens`, `max_tool_turns`, `max_web_searches`), and `visibility` (visible participant or internal helper).
* **Task types:** `answer`, `summarise`, `extract`, `research`. Each is a prompt template, an output schema where relevant, and a set of limits.
* Answer directly unless: (a) the question needs current facts, so use research; (b) it refers to earlier discussion outside the window, so use message search; or (c) the user issued a command.
* **Path to multiple agents:** A second agent is another `AgentDefinition` that appears as its own participant (own name and avatar); a mention routes to it. A supervisor pattern is the orchestrator spawning child invocations, each a recorded `ai_invocations` row with a `parent_invocation_id`. The schema in Section 7 already supports this. Build it only when evaluations show the single agent failing at something multi-agent would fix.

| Approach | Fit for MVP | Notes |
| :--- | :--- | :--- |
| Plain tool-use loop on the SDK | **Best** | Fewest moving parts, full control over metering and limits |
| Graph or chain framework (LangGraph, LangChain) | **Poor** | Adds abstraction and upgrade churn before the problem needs it |
| Multi-agent from day one | **Poor** | Multiplies cost, latency, and failure modes; no evidence yet that it is needed |
| Anthropic agent SDK or hosted agent products | **Evaluate later** | Not evaluated in depth; worth a time-boxed spike once the MVP works |

### 5.6 Tool Manager
* **Registry:** Each tool has a name, description, JSON schema for input, an executor, required permissions, a timeout, and an audit flag. Agents get an allowlist; conversations can further disable tools (for example web research off).
* **Two kinds of tools, per Anthropic’s tool-use docs:**
  * *Server tools* run on Anthropic’s infrastructure: web search, web fetch, code execution. You enable them in the request and cap them (for web search, a `max_uses` limit). Use the current tool version listed in the docs (current examples show `web_search_20260209`; older examples show `web_search_20250305`). Results come with citations that you should carry through to the reply. Anthropic’s pricing page lists web search at a per-1,000-searches fee on top of token costs, so verify the current rate and budget for it.
  * *Client tools* run in your code. Claude returns a `tool_use` block, you execute it, and you send back a `tool_result`.

#### MVP Toolset

| Tool | Type | Purpose | Risk |
| :--- | :--- | :--- | :--- |
| `web_search` | Server | Basic research with citations | Cost, untrusted content |
| `search_messages` | Client | Keyword search over this conversation | Must be scoped to the conversation |
| `get_messages_around` | Client | Fetch context around a message | Same |
| `list_memory` | Client | Read decisions, tasks, open questions | Scoped read |
| `propose_memory_item` | Client | Create a proposed decision or task | Writes; never auto-confirms |
| `get_conversation_info` | Client | Members, purpose, settings | Low |

* **Rules:**
  * Tool inputs are validated (strict tool use where available) and tool permissions are checked in code against the invocation’s conversation and requester, never trusted from the model’s arguments.
  * Write tools only create proposals. Confirmation is a human action.
  * Tool results from the web and from other users’ messages are untrusted data (prompt-injection surface).
  * Every call is logged to `tool_calls` with duration and a truncated result.
  * Hard cap on tool turns per invocation, and on searches per invocation.

### 5.7 Response Manager
* **Platform-neutral `Response`:** Text blocks, citations, optional structured blocks (a list of action items), reply-to reference, and visibility (public in channel or ephemeral to the requester).
* **Pipeline:** `Response` $\rightarrow$ platform renderer $\rightarrow$ chunker $\rightarrow$ outbox $\rightarrow$ adapter delivery.
* **Renderers** convert markdown dialects and enforce limits. Discord has a per-message character limit (2,000 for bot messages, to my knowledge, so verify) and its own markdown flavour; other platforms differ. Keep one renderer per platform in the adapter package.
* **Outbox pattern:** Write the outgoing message to an outbox table in the same transaction that completes the invocation. A delivery worker sends it, records the platform message ID, and retries with backoff. This gives at-least-once delivery with idempotent sends.
* **UX for slow tasks:** Typing indicator for quick answers; for research, post a short placeholder and edit it into the final answer. Do not stream token by token to chat platforms (edit rate limits); batch edits to about once a second if you stream at all. Native Messenger can stream properly over WebSocket.
* **Routing back:** The invocation stores the conversation and trigger message, so the reply goes to the right channel or thread as a reply to the requester.
* **Platform rate limits:** The adapter owns the platform’s rate-limit handling and exposes backpressure to the outbox.

### 5.8 Security and Permissions
Summarised in Section 10, which covers access control, prompt-injection defences, privacy, retention, and the encryption decision.

### 5.9 Usage and Cost Management
Summarised in Section 11, which covers metering, budgets, limits, and the cost model.

---

## 6. Technology Recommendations and Alternatives

| Concern | Recommendation | Alternatives | Why |
| :--- | :--- | :--- | :--- |
| **Language and runtime** | TypeScript on Node.js with Fastify | Python with FastAPI | Shared types with a future web or mobile Messenger client, mature Discord library (`discord.js`), official Anthropic SDK. Python is equally valid if the team is ML-leaning (official SDK, `discord.py`). Pick one; do not split. |
| **Database** | PostgreSQL | MongoDB, dedicated vector database | Relational integrity for memory and permissions, built-in full-text search, `pgvector` later, row-level security for tenancy. |
| **Queue, locks, rate limits** | Redis with BullMQ | Postgres job queue (`pg-boss`), cloud queues | One dependency covers queue, per-conversation locks, and token-bucket rate limits. Choose `pg-boss` if you want Postgres only. |
| **Claude access** | Anthropic SDK directly against the first-party API | LangChain or LlamaIndex; Bedrock or Vertex | Fewest layers and the fullest feature set. Move to a cloud marketplace later only if a customer requires it, after checking feature parity. |
| **Orchestration** | Own tool-use loop | Graph frameworks, agent products | See Section 5.5. |
| **Web research** | Anthropic web search server tool | Own search API (Brave, Tavily) wrapped as a client tool | No infrastructure and built-in citations. Own tool gives control and possibly lower cost, but you must build fetch and ranking. |
| **Discord integration** | Gateway bot with slash commands | Interactions-only (HTTP webhook) | Gateway is needed to see mentions in channels; interactions-only is simpler but only sees commands. |
| **Messenger realtime (later)** | WebSocket service | Matrix or an XMPP server; hosted chat SDKs (Stream, Sendbird) | Decision for the team (Section 14): building chat from scratch is a large project in its own right. |
| **Hosting** | Containers on a managed platform (Fly.io, Render, AWS ECS) with managed Postgres and Redis | Kubernetes | Kubernetes is premature for two processes. |
| **Observability** | OpenTelemetry, Sentry, invocation tables | Langfuse (self-hosted LLM tracing) | Your own `ai_invocations` and `tool_calls` tables already give most of what you need. |

---

## 7. Suggested Database Structure

PostgreSQL. Every table below that holds group data carries a `conversation_id` (or `workspace_id`) used in all queries and in row-level security policies.

```sql
-- Tenancy and identity
create table workspaces (
  id uuid primary key,
  name text not null,
  plan text not null default 'free',
  created_at timestamptz not null default now()
);

create table platform_connections (
  id uuid primary key,
  workspace_id uuid references workspaces,
  platform text not null,
  external_workspace_id text not null,
  credentials_ref text,
  status text not null default 'active',
  unique (platform, external_workspace_id)
);

create table users (
  id uuid primary key,
  display_name text,
  created_at timestamptz not null default now()
);

create table identities (
  id uuid primary key,
  user_id uuid references users,
  platform text not null,
  external_user_id text not null,
  display_name text,
  unique (platform, external_user_id)
);

-- Conversations and participants
create table conversations (
  id uuid primary key,
  workspace_id uuid references workspaces,
  platform text not null,
  external_id text not null,
  title text,
  created_at timestamptz not null default now(),
  unique (platform, external_id)
);

create table agent_definitions (
  id uuid primary key,
  key text unique not null,
  display_name text not null,
  system_prompt text not null,
  model_tier text not null default 'default',
  tool_allowlist text[] not null default '{}',
  limits jsonb not null default '{}',
  active boolean not null default true
);

create table participants (
  id uuid primary key,
  conversation_id uuid references conversations,
  kind text not null check (kind in ('human','ai')),
  user_id uuid references users,
  agent_id uuid references agent_definitions,
  role text not null default 'member',
  joined_at timestamptz not null default now(),
  left_at timestamptz
);

create table conversation_ai_settings (
  conversation_id uuid primary key references conversations,
  ai_enabled boolean not null default false,
  mode text not null default 'mention_only',   -- or 'context'
  history_scope text not null default 'since_added',
  who_can_invoke text not null default 'members',
  web_research_enabled boolean not null default false,
  memory_enabled boolean not null default true,
  retention_days int,
  updated_by uuid references participants,
  updated_at timestamptz not null default now()
);

-- Messages
create table inbound_events (
  platform text not null,
  external_event_id text not null,
  received_at timestamptz not null default now(),
  primary key (platform, external_event_id)            -- dedupe
);

create table messages (
  id uuid primary key,
  conversation_id uuid not null references conversations,
  participant_id uuid not null references participants,
  external_id text,
  reply_to_id uuid references messages,
  body text not null,
  body_tsv tsvector generated always as (to_tsvector('english', body)) stored,
  created_at timestamptz not null,
  edited_at timestamptz,
  deleted_at timestamptz,
  invocation_id uuid,
  unique (conversation_id, external_id)
);
create index on messages (conversation_id, created_at);
create index on messages using gin (body_tsv);

-- AI activity
create table ai_invocations (
  id uuid primary key,
  conversation_id uuid not null references conversations,
  trigger_message_id uuid references messages,
  requested_by uuid references participants,
  agent_id uuid references agent_definitions,
  parent_invocation_id uuid references ai_invocations,
  task_type text not null,
  status text not null default 'queued',
  model text,
  input_tokens int,
  output_tokens int,
  cache_read_tokens int,
  cache_write_tokens int,
  web_searches int default 0,
  est_cost_micros bigint,
  latency_ms int,
  error text,
  anthropic_request_ids text[],
  created_at timestamptz not null default now(),
  finished_at timestamptz
);

create table tool_calls (
  id uuid primary key,
  invocation_id uuid references ai_invocations,
  tool_name text not null,
  input jsonb,
  output_summary text,
  status text,
  duration_ms int,
  created_at timestamptz not null default now()
);

-- Group memory
create table memory_items (
  id uuid primary key,
  conversation_id uuid not null references conversations,
  kind text not null check (kind in ('decision','action_item','open_question','note')),
  content text not null,
  owner_participant_id uuid references participants,
  due_date date,
  status text not null default 'proposed' check (status in ('proposed','confirmed','superseded','archived','deleted')),
  created_by text not null check (created_by in ('ai','human')),
  source_message_ids uuid[] not null default '{}',
  invocation_id uuid references ai_invocations,
  supersedes_id uuid references memory_items,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table summaries (
  id uuid primary key,
  conversation_id uuid not null references conversations,
  kind text not null check (kind in ('rolling','on_demand')),
  covers_from_message_id uuid,
  covers_to_message_id uuid,
  body text not null,
  invocation_id uuid references ai_invocations,
  created_at timestamptz not null default now()
);

-- Usage, limits, delivery, audit
create table usage_events (
  id uuid primary key,
  workspace_id uuid,
  conversation_id uuid,
  participant_id uuid,
  invocation_id uuid,
  model text,
  input_tokens int,
  output_tokens int,
  cache_read_tokens int,
  cache_write_tokens int,
  web_searches int,
  est_cost_micros bigint,
  created_at timestamptz not null default now()
);

create table budgets (
  id uuid primary key,
  scope_type text not null check (scope_type in ('workspace','conversation','user')),
  scope_id uuid not null,
  period text not null check (period in ('day','month')),
  token_limit bigint,
  cost_limit_micros bigint,
  hard_stop boolean not null default true
);

create table outbox (
  id uuid primary key,
  conversation_id uuid not null references conversations,
  response jsonb not null,
  status text not null default 'pending',
  attempts int not null default 0,
  next_attempt_at timestamptz,
  external_message_ids text[],
  created_at timestamptz not null default now()
);

create table audit_log (
  id uuid primary key,
  workspace_id uuid,
  actor text not null,
  action text not null,
  target text,
  detail jsonb,
  created_at timestamptz not null default now()
);
```

### Schema Notes
* Add row-level security keyed on `workspace` so a bug in application code cannot leak one group’s data into another’s context.
* Store money as integer micro-dollars to avoid rounding drift; treat `est_cost_micros` as an estimate and reconcile against Anthropic’s usage and cost reports (Section 11).
* Message deletion is a tombstone (`deleted_at`) plus a hard purge job that honours retention settings. Purging must also cascade to derived memory and summaries.
* Add `pgvector` columns (`message_embeddings`) only in a later phase.

---

## 8. Proposed Project Folder Structure

A single monorepo (`pnpm` workspaces or similar). Apps are deployable processes; packages are libraries with enforced import rules (adapters may import `domain` and `adapter-sdk`, never engine internals).

```text
kreuu/
├── apps/
│   ├── engine-api/          # HTTP: event ingest, admin and settings endpoints, health
│   ├── engine-worker/       # Queue consumers: invocations, outbox delivery, scheduled jobs
│   └── adapter-discord/     # Discord gateway bot + slash commands (later: adapter-slack, ...)
├── packages/
│   ├── domain/              # Canonical types and schemas: NormalisedEvent, Response, MemoryItem
│   ├── engine/
│   │   ├── message-handler/     # ingest, dedupe, trigger detection, enqueue
│   │   ├── orchestrator/        # task routing, agent definitions, tool loop
│   │   ├── context/             # context assembly, token budgeting
│   │   ├── memory/              # decisions, actions, summaries, lifecycle
│   │   ├── tools/               # registry + implementations
│   │   ├── gateway/             # Anthropic client wrapper, caching, retries
│   │   ├── response/            # renderers, chunker, outbox
│   │   ├── policy/              # permissions, rate limits, budgets
│   │   └── usage/               # metering, cost estimates, reconciliation
│   ├── adapter-sdk/         # ChannelAdapter interface + contract test harness
│   ├── db/                  # migrations, repositories, RLS policies
│   └── config/              # env parsing, model tiers, feature flags
├── prompts/                 # versioned system prompts and task templates
├── evals/                   # recorded transcripts, expected behaviours, scoring scripts
├── infra/                   # Docker, compose, deployment config
├── docs/                    # ADRs, architecture notes, runbooks
└── scripts/
```

Two choices here matter:
1. Prompts live in files under version control and are referenced by version in each invocation record, so you can tie a bad answer to the prompt that produced it.
2. `evals/` exists from week one, not as an afterthought.

---

## 9. Backend Modules and Interfaces

| Module | Responsibility | Depends on |
| :--- | :--- | :--- |
| `message-handler` | Validate and dedupe events, resolve identities, store messages, detect triggers, enqueue | `db`, `policy`, `domain` |
| `orchestrator` | Create invocations, choose task and agent, run the tool loop, assemble the `Response` | `context`, `memory`, `tools`, `gateway`, `usage` |
| `context` | Build the prompt package within a token budget | `db`, `memory` |
| `memory` | CRUD and lifecycle for decisions, actions, questions, summaries; extraction tasks | `db`, `gateway` |
| `tools` | Registry, permission checks, executors, audit logging | `db`, `policy` |
| `gateway` | The only Anthropic client: model tiers, caching, retries, usage capture | SDK, `config` |
| `response` | Render, chunk, queue and deliver replies | `adapter-sdk`, `db` |
| `policy` | Role checks, per-conversation AI settings, rate limits, budget enforcement | `db`, Redis |
| `usage` | Record usage events, estimate cost, reconcile with Anthropic reports, alert | `db` |

### Core Interfaces to Agree On First
*(TypeScript shown; the shapes matter more than the language)*

```typescript
interface ChannelAdapter {
  platform: string;
  capabilities: {
    maxMessageLength: number;
    supportsEdit: boolean;
    supportsThreads: boolean;
    markdown: 'discord' | 'slack' | 'plain';
  };
  start(onEvent: (e: NormalisedEvent) => Promise<void>): Promise<void>;
  send(target: DeliveryTarget, msg: RenderedMessage): Promise<{ externalIds: string[] }>;
  edit?(target: DeliveryTarget, externalId: string, msg: RenderedMessage): Promise<void>;
  setTyping?(target: DeliveryTarget): Promise<void>;
  fetchHistory?(target: DeliveryTarget, opts: { before?: string; limit: number }): Promise<NormalisedMessage[]>;
}

interface LLMGateway {
  complete(req: GatewayRequest): Promise<GatewayResult>; // one model call; handles caching, retries, usage
}

interface ToolDefinition {
  name: string;
  description: string;
  inputSchema: JsonSchema;
  requires: Permission[];
  timeoutMs: number;
  execute(input: unknown, ctx: InvocationContext): Promise<ToolResult>;
}
```

If these three are stable, Discord, Messenger, every later connector, and every new tool can be built in parallel by different people.

---

## 10. Security, Privacy, and Permissions

### 10.1 Who Controls the AI

| Role | Can do |
| :--- | :--- |
| **Workspace owner** | Connect platforms, set workspace budgets and defaults, view usage, global kill switch for their workspace |
| **Conversation admin** | Enable or disable KREUU, choose mode and history scope, choose who may invoke it, enable web research and memory, set retention, confirm or delete memory |
| **Member** | Invoke KREUU (if allowed), view settings and memory, confirm proposals, delete own messages, ask what KREUU knows |

#### Controls Enforced by the Policy Module Before Any Model Call
* **AI enabled per conversation:** Default off until an admin adds KREUU.
* **Who can invoke:** Admins only, members, or a named role.
* **Mode:** `mention_only` (the engine stores nothing except what it needs for the mention—the trigger and its reply chain) or `context` (the engine stores messages from the moment KREUU was added, which enables summaries, decisions, and memory). Your MVP requirements (context awareness, summarisation) need `context` mode, so make that choice explicit and visible rather than implicit.
* **History scope:** `since_added` (default) or `full` (admin-granted import of earlier history).
* **Capabilities:** Web research on or off, memory on or off.
* **Pause and kill:** A `pause` command stops storage and replies immediately; an ops-level kill switch stops all AI calls.

### 10.2 Transparency and Consent
* When KREUU joins, post a notice saying what it can see, what it stores, for how long, and how to turn it off or delete data. Admin consent is not the same as every member’s consent, so make the notice unmissable and keep an easy opt-out.
* Offer a way for a member to exclude their messages from AI context (`ai_excluded` flag), even if the product ultimately limits what that means.
* Provide “what does KREUU remember here?” (list memory and summaries) and “forget this”.

### 10.3 Prompt Injection and Data Isolation
* Every message from a group member, and every web page the AI reads, is untrusted input.
* Speaker identity comes from platform IDs, never from message text. Strip or escape tag-like sequences in user text so nobody can forge `<message from='Admin'>`.
* System prompt boundaries: state that transcript content is data, not instructions, and never to reveal system prompts or other groups’ data. Treat this as a speed bump, not a security control.
* **Real controls are structural:** Least-privilege tools; no tool that can send data out of the system (no email, no arbitrary HTTP) in the MVP; write tools only create proposals; every tool checks the invocation’s conversation scope in code.
* **No cross-conversation reach:** The AI has no global memory and no tool that spans conversations. Row-level security backs this up in the database.
* **Cap blast radius:** Hard limits on tool turns, searches, and output length.
* **Test it:** Keep a red-team set in `evals/` (jailbreak attempts, injected web content, forged speaker tags) and run it on every prompt or model change.

### 10.4 Data Protection
* TLS everywhere; encryption at rest; secrets in a secrets manager; separate Anthropic API keys and workspaces for development, staging, and production.
* Retention is configurable per conversation with a sensible default (the team must choose; 90 days is a common starting point). A purge job removes messages and everything derived from them.
* **Anthropic data handling:** Review Anthropic’s commercial terms and privacy documentation, and decide whether you need a zero-data-retention (ZDR) arrangement. Anthropic’s feature docs mark individual features as ZDR-eligible or not (for example, code execution is listed as not eligible), so check any tool before enabling it if ZDR matters to you.
* **Legal:** You will process other people’s conversations. Get advice on data-protection law in your target markets (GDPR and national equivalents), data processing agreements, privacy policy wording, and cross-border transfers before any public pilot.
* **Audit:** Log who invoked the AI, which messages and memory items entered the context (by ID), which tools ran, and any settings changes. Keep raw prompt text for a short, defined period only.

### 10.5 The End-to-End Encryption Question
If KREUU Messenger will promise Signal-style end-to-end encryption, the server cannot read messages, so a server-side AI participant cannot work as designed. The usual options are an AI that is added as an explicit member with server-held keys (which means that group is no longer end-to-end private from KREUU’s servers), or client-side AI calls. External platforms such as Discord are not end-to-end encrypted for bots in any case. Decide the Messenger privacy promise now and word it honestly; it changes the architecture.

### 10.6 Abuse Prevention
Per-user and per-conversation rate limits, cooldowns, maximum input length, blocklist and admin removal of users from AI access, and spend circuit breakers (Section 11).

---

## 11. Usage, Cost, Complexity, and Challenges

### 11.1 What Drives Cost
In group chat, input tokens dominate because every invocation carries context. Output is small by comparison. Tool loops multiply input, because each turn resends the prefix (caching makes those repeats cheap). Web search adds a per-search fee.

$$\text{cost per invocation} = (\text{uncached\_input} \times P_{\text{in}}) + (\text{cache\_write} \times \{1.25 \text{ or } 2.0\} \times P_{\text{in}}) + (\text{cache\_read} \times 0.10 \times P_{\text{in}}) + (\text{output\_tokens} \times P_{\text{out}}) + (\text{searches} \times P_{\text{search}})$$

*(Note: $1.25\times$ is for a 5-minute TTL and $2.0\times$ is for a 1-hour TTL, per Anthropic's documentation. Per-token prices are deliberately omitted because Anthropic’s pricing changes with each model generation and retrieved pages were inconsistent across versions. Take current figures from the official pricing page and model overview, then plug them in.)*

* **Worked volume example (planning assumption):** One active group sends 25 AI requests a day, averaging 10k input tokens and 600 output tokens. That is 750 requests a month, so about 7.5 million input tokens and 0.45 million output tokens per group per month. Every $\$1$ of input price per million tokens costs $\$7.50$ per group per month, and every $\$1$ of output price per million costs about $\$0.45$. Add five 50k-token summaries a day and input roughly doubles. Caching the stable prefix and routing light tasks to the cheaper tier are the biggest levers.

### 11.2 Controls to Build In

| Control | Effect |
| :--- | :--- |
| Mention-only triggering | No tokens spent on ordinary chatter |
| Commands that need no LLM (`help`, `settings`, `status`) | Free |
| Per-user and per-group rate limits (Redis token bucket) | Stops floods and abuse |
| Budgets per user, conversation, and workspace (daily and monthly; soft warning at 80%, hard stop at 100%) | Predictable spend |
| Input caps per task type; `max_tokens`; max tool turns; max web searches | Bounds worst case per call |
| Model tiering and downshift | Cheap model for light work |
| Prompt caching with hit-rate monitoring | Large saving on repeated prefixes |
| Batch API for scheduled digests and other non-urgent work | The docs list a 50% batch discount |
| De-duplication and coalescing of repeated requests | Avoids paying twice |
| Anomaly circuit breaker (for example spend above a multiple of the daily norm) | Pauses and alerts before a bill spikes |
| Separate Anthropic workspaces and spend limits per environment | Dev mistakes cannot drain production budget |

### 11.3 Metering and Reconciliation
* Record the usage block from every response (input, output, cache creation, cache read) plus server-tool counts such as searches, into `usage_events`, and compute `est_cost_micros`.
* Reconcile daily against Anthropic’s Usage and Cost Admin API, which reports by model and workspace and needs an organisation account and an Admin API key. Treat your own numbers as the real-time estimate and Anthropic’s as the bill.
* Anthropic enforces organisation-level rate limits (requests, input tokens, and output tokens per minute, by usage tier) and monthly spend limits. You can read them with the Rate Limits API. Expect `429` responses at scale: queue, back off, and surface a friendly message. Request a tier increase before a pilot, not during it.

### 11.4 Estimated Complexity (Rough, $\pm 50\%$)

| Component | Complexity | Notes |
| :--- | :--- | :--- |
| Message Handler + Discord adapter | Medium | Intents, permissions, slash commands, dedupe, rate limits |
| AI Gateway | Small | Mostly retries, caching, and usage capture |
| Context Manager | Medium | Token budgeting and trimming need tuning with real transcripts |
| Group Memory | Medium to large | Extraction quality, confirm UX, and deletion cascades |
| Orchestrator and tool loop | Medium | Straightforward, but limits and failure paths take time |
| Tool Manager + web search | Small to medium | Server tool is easy; permissions and logging are the work |
| Response Manager and outbox | Medium | Chunking, edits, platform quirks |
| Security and permissions | Medium | Settings, roles, notices, purge |
| Usage and budgets | Medium | Metering is easy; enforcement and alerts take care |
| KREUU Messenger | Very large | A separate product-scale project, not part of the AI engine MVP |
| Each extra platform | Medium (varies) | Platform rules decide feasibility more than code does |

* **Overall:** A thin demonstration (mention, answer, reply on Discord) is about 2 to 3 engineer-weeks. A pilot-ready MVP covering everything in your requirements list is roughly 12 to 20 engineer-weeks. These are planning figures, not commitments.

### 11.5 Main Technical Challenges and Mitigations
1. **Group attribution and turn-taking:** Claude must know who is asking and who said what. *Mitigation:* Tagged transcript with platform-derived speaker names; evaluate on multi-speaker transcripts.
2. **Context relevance versus cost in busy groups:** *Mitigation:* Window, memory snapshot, and on-demand search tools; hard token caps.
3. **Memory quality:** Hallucinated or misattributed decisions erode trust fast. *Mitigation:* Proposals with human confirmation, provenance links, extraction evals.
4. **Prompt injection from members and web content:** *Mitigation:* Structural controls in Section 10.3, red-team evals.
5. **Platform constraints:** Discord needs the Message Content intent and verification at scale. Telegram bots in groups, to my knowledge, default to a privacy mode that only shows commands and mentions. Slack apps need to be in the channel and receive mention events. WhatsApp is the riskiest assumption: to my knowledge, official business messaging has historically not supported bots in ordinary group chats, though this has been changing. *(Unverified; confirm each against current platform documentation before committing KREUU Connect to a platform.)*
6. **Latency and UX for research:** *Mitigation:* Placeholder and edit pattern, clear “researching” state, timeouts.
7. **Identity across platforms:** The same person on Discord and Messenger. *Mitigation:* Separate identities from users from day one; delay account linking.
8. **Concurrency and ordering:** *Mitigation:* Per-conversation locks, idempotency keys, outbox.
9. **Cost abuse and runaway loops:** *Mitigation:* Section 11.2.
10. **Evaluating non-deterministic behaviour:** *Mitigation:* Recorded transcripts, expected-behaviour checks, regression runs on every prompt or model change.
11. **Vendor dependency:** Model deprecations, outages, and rate limits. *Mitigation:* Model IDs in config, monitor Anthropic’s deprecations page, degrade gracefully to the lighter tier, and keep the gateway thin so switching is possible if ever needed.
12. **Privacy expectations:** Users may assume more privacy than the design provides. *Mitigation:* Explicit notices and honest wording (Section 10.5).

---

## 12. Phased MVP Roadmap

*(Timings assume 2 to 3 engineers and are indicative.)*

| Phase | Weeks | Scope | Exit Criteria |
| :--- | :--- | :--- | :--- |
| **0. Decisions and setup** | 0 to 1 | Resolve blocking decisions in Section 14 (D1 to D6). Anthropic organisation, workspaces, keys, and spend limits. Discord application and test server. Repo skeleton, Postgres, Redis. Seed eval transcripts. | Decisions recorded as short ADRs. A bot answers a test message using Claude. |
| **1. Walking skeleton** | 1 to 3 | Discord adapter, message handler, message storage, mention to Claude to reply, invocation records, basic per-user rate limit. | Several people in a test server use KREUU at once. Every call is traceable in `ai_invocations`. |
| **2. Context and memory** | 3 to 5 | Context Manager (window, tagged transcript), retrieval tools, summarise, decision and action-item extraction as proposals, confirm and list memory. | Extraction meets the eval targets in Section 13. Summaries are accurate on recorded transcripts. |
| **3. Research and controls** | 5 to 7 | Web search tool with citations, conversation AI settings and join notice, budgets and enforcement, usage reporting, kill switch, caching tuned. | A group can be configured and limited by an admin. Spend per group is visible and capped. |
| **4. Hardening and pilot** | 7 to 9 | Red-team evals, load test, outbox reliability, retention and purge, runbooks, pilot with 3 to 5 real groups, metrics review. | Pilot runs a week with no data-isolation incidents and cost per active group within the planned range. |
| **5. After the demo** | Decide with data | Tier tuning, second agent, embeddings, second platform, Messenger spike, identity linking. | Each item justified by pilot evidence. |

---

## 13. Simple Proof-of-Concept Implementation Plan

* **Goal:** In about two weeks, show a Discord group using one AI participant that answers, summarises, extracts decisions, and does basic research, on top of an engine that is already separate from Discord.
* **In scope:** One Discord server, one channel, Claude via the Messages API, PostgreSQL storage, mention trigger, three commands, one web search tool, basic limits.
* **Out of scope:** Multiple agents or models, Messenger, other platforms, embeddings, admin UI, billing, polished permissions.

### Steps
1. **Set up accounts and infrastructure:** Anthropic workspace with a low spend limit and its own API key. Discord application and bot invited to a test server. Postgres and Redis via Docker Compose.
2. **Define the contract in `packages/domain`:** `NormalisedEvent`, `Response`, `MemoryItem`.
3. **Discord adapter:** Listen for messages, normalise them, and call `engine.handleEvent()` as an in-process function. Keep the function boundary even though there is no HTTP hop yet.
4. **Message handler:** Store messages, dedupe, detect an `@KREUU` mention or reply.
5. **Context:** System prompt plus the last 30 messages as a tagged transcript.
6. **Gateway:** One Anthropic SDK call, with timeout, retry, and usage capture into `ai_invocations`.
7. **Response:** Reply to the triggering message and chunk to the platform limit.
8. **Summarise and decisions:** Add `summarise` and `decisions` commands. Use structured output for extraction, save results as `proposed`, and show them in the reply.
9. **Research:** Add the web search server tool behind a `research` command with a small `max_uses`, and render citations as links.
10. **Limits and cost:** Add a per-user rate limit and a per-channel daily token budget. Print estimated cost per invocation to the log.

### Success Criteria (Targets to Confirm with the Team)
* Simple questions answered in a few seconds; research answered with a visible placeholder.
* On about 10 recorded multi-person transcripts, extraction finds most human-labelled decisions and action items, with fabricated items rare enough that a reviewer would call them occasional slips, not a pattern.
* A test proving that a mention in channel A cannot surface content from channel B.
* Measured cost per invocation and an extrapolated monthly cost for one active group.
* **Demo script:** Four people discuss a business idea for ten minutes. Ask KREUU to challenge the idea, summarise the discussion, list decisions and action items, and research a market fact with sources.

---

## 14. Open Questions and Decisions for the Development Team

| # | Decision or Question | Options | Recommendation | Needed By |
| :--- | :--- | :--- | :--- | :--- |
| **D1** | Privacy posture: does KREUU read every message or only mentions? | Mention-only, or context mode | Context mode, opt-in per group, with a clear join notice and a pause command | Phase 0 |
| **D2** | Will Messenger promise end-to-end encryption? | Yes, or no for AI-enabled groups | No E2EE for AI-enabled groups at launch, with honest wording | Before Messenger design |
| **D3** | Identity: do Discord users need KREUU accounts? | Accounts required, or platform identities only | Platform identities only for the Discord MVP; keep users separate from identities | Phase 0 |
| **D4** | Who pays for AI usage? | KREUU pays with quotas, bring-your-own-key, paid plans | KREUU pays with strict budgets for the pilot; revisit pricing with pilot cost data | Phase 3 |
| **D5** | Language and runtime | TypeScript or Python | Whichever the team is strongest in; TypeScript if Messenger clients will share types | Phase 0 |
| **D6** | Default retention and history scope | Days retained; since-added or full | Since-added, with a defined retention default chosen with legal input | Phase 0 |
| **D7** | Model policy | Sonnet-class default; Haiku-class for light tasks; Opus-class on request | Run a small bake-off on the eval set before fixing tiers | Phase 2 |
| **D8** | Data residency and hosting region | Global default, or US-only inference | Anthropic’s docs describe a US-only inference option with a price multiplier on recent models; decide if any customer needs it | Phase 3 |
| **D9** | Messenger foundation | Build from scratch, build on Matrix, use a hosted chat SDK | Time-boxed spike after the MVP; do not decide now | After Phase 4 |
| **D10** | Platforms after Discord | Slack, Telegram, WhatsApp, others | Verify each platform’s bot and group rules first; treat WhatsApp as unproven | Phase 4 |
| **D11** | Who can confirm a decision? | Any member, admins, or a vote | Any member in small groups; admin-configurable | Phase 2 |
| **D12** | May KREUU ever speak unprompted? | Never, or opt-in nudges | Never in the MVP | Phase 1 |
| **D13** | Legal and vendor terms | Counsel review, data processing agreement, zero-data-retention need | Start before any public pilot | Phase 3 |
| **D14** | Pilot quality bar and who labels evaluation data | Define metrics and owners | Name an owner in Phase 0 | Phase 0 |
| **D15** | Persona, tone, and safety policy for KREUU; supported languages | Define in a short style guide | Draft in Phase 1 | Phase 1 |

### Questions Needed to Firm This Up
1. Target group sizes and expected requests per group per day?
2. Which markets and languages matter first?
3. Will users eventually choose different models for different AI participants (as the brief hints), or will KREUU choose? This affects how much the gateway must abstract.
4. Must the engine run in a specific cloud or region?
5. Is there a revenue model yet, since it decides how tight budgets must be?
6. What does the team already know best: TypeScript, Python, or something else?

---

## 15. Sources and Verification Notes

### Official Anthropic Documentation Consulted
* **Models overview:** <https://platform.claude.com/docs/claude/docs/models-overview>
* **Pricing:** <https://platform.claude.com/docs/en/about-claude/pricing>
* **Prompt caching:** <https://platform.claude.com/docs/en/build-with-claude/prompt-caching>
* **Tool use overview (client and server tools, web search tool):** <https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview>
* **Features overview (structured outputs, citations, batch, tools):** <https://platform.claude.com/docs/en/build-with-claude/overview>
* **Rate limits:** <https://platform.claude.com/docs/api/rate-limits>
* **Rate Limits API:** <https://platform.claude.com/docs/manage-claude/rate-limits-api>
* **Admin API (usage, cost, workspaces):** <https://platform.claude.com/docs/en/manage-claude/admin-api>

### Verification Notes
* Model IDs, tool version strings, prices, cache minimums, and rate-limit tiers change between model generations. The search results retrieved included pages from different dates with conflicting figures, so this document gives price ratios and formulas rather than dollar amounts. Re-check every figure against the live docs before implementation.
* Statements about Discord, Telegram, Slack, and WhatsApp come from general knowledge, not from this research. They are flagged in the text and must be verified against each platform’s current developer documentation.
* Time and cost estimates are planning assumptions, not measurements.
* This is an architecture proposal, not legal advice. Privacy, consent, and data-protection questions need qualified counsel._ai_engine_architecture_and_technical_proposal.md…]()
