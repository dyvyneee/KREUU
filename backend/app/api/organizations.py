"""Multi-organisation REST API for KREUU.

Provides a thread-safe, in-memory multi-tenant organisation store with strict
per-organisation isolation (`org_id` scoping) and Pydantic schemas aligned with
`Workspace`, `AgentDefinition`, `Conversation`, and `GroupPermissionService` so
migrating persistence to SQLAlchemy/PostgreSQL later requires only swapping the
store implementation behind these endpoints.
"""

from __future__ import annotations

import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.langgraph.isolation import InvalidGroupError, make_thread_id
from app.services.conversation_service import DEFAULT_ALLOWED_ACTIONS

router = APIRouter(prefix="/api/orgs", tags=["Organizations"])

PlanTier = Literal["free", "pro", "enterprise"]
MemberRole = Literal["owner", "admin", "member", "viewer"]
MemberStatus = Literal["active", "invited", "suspended"]
PlatformName = Literal["slack", "telegram", "discord"]
ProviderName = Literal["claude", "anthropic", "openai", "gemini", "fake"]
DecisionStatus = Literal["active", "superseded"]

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_AGENT_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")

VALID_ACTIONS: frozenset[str] = DEFAULT_ALLOWED_ACTIONS | frozenset({"admin"})

SLACK_OAUTH_SCOPES: list[str] = [
    "app_mentions:read",
    "channels:history",
    "channels:read",
    "chat:write",
    "groups:history",
    "groups:read",
    "im:history",
    "users:read",
]

PLAN_QUOTAS: dict[str, dict[str, Any]] = {
    "free": {
        "monthly_reply_limit": 500,
        "seat_limit": 5,
        "channel_limit": 3,
        "storage_limit_mb": 250.0,
        "default_daily_limit": 50,
        "default_retention_days": 30,
        "price_usd": 0.0,
    },
    "pro": {
        "monthly_reply_limit": 10000,
        "seat_limit": 25,
        "channel_limit": 25,
        "storage_limit_mb": 5000.0,
        "default_daily_limit": 500,
        "default_retention_days": 180,
        "price_usd": 49.0,
    },
    "enterprise": {
        "monthly_reply_limit": 100000,
        "seat_limit": 250,
        "channel_limit": 250,
        "storage_limit_mb": 50000.0,
        "default_daily_limit": 5000,
        "default_retention_days": 365,
        "price_usd": 299.0,
    },
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if len(slug) < 2:
        slug = f"org-{uuid.uuid4().hex[:6]}"
    return slug[:64].rstrip("-")


def _clean_domain(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if not _DOMAIN_RE.fullmatch(cleaned):
        raise ValueError("domain must be a valid hostname such as 'acme.io'")
    return cleaned


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class OrgCounts(BaseModel):
    members: int
    integrations: int
    conversations: int
    decisions: int
    agents: int


class OrganizationOut(BaseModel):
    id: str
    name: str
    slug: str
    plan: PlanTier
    domain: str | None = None
    default_provider: str
    default_model: str
    sso_enabled: bool
    data_retention_days: int
    daily_reply_limit: int
    byo_api_key_configured: bool
    byo_api_key_provider: str | None = None
    overage_alert_percent: int = 80
    isolation_namespace: str
    created_at: datetime
    updated_at: datetime
    member_count: int
    integration_count: int
    conversation_count: int
    counts: OrgCounts


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    slug: str | None = Field(default=None, min_length=2, max_length=64)
    plan: PlanTier = "free"
    domain: str | None = Field(default=None, max_length=255)
    default_provider: ProviderName | None = None
    default_model: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("name must be at least 2 non-whitespace characters")
        return cleaned

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not _SLUG_RE.fullmatch(cleaned):
            raise ValueError(
                "slug must contain only lowercase letters, digits, and single hyphens"
            )
        return cleaned

    @field_validator("plan", mode="before")
    @classmethod
    def normalize_plan(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("default_provider", mode="before")
    @classmethod
    def normalize_provider(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("domain")
    @classmethod
    def validate_domain(cls, v: str | None) -> str | None:
        return _clean_domain(v)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    plan: PlanTier | None = None
    domain: str | None = Field(default=None, max_length=255)
    default_provider: ProviderName | None = None
    default_model: str | None = Field(default=None, min_length=1, max_length=120)
    sso_enabled: bool | None = None
    data_retention_days: int | None = Field(default=None, ge=7, le=3650)
    daily_reply_limit: int | None = Field(default=None, ge=10, le=100000)
    byo_api_key_configured: bool | None = None
    byo_api_key_provider: str | None = Field(default=None, max_length=40)
    overage_alert_percent: int | None = Field(default=None, ge=10, le=100)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("name must be at least 2 non-whitespace characters")
        return cleaned

    @field_validator("plan", mode="before")
    @classmethod
    def normalize_plan(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("default_provider", mode="before")
    @classmethod
    def normalize_provider(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("domain")
    @classmethod
    def validate_domain(cls, v: str | None) -> str | None:
        return _clean_domain(v)


class MemberCreate(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=2, max_length=100)
    role: MemberRole = "member"

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("display_name must be at least 2 characters")
        return cleaned

    @field_validator("role", mode="before")
    @classmethod
    def normalize_role(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v


class MemberUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=100)
    role: MemberRole | None = None
    status: MemberStatus | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("display_name must be at least 2 characters")
        return cleaned

    @field_validator("role", "status", mode="before")
    @classmethod
    def normalize_lower(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v


class MemberOut(BaseModel):
    id: str
    org_id: str
    email: EmailStr
    display_name: str
    role: MemberRole
    status: MemberStatus
    joined_at: datetime


class IntegrationCreate(BaseModel):
    platform: PlatformName
    label: str = Field(min_length=1, max_length=120)
    external_workspace_id: str = Field(min_length=1, max_length=128)
    webhook_verified: bool = False
    bot_handle: str | None = Field(default=None, max_length=100)
    channel_count: int = Field(default=1, ge=0, le=10000)

    @field_validator("platform", mode="before")
    @classmethod
    def normalize_platform(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("label", "external_workspace_id")
    @classmethod
    def strip_required(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("value must not be empty")
        return cleaned


class IntegrationOut(BaseModel):
    id: str
    org_id: str
    platform: PlatformName
    label: str
    external_workspace_id: str
    webhook_verified: bool
    status: Literal["connected", "pending_verification"]
    webhook_path: str
    bot_handle: str | None = None
    channel_count: int
    backfill_enabled: bool = True
    connected_at: datetime


class SlackInstallUrlOut(BaseModel):
    org_id: str
    configured: bool
    mode: Literal["live", "setup_preview"]
    install_url: str
    client_id_present: bool
    required_scopes: list[str]
    redirect_uri: str
    state: str
    setup_instructions: str


class ConversationOut(BaseModel):
    id: str
    org_id: str
    workspace_id: str
    platform: PlatformName
    external_id: str
    thread_id: str
    title: str
    ai_enabled: bool
    is_private: bool
    member_count: int
    message_count: int
    decision_count: int
    last_message_preview: str
    last_message_at: datetime
    created_at: datetime


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    org_id: str
    sender_id: str
    sender_name: str
    is_bot: bool
    role: Literal["user", "assistant"]
    text: str
    timestamp: datetime
    edited: bool = False
    deleted: bool = False


class DecisionOut(BaseModel):
    id: str
    org_id: str
    conversation_id: str
    conversation_title: str
    platform: PlatformName
    title: str
    summary: str
    status: DecisionStatus
    owner: str
    action_items: list[str]
    decided_at: datetime


class AgentCreate(BaseModel):
    key: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=2, max_length=120)
    system_prompt: str = Field(min_length=5, max_length=8000)
    model_tier: str = Field(default="default", min_length=1, max_length=64)
    tool_allowlist: list[str] = Field(default_factory=list)
    limits: dict[str, Any] = Field(default_factory=dict)
    active: bool = True

    @field_validator("key")
    @classmethod
    def validate_key(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not _AGENT_KEY_RE.fullmatch(cleaned):
            raise ValueError(
                "key must be 2-64 lowercase letters, digits, '_' or '-'"
            )
        return cleaned

    @field_validator("display_name", "system_prompt", "model_tier")
    @classmethod
    def strip_text(cls, v: str) -> str:
        return v.strip()


class AgentUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    system_prompt: str | None = Field(default=None, min_length=5, max_length=8000)
    model_tier: str | None = Field(default=None, min_length=1, max_length=64)
    tool_allowlist: list[str] | None = None
    limits: dict[str, Any] | None = None
    active: bool | None = None

    @field_validator("display_name", "system_prompt", "model_tier")
    @classmethod
    def strip_optional_text(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None


class AgentOut(BaseModel):
    id: str
    org_id: str
    key: str
    display_name: str
    system_prompt: str
    model_tier: str
    tool_allowlist: list[str]
    limits: dict[str, Any]
    active: bool
    created_at: datetime
    updated_at: datetime


class GroupPermissionUpdate(BaseModel):
    enabled: bool = True
    is_private: bool = False
    allowed_actions: list[str] = Field(
        default_factory=lambda: sorted(DEFAULT_ALLOWED_ACTIONS)
    )
    admin_ids: list[str] = Field(default_factory=list)
    platform: PlatformName | None = None
    title: str | None = Field(default=None, max_length=150)
    private_member_ids: list[str] | None = None
    blocked_sender_ids: list[str] | None = None

    @field_validator("allowed_actions")
    @classmethod
    def validate_actions(cls, actions: list[str]) -> list[str]:
        normalised: list[str] = []
        for raw in actions:
            item = raw.strip().lower()
            if item not in VALID_ACTIONS:
                raise ValueError(
                    f"Unsupported action {raw!r}; allowed actions: {sorted(VALID_ACTIONS)}"
                )
            if item not in normalised:
                normalised.append(item)
        return normalised

    @field_validator("platform", mode="before")
    @classmethod
    def normalize_platform(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v


class GroupPermissionOut(BaseModel):
    group_id: str
    org_id: str
    platform: PlatformName
    thread_id: str
    title: str
    enabled: bool
    is_private: bool
    allowed_actions: list[str]
    admin_ids: list[str]
    private_member_ids: list[str]
    blocked_sender_ids: list[str]
    updated_at: datetime


class InvoiceOut(BaseModel):
    id: str
    date: str
    amount_usd: float
    status: Literal["paid", "upcoming", "open"]
    plan: PlanTier
    description: str


class OrgUsageOut(BaseModel):
    org_id: str
    plan: PlanTier
    billing_period: str
    monthly_replies: int
    monthly_reply_limit: int
    daily_reply_limit: int
    seats_used: int
    seat_limit: int
    active_channels: int
    channel_limit: int
    storage_mb: float
    storage_limit_mb: float
    data_retention_days: int
    overage_alert_percent: int
    byo_api_key_configured: bool
    invoices: list[InvoiceOut]


class DeleteResultOut(BaseModel):
    deleted: bool = True
    id: str


# ---------------------------------------------------------------------------
# Internal In-Memory Multi-Org Store Records
# ---------------------------------------------------------------------------


@dataclass
class _OrgRecord:
    id: str
    name: str
    slug: str
    plan: PlanTier
    domain: str | None
    default_provider: str
    default_model: str
    sso_enabled: bool
    data_retention_days: int
    daily_reply_limit: int
    byo_api_key_configured: bool
    byo_api_key_provider: str | None
    overage_alert_percent: int
    created_at: datetime
    updated_at: datetime
    monthly_replies: int = 0
    storage_mb: float = 12.4
    members: dict[str, MemberOut] = field(default_factory=dict)
    integrations: dict[str, IntegrationOut] = field(default_factory=dict)
    conversations: dict[str, ConversationOut] = field(default_factory=dict)
    messages: dict[str, list[MessageOut]] = field(default_factory=dict)
    decisions: dict[str, DecisionOut] = field(default_factory=dict)
    agents: dict[str, AgentOut] = field(default_factory=dict)
    permissions: dict[str, GroupPermissionOut] = field(default_factory=dict)
    invoices: list[InvoiceOut] = field(default_factory=list)


def _default_starter_agents(org_id: str, created_at: datetime) -> dict[str, AgentOut]:
    general = AgentOut(
        id=f"agt_{org_id}_general",
        org_id=org_id,
        key="kreuu_teammate",
        display_name="General KREUU Teammate",
        system_prompt=(
            "You are KREUU, a sharp, concise AI teammate embedded in group chat. "
            "Summarise discussions accurately, highlight open decisions, and never "
            "leak context outside this group's isolated memory thread."
        ),
        model_tier="default",
        tool_allowlist=["chat", "summarise", "brainstorm"],
        limits={"max_tokens": 1024, "temperature": 0.4},
        active=True,
        created_at=created_at,
        updated_at=created_at,
    )
    researcher = AgentOut(
        id=f"agt_{org_id}_research",
        org_id=org_id,
        key="research_analyst",
        display_name="Research Analyst",
        system_prompt=(
            "Provide structured comparisons, trade-off matrices, and source-checked "
            "technical answers tailored to the team's active project context."
        ),
        model_tier="reasoning",
        tool_allowlist=["research", "summarise"],
        limits={"max_tokens": 2048, "temperature": 0.2},
        active=True,
        created_at=created_at,
        updated_at=created_at,
    )
    extractor = AgentOut(
        id=f"agt_{org_id}_actions",
        org_id=org_id,
        key="action_extractor",
        display_name="Decision & Action Extractor",
        system_prompt=(
            "Identify committed decisions, owners, and due dates from group threads "
            "and write clean entries to the organisation Decision Ledger."
        ),
        model_tier="fast",
        tool_allowlist=["extract_actions", "summarise"],
        limits={"max_tokens": 768, "temperature": 0.1},
        active=True,
        created_at=created_at,
        updated_at=created_at,
    )
    return {a.id: a for a in (general, researcher, extractor)}


def _build_seed_orgs() -> dict[str, _OrgRecord]:
    now = _now()

    # ------------------------------------------------------------------
    # 1. ChowKart (Pro) — mirrors the live KREUU Slack workspace
    # ------------------------------------------------------------------
    ck_id = "org_chowkart"
    ck_created = now - timedelta(days=48)
    ck = _OrgRecord(
        id=ck_id,
        name="ChowKart",
        slug="chowkart",
        plan="pro",
        domain="chowkart.io",
        default_provider="claude",
        default_model="claude-sonnet-4-5",
        sso_enabled=False,
        data_retention_days=180,
        daily_reply_limit=500,
        byo_api_key_configured=False,
        byo_api_key_provider=None,
        overage_alert_percent=80,
        created_at=ck_created,
        updated_at=now - timedelta(hours=2),
        monthly_replies=3420,
        storage_mb=412.6,
        agents=_default_starter_agents(ck_id, ck_created),
        invoices=[
            InvoiceOut(
                id="inv_ck_2026_12",
                date="2026-12-01",
                amount_usd=49.0,
                status="paid",
                plan="pro",
                description="KREUU Pro Plan — December 2026 (25 seats)",
            ),
            InvoiceOut(
                id="inv_ck_2026_11",
                date="2026-11-01",
                amount_usd=49.0,
                status="paid",
                plan="pro",
                description="KREUU Pro Plan — November 2026 (25 seats)",
            ),
        ],
    )
    for m in (
        MemberOut(
            id="mem_ck_quadri",
            org_id=ck_id,
            email="quadri@chowkart.io",
            display_name="Quadri Adeyemi",
            role="owner",
            status="active",
            joined_at=ck_created,
        ),
        MemberOut(
            id="mem_ck_ada",
            org_id=ck_id,
            email="ada@chowkart.io",
            display_name="Ada Okafor",
            role="admin",
            status="active",
            joined_at=ck_created + timedelta(days=2),
        ),
        MemberOut(
            id="mem_ck_beryl",
            org_id=ck_id,
            email="beryl@chowkart.io",
            display_name="Beryl Mensah",
            role="member",
            status="active",
            joined_at=ck_created + timedelta(days=5),
        ),
        MemberOut(
            id="mem_ck_tee",
            org_id=ck_id,
            email="tee@chowkart.io",
            display_name="Tee Balogun",
            role="viewer",
            status="invited",
            joined_at=now - timedelta(days=1),
        ),
    ):
        ck.members[m.id] = m

    for integ in (
        IntegrationOut(
            id="int_ck_slack",
            org_id=ck_id,
            platform="slack",
            label="ChowKart HQ Slack",
            external_workspace_id="T0CM2SEF3PF",
            webhook_verified=True,
            status="connected",
            webhook_path="/webhooks/slack",
            bot_handle="@kreuu",
            channel_count=6,
            backfill_enabled=True,
            connected_at=ck_created + timedelta(days=1),
        ),
        IntegrationOut(
            id="int_ck_telegram",
            org_id=ck_id,
            platform="telegram",
            label="ChowKart Ops Telegram",
            external_workspace_id="-1006051999802",
            webhook_verified=True,
            status="connected",
            webhook_path="/webhooks/telegram",
            bot_handle="@kreuu_ops_bot",
            channel_count=2,
            backfill_enabled=True,
            connected_at=ck_created + timedelta(days=9),
        ),
    ):
        ck.integrations[integ.id] = integ

    ck_conv1_ext = "T0CM2SEF3PF-C0CMA2B5YSD"
    ck_conv2_ext = "-1006051999802"
    ck_conv1_id = "conv_ck_slack_launch"
    ck_conv2_id = "conv_ck_tg_ops"

    ck.messages[ck_conv1_id] = [
        MessageOut(
            id="msg_ck_101",
            conversation_id=ck_conv1_id,
            org_id=ck_id,
            sender_id="U01QUADRI",
            sender_name="Quadri",
            is_bot=False,
            role="user",
            text="Team, should we roll out instant rider payouts to Lagos Zone B this Friday or wait for Stripe webhook retries?",
            timestamp=now - timedelta(hours=5, minutes=20),
        ),
        MessageOut(
            id="msg_ck_102",
            conversation_id=ck_conv1_id,
            org_id=ck_id,
            sender_id="U02ADA",
            sender_name="Ada",
            is_bot=False,
            role="user",
            text="Idempotency keys are live in staging. @kreuu summarise the rollout checklist and log our Friday go-live decision.",
            timestamp=now - timedelta(hours=5, minutes=12),
        ),
        MessageOut(
            id="msg_ck_103",
            conversation_id=ck_conv1_id,
            org_id=ck_id,
            sender_id="kreuu-bot",
            sender_name="KREUU",
            is_bot=True,
            role="assistant",
            text="Logged decision: Ship instant rider payouts to Lagos Zone B on Friday 14:00 WAT once staging webhook retry soak finishes. Owners: Ada (webhook telemetry), Beryl (rider SMS notice).",
            timestamp=now - timedelta(hours=5, minutes=11),
        ),
    ]
    ck.messages[ck_conv2_id] = [
        MessageOut(
            id="msg_ck_201",
            conversation_id=ck_conv2_id,
            org_id=ck_id,
            sender_id="778102",
            sender_name="Beryl",
            is_bot=False,
            role="user",
            text="@kreuu_ops_bot compare cold-chain courier SLAs for Lekki vs Ikeja hubs.",
            timestamp=now - timedelta(hours=2, minutes=40),
        ),
        MessageOut(
            id="msg_ck_202",
            conversation_id=ck_conv2_id,
            org_id=ck_id,
            sender_id="kreuu-bot",
            sender_name="KREUU",
            is_bot=True,
            role="assistant",
            text="Lekki averages 24m median dispatch vs 31m in Ikeja during peak rain hours; recommend shifting 2 backup bikes to Ikeja hub between 17:00-20:00.",
            timestamp=now - timedelta(hours=2, minutes=39),
        ),
    ]

    ck.decisions["dec_ck_1"] = DecisionOut(
        id="dec_ck_1",
        org_id=ck_id,
        conversation_id=ck_conv1_id,
        conversation_title="#product-launch",
        platform="slack",
        title="Launch instant rider payouts for Lagos Zone B on Friday",
        summary="Approved rollout at 14:00 WAT pending 24h webhook retry soak in staging.",
        status="active",
        owner="Ada Okafor",
        action_items=[
            "Verify Stripe webhook retry telemetry in staging (Ada)",
            "Queue rider SMS rollout notification (Beryl)",
        ],
        decided_at=now - timedelta(hours=5, minutes=11),
    )
    ck.decisions["dec_ck_2"] = DecisionOut(
        id="dec_ck_2",
        org_id=ck_id,
        conversation_id=ck_conv2_id,
        conversation_title="ChowKart Ops Dispatch",
        platform="telegram",
        title="Rebalance peak-hour courier fleet toward Ikeja hub",
        summary="Move 2 reserve riders to Ikeja hub from 17:00-20:00 WAT to cut peak SLA variance.",
        status="active",
        owner="Beryl Mensah",
        action_items=[
            "Update dispatch zone schedule for Ikeja (Beryl)",
        ],
        decided_at=now - timedelta(hours=2, minutes=35),
    )

    ck.conversations[ck_conv1_id] = ConversationOut(
        id=ck_conv1_id,
        org_id=ck_id,
        workspace_id=ck_id,
        platform="slack",
        external_id=ck_conv1_ext,
        thread_id=make_thread_id("slack", ck_conv1_ext),
        title="#product-launch",
        ai_enabled=True,
        is_private=False,
        member_count=12,
        message_count=len(ck.messages[ck_conv1_id]),
        decision_count=1,
        last_message_preview=ck.messages[ck_conv1_id][-1].text[:120],
        last_message_at=ck.messages[ck_conv1_id][-1].timestamp,
        created_at=ck_created + timedelta(days=1),
    )
    ck.conversations[ck_conv2_id] = ConversationOut(
        id=ck_conv2_id,
        org_id=ck_id,
        workspace_id=ck_id,
        platform="telegram",
        external_id=ck_conv2_ext,
        thread_id=make_thread_id("telegram", ck_conv2_ext),
        title="ChowKart Ops Dispatch",
        ai_enabled=True,
        is_private=True,
        member_count=7,
        message_count=len(ck.messages[ck_conv2_id]),
        decision_count=1,
        last_message_preview=ck.messages[ck_conv2_id][-1].text[:120],
        last_message_at=ck.messages[ck_conv2_id][-1].timestamp,
        created_at=ck_created + timedelta(days=9),
    )

    ck.permissions[ck_conv1_ext] = GroupPermissionOut(
        group_id=ck_conv1_ext,
        org_id=ck_id,
        platform="slack",
        thread_id=make_thread_id("slack", ck_conv1_ext),
        title="#product-launch",
        enabled=True,
        is_private=False,
        allowed_actions=sorted(DEFAULT_ALLOWED_ACTIONS),
        admin_ids=["U01QUADRI", "U02ADA"],
        private_member_ids=[],
        blocked_sender_ids=[],
        updated_at=now - timedelta(hours=5),
    )
    ck.permissions[ck_conv2_ext] = GroupPermissionOut(
        group_id=ck_conv2_ext,
        org_id=ck_id,
        platform="telegram",
        thread_id=make_thread_id("telegram", ck_conv2_ext),
        title="ChowKart Ops Dispatch",
        enabled=True,
        is_private=True,
        allowed_actions=["chat", "extract_actions", "summarise"],
        admin_ids=["778102"],
        private_member_ids=["778102", "778109"],
        blocked_sender_ids=[],
        updated_at=now - timedelta(hours=2),
    )

    # ------------------------------------------------------------------
    # 2. Acme Labs (Enterprise) — demonstrates strict cross-org isolation
    # ------------------------------------------------------------------
    ac_id = "org_acmelabs"
    ac_created = now - timedelta(days=110)
    ac = _OrgRecord(
        id=ac_id,
        name="Acme Labs",
        slug="acme-labs",
        plan="enterprise",
        domain="acmelabs.ai",
        default_provider="openai",
        default_model="gpt-4o",
        sso_enabled=True,
        data_retention_days=365,
        daily_reply_limit=5000,
        byo_api_key_configured=True,
        byo_api_key_provider="openai",
        overage_alert_percent=85,
        created_at=ac_created,
        updated_at=now - timedelta(hours=1),
        monthly_replies=28940,
        storage_mb=4820.5,
        agents=_default_starter_agents(ac_id, ac_created),
        invoices=[
            InvoiceOut(
                id="inv_ac_2026_12",
                date="2026-12-01",
                amount_usd=299.0,
                status="paid",
                plan="enterprise",
                description="KREUU Enterprise — December 2026 (SSO + BYOK + 250 seats)",
            ),
            InvoiceOut(
                id="inv_ac_2026_11",
                date="2026-11-01",
                amount_usd=299.0,
                status="paid",
                plan="enterprise",
                description="KREUU Enterprise — November 2026 (SSO + BYOK + 250 seats)",
            ),
        ],
    )
    for m in (
        MemberOut(
            id="mem_ac_elena",
            org_id=ac_id,
            email="elena@acmelabs.ai",
            display_name="Elena Vance",
            role="owner",
            status="active",
            joined_at=ac_created,
        ),
        MemberOut(
            id="mem_ac_marcus",
            org_id=ac_id,
            email="marcus@acmelabs.ai",
            display_name="Marcus Chen",
            role="admin",
            status="active",
            joined_at=ac_created + timedelta(days=4),
        ),
        MemberOut(
            id="mem_ac_priya",
            org_id=ac_id,
            email="priya@acmelabs.ai",
            display_name="Priya Nair",
            role="member",
            status="active",
            joined_at=ac_created + timedelta(days=12),
        ),
    ):
        ac.members[m.id] = m

    for integ in (
        IntegrationOut(
            id="int_ac_slack",
            org_id=ac_id,
            platform="slack",
            label="Acme Enterprise Grid",
            external_workspace_id="T9ACME00123",
            webhook_verified=True,
            status="connected",
            webhook_path="/webhooks/slack",
            bot_handle="@kreuu",
            channel_count=18,
            backfill_enabled=True,
            connected_at=ac_created + timedelta(days=1),
        ),
        IntegrationOut(
            id="int_ac_discord",
            org_id=ac_id,
            platform="discord",
            label="Acme Developer Guild",
            external_workspace_id="99812039481203948",
            webhook_verified=True,
            status="connected",
            webhook_path="/webhooks/discord",
            bot_handle="/kreuu",
            channel_count=9,
            backfill_enabled=False,
            connected_at=ac_created + timedelta(days=14),
        ),
    ):
        ac.integrations[integ.id] = integ

    ac_conv1_ext = "T9ACME00123-C9SECARCH01"
    ac_conv2_ext = "99812039481203948-platform-eng"
    ac_conv1_id = "conv_ac_slack_sec"
    ac_conv2_id = "conv_ac_discord_eng"

    ac.messages[ac_conv1_id] = [
        MessageOut(
            id="msg_ac_101",
            conversation_id=ac_conv1_id,
            org_id=ac_id,
            sender_id="U9ELENA",
            sender_name="Elena",
            is_bot=False,
            role="user",
            text="@kreuu confirm SOC2 retention policy for all private security channels.",
            timestamp=now - timedelta(hours=3, minutes=15),
        ),
        MessageOut(
            id="msg_ac_102",
            conversation_id=ac_conv1_id,
            org_id=ac_id,
            sender_id="kreuu-bot",
            sender_name="KREUU",
            is_bot=True,
            role="assistant",
            text="Acme Labs Enterprise retention is locked to 365 days with SAML SSO enforcement and strict per-channel thread isolation (slack:T9ACME00123-C9SECARCH01).",
            timestamp=now - timedelta(hours=3, minutes=14),
        ),
    ]
    ac.messages[ac_conv2_id] = [
        MessageOut(
            id="msg_ac_201",
            conversation_id=ac_conv2_id,
            org_id=ac_id,
            sender_id="D9MARCUS",
            sender_name="Marcus",
            is_bot=False,
            role="user",
            text="/kreuu draft migration plan from v1 webhooks to Celery workers.",
            timestamp=now - timedelta(hours=1, minutes=20),
        ),
        MessageOut(
            id="msg_ac_202",
            conversation_id=ac_conv2_id,
            org_id=ac_id,
            sender_id="kreuu-bot",
            sender_name="KREUU",
            is_bot=True,
            role="assistant",
            text="Phase 1: Enable Redis conversation store. Phase 2: Switch KREUU_DISPATCH_MODE=celery on canary pods. Phase 3: Monitor /health/ready queue latency.",
            timestamp=now - timedelta(hours=1, minutes=19),
        ),
    ]

    ac.decisions["dec_ac_1"] = DecisionOut(
        id="dec_ac_1",
        org_id=ac_id,
        conversation_id=ac_conv1_id,
        conversation_title="#security-architecture",
        platform="slack",
        title="Enforce SAML SSO + 365-day audit retention across Acme Labs",
        summary="All private channels require explicit allowlists and BYO OpenAI enterprise keys.",
        status="active",
        owner="Elena Vance",
        action_items=[
            "Rotate OpenAI enterprise key on Q1 boundary (Elena)",
            "Audit private channel membership allowlist (Marcus)",
        ],
        decided_at=now - timedelta(hours=3, minutes=10),
    )

    ac.conversations[ac_conv1_id] = ConversationOut(
        id=ac_conv1_id,
        org_id=ac_id,
        workspace_id=ac_id,
        platform="slack",
        external_id=ac_conv1_ext,
        thread_id=make_thread_id("slack", ac_conv1_ext),
        title="#security-architecture",
        ai_enabled=True,
        is_private=True,
        member_count=5,
        message_count=len(ac.messages[ac_conv1_id]),
        decision_count=1,
        last_message_preview=ac.messages[ac_conv1_id][-1].text[:120],
        last_message_at=ac.messages[ac_conv1_id][-1].timestamp,
        created_at=ac_created + timedelta(days=2),
    )
    ac.conversations[ac_conv2_id] = ConversationOut(
        id=ac_conv2_id,
        org_id=ac_id,
        workspace_id=ac_id,
        platform="discord",
        external_id=ac_conv2_ext,
        thread_id=make_thread_id("discord", ac_conv2_ext),
        title="#platform-eng",
        ai_enabled=True,
        is_private=False,
        member_count=19,
        message_count=len(ac.messages[ac_conv2_id]),
        decision_count=0,
        last_message_preview=ac.messages[ac_conv2_id][-1].text[:120],
        last_message_at=ac.messages[ac_conv2_id][-1].timestamp,
        created_at=ac_created + timedelta(days=14),
    )

    ac.permissions[ac_conv1_ext] = GroupPermissionOut(
        group_id=ac_conv1_ext,
        org_id=ac_id,
        platform="slack",
        thread_id=make_thread_id("slack", ac_conv1_ext),
        title="#security-architecture",
        enabled=True,
        is_private=True,
        allowed_actions=["chat", "extract_actions", "research", "summarise"],
        admin_ids=["U9ELENA", "U9MARCUS"],
        private_member_ids=["U9ELENA", "U9MARCUS", "U9PRIYA"],
        blocked_sender_ids=[],
        updated_at=now - timedelta(hours=3),
    )
    ac.permissions[ac_conv2_ext] = GroupPermissionOut(
        group_id=ac_conv2_ext,
        org_id=ac_id,
        platform="discord",
        thread_id=make_thread_id("discord", ac_conv2_ext),
        title="#platform-eng",
        enabled=True,
        is_private=False,
        allowed_actions=sorted(DEFAULT_ALLOWED_ACTIONS),
        admin_ids=["D9MARCUS"],
        private_member_ids=[],
        blocked_sender_ids=[],
        updated_at=now - timedelta(hours=1),
    )

    # ------------------------------------------------------------------
    # 3. Founders Sandbox (Free) — starter workspace
    # ------------------------------------------------------------------
    fs_id = "org_founders"
    fs_created = now - timedelta(days=10)
    fs = _OrgRecord(
        id=fs_id,
        name="Founders Sandbox",
        slug="founders-sandbox",
        plan="free",
        domain="founders.dev",
        default_provider="claude",
        default_model="claude-sonnet-4-5",
        sso_enabled=False,
        data_retention_days=30,
        daily_reply_limit=50,
        byo_api_key_configured=False,
        byo_api_key_provider=None,
        overage_alert_percent=80,
        created_at=fs_created,
        updated_at=now - timedelta(hours=6),
        monthly_replies=118,
        storage_mb=24.8,
        agents=_default_starter_agents(fs_id, fs_created),
        invoices=[
            InvoiceOut(
                id="inv_fs_2026_12",
                date="2026-12-01",
                amount_usd=0.0,
                status="paid",
                plan="free",
                description="KREUU Free Sandbox — December 2026",
            )
        ],
    )
    fs.members["mem_fs_sam"] = MemberOut(
        id="mem_fs_sam",
        org_id=fs_id,
        email="sam@founders.dev",
        display_name="Samira Osei",
        role="owner",
        status="active",
        joined_at=fs_created,
    )
    fs.integrations["int_fs_tg"] = IntegrationOut(
        id="int_fs_tg",
        org_id=fs_id,
        platform="telegram",
        label="Founders War Room",
        external_workspace_id="-1009912345678",
        webhook_verified=True,
        status="connected",
        webhook_path="/webhooks/telegram",
        bot_handle="@kreuu_sandbox_bot",
        channel_count=1,
        backfill_enabled=True,
        connected_at=fs_created + timedelta(days=1),
    )
    fs_conv_ext = "-1009912345678"
    fs_conv_id = "conv_fs_tg_warroom"
    fs.messages[fs_conv_id] = [
        MessageOut(
            id="msg_fs_101",
            conversation_id=fs_conv_id,
            org_id=fs_id,
            sender_id="554433",
            sender_name="Samira",
            is_bot=False,
            role="user",
            text="@kreuu_sandbox_bot brainstorm 3 launch taglines for our beta waitlist.",
            timestamp=now - timedelta(hours=8),
        ),
        MessageOut(
            id="msg_fs_102",
            conversation_id=fs_conv_id,
            org_id=fs_id,
            sender_id="kreuu-bot",
            sender_name="KREUU",
            is_bot=True,
            role="assistant",
            text="1. 'One shared brain inside every group chat.' 2. 'Decisions remembered, threads unscrambled.' 3. 'Bring AI into the room where your team already talks.'",
            timestamp=now - timedelta(hours=7, minutes=59),
        ),
    ]
    fs.conversations[fs_conv_id] = ConversationOut(
        id=fs_conv_id,
        org_id=fs_id,
        workspace_id=fs_id,
        platform="telegram",
        external_id=fs_conv_ext,
        thread_id=make_thread_id("telegram", fs_conv_ext),
        title="Founders War Room",
        ai_enabled=True,
        is_private=False,
        member_count=4,
        message_count=len(fs.messages[fs_conv_id]),
        decision_count=0,
        last_message_preview=fs.messages[fs_conv_id][-1].text[:120],
        last_message_at=fs.messages[fs_conv_id][-1].timestamp,
        created_at=fs_created + timedelta(days=1),
    )
    fs.permissions[fs_conv_ext] = GroupPermissionOut(
        group_id=fs_conv_ext,
        org_id=fs_id,
        platform="telegram",
        thread_id=make_thread_id("telegram", fs_conv_ext),
        title="Founders War Room",
        enabled=True,
        is_private=False,
        allowed_actions=sorted(DEFAULT_ALLOWED_ACTIONS),
        admin_ids=["554433"],
        private_member_ids=[],
        blocked_sender_ids=[],
        updated_at=now - timedelta(hours=7),
    )

    return {
        ck.id: ck,
        ac.id: ac,
        fs.id: fs,
    }


class MultiOrgStore:
    """Thread-safe in-memory multi-organisation store with strict tenant scoping."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._orgs: dict[str, _OrgRecord] = _build_seed_orgs()

    def reset(self) -> None:
        with self._lock:
            self._orgs = _build_seed_orgs()

    def _get_org_or_404(self, org_id: str) -> _OrgRecord:
        org = self._orgs.get(org_id)
        if org is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Organisation '{org_id}' not found.",
            )
        return org

    @staticmethod
    def _serialize_org(org: _OrgRecord) -> OrganizationOut:
        counts = OrgCounts(
            members=len(org.members),
            integrations=len(org.integrations),
            conversations=len(org.conversations),
            decisions=len(org.decisions),
            agents=len(org.agents),
        )
        return OrganizationOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            plan=org.plan,
            domain=org.domain,
            default_provider=org.default_provider,
            default_model=org.default_model,
            sso_enabled=org.sso_enabled,
            data_retention_days=org.data_retention_days,
            daily_reply_limit=org.daily_reply_limit,
            byo_api_key_configured=org.byo_api_key_configured,
            byo_api_key_provider=org.byo_api_key_provider,
            overage_alert_percent=org.overage_alert_percent,
            isolation_namespace=f"platform:{org.slug}-<group>",
            created_at=org.created_at,
            updated_at=org.updated_at,
            member_count=counts.members,
            integration_count=counts.integrations,
            conversation_count=counts.conversations,
            counts=counts,
        )

    # --- Organisations ---

    def list_orgs(self) -> list[OrganizationOut]:
        with self._lock:
            return [self._serialize_org(org) for org in self._orgs.values()]

    def create_org(self, payload: OrganizationCreate) -> OrganizationOut:
        with self._lock:
            resolved_slug = payload.slug or _slugify(payload.name)
            if any(existing.slug == resolved_slug for existing in self._orgs.values()):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"An organisation with slug '{resolved_slug}' already exists.",
                )

            now = _now()
            org_id = f"org_{uuid.uuid4().hex[:10]}"
            quotas = PLAN_QUOTAS[payload.plan]
            provider = payload.default_provider or "claude"
            default_models = {
                "claude": "claude-sonnet-4-5",
                "anthropic": "claude-sonnet-4-5",
                "openai": "gpt-4o",
                "gemini": "gemini-2.5-pro",
                "fake": "fake-model",
            }
            model = payload.default_model or default_models.get(provider, "claude-sonnet-4-5")

            record = _OrgRecord(
                id=org_id,
                name=payload.name,
                slug=resolved_slug,
                plan=payload.plan,
                domain=payload.domain,
                default_provider=provider,
                default_model=model,
                sso_enabled=payload.plan == "enterprise",
                data_retention_days=quotas["default_retention_days"],
                daily_reply_limit=quotas["default_daily_limit"],
                byo_api_key_configured=False,
                byo_api_key_provider=None,
                overage_alert_percent=80,
                created_at=now,
                updated_at=now,
                monthly_replies=0,
                storage_mb=0.0,
                agents=_default_starter_agents(org_id, now),
                invoices=[
                    InvoiceOut(
                        id=f"inv_{org_id}_{now.strftime('%Y_%m')}",
                        date=now.strftime("%Y-%m-%d"),
                        amount_usd=quotas["price_usd"],
                        status="paid" if quotas["price_usd"] == 0 else "upcoming",
                        plan=payload.plan,
                        description=f"KREUU {payload.plan.title()} Plan — Initial Period",
                    )
                ],
            )
            self._orgs[org_id] = record
            return self._serialize_org(record)

    def get_org(self, org_id: str) -> OrganizationOut:
        with self._lock:
            return self._serialize_org(self._get_org_or_404(org_id))

    def update_org(self, org_id: str, payload: OrganizationUpdate) -> OrganizationOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            updates = payload.model_dump(exclude_unset=True)
            for field_name, value in updates.items():
                setattr(org, field_name, value)
            if "byo_api_key_configured" in updates and not updates["byo_api_key_configured"]:
                org.byo_api_key_provider = None
            org.updated_at = _now()
            return self._serialize_org(org)

    def delete_org(self, org_id: str) -> DeleteResultOut:
        with self._lock:
            self._get_org_or_404(org_id)
            if len(self._orgs) <= 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot delete the sole remaining organisation.",
                )
            del self._orgs[org_id]
            return DeleteResultOut(deleted=True, id=org_id)

    # --- Members & RBAC ---

    def list_members(self, org_id: str) -> list[MemberOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            return list(org.members.values())

    def invite_member(self, org_id: str, payload: MemberCreate) -> MemberOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            email_lower = str(payload.email).lower()
            if any(str(m.email).lower() == email_lower for m in org.members.values()):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Member with email '{email_lower}' already exists in this organisation.",
                )
            member = MemberOut(
                id=f"mem_{uuid.uuid4().hex[:10]}",
                org_id=org.id,
                email=payload.email,
                display_name=payload.display_name,
                role=payload.role,
                status="invited",
                joined_at=_now(),
            )
            org.members[member.id] = member
            org.updated_at = _now()
            return member

    def update_member(
        self, org_id: str, member_id: str, payload: MemberUpdate
    ) -> MemberOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            existing = org.members.get(member_id)
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Member '{member_id}' not found in organisation '{org_id}'.",
                )
            updates = payload.model_dump(exclude_unset=True)
            updated = existing.model_copy(update=updates)
            org.members[member_id] = updated
            org.updated_at = _now()
            return updated

    def delete_member(self, org_id: str, member_id: str) -> DeleteResultOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            if member_id not in org.members:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Member '{member_id}' not found in organisation '{org_id}'.",
                )
            del org.members[member_id]
            org.updated_at = _now()
            return DeleteResultOut(deleted=True, id=member_id)

    # --- Integrations ---

    def list_integrations(self, org_id: str) -> list[IntegrationOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            return list(org.integrations.values())

    def create_integration(
        self, org_id: str, payload: IntegrationCreate
    ) -> IntegrationOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            integration = IntegrationOut(
                id=f"int_{uuid.uuid4().hex[:10]}",
                org_id=org.id,
                platform=payload.platform,
                label=payload.label,
                external_workspace_id=payload.external_workspace_id,
                webhook_verified=payload.webhook_verified,
                status="connected" if payload.webhook_verified else "pending_verification",
                webhook_path=f"/webhooks/{payload.platform}",
                bot_handle=payload.bot_handle,
                channel_count=payload.channel_count,
                backfill_enabled=payload.platform in {"slack", "telegram"},
                connected_at=_now(),
            )
            org.integrations[integration.id] = integration
            org.updated_at = _now()
            return integration

    def delete_integration(self, org_id: str, integration_id: str) -> DeleteResultOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            if integration_id not in org.integrations:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Integration '{integration_id}' not found in organisation '{org_id}'.",
                )
            del org.integrations[integration_id]
            org.updated_at = _now()
            return DeleteResultOut(deleted=True, id=integration_id)

    def get_slack_install_url(
        self, org_id: str, base_url: str
    ) -> SlackInstallUrlOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            client_id = (os.getenv("SLACK_CLIENT_ID") or "").strip()
            public_base = (
                os.getenv("KREUU_PUBLIC_BASE_URL") or base_url.rstrip("/")
            ).rstrip("/")
            redirect_uri = (
                os.getenv("SLACK_REDIRECT_URI")
                or f"{public_base}/api/orgs/{org.id}/integrations/slack/callback"
            ).strip()
            state = f"org:{org.id}:{org.slug}"

            configured = bool(client_id)
            effective_client_id = client_id if configured else "YOUR_SLACK_CLIENT_ID"
            query = urlencode(
                {
                    "client_id": effective_client_id,
                    "scope": ",".join(SLACK_OAUTH_SCOPES),
                    "redirect_uri": redirect_uri,
                    "state": state,
                }
            )
            install_url = f"https://slack.com/oauth/v2/authorize?{query}"

            if configured:
                instructions = (
                    "Slack OAuth v2 is configured. Open install_url to authorise a Slack "
                    f"workspace and bind it to {org.name}."
                )
            else:
                instructions = (
                    "Setup preview: set SLACK_CLIENT_ID (and SLACK_CLIENT_SECRET) in backend/.env "
                    "and register the redirect_uri in your Slack App OAuth & Permissions settings "
                    "to enable live multi-workspace Slack installs."
                )

            return SlackInstallUrlOut(
                org_id=org.id,
                configured=configured,
                mode="live" if configured else "setup_preview",
                install_url=install_url,
                client_id_present=configured,
                required_scopes=list(SLACK_OAUTH_SCOPES),
                redirect_uri=redirect_uri,
                state=state,
                setup_instructions=instructions,
            )

    # --- Conversations & Decisions (strict org_id isolation) ---

    def list_conversations(
        self,
        org_id: str,
        *,
        platform: PlatformName | None = None,
        q: str | None = None,
    ) -> list[ConversationOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            items = list(org.conversations.values())
            if platform is not None:
                items = [c for c in items if c.platform == platform]
            if q:
                needle = q.strip().lower()
                items = [
                    c
                    for c in items
                    if needle in c.title.lower()
                    or needle in c.thread_id.lower()
                    or needle in c.external_id.lower()
                ]
            return items

    def list_conversation_messages(
        self, org_id: str, conv_id: str
    ) -> list[MessageOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            if conv_id not in org.conversations:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Conversation '{conv_id}' not found in organisation '{org_id}'.",
                )
            return list(org.messages.get(conv_id, []))

    def list_decisions(
        self, org_id: str, *, conversation_id: str | None = None
    ) -> list[DecisionOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            items = list(org.decisions.values())
            if conversation_id is not None:
                if conversation_id not in org.conversations:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=(
                            f"Conversation '{conversation_id}' not found in "
                            f"organisation '{org_id}'."
                        ),
                    )
                items = [d for d in items if d.conversation_id == conversation_id]
            return items

    # --- Agents ---

    def list_agents(self, org_id: str) -> list[AgentOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            return list(org.agents.values())

    def create_agent(self, org_id: str, payload: AgentCreate) -> AgentOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            if any(a.key == payload.key for a in org.agents.values()):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent with key '{payload.key}' already exists in this organisation.",
                )
            now = _now()
            agent = AgentOut(
                id=f"agt_{uuid.uuid4().hex[:10]}",
                org_id=org.id,
                key=payload.key,
                display_name=payload.display_name,
                system_prompt=payload.system_prompt,
                model_tier=payload.model_tier,
                tool_allowlist=list(payload.tool_allowlist),
                limits=dict(payload.limits),
                active=payload.active,
                created_at=now,
                updated_at=now,
            )
            org.agents[agent.id] = agent
            org.updated_at = now
            return agent

    def update_agent(
        self, org_id: str, agent_id: str, payload: AgentUpdate
    ) -> AgentOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            existing = org.agents.get(agent_id)
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Agent '{agent_id}' not found in organisation '{org_id}'.",
                )
            updates = payload.model_dump(exclude_unset=True)
            updates["updated_at"] = _now()
            updated = existing.model_copy(update=updates)
            org.agents[agent_id] = updated
            org.updated_at = updates["updated_at"]
            return updated

    # --- Group Permissions ---

    def list_permissions(self, org_id: str) -> list[GroupPermissionOut]:
        with self._lock:
            org = self._get_org_or_404(org_id)
            return list(org.permissions.values())

    def upsert_permission(
        self, org_id: str, group_id: str, payload: GroupPermissionUpdate
    ) -> GroupPermissionOut:
        with self._lock:
            org = self._get_org_or_404(org_id)

            # Support looking up by raw group_id or full "platform:group_id" thread_id.
            existing = org.permissions.get(group_id)
            resolved_group_id = group_id
            inferred_platform: PlatformName | None = payload.platform

            if existing is None:
                for perm in org.permissions.values():
                    if perm.thread_id == group_id:
                        existing = perm
                        resolved_group_id = perm.group_id
                        break

            if existing is None and ":" in group_id:
                prefix, rest = group_id.split(":", 1)
                if prefix in {"slack", "telegram", "discord"}:
                    inferred_platform = inferred_platform or prefix  # type: ignore[assignment]
                    resolved_group_id = rest
                    existing = org.permissions.get(resolved_group_id)

            # Strict cross-org guard: never allow one org to overwrite another org's group_id.
            if existing is None:
                for other_id, other_org in self._orgs.items():
                    if other_id != org_id and (
                        resolved_group_id in other_org.permissions
                        or any(
                            p.thread_id == group_id
                            for p in other_org.permissions.values()
                        )
                    ):
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Group '{group_id}' not found in organisation '{org_id}'.",
                        )

            platform: PlatformName = (
                inferred_platform
                or (existing.platform if existing is not None else "slack")
            )
            try:
                thread_id = make_thread_id(platform, resolved_group_id)
            except InvalidGroupError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc

            now = _now()
            title = (
                payload.title
                or (existing.title if existing is not None else resolved_group_id)
            )
            private_members = (
                list(payload.private_member_ids)
                if payload.private_member_ids is not None
                else (list(existing.private_member_ids) if existing else [])
            )
            blocked_senders = (
                list(payload.blocked_sender_ids)
                if payload.blocked_sender_ids is not None
                else (list(existing.blocked_sender_ids) if existing else [])
            )

            updated = GroupPermissionOut(
                group_id=resolved_group_id,
                org_id=org.id,
                platform=platform,
                thread_id=thread_id,
                title=title,
                enabled=payload.enabled,
                is_private=payload.is_private,
                allowed_actions=list(payload.allowed_actions),
                admin_ids=list(payload.admin_ids),
                private_member_ids=private_members,
                blocked_sender_ids=blocked_senders,
                updated_at=now,
            )
            org.permissions[resolved_group_id] = updated

            # Keep matching conversation metadata in sync within this org.
            for conv_id, conv in list(org.conversations.items()):
                if conv.external_id == resolved_group_id or conv.thread_id == thread_id:
                    org.conversations[conv_id] = conv.model_copy(
                        update={
                            "ai_enabled": payload.enabled,
                            "is_private": payload.is_private,
                        }
                    )

            org.updated_at = now
            return updated

    # --- Usage & Billing ---

    def get_usage(self, org_id: str) -> OrgUsageOut:
        with self._lock:
            org = self._get_org_or_404(org_id)
            quotas = PLAN_QUOTAS[org.plan]
            return OrgUsageOut(
                org_id=org.id,
                plan=org.plan,
                billing_period=_now().strftime("%Y-%m"),
                monthly_replies=org.monthly_replies,
                monthly_reply_limit=quotas["monthly_reply_limit"],
                daily_reply_limit=org.daily_reply_limit,
                seats_used=len(org.members),
                seat_limit=quotas["seat_limit"],
                active_channels=len(org.conversations),
                channel_limit=quotas["channel_limit"],
                storage_mb=org.storage_mb,
                storage_limit_mb=quotas["storage_limit_mb"],
                data_retention_days=org.data_retention_days,
                overage_alert_percent=org.overage_alert_percent,
                byo_api_key_configured=org.byo_api_key_configured,
                invoices=list(org.invoices),
            )


_store = MultiOrgStore()


def reset_org_store() -> None:
    """Reset the in-memory multi-org store back to its clean seeded state (for tests)."""
    _store.reset()


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


@router.get("", response_model=list[OrganizationOut])
async def list_organizations() -> list[OrganizationOut]:
    """List all organisations with member, integration, and conversation counts."""
    return _store.list_orgs()


@router.post("", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_organization(payload: OrganizationCreate) -> OrganizationOut:
    """Create a new organisation with slug uniqueness validation."""
    return _store.create_org(payload)


@router.get("/{org_id}", response_model=OrganizationOut)
async def get_organization(org_id: str) -> OrganizationOut:
    """Return full details for one organisation."""
    return _store.get_org(org_id)


@router.patch("/{org_id}", response_model=OrganizationOut)
async def update_organization(
    org_id: str, payload: OrganizationUpdate
) -> OrganizationOut:
    """Update organisation settings, plan, AI defaults, SSO, retention, or BYOK flags."""
    return _store.update_org(org_id, payload)


@router.delete("/{org_id}", response_model=DeleteResultOut)
async def delete_organization(org_id: str) -> DeleteResultOut:
    """Archive/delete an organisation (returns 404 if missing, 409 if last remaining org)."""
    return _store.delete_org(org_id)


@router.get("/{org_id}/members", response_model=list[MemberOut])
async def list_members(org_id: str) -> list[MemberOut]:
    """List members belonging to the organisation."""
    return _store.list_members(org_id)


@router.post(
    "/{org_id}/members",
    response_model=MemberOut,
    status_code=status.HTTP_201_CREATED,
)
async def invite_member(org_id: str, payload: MemberCreate) -> MemberOut:
    """Invite a new member with an RBAC role to the organisation."""
    return _store.invite_member(org_id, payload)


@router.patch("/{org_id}/members/{member_id}", response_model=MemberOut)
async def update_member(
    org_id: str, member_id: str, payload: MemberUpdate
) -> MemberOut:
    """Update a member's RBAC role, display name, or status within the organisation."""
    return _store.update_member(org_id, member_id, payload)


@router.delete("/{org_id}/members/{member_id}", response_model=DeleteResultOut)
async def delete_member(org_id: str, member_id: str) -> DeleteResultOut:
    """Remove a member from the organisation."""
    return _store.delete_member(org_id, member_id)


@router.get("/{org_id}/integrations", response_model=list[IntegrationOut])
async def list_integrations(org_id: str) -> list[IntegrationOut]:
    """List platform integrations connected to the organisation."""
    return _store.list_integrations(org_id)


@router.post(
    "/{org_id}/integrations",
    response_model=IntegrationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_integration(
    org_id: str, payload: IntegrationCreate
) -> IntegrationOut:
    """Register a Slack, Telegram, or Discord integration for the organisation."""
    return _store.create_integration(org_id, payload)


@router.delete(
    "/{org_id}/integrations/{integration_id}", response_model=DeleteResultOut
)
async def delete_integration(org_id: str, integration_id: str) -> DeleteResultOut:
    """Disconnect a platform integration from the organisation."""
    return _store.delete_integration(org_id, integration_id)


@router.get(
    "/{org_id}/integrations/slack/install-url", response_model=SlackInstallUrlOut
)
async def get_slack_install_url(
    org_id: str, request: Request
) -> SlackInstallUrlOut:
    """Return a Slack OAuth v2 install URL (live if SLACK_CLIENT_ID is set, else preview)."""
    return _store.get_slack_install_url(org_id, str(request.base_url))


@router.get("/{org_id}/conversations", response_model=list[ConversationOut])
async def list_conversations(
    org_id: str,
    platform: PlatformName | None = Query(default=None),
    q: str | None = Query(default=None),
) -> list[ConversationOut]:
    """List isolated conversations scoped strictly to the organisation."""
    return _store.list_conversations(org_id, platform=platform, q=q)


@router.get(
    "/{org_id}/conversations/{conv_id}/messages", response_model=list[MessageOut]
)
async def list_conversation_messages(
    org_id: str, conv_id: str
) -> list[MessageOut]:
    """List messages for a conversation owned by the organisation (404 across orgs)."""
    return _store.list_conversation_messages(org_id, conv_id)


@router.get("/{org_id}/decisions", response_model=list[DecisionOut])
async def list_decisions(
    org_id: str,
    conversation_id: str | None = Query(default=None),
) -> list[DecisionOut]:
    """List extracted Decision Ledger items scoped strictly to the organisation."""
    return _store.list_decisions(org_id, conversation_id=conversation_id)


@router.get("/{org_id}/agents", response_model=list[AgentOut])
async def list_agents(org_id: str) -> list[AgentOut]:
    """List AI agent definitions configured for the organisation."""
    return _store.list_agents(org_id)


@router.post(
    "/{org_id}/agents",
    response_model=AgentOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_agent(org_id: str, payload: AgentCreate) -> AgentOut:
    """Create a new AI agent definition scoped to the organisation."""
    return _store.create_agent(org_id, payload)


@router.patch("/{org_id}/agents/{agent_id}", response_model=AgentOut)
async def update_agent(
    org_id: str, agent_id: str, payload: AgentUpdate
) -> AgentOut:
    """Update an AI agent definition owned by the organisation."""
    return _store.update_agent(org_id, agent_id, payload)


@router.get("/{org_id}/permissions", response_model=list[GroupPermissionOut])
async def list_permissions(org_id: str) -> list[GroupPermissionOut]:
    """List per-group AI permissions for the organisation."""
    return _store.list_permissions(org_id)


@router.put("/{org_id}/permissions/{group_id}", response_model=GroupPermissionOut)
async def put_permission(
    org_id: str, group_id: str, payload: GroupPermissionUpdate
) -> GroupPermissionOut:
    """Create or update AI permission settings for a group within the organisation."""
    return _store.upsert_permission(org_id, group_id, payload)


@router.get("/{org_id}/usage", response_model=OrgUsageOut)
async def get_usage(org_id: str) -> OrgUsageOut:
    """Return plan quotas, live seat/channel usage, retention, and invoice history."""
    return _store.get_usage(org_id)
