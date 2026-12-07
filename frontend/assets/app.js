/* ============================================================================
   KREUU Shared Frontend Runtime (assets/app.js)
   Exposes window.KreuuApp, manages multi-org state & JWT auth, provides
   resilient API client with seeded multi-org fallback, and auto-renders
   the shared KREUU App Shell around #page-root on <body class="app-body">.
   ============================================================================ */
(function () {
  'use strict';

  const STORAGE_KEYS = {
    TOKEN: 'kreuu_token',
    USER: 'kreuu_user',
    DEMO: 'kreuu_demo_mode',
    ORGS: 'kreuu_orgs_v1',
    ACTIVE_ORG: 'kreuu_active_org_v1',
    STORE: 'kreuu_local_store_v1',
  };

  const API_BASE =
    window.location.protocol === 'http:' || window.location.protocol === 'https:'
      ? ''
      : 'http://127.0.0.1:8000';

  const DEFAULT_DEMO_USER = {
    id: '00000000-0000-4000-8000-000000000001',
    email: 'dyvyne@kreuu.site',
    display_name: 'Dyvyne',
    created_at: '2026-11-18T10:00:00Z',
  };

  /* --------------------------------------------------------------------------
     Utilities
     -------------------------------------------------------------------------- */

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return {
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      }[ch];
    });
  }

  function slugify(str) {
    return String(str || '')
      .toLowerCase()
      .trim()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 48) || 'org-' + Math.random().toString(36).slice(2, 7);
  }

  function initials(name) {
    const parts = String(name || 'KR').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return 'KR';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function formatRelativeTime(iso) {
    if (!iso) return '—';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    const diffSec = Math.round((Date.now() - date.getTime()) / 1000);
    if (diffSec < 45) return 'just now';
    if (diffSec < 3600) return Math.floor(diffSec / 60) + 'm ago';
    if (diffSec < 86400) return Math.floor(diffSec / 3600) + 'h ago';
    if (diffSec < 172800) return 'Yesterday';
    if (diffSec < 604800) return Math.floor(diffSec / 86400) + 'd ago';
    return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  }

  function safeJsonParse(raw, fallback) {
    if (!raw) return fallback;
    try {
      return JSON.parse(raw);
    } catch (_err) {
      return fallback;
    }
  }

  function storageGet(key, fallback) {
    try {
      const raw = window.localStorage.getItem(key);
      return raw === null ? fallback : safeJsonParse(raw, fallback);
    } catch (_err) {
      return fallback;
    }
  }

  function storageSet(key, value) {
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch (_err) {
      // Ignore storage quota / private-mode errors
    }
  }

  function storageRemove(key) {
    try {
      window.localStorage.removeItem(key);
    } catch (_err) {
      // Ignore
    }
  }

  function hoursAgo(h) {
    return new Date(Date.now() - h * 3600 * 1000).toISOString();
  }

  function minsAgo(m) {
    return new Date(Date.now() - m * 60 * 1000).toISOString();
  }

  /* --------------------------------------------------------------------------
     Rich Seeded Multi-Org Store (fallback when backend/DB is unavailable)
     -------------------------------------------------------------------------- */

  function buildSeedStore() {
    const orgs = [
      {
        id: 'org-chowkart',
        name: 'ChowKart',
        slug: 'chowkart',
        plan: 'pro',
        domain: 'chowkart.io',
        default_provider: 'anthropic',
        default_model: 'claude-sonnet-4-20250514',
        sso_enabled: false,
        data_retention_days: 90,
        daily_reply_limit: 500,
        byo_api_key_configured: false,
        overage_alert_percent: 80,
        created_at: '2026-11-18T10:15:00Z',
        member_count: 4,
        integration_count: 2,
        conversation_count: 3,
      },
      {
        id: 'org-acme',
        name: 'Acme Labs',
        slug: 'acme-labs',
        plan: 'enterprise',
        domain: 'acmelabs.ai',
        default_provider: 'openai',
        default_model: 'gpt-4o',
        sso_enabled: true,
        data_retention_days: 365,
        daily_reply_limit: 2500,
        byo_api_key_configured: true,
        overage_alert_percent: 85,
        created_at: '2026-10-04T09:00:00Z',
        member_count: 5,
        integration_count: 3,
        conversation_count: 2,
      },
      {
        id: 'org-sandbox',
        name: 'Founders Sandbox',
        slug: 'founders-sandbox',
        plan: 'free',
        domain: 'sandbox.kreuu.site',
        default_provider: 'gemini',
        default_model: 'gemini-2.5-flash',
        sso_enabled: false,
        data_retention_days: 30,
        daily_reply_limit: 100,
        byo_api_key_configured: false,
        overage_alert_percent: 90,
        created_at: '2026-12-01T14:30:00Z',
        member_count: 2,
        integration_count: 1,
        conversation_count: 1,
      },
    ];

    const members = {
      'org-chowkart': [
        { id: 'mem-ck-1', org_id: 'org-chowkart', email: 'dyvyne@chowkart.io', display_name: 'Dyvyne', role: 'owner', status: 'active', joined_at: '2026-11-18T10:15:00Z' },
        { id: 'mem-ck-2', org_id: 'org-chowkart', email: 'dami@chowkart.io', display_name: 'Dami (Spacewalker)', role: 'admin', status: 'active', joined_at: '2026-11-18T11:00:00Z' },
        { id: 'mem-ck-3', org_id: 'org-chowkart', email: 'beryl@chowkart.io', display_name: 'Beryl', role: 'member', status: 'active', joined_at: '2026-11-20T09:30:00Z' },
        { id: 'mem-ck-4', org_id: 'org-chowkart', email: 'jpce@chowkart.io', display_name: 'JPCE', role: 'viewer', status: 'pending', joined_at: hoursAgo(6) },
      ],
      'org-acme': [
        { id: 'mem-ac-1', org_id: 'org-acme', email: 'ada@acmelabs.ai', display_name: 'Ada Okafor', role: 'owner', status: 'active', joined_at: '2026-10-04T09:00:00Z' },
        { id: 'mem-ac-2', org_id: 'org-acme', email: 'samir@acmelabs.ai', display_name: 'Samir Patel', role: 'admin', status: 'active', joined_at: '2026-10-06T12:00:00Z' },
        { id: 'mem-ac-3', org_id: 'org-acme', email: 'elena@acmelabs.ai', display_name: 'Elena Rostova', role: 'admin', status: 'active', joined_at: '2026-10-12T15:10:00Z' },
        { id: 'mem-ac-4', org_id: 'org-acme', email: 'tunde@acmelabs.ai', display_name: 'Tunde Bello', role: 'member', status: 'active', joined_at: '2026-11-02T08:45:00Z' },
        { id: 'mem-ac-5', org_id: 'org-acme', email: 'compliance@acmelabs.ai', display_name: 'Audit Bot', role: 'viewer', status: 'active', joined_at: '2026-11-15T10:00:00Z' },
      ],
      'org-sandbox': [
        { id: 'mem-sb-1', org_id: 'org-sandbox', email: 'dyvyne@kreuu.site', display_name: 'Dyvyne', role: 'owner', status: 'active', joined_at: '2026-12-01T14:30:00Z' },
        { id: 'mem-sb-2', org_id: 'org-sandbox', email: 'henry@kreuu.site', display_name: 'Henry', role: 'member', status: 'active', joined_at: '2026-12-02T16:20:00Z' },
      ],
    };

    const integrations = {
      'org-chowkart': [
        { id: 'int-ck-slack', org_id: 'org-chowkart', platform: 'slack', label: 'ChowKart Workspace', external_workspace_id: 'T0CM2SEF3PF', webhook_verified: true, status: 'connected', connected_channels: 2, history_backfilled: true, connected_at: '2026-11-19T14:22:00Z' },
        { id: 'int-ck-tg', org_id: 'org-chowkart', platform: 'telegram', label: '@kreuu_chowkart_bot', external_workspace_id: '-1006051999802', webhook_verified: true, status: 'connected', connected_channels: 1, history_backfilled: false, connected_at: '2026-11-26T09:10:00Z' },
      ],
      'org-acme': [
        { id: 'int-ac-slack', org_id: 'org-acme', platform: 'slack', label: 'Acme Labs Enterprise Grid', external_workspace_id: 'T99ACMELABS', webhook_verified: true, status: 'connected', connected_channels: 4, history_backfilled: true, connected_at: '2026-10-08T11:30:00Z' },
        { id: 'int-ac-discord', org_id: 'org-acme', platform: 'discord', label: 'Acme Research Guild', external_workspace_id: '118822994455667788', webhook_verified: true, status: 'connected', connected_channels: 2, history_backfilled: true, connected_at: '2026-10-14T16:45:00Z' },
        { id: 'int-ac-tg', org_id: 'org-acme', platform: 'telegram', label: '@acme_incident_bot', external_workspace_id: '-1009988776655', webhook_verified: true, status: 'connected', connected_channels: 1, history_backfilled: false, connected_at: '2026-11-01T08:00:00Z' },
      ],
      'org-sandbox': [
        { id: 'int-sb-discord', org_id: 'org-sandbox', platform: 'discord', label: 'Claude Builders Club', external_workspace_id: '129944556677889900', webhook_verified: true, status: 'connected', connected_channels: 1, history_backfilled: true, connected_at: '2026-12-01T15:00:00Z' },
      ],
    };

    const conversations = {
      'org-chowkart': [
        { id: 'conv-ck-eng', org_id: 'org-chowkart', platform: 'slack', title: '#engineering', thread_id: 'slack:T0CM2SEF3PF-C0CMA2B5YSD', external_group_id: 'T0CM2SEF3PF-C0CMA2B5YSD', participant_count: 6, message_count: 4, decision_count: 2, isolation_enforced: true, last_activity_at: minsAgo(14) },
        { id: 'conv-ck-ops', org_id: 'org-chowkart', platform: 'slack', title: '#launch-ops', thread_id: 'slack:T0CM2SEF3PF-C0LAUNCH99', external_group_id: 'T0CM2SEF3PF-C0LAUNCH99', participant_count: 5, message_count: 3, decision_count: 1, isolation_enforced: true, last_activity_at: hoursAgo(3) },
        { id: 'conv-ck-tg', org_id: 'org-chowkart', platform: 'telegram', title: 'Founders Ops', thread_id: 'telegram:-1006051999802', external_group_id: '-1006051999802', participant_count: 4, message_count: 3, decision_count: 1, isolation_enforced: true, last_activity_at: hoursAgo(8) },
      ],
      'org-acme': [
        { id: 'conv-ac-sec', org_id: 'org-acme', platform: 'slack', title: '#security-architecture', thread_id: 'slack:T99ACMELABS-C01SECARCH', external_group_id: 'T99ACMELABS-C01SECARCH', participant_count: 8, message_count: 3, decision_count: 2, isolation_enforced: true, last_activity_at: minsAgo(35) },
        { id: 'conv-ac-res', org_id: 'org-acme', platform: 'discord', title: '#model-evals', thread_id: 'discord:118822994455667788-9901', external_group_id: '118822994455667788-9901', participant_count: 5, message_count: 3, decision_count: 1, isolation_enforced: true, last_activity_at: hoursAgo(5) },
      ],
      'org-sandbox': [
        { id: 'conv-sb-mvp', org_id: 'org-sandbox', platform: 'discord', title: '#project-plan', thread_id: 'discord:129944556677889900-4410', external_group_id: '129944556677889900-4410', participant_count: 4, message_count: 4, decision_count: 2, isolation_enforced: true, last_activity_at: hoursAgo(2) },
      ],
    };

    const messages = {
      'conv-ck-eng': [
        { id: 'm-ck-1', conversation_id: 'conv-ck-eng', sender_name: 'Dami', sender_role: 'human', content: 'We need to switch the webhook dispatcher to Celery + Redis before Friday load testing.', created_at: hoursAgo(2), edited: false, deleted: false },
        { id: 'm-ck-2', conversation_id: 'conv-ck-eng', sender_name: 'Promise', sender_role: 'human', content: 'Agreed. Let us keep in_process as fallback for local dev so pytest never needs Redis.', created_at: hoursAgo(1.5), edited: true, deleted: false },
        { id: 'm-ck-3', conversation_id: 'conv-ck-eng', sender_name: 'Beryl', sender_role: 'human', content: '@KREUU summarise our staging rollout decision and who owns the Redis config.', created_at: minsAgo(16), edited: false, deleted: false },
        { id: 'm-ck-4', conversation_id: 'conv-ck-eng', sender_name: 'KREUU', sender_role: 'ai', content: 'Decision recorded for #engineering: staging will run Celery + Redis for webhook dispatch ahead of Friday load testing, while local dev retains in_process mode. Owner: Dami for Redis provisioning, Promise for CI verification.', created_at: minsAgo(14), edited: false, deleted: false },
      ],
      'conv-ck-ops': [
        { id: 'm-ck-5', conversation_id: 'conv-ck-ops', sender_name: 'Dyvyne', sender_role: 'human', content: 'Let us onboard the first 5 campus food vendors on Monday instead of Wednesday.', created_at: hoursAgo(4), edited: false, deleted: false },
        { id: 'm-ck-6', conversation_id: 'conv-ck-ops', sender_name: 'Beryl', sender_role: 'human', content: '@KREUU log that launch date change and list the onboarding checklist.', created_at: hoursAgo(3.1), edited: false, deleted: false },
        { id: 'm-ck-7', conversation_id: 'conv-ck-ops', sender_name: 'KREUU', sender_role: 'ai', content: 'Logged: Vendor pilot moves up to Monday (superseding Wednesday). Action items: 1) Confirm menu photos (Beryl), 2) Verify Slack alerts channel (Dyvyne).', created_at: hoursAgo(3), edited: false, deleted: false },
      ],
      'conv-ck-tg': [
        { id: 'm-ck-8', conversation_id: 'conv-ck-tg', sender_name: 'Dyvyne', sender_role: 'human', content: 'Keep Telegram delivery alerts in this group only — no cross-posting to Slack.', created_at: hoursAgo(9), edited: false, deleted: false },
        { id: 'm-ck-9', conversation_id: 'conv-ck-tg', sender_name: 'KREUU', sender_role: 'ai', content: 'Confirmed. Group memory and summaries stay isolated to telegram:-1006051999802.', created_at: hoursAgo(8), edited: false, deleted: false },
      ],
      'conv-ac-sec': [
        { id: 'm-ac-1', conversation_id: 'conv-ac-sec', sender_name: 'Ada Okafor', sender_role: 'human', content: 'All enterprise tenants must enforce 365-day audit retention and SAML SSO before GA.', created_at: hoursAgo(1), edited: false, deleted: false },
        { id: 'm-ac-2', conversation_id: 'conv-ac-sec', sender_name: 'Samir Patel', sender_role: 'human', content: '@KREUU record this requirement and confirm our group isolation thread prefix.', created_at: minsAgo(37), edited: false, deleted: false },
        { id: 'm-ac-3', conversation_id: 'conv-ac-sec', sender_name: 'KREUU', sender_role: 'ai', content: 'Recorded: Enterprise GA requires SAML SSO + 365-day retention (owner: Ada Okafor). This thread is strictly isolated under slack:T99ACMELABS-C01SECARCH.', created_at: minsAgo(35), edited: false, deleted: false },
      ],
      'conv-ac-res': [
        { id: 'm-ac-4', conversation_id: 'conv-ac-res', sender_name: 'Elena Rostova', sender_role: 'human', content: 'GPT-4o scored 94% on our structured action-extraction benchmark; Claude Sonnet scored 96% on multi-turn synthesis.', created_at: hoursAgo(5.2), edited: false, deleted: false },
        { id: 'm-ac-5', conversation_id: 'conv-ac-res', sender_name: 'KREUU', sender_role: 'ai', content: 'Logged benchmark decision: route synthesis agents to Claude Sonnet and keep GPT-4o as primary extraction fallback.', created_at: hoursAgo(5), edited: false, deleted: false },
      ],
      'conv-sb-mvp': [
        { id: 'm-sb-1', conversation_id: 'conv-sb-mvp', sender_name: 'Dyvyne', sender_role: 'human', content: 'Final answer: we drop the online survey and run 8 in-person trader interviews instead.', created_at: hoursAgo(3), edited: false, deleted: false },
        { id: 'm-sb-2', conversation_id: 'conv-sb-mvp', sender_name: 'Henry', sender_role: 'human', content: '@KREUU what did we pick for user research?', created_at: hoursAgo(2.1), edited: false, deleted: false },
        { id: 'm-sb-3', conversation_id: 'conv-sb-mvp', sender_name: 'KREUU', sender_role: 'ai', content: 'The group chose 8 in-person trader interviews (replacing the earlier online survey plan).', created_at: hoursAgo(2), edited: false, deleted: false },
      ],
    };

    const decisions = {
      'org-chowkart': [
        { id: 'dec-ck-1', org_id: 'org-chowkart', conversation_id: 'conv-ck-eng', channel_title: '#engineering', platform: 'slack', summary: 'Use Celery + Redis dispatch in staging while keeping in_process fallback for local dev', status: 'active', owner: 'Dami', superseded_by: null, created_at: minsAgo(14) },
        { id: 'dec-ck-2', org_id: 'org-chowkart', conversation_id: 'conv-ck-eng', channel_title: '#engineering', platform: 'slack', summary: 'Run webhook dispatch synchronously inside FastAPI workers', status: 'superseded', owner: 'Dami', superseded_by: 'dec-ck-1', created_at: hoursAgo(30) },
        { id: 'dec-ck-3', org_id: 'org-chowkart', conversation_id: 'conv-ck-ops', channel_title: '#launch-ops', platform: 'slack', summary: 'Start campus vendor pilot on Monday with 5 partner kitchens', status: 'active', owner: 'Dyvyne', superseded_by: null, created_at: hoursAgo(3) },
        { id: 'dec-ck-4', org_id: 'org-chowkart', conversation_id: 'conv-ck-tg', channel_title: 'Founders Ops', platform: 'telegram', summary: 'Keep delivery incident alerts isolated inside Telegram Founders Ops', status: 'active', owner: 'Dyvyne', superseded_by: null, created_at: hoursAgo(8) },
      ],
      'org-acme': [
        { id: 'dec-ac-1', org_id: 'org-acme', conversation_id: 'conv-ac-sec', channel_title: '#security-architecture', platform: 'slack', summary: 'Enforce SAML SSO and 365-day audit log retention for Enterprise GA', status: 'active', owner: 'Ada Okafor', superseded_by: null, created_at: minsAgo(35) },
        { id: 'dec-ac-2', org_id: 'org-acme', conversation_id: 'conv-ac-sec', channel_title: '#security-architecture', platform: 'slack', summary: '90-day default retention across all enterprise channels', status: 'superseded', owner: 'Samir Patel', superseded_by: 'dec-ac-1', created_at: hoursAgo(72) },
        { id: 'dec-ac-3', org_id: 'org-acme', conversation_id: 'conv-ac-res', channel_title: '#model-evals', platform: 'discord', summary: 'Use Claude Sonnet for synthesis and GPT-4o for structured action extraction', status: 'active', owner: 'Elena Rostova', superseded_by: null, created_at: hoursAgo(5) },
      ],
      'org-sandbox': [
        { id: 'dec-sb-1', org_id: 'org-sandbox', conversation_id: 'conv-sb-mvp', channel_title: '#project-plan', platform: 'discord', summary: 'Conduct 8 in-person trader interviews instead of an online survey', status: 'active', owner: 'Dyvyne', superseded_by: null, created_at: hoursAgo(2) },
        { id: 'dec-sb-2', org_id: 'org-sandbox', conversation_id: 'conv-sb-mvp', channel_title: '#project-plan', platform: 'discord', summary: 'Run online Google Form survey first', status: 'superseded', owner: 'Henry', superseded_by: 'dec-sb-1', created_at: hoursAgo(48) },
      ],
    };

    const agents = {
      'org-chowkart': [
        { id: 'agt-ck-1', org_id: 'org-chowkart', name: 'General KREUU Teammate', slug: 'general-teammate', role: 'Group Memory & Q&A', model_tier: 'balanced', provider: 'anthropic', model: 'claude-sonnet-4-20250514', system_prompt: 'You are KREUU, a concise AI teammate for ChowKart. Cite who decided what and keep memory strictly inside the current group.', is_active: true, updated_at: hoursAgo(4) },
        { id: 'agt-ck-2', org_id: 'org-chowkart', name: 'Action Extractor', slug: 'action-extractor', role: 'Decisions & Owners', model_tier: 'fast', provider: 'anthropic', model: 'claude-3-5-haiku-latest', system_prompt: 'Extract confirmed decisions, superseded plans, owners, and due dates from group threads in crisp bullet points.', is_active: true, updated_at: hoursAgo(12) },
        { id: 'agt-ck-3', org_id: 'org-chowkart', name: 'Research Analyst', slug: 'research-analyst', role: 'Deep Comparisons', model_tier: 'reasoning', provider: 'anthropic', model: 'claude-sonnet-4-20250514', system_prompt: 'Challenge assumptions constructively, surface edge cases, and compare tradeoffs clearly.', is_active: false, updated_at: hoursAgo(48) },
      ],
      'org-acme': [
        { id: 'agt-ac-1', org_id: 'org-acme', name: 'Security Architecture Copilot', slug: 'security-copilot', role: 'Compliance & Threat Modeling', model_tier: 'reasoning', provider: 'openai', model: 'gpt-4o', system_prompt: 'Review architecture threads for tenant isolation, SOC2 controls, and audit retention compliance.', is_active: true, updated_at: hoursAgo(1) },
        { id: 'agt-ac-2', org_id: 'org-acme', name: 'Executive Brief Writer', slug: 'exec-brief', role: 'Daily Catch-Up', model_tier: 'balanced', provider: 'anthropic', model: 'claude-sonnet-4-20250514', system_prompt: 'Summarise long technical threads into five executive bullet points with owners.', is_active: true, updated_at: hoursAgo(6) },
      ],
      'org-sandbox': [
        { id: 'agt-sb-1', org_id: 'org-sandbox', name: 'Campus Study Teammate', slug: 'study-teammate', role: 'Project Planning', model_tier: 'fast', provider: 'gemini', model: 'gemini-2.5-flash', system_prompt: 'Help student teams stay aligned on research methods, deadlines, and group decisions.', is_active: true, updated_at: hoursAgo(2) },
      ],
    };

    const permissions = {
      'org-chowkart': [
        { group_id: 'slack:T0CM2SEF3PF-C0CMA2B5YSD', org_id: 'org-chowkart', group_name: '#engineering', platform: 'slack', enabled: true, is_private: false, allowed_actions: ['chat', 'summarise', 'research', 'brainstorm', 'extract_actions'], admin_ids: ['U01DAMI', 'U02DYVYNE'] },
        { group_id: 'slack:T0CM2SEF3PF-C0LAUNCH99', org_id: 'org-chowkart', group_name: '#launch-ops', platform: 'slack', enabled: true, is_private: true, allowed_actions: ['chat', 'summarise', 'extract_actions'], admin_ids: ['U02DYVYNE'] },
        { group_id: 'telegram:-1006051999802', org_id: 'org-chowkart', group_name: 'Founders Ops', platform: 'telegram', enabled: true, is_private: true, allowed_actions: ['chat', 'summarise', 'extract_actions'], admin_ids: ['tg:771204'] },
      ],
      'org-acme': [
        { group_id: 'slack:T99ACMELABS-C01SECARCH', org_id: 'org-acme', group_name: '#security-architecture', platform: 'slack', enabled: true, is_private: true, allowed_actions: ['chat', 'summarise', 'research', 'extract_actions'], admin_ids: ['U99ADA', 'U99SAMIR'] },
        { group_id: 'discord:118822994455667788-9901', org_id: 'org-acme', group_name: '#model-evals', platform: 'discord', enabled: true, is_private: false, allowed_actions: ['chat', 'summarise', 'research', 'brainstorm'], admin_ids: ['dc:88210'] },
      ],
      'org-sandbox': [
        { group_id: 'discord:129944556677889900-4410', org_id: 'org-sandbox', group_name: '#project-plan', platform: 'discord', enabled: true, is_private: false, allowed_actions: ['chat', 'summarise', 'brainstorm', 'extract_actions'], admin_ids: ['dc:10492'] },
      ],
    };

    const usage = {
      'org-chowkart': {
        org_id: 'org-chowkart',
        plan: 'pro',
        monthly_replies_used: 3420,
        monthly_replies_limit: 10000,
        daily_reply_limit: 500,
        seats_used: 4,
        seats_limit: 25,
        active_channels: 3,
        channels_limit: 20,
        data_retention_days: 90,
        overage_alert_percent: 80,
        byo_api_key_configured: false,
        invoices: [
          { id: 'INV-CK-2026-12', date: '2026-12-01', amount_usd: 49, status: 'paid', plan: 'Pro' },
          { id: 'INV-CK-2026-11', date: '2026-11-01', amount_usd: 49, status: 'paid', plan: 'Pro' },
        ],
      },
      'org-acme': {
        org_id: 'org-acme',
        plan: 'enterprise',
        monthly_replies_used: 18450,
        monthly_replies_limit: 100000,
        daily_reply_limit: 2500,
        seats_used: 5,
        seats_limit: 250,
        active_channels: 7,
        channels_limit: 200,
        data_retention_days: 365,
        overage_alert_percent: 85,
        byo_api_key_configured: true,
        invoices: [
          { id: 'INV-AC-2026-12', date: '2026-12-01', amount_usd: 299, status: 'paid', plan: 'Enterprise' },
          { id: 'INV-AC-2026-11', date: '2026-11-01', amount_usd: 299, status: 'paid', plan: 'Enterprise' },
          { id: 'INV-AC-2026-10', date: '2026-10-01', amount_usd: 299, status: 'paid', plan: 'Enterprise' },
        ],
      },
      'org-sandbox': {
        org_id: 'org-sandbox',
        plan: 'free',
        monthly_replies_used: 185,
        monthly_replies_limit: 500,
        daily_reply_limit: 100,
        seats_used: 2,
        seats_limit: 5,
        active_channels: 1,
        channels_limit: 3,
        data_retention_days: 30,
        overage_alert_percent: 90,
        byo_api_key_configured: false,
        invoices: [],
      },
    };

    return { orgs, members, integrations, conversations, messages, decisions, agents, permissions, usage };
  }

  function loadLocalStore() {
    const existing = storageGet(STORAGE_KEYS.STORE, null);
    if (existing && Array.isArray(existing.orgs) && existing.orgs.length) {
      return existing;
    }
    const seeded = buildSeedStore();
    storageSet(STORAGE_KEYS.STORE, seeded);
    return seeded;
  }

  function saveLocalStore(store) {
    storageSet(STORAGE_KEYS.STORE, store);
    if (store && Array.isArray(store.orgs)) {
      storageSet(STORAGE_KEYS.ORGS, store.orgs);
    }
  }

  function planLimits(plan) {
    const p = String(plan || 'free').toLowerCase();
    if (p === 'enterprise') return { replies: 100000, seats: 250, channels: 200, retention: 365, daily: 2500 };
    if (p === 'pro') return { replies: 10000, seats: 25, channels: 20, retention: 90, daily: 500 };
    return { replies: 500, seats: 5, channels: 3, retention: 30, daily: 100 };
  }

  /* --------------------------------------------------------------------------
     Local Stateful Fallback Router (mirrors backend /api/orgs/* & /health)
     -------------------------------------------------------------------------- */

  function localApiFallback(path, options) {
    const method = String((options && options.method) || 'GET').toUpperCase();
    const rawBody = options && options.body;
    const body = typeof rawBody === 'string' ? safeJsonParse(rawBody, {}) : (rawBody || {});
    const cleanPath = String(path || '').split('?')[0].replace(/\/+$/, '') || '/';

    if (cleanPath === '/health') {
      return {
        status: 'demo',
        service: 'KREUU Local Fallback',
        ai_ready: true,
        configured_platforms: ['slack', 'telegram', 'discord'],
        dispatch_mode: 'in_process',
        conversation_store: 'memory',
      };
    }

    const store = loadLocalStore();
    const findOrg = (id) => store.orgs.find((o) => o.id === id || o.slug === id);

    // GET /api/orgs
    if (cleanPath === '/api/orgs' && method === 'GET') {
      return store.orgs.map((o) => ({
        ...o,
        member_count: (store.members[o.id] || []).length,
        integration_count: (store.integrations[o.id] || []).length,
        conversation_count: (store.conversations[o.id] || []).length,
      }));
    }

    // POST /api/orgs
    if (cleanPath === '/api/orgs' && method === 'POST') {
      const name = String(body.name || '').trim();
      if (name.length < 2) {
        const err = new Error('Organisation name must be at least 2 characters.');
        err.status = 422;
        throw err;
      }
      const slug = slugify(body.slug || name);
      if (store.orgs.some((o) => o.slug === slug)) {
        const err = new Error('An organisation with slug "' + slug + '" already exists.');
        err.status = 409;
        throw err;
      }
      const plan = body.plan || 'pro';
      const limits = planLimits(plan);
      const id = 'org-' + slug + '-' + Math.random().toString(36).slice(2, 6);
      const user = getUser() || DEFAULT_DEMO_USER;
      const org = {
        id,
        name,
        slug,
        plan,
        domain: String(body.domain || slug + '.kreuu.site').trim(),
        default_provider: body.default_provider || 'anthropic',
        default_model: body.default_model || 'claude-sonnet-4-20250514',
        sso_enabled: plan === 'enterprise',
        data_retention_days: limits.retention,
        daily_reply_limit: limits.daily,
        byo_api_key_configured: false,
        overage_alert_percent: 80,
        created_at: new Date().toISOString(),
        member_count: 1,
        integration_count: 0,
        conversation_count: 0,
      };
      store.orgs.push(org);
      store.members[id] = [
        {
          id: 'mem-' + Math.random().toString(36).slice(2, 8),
          org_id: id,
          email: user.email,
          display_name: user.display_name,
          role: 'owner',
          status: 'active',
          joined_at: new Date().toISOString(),
        },
      ];
      store.integrations[id] = [];
      store.conversations[id] = [];
      store.decisions[id] = [];
      store.agents[id] = [
        {
          id: 'agt-' + Math.random().toString(36).slice(2, 8),
          org_id: id,
          name: 'General KREUU Teammate',
          slug: 'general-teammate',
          role: 'Group Memory & Q&A',
          model_tier: 'balanced',
          provider: org.default_provider,
          model: org.default_model,
          system_prompt: 'You are KREUU, an AI teammate for ' + name + '. Keep decisions clear and isolated per group.',
          is_active: true,
          updated_at: new Date().toISOString(),
        },
      ];
      store.permissions[id] = [];
      store.usage[id] = {
        org_id: id,
        plan,
        monthly_replies_used: 0,
        monthly_replies_limit: limits.replies,
        daily_reply_limit: limits.daily,
        seats_used: 1,
        seats_limit: limits.seats,
        active_channels: 0,
        channels_limit: limits.channels,
        data_retention_days: limits.retention,
        overage_alert_percent: 80,
        byo_api_key_configured: false,
        invoices: [],
      };
      saveLocalStore(store);
      return org;
    }

    // Match /api/orgs/{org_id}...
    const orgMatch = cleanPath.match(/^\/api\/orgs\/([^/]+)(\/.*)?$/);
    if (!orgMatch) {
      const err = new Error('Endpoint unavailable offline: ' + cleanPath);
      err.status = 503;
      throw err;
    }

    const orgId = decodeURIComponent(orgMatch[1]);
    const sub = orgMatch[2] || '';
    const org = findOrg(orgId);
    if (!org) {
      const err = new Error('Organisation not found');
      err.status = 404;
      throw err;
    }

    // /api/orgs/{id}
    if (!sub) {
      if (method === 'GET') return org;
      if (method === 'PATCH') {
        Object.assign(org, body);
        if (body.plan && store.usage[org.id]) {
          const lim = planLimits(body.plan);
          store.usage[org.id].plan = body.plan;
          store.usage[org.id].monthly_replies_limit = lim.replies;
          store.usage[org.id].seats_limit = lim.seats;
          store.usage[org.id].channels_limit = lim.channels;
          if (!body.data_retention_days) org.data_retention_days = lim.retention;
          if (!body.daily_reply_limit) org.daily_reply_limit = lim.daily;
        }
        if (store.usage[org.id]) {
          if (typeof body.daily_reply_limit === 'number') store.usage[org.id].daily_reply_limit = body.daily_reply_limit;
          if (typeof body.data_retention_days === 'number') store.usage[org.id].data_retention_days = body.data_retention_days;
          if (typeof body.byo_api_key_configured === 'boolean') store.usage[org.id].byo_api_key_configured = body.byo_api_key_configured;
          if (typeof body.overage_alert_percent === 'number') store.usage[org.id].overage_alert_percent = body.overage_alert_percent;
        }
        saveLocalStore(store);
        return org;
      }
      if (method === 'DELETE') {
        store.orgs = store.orgs.filter((o) => o.id !== org.id);
        delete store.members[org.id];
        delete store.integrations[org.id];
        delete store.conversations[org.id];
        delete store.decisions[org.id];
        delete store.agents[org.id];
        delete store.permissions[org.id];
        delete store.usage[org.id];
        saveLocalStore(store);
        return { deleted: true, id: org.id };
      }
    }

    // Members
    if (sub === '/members') {
      const list = store.members[org.id] || [];
      if (method === 'GET') return list;
      if (method === 'POST') {
        const mem = {
          id: 'mem-' + Math.random().toString(36).slice(2, 9),
          org_id: org.id,
          email: String(body.email || '').trim().toLowerCase(),
          display_name: String(body.display_name || (body.email || '').split('@')[0] || 'Teammate').trim(),
          role: body.role || 'member',
          status: 'pending',
          joined_at: new Date().toISOString(),
        };
        list.push(mem);
        store.members[org.id] = list;
        org.member_count = list.length;
        if (store.usage[org.id]) store.usage[org.id].seats_used = list.length;
        saveLocalStore(store);
        return mem;
      }
    }
    const memMatch = sub.match(/^\/members\/([^/]+)$/);
    if (memMatch) {
      const memId = decodeURIComponent(memMatch[1]);
      const list = store.members[org.id] || [];
      const idx = list.findIndex((m) => m.id === memId);
      if (idx === -1) { const e = new Error('Member not found'); e.status = 404; throw e; }
      if (method === 'PATCH') {
        Object.assign(list[idx], body);
        saveLocalStore(store);
        return list[idx];
      }
      if (method === 'DELETE') {
        list.splice(idx, 1);
        org.member_count = list.length;
        if (store.usage[org.id]) store.usage[org.id].seats_used = list.length;
        saveLocalStore(store);
        return { deleted: true, id: memId };
      }
    }

    // Integrations
    if (sub === '/integrations/slack/install-url' && method === 'GET') {
      const origin = window.location.protocol.startsWith('http') ? window.location.origin : 'http://127.0.0.1:8000';
      const scopes = ['app_mentions:read', 'channels:history', 'channels:read', 'chat:write', 'groups:history', 'groups:read', 'im:history', 'im:read', 'users:read'];
      return {
        org_id: org.id,
        configured: false,
        scopes,
        redirect_uri: origin + '/webhooks/slack/oauth/callback',
        install_url: 'https://slack.com/oauth/v2/authorize?client_id=CONFIGURE_SLACK_CLIENT_ID&scope=' + encodeURIComponent(scopes.join(',')) + '&state=' + encodeURIComponent(org.id),
        note: 'Demo preview URL. Configure SLACK_CLIENT_ID on the backend for live multi-workspace OAuth.',
      };
    }
    if (sub === '/integrations') {
      const list = store.integrations[org.id] || [];
      if (method === 'GET') return list;
      if (method === 'POST') {
        const item = {
          id: 'int-' + Math.random().toString(36).slice(2, 9),
          org_id: org.id,
          platform: String(body.platform || 'slack').toLowerCase(),
          label: String(body.label || (org.name + ' ' + (body.platform || 'Slack'))).trim(),
          external_workspace_id: String(body.external_workspace_id || 'WS-' + Math.random().toString(36).slice(2, 8).toUpperCase()).trim(),
          webhook_verified: body.webhook_verified !== false,
          status: 'connected',
          connected_channels: 1,
          history_backfilled: false,
          connected_at: new Date().toISOString(),
        };
        list.push(item);
        store.integrations[org.id] = list;
        org.integration_count = list.length;
        saveLocalStore(store);
        return item;
      }
    }
    const intMatch = sub.match(/^\/integrations\/([^/]+)$/);
    if (intMatch && method === 'DELETE') {
      const intId = decodeURIComponent(intMatch[1]);
      const list = store.integrations[org.id] || [];
      const idx = list.findIndex((i) => i.id === intId);
      if (idx === -1) { const e = new Error('Integration not found'); e.status = 404; throw e; }
      list.splice(idx, 1);
      org.integration_count = list.length;
      saveLocalStore(store);
      return { deleted: true, id: intId };
    }

    // Conversations & Messages & Decisions
    if (sub === '/conversations' && method === 'GET') {
      return store.conversations[org.id] || [];
    }
    const convMsgMatch = sub.match(/^\/conversations\/([^/]+)\/messages$/);
    if (convMsgMatch && method === 'GET') {
      const convId = decodeURIComponent(convMsgMatch[1]);
      const owned = (store.conversations[org.id] || []).some((c) => c.id === convId);
      if (!owned) { const e = new Error('Conversation not found in this organisation'); e.status = 404; throw e; }
      return store.messages[convId] || [];
    }
    if (sub === '/decisions' && method === 'GET') {
      return store.decisions[org.id] || [];
    }

    // Agents
    if (sub === '/agents') {
      const list = store.agents[org.id] || [];
      if (method === 'GET') return list;
      if (method === 'POST') {
        const agt = {
          id: 'agt-' + Math.random().toString(36).slice(2, 9),
          org_id: org.id,
          name: String(body.name || 'Specialised Agent').trim(),
          slug: slugify(body.slug || body.name || 'agent'),
          role: String(body.role || 'Custom Assistant').trim(),
          model_tier: body.model_tier || 'balanced',
          provider: body.provider || org.default_provider || 'anthropic',
          model: body.model || org.default_model || 'claude-sonnet-4-20250514',
          system_prompt: String(body.system_prompt || 'Be concise and cite group decisions.').trim(),
          is_active: body.is_active !== false,
          updated_at: new Date().toISOString(),
        };
        list.push(agt);
        store.agents[org.id] = list;
        saveLocalStore(store);
        return agt;
      }
    }
    const agtMatch = sub.match(/^\/agents\/([^/]+)$/);
    if (agtMatch && method === 'PATCH') {
      const agtId = decodeURIComponent(agtMatch[1]);
      const list = store.agents[org.id] || [];
      const item = list.find((a) => a.id === agtId);
      if (!item) { const e = new Error('Agent not found'); e.status = 404; throw e; }
      Object.assign(item, body, { updated_at: new Date().toISOString() });
      saveLocalStore(store);
      return item;
    }

    // Permissions
    if (sub === '/permissions' && method === 'GET') {
      return store.permissions[org.id] || [];
    }
    const permMatch = sub.match(/^\/permissions\/(.+)$/);
    if (permMatch && method === 'PUT') {
      const groupId = decodeURIComponent(permMatch[1]);
      const list = store.permissions[org.id] || [];
      let item = list.find((p) => p.group_id === groupId);
      if (!item) {
        item = {
          group_id: groupId,
          org_id: org.id,
          group_name: body.group_name || groupId,
          platform: body.platform || groupId.split(':')[0] || 'slack',
          enabled: true,
          is_private: false,
          allowed_actions: ['chat', 'summarise'],
          admin_ids: [],
        };
        list.push(item);
        store.permissions[org.id] = list;
      }
      Object.assign(item, body);
      saveLocalStore(store);
      return item;
    }

    // Usage
    if (sub === '/usage' && method === 'GET') {
      if (!store.usage[org.id]) {
        const lim = planLimits(org.plan);
        store.usage[org.id] = {
          org_id: org.id,
          plan: org.plan,
          monthly_replies_used: 0,
          monthly_replies_limit: lim.replies,
          daily_reply_limit: org.daily_reply_limit || lim.daily,
          seats_used: (store.members[org.id] || []).length,
          seats_limit: lim.seats,
          active_channels: (store.conversations[org.id] || []).length,
          channels_limit: lim.channels,
          data_retention_days: org.data_retention_days || lim.retention,
          overage_alert_percent: org.overage_alert_percent || 80,
          byo_api_key_configured: Boolean(org.byo_api_key_configured),
          invoices: [],
        };
      }
      return store.usage[org.id];
    }

    const err = new Error('Not found: ' + cleanPath);
    err.status = 404;
    throw err;
  }

  /* --------------------------------------------------------------------------
     State Management
     -------------------------------------------------------------------------- */

  const state = {
    orgs: [],
    activeOrgId: null,
    health: null,
    backendOnline: false,
    ready: false,
  };

  function getToken() {
    try {
      return window.localStorage.getItem(STORAGE_KEYS.TOKEN) || '';
    } catch (_err) {
      return '';
    }
  }

  function getUser() {
    const saved = storageGet(STORAGE_KEYS.USER, null);
    if (saved && saved.email) return saved;
    const isDemo = storageGet(STORAGE_KEYS.DEMO, false);
    if (isDemo || document.body.classList.contains('app-body')) {
      return DEFAULT_DEMO_USER;
    }
    return null;
  }

  function isAuthenticated() {
    return Boolean(getToken()) || Boolean(storageGet(STORAGE_KEYS.DEMO, false));
  }

  function setSession(token, user, opts) {
    try {
      if (token) window.localStorage.setItem(STORAGE_KEYS.TOKEN, token);
      else window.localStorage.removeItem(STORAGE_KEYS.TOKEN);
    } catch (_err) {}
    if (user) storageSet(STORAGE_KEYS.USER, user);
    storageSet(STORAGE_KEYS.DEMO, Boolean(opts && opts.demo));
    renderUserMenu();
  }

  function enterDemoMode(customUser) {
    setSession('', customUser || DEFAULT_DEMO_USER, { demo: true });
  }

  function logout() {
    storageRemove(STORAGE_KEYS.TOKEN);
    storageRemove(STORAGE_KEYS.USER);
    storageRemove(STORAGE_KEYS.DEMO);
    toast('Signed out of KREUU', 'info');
    window.location.href = 'auth.html';
  }

  function getOrgs() {
    if (state.orgs.length) return state.orgs;
    const saved = storageGet(STORAGE_KEYS.ORGS, null);
    if (Array.isArray(saved) && saved.length) {
      state.orgs = saved;
      return state.orgs;
    }
    const store = loadLocalStore();
    state.orgs = store.orgs || [];
    return state.orgs;
  }

  function saveOrgs(orgs) {
    if (!Array.isArray(orgs)) return;
    state.orgs = orgs;
    storageSet(STORAGE_KEYS.ORGS, orgs);
    const store = loadLocalStore();
    store.orgs = orgs;
    storageSet(STORAGE_KEYS.STORE, store);
    if (!state.activeOrgId || !orgs.some((o) => o.id === state.activeOrgId)) {
      state.activeOrgId = orgs[0] ? orgs[0].id : null;
      if (state.activeOrgId) storageSet(STORAGE_KEYS.ACTIVE_ORG, state.activeOrgId);
    }
    renderOrgSwitcher();
    updateIsolationFooter();
  }

  function getActiveOrg() {
    const orgs = getOrgs();
    const savedId = state.activeOrgId || storageGet(STORAGE_KEYS.ACTIVE_ORG, null);
    const found = orgs.find((o) => o.id === savedId || o.slug === savedId) || orgs[0] || null;
    if (found) state.activeOrgId = found.id;
    return found;
  }

  function setActiveOrg(orgId) {
    const orgs = getOrgs();
    const target = orgs.find((o) => o.id === orgId || o.slug === orgId);
    if (!target) return null;
    state.activeOrgId = target.id;
    storageSet(STORAGE_KEYS.ACTIVE_ORG, target.id);
    renderOrgSwitcher();
    updateIsolationFooter();
    window.dispatchEvent(new CustomEvent('kreuu:org-changed', { detail: target }));
    return target;
  }

  function getHealth() {
    return state.health;
  }

  function getState() {
    return {
      user: getUser(),
      token: getToken(),
      demoMode: Boolean(storageGet(STORAGE_KEYS.DEMO, false)) || !getToken(),
      orgs: getOrgs(),
      activeOrgId: state.activeOrgId,
      activeOrg: getActiveOrg(),
      health: state.health,
      backendOnline: state.backendOnline,
      ready: state.ready,
    };
  }

  /* --------------------------------------------------------------------------
     API Client
     -------------------------------------------------------------------------- */

  async function api(path, options) {
    const opts = Object.assign({}, options || {});
    const method = String(opts.method || 'GET').toUpperCase();
    const url = /^https?:\/\//i.test(path) ? path : API_BASE + path;

    const headers = Object.assign({ Accept: 'application/json' }, opts.headers || {});
    const token = getToken();
    if (token && !headers.Authorization) {
      headers.Authorization = 'Bearer ' + token;
    }

    let fetchBody = opts.body;
    if (fetchBody !== undefined && fetchBody !== null && typeof fetchBody === 'object' && !(fetchBody instanceof FormData)) {
      headers['Content-Type'] = headers['Content-Type'] || 'application/json';
      fetchBody = JSON.stringify(fetchBody);
    }

    const allowFallback = opts.fallback !== false && !String(path).startsWith('/auth');

    try {
      const response = await fetch(url, {
        method,
        headers,
        body: method === 'GET' || method === 'HEAD' ? undefined : fetchBody,
      });

      const contentType = response.headers.get('content-type') || '';
      const data = contentType.includes('application/json')
        ? await response.json().catch(() => null)
        : await response.text().catch(() => null);

      if (response.ok) {
        if (String(path).startsWith('/health') || String(path).startsWith('/api/')) {
          state.backendOnline = true;
        }
        return data;
      }

      // If live backend returned 4xx (validation, auth, conflict, cross-org 404), surface it
      const detail =
        (data && (data.detail || data.error || data.message)) ||
        (typeof data === 'string' && data) ||
        'Request failed (' + response.status + ')';

      // Only fall back on 5xx / server down when allowed
      if (allowFallback && response.status >= 500) {
        state.backendOnline = false;
        return localApiFallback(path, opts);
      }

      const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
      err.status = response.status;
      err.data = data;
      throw err;
    } catch (err) {
      // Network error (TypeError from fetch) -> graceful fallback for non-auth endpoints
      if (allowFallback && (!err || !err.status)) {
        state.backendOnline = false;
        return localApiFallback(path, opts);
      }
      throw err;
    }
  }

  async function createOrg(data) {
    const payload = {
      name: String((data && data.name) || '').trim(),
      slug: slugify((data && (data.slug || data.name)) || ''),
      plan: (data && data.plan) || 'pro',
      domain: String((data && data.domain) || '').trim() || undefined,
      default_provider: (data && data.default_provider) || undefined,
      default_model: (data && data.default_model) || undefined,
    };
    const created = await api('/api/orgs', { method: 'POST', body: payload });
    const current = getOrgs().filter((o) => o.id !== created.id);
    current.push(created);
    saveOrgs(current);
    setActiveOrg(created.id);
    return created;
  }

  async function refreshOrgs() {
    try {
      const res = await api('/api/orgs', { method: 'GET' });
      const list = Array.isArray(res)
        ? res
        : Array.isArray(res && res.organizations)
          ? res.organizations
          : Array.isArray(res && res.items)
            ? res.items
            : null;
      if (list && list.length) {
        saveOrgs(list);
      } else {
        getOrgs();
        renderOrgSwitcher();
      }
    } catch (_err) {
      getOrgs();
      renderOrgSwitcher();
    }
    return getOrgs();
  }

  async function refreshHealth() {
    try {
      const data = await api('/health', { method: 'GET' });
      state.health = data;
    } catch (_err) {
      state.health = {
        status: 'offline',
        service: 'KREUU Backend',
        ai_ready: false,
        configured_platforms: [],
        dispatch_mode: 'in_process',
        conversation_store: 'memory',
      };
    }
    renderHealthPill();
    return state.health;
  }

  /* --------------------------------------------------------------------------
     Toast Notifications & Clipboard Helper
     -------------------------------------------------------------------------- */

  function ensureToastStack() {
    let stack = document.getElementById('kreuu-toast-stack');
    if (!stack) {
      stack = document.createElement('div');
      stack.id = 'kreuu-toast-stack';
      stack.className = 'toast-stack';
      stack.setAttribute('role', 'status');
      stack.setAttribute('aria-live', 'polite');
      document.body.appendChild(stack);
    }
    return stack;
  }

  function toast(message, type) {
    const stack = ensureToastStack();
    const item = document.createElement('div');
    const variant = ['info', 'success', 'warn', 'error'].includes(type) ? type : 'info';
    item.className = 'toast-item ' + variant;
    item.innerHTML = '<span class="toast-dot" aria-hidden="true"></span><span>' + escapeHtml(message) + '</span>';
    stack.appendChild(item);

    window.setTimeout(function () {
      item.classList.add('leaving');
      window.setTimeout(function () {
        if (item.parentNode) item.parentNode.removeChild(item);
      }, 240);
    }, 3400);
  }

  async function copyText(text, label) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      toast((label || 'Copied') + ' copied to clipboard', 'success');
      return true;
    } catch (_err) {
      toast('Could not copy automatically', 'warn');
      return false;
    }
  }

  /* --------------------------------------------------------------------------
     Shared App Shell Auto-Renderer
     -------------------------------------------------------------------------- */

  const SVG_SPRITE = `
<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">
  <defs>
    <linearGradient id="lg-robot" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#35C8FF"/><stop offset="50%" stop-color="#7657FF"/><stop offset="100%" stop-color="#D94BFF"/></linearGradient>
    <linearGradient id="lg-u2" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#35C8FF"/><stop offset="100%" stop-color="#7657FF"/></linearGradient>
    <mask id="lg-firstU" maskUnits="userSpaceOnUse" x="0" y="0" width="474" height="225">
      <rect width="474" height="225" fill="white"/>
      <path d="M325 101V153 C325 180 342 197 367 197 C392 197 409 180 409 153V101" fill="none" stroke="black" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/>
    </mask>
  </defs>
  <symbol id="kreuu-logo" viewBox="32 32 386 172">
    <g fill="none" stroke="currentColor" stroke-width="11" stroke-linecap="round" stroke-linejoin="round">
      <path d="M43 101V197"/><path d="M88 101Q78 128 68 149"/><path d="M68 149Q80 174 91 197"/>
      <path d="M125 197V101H149A25 25 0 0 1 149 151H125"/><path d="M153 151L178 197"/>
      <path d="M270 101H230C211 101 201 119 201 149C201 179 215 197 238 197C252 197 264 191 272 180"/><path d="M205 149H267"/>
    </g>
    <circle cx="68" cy="149" r="7" fill="#35C8FF"/>
    <path d="M285 101V153 C285 180 302 197 327 197 C352 197 369 180 369 153V101" fill="none" stroke="var(--u1, #6A0DAD)" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" mask="url(#lg-firstU)"/>
    <path d="M325 101V153 C325 180 342 197 367 197 C392 197 409 180 409 153V101" fill="none" stroke="url(#lg-u2)" stroke-width="11" stroke-linecap="round" stroke-linejoin="round"/>
    <g fill="url(#lg-robot)" stroke="url(#lg-robot)" stroke-width="5.5" stroke-linecap="round">
      <path d="M333 53L327 40"/><path d="M352 53L358 40"/>
      <rect x="325" y="55" width="36" height="32" rx="10"/>
      <circle cx="336" cy="68" r="3" fill="#FFFFFF" stroke="none"/><circle cx="350" cy="68" r="3" fill="#FFFFFF" stroke="none"/>
      <path d="M336 77C340 82 346 82 350 77" fill="none" stroke="#FFFFFF" stroke-width="2.8"/>
    </g>
  </symbol>
  <symbol id="robot-mini" viewBox="0 0 40 40">
    <path d="M14 9L11 3M26 9L29 3" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>
    <rect x="5" y="9" width="30" height="26" rx="9" fill="#fff"/>
    <circle cx="14.5" cy="20" r="2.6" fill="#5B36D6"/><circle cx="25.5" cy="20" r="2.6" fill="#5B36D6"/>
    <path d="M14.5 27c3 3 8 3 11 0" stroke="#5B36D6" stroke-width="2.3" fill="none" stroke-linecap="round"/>
  </symbol>
</svg>`;

  const NAV_ITEMS = [
    {
      section: 'Organisation',
      items: [
        { key: 'dashboard', href: 'dashboard.html', label: 'Overview', icon: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>' },
        { key: 'organizations', href: 'organizations.html', label: 'Organisations & Team', icon: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>' },
        { key: 'billing', href: 'billing.html', label: 'Plans & Billing', icon: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>' },
      ],
    },
    {
      section: 'Connect & AI',
      items: [
        { key: 'integrations', href: 'integrations.html', label: 'Integrations Hub', icon: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>' },
        { key: 'conversations', href: 'conversations.html', label: 'Conversations & Ledger', icon: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>' },
        { key: 'agents', href: 'agents.html', label: 'AI Agents & Guardrails', icon: '<path d="M12 2v4"/><rect x="4" y="6" width="16" height="12" rx="4"/><circle cx="9.5" cy="12" r="1.2"/><circle cx="14.5" cy="12" r="1.2"/><path d="M9.5 15.5c1.5 1 3.5 1 5 0"/>' },
      ],
    },
  ];

  function injectSvgSprite() {
    if (document.getElementById('kreuu-logo')) return;
    const holder = document.createElement('div');
    holder.innerHTML = SVG_SPRITE;
    if (holder.firstElementChild) {
      document.body.insertBefore(holder.firstElementChild, document.body.firstChild);
    }
  }

  function renderOrgSwitcher() {
    const btn = document.getElementById('kreuu-org-switcher-btn');
    const listEl = document.getElementById('kreuu-org-menu-list');
    if (!btn || !listEl) return;

    const orgs = getOrgs();
    const active = getActiveOrg();

    if (active) {
      btn.innerHTML =
        '<span class="org-avatar">' + escapeHtml(initials(active.name)) + '</span>' +
        '<span class="org-switcher-meta">' +
          '<span class="org-switcher-name">' + escapeHtml(active.name) + '</span>' +
          '<span class="org-switcher-sub">' + escapeHtml(String(active.plan || 'free').toUpperCase()) + ' · ' + escapeHtml(active.slug) + '</span>' +
        '</span>' +
        '<svg class="org-switcher-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M6 9l6 6 6-6"/></svg>';
    }

    listEl.innerHTML = orgs
      .map(function (org) {
        const isCurrent = active && org.id === active.id;
        return (
          '<button type="button" class="org-menu-item' + (isCurrent ? ' active' : '') + '" data-org-id="' + escapeHtml(org.id) + '">' +
            '<span class="org-avatar" style="width:28px;height:28px;font-size:.68rem">' + escapeHtml(initials(org.name)) + '</span>' +
            '<span class="org-menu-item-info">' +
              '<strong>' + escapeHtml(org.name) + '</strong>' +
              '<small>' + escapeHtml(String(org.plan || 'free').toUpperCase()) + ' · ' + escapeHtml(org.domain || org.slug) + '</small>' +
            '</span>' +
            (isCurrent ? '<span class="org-menu-check" aria-label="Active">&#10003;</span>' : '') +
          '</button>'
        );
      })
      .join('');

    listEl.querySelectorAll('[data-org-id]').forEach(function (itemBtn) {
      itemBtn.addEventListener('click', function () {
        const id = itemBtn.getAttribute('data-org-id');
        const switched = setActiveOrg(id);
        const switcher = document.getElementById('kreuu-org-switcher');
        if (switcher) switcher.classList.remove('open');
        if (switched) toast('Switched organisation to ' + switched.name, 'info');
      });
    });
  }

  function updateIsolationFooter() {
    const el = document.getElementById('kreuu-sidebar-iso-slug');
    const active = getActiveOrg();
    if (el && active) {
      el.textContent = 'Tenant: ' + active.slug;
    }
  }

  function renderHealthPill() {
    const pill = document.getElementById('kreuu-health-pill');
    if (!pill) return;
    const h = state.health;
    if (!h) {
      pill.innerHTML = '<span class="status-dot"></span><span>Checking API…</span>';
      return;
    }
    const isLive = state.backendOnline && h.status === 'healthy';
    const dotClass = isLive ? 'online' : h.status === 'demo' ? 'demo' : 'offline';
    const label = isLive ? 'API Online' : h.status === 'demo' ? 'Demo Mode' : 'API Offline';
    const platforms = Array.isArray(h.configured_platforms) && h.configured_platforms.length
      ? ' · ' + h.configured_platforms.length + ' platforms'
      : '';
    pill.innerHTML =
      '<span class="status-dot ' + dotClass + '"></span>' +
      '<span>' + escapeHtml(label) + '</span>' +
      '<span class="health-label-extra muted">' + escapeHtml(platforms) + '</span>';
    pill.title = 'Service: ' + (h.service || 'KREUU') + ' | Store: ' + (h.conversation_store || 'memory') + ' | Dispatch: ' + (h.dispatch_mode || 'in_process');
  }

  function renderUserMenu() {
    const btn = document.getElementById('kreuu-user-menu-btn');
    const head = document.getElementById('kreuu-user-dropdown-head');
    if (!btn || !head) return;

    const user = getUser() || DEFAULT_DEMO_USER;
    const demo = !getToken();
    btn.innerHTML =
      '<span class="avatar avatar-sm">' + escapeHtml(initials(user.display_name)) + '</span>' +
      '<span class="user-menu-name">' + escapeHtml(user.display_name) + '</span>';

    head.innerHTML =
      '<strong>' + escapeHtml(user.display_name) + (demo ? ' <span class="badge badge-lime" style="margin-left:4px">Demo</span>' : '') + '</strong>' +
      '<small>' + escapeHtml(user.email) + '</small>';
  }

  function openCreateOrgModal() {
    let modal = document.getElementById('kreuu-new-org-modal');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'kreuu-new-org-modal';
      modal.className = 'modal-backdrop';
      modal.setAttribute('role', 'dialog');
      modal.setAttribute('aria-modal', 'true');
      modal.setAttribute('aria-labelledby', 'kreuuNewOrgTitle');
      modal.innerHTML = `
        <div class="modal-dialog">
          <div class="modal-head">
            <h3 id="kreuuNewOrgTitle">Create Organisation</h3>
            <button type="button" class="modal-close" data-close-modal aria-label="Close">&times;</button>
          </div>
          <form id="kreuuNewOrgForm">
            <div class="modal-body">
              <div class="field">
                <label class="label" for="kno-name">Organisation name</label>
                <input class="input" id="kno-name" required minlength="2" placeholder="e.g. Lagos Fintech Guild">
              </div>
              <div class="field-row">
                <div class="field">
                  <label class="label" for="kno-slug">Tenant slug</label>
                  <input class="input mono" id="kno-slug" required placeholder="lagos-fintech-guild">
                </div>
                <div class="field">
                  <label class="label" for="kno-plan">Plan</label>
                  <select class="select" id="kno-plan">
                    <option value="free">Free (500 replies/mo)</option>
                    <option value="pro" selected>Pro (10,000 replies/mo)</option>
                    <option value="enterprise">Enterprise (100,000 replies/mo + SSO)</option>
                  </select>
                </div>
              </div>
              <div class="field">
                <label class="label" for="kno-domain">Primary domain <span class="muted">(optional)</span></label>
                <input class="input" id="kno-domain" placeholder="company.com">
              </div>
              <div class="error-text" id="kno-err"></div>
            </div>
            <div class="modal-foot">
              <button type="button" class="btn btn-ghost btn-sm" data-close-modal>Cancel</button>
              <button type="submit" class="btn btn-primary btn-sm" id="kno-submit">Create &amp; Switch</button>
            </div>
          </form>
        </div>`;
      document.body.appendChild(modal);

      const close = () => modal.classList.remove('open');
      modal.querySelectorAll('[data-close-modal]').forEach((b) => b.addEventListener('click', close));
      modal.addEventListener('click', (e) => { if (e.target === modal) close(); });

      const nameInput = modal.querySelector('#kno-name');
      const slugInput = modal.querySelector('#kno-slug');
      let slugTouched = false;
      slugInput.addEventListener('input', () => { slugTouched = true; });
      nameInput.addEventListener('input', () => {
        if (!slugTouched) slugInput.value = slugify(nameInput.value);
      });

      modal.querySelector('#kreuuNewOrgForm').addEventListener('submit', async function (e) {
        e.preventDefault();
        const errEl = modal.querySelector('#kno-err');
        const submitBtn = modal.querySelector('#kno-submit');
        errEl.textContent = '';
        submitBtn.disabled = true;
        try {
          const created = await createOrg({
            name: nameInput.value,
            slug: slugInput.value,
            plan: modal.querySelector('#kno-plan').value,
            domain: modal.querySelector('#kno-domain').value,
          });
          toast('Created organisation "' + created.name + '"', 'success');
          nameInput.value = '';
          slugInput.value = '';
          slugTouched = false;
          modal.querySelector('#kno-domain').value = '';
          close();
        } catch (err) {
          errEl.textContent = err.message || 'Could not create organisation';
        } finally {
          submitBtn.disabled = false;
        }
      });
    }
    modal.classList.add('open');
    const first = modal.querySelector('#kno-name');
    if (first) window.setTimeout(() => first.focus(), 60);
  }

  function mountAppShell() {
    if (!document.body.classList.contains('app-body')) return;
    if (document.getElementById('app-sidebar')) return;

    injectSvgSprite();

    const currentPage = document.body.dataset.appPage || '';
    let shell = document.getElementById('app-shell');
    let pageRoot = document.getElementById('page-root');

    if (!shell) {
      shell = document.createElement('div');
      shell.id = 'app-shell';
      if (pageRoot) {
        pageRoot.parentNode.insertBefore(shell, pageRoot);
        shell.appendChild(pageRoot);
      } else {
        document.body.appendChild(shell);
      }
    }
    shell.classList.add('app-shell');

    if (!pageRoot) {
      pageRoot = document.createElement('main');
      pageRoot.id = 'page-root';
      pageRoot.className = 'app-main';
      shell.appendChild(pageRoot);
    }

    // Build Sidebar
    const sidebar = document.createElement('aside');
    sidebar.className = 'app-sidebar';
    sidebar.id = 'app-sidebar';
    sidebar.setAttribute('aria-label', 'Main navigation');

    const navHtml = NAV_ITEMS.map(function (group) {
      const links = group.items
        .map(function (item) {
          const active = item.key === currentPage;
          return (
            '<a class="nav-link' + (active ? ' active' : '') + '" href="' + item.href + '"' +
            (active ? ' aria-current="page"' : '') + '>' +
              '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + item.icon + '</svg>' +
              '<span>' + escapeHtml(item.label) + '</span>' +
            '</a>'
          );
        })
        .join('');
      return '<div class="nav-section-label">' + escapeHtml(group.section) + '</div>' + links;
    }).join('');

    sidebar.innerHTML =
      '<div class="sidebar-brand">' +
        '<a class="sidebar-brand-link" href="dashboard.html" aria-label="KREUU Dashboard">' +
          '<svg class="sidebar-logo-svg" viewBox="32 32 386 172"><use href="#kreuu-logo"/></svg>' +
          '<span class="sidebar-pill">App</span>' +
        '</a>' +
        '<button type="button" class="sidebar-close" id="kreuu-sidebar-close" aria-label="Close navigation">&times;</button>' +
      '</div>' +
      '<nav class="sidebar-nav">' + navHtml + '</nav>' +
      '<div class="sidebar-footer">' +
        '<div class="sidebar-isolation">' +
          '<span class="status-dot online" aria-hidden="true"></span>' +
          '<div><b>Group Isolation Active</b><span id="kreuu-sidebar-iso-slug">Tenant scoped</span></div>' +
        '</div>' +
        '<div class="sidebar-links-row">' +
          '<a class="sidebar-mini-link" href="onboarding.html">+ Setup Wizard</a>' +
          '<a class="sidebar-mini-link" href="kreuu-website.html">Website</a>' +
        '</div>' +
      '</div>';

    // Mobile backdrop
    const backdrop = document.createElement('div');
    backdrop.className = 'app-drawer-backdrop';
    backdrop.id = 'app-drawer-backdrop';

    // Content column with Topbar + existing #page-root
    const contentCol = document.createElement('div');
    contentCol.className = 'app-content';

    const topbar = document.createElement('header');
    topbar.className = 'app-topbar';
    topbar.id = 'app-topbar';
    topbar.innerHTML =
      '<div class="topbar-left">' +
        '<button type="button" class="menu-toggle" id="kreuu-menu-toggle" aria-label="Open menu" aria-expanded="false">' +
          '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>' +
        '</button>' +
        '<div class="org-switcher" id="kreuu-org-switcher">' +
          '<button type="button" class="org-switcher-btn" id="kreuu-org-switcher-btn" aria-haspopup="listbox" aria-expanded="false"></button>' +
          '<div class="org-menu" role="listbox" aria-label="Switch organisation">' +
            '<div class="org-menu-head">Switch Organisation</div>' +
            '<div class="org-menu-list" id="kreuu-org-menu-list"></div>' +
            '<div class="org-menu-divider"></div>' +
            '<button type="button" class="org-menu-action" id="kreuu-new-org-shortcut">+ New Organisation</button>' +
            '<a class="org-menu-action" href="organizations.html">Manage Organisations &amp; RBAC</a>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="topbar-right">' +
        '<button type="button" class="health-pill" id="kreuu-health-pill" title="Click to refresh backend status">' +
          '<span class="status-dot"></span><span>Checking API…</span>' +
        '</button>' +
        '<div class="user-menu" id="kreuu-user-menu">' +
          '<button type="button" class="user-menu-btn" id="kreuu-user-menu-btn" aria-haspopup="menu" aria-expanded="false"></button>' +
          '<div class="user-dropdown" role="menu">' +
            '<div class="user-dropdown-head" id="kreuu-user-dropdown-head"></div>' +
            '<a class="user-dropdown-item" href="onboarding.html">Multi-Org Setup Wizard</a>' +
            '<a class="user-dropdown-item" href="auth.html">Switch Account / Sign In</a>' +
            '<a class="user-dropdown-item" href="kreuu-website.html">Back to Website</a>' +
            '<button type="button" class="user-dropdown-item danger" id="kreuu-logout-btn">Sign Out</button>' +
          '</div>' +
        '</div>' +
      '</div>';

    contentCol.appendChild(topbar);
    contentCol.appendChild(pageRoot);

    shell.insertBefore(sidebar, shell.firstChild);
    shell.insertBefore(backdrop, sidebar.nextSibling);
    shell.appendChild(contentCol);

    // Wire Shell Interactions
    const toggleDrawer = (open) => {
      sidebar.classList.toggle('open', open);
      backdrop.classList.toggle('open', open);
      const toggleBtn = document.getElementById('kreuu-menu-toggle');
      if (toggleBtn) toggleBtn.setAttribute('aria-expanded', String(open));
    };

    document.getElementById('kreuu-menu-toggle').addEventListener('click', () => toggleDrawer(true));
    document.getElementById('kreuu-sidebar-close').addEventListener('click', () => toggleDrawer(false));
    backdrop.addEventListener('click', () => toggleDrawer(false));

    const orgSwitcher = document.getElementById('kreuu-org-switcher');
    const orgBtn = document.getElementById('kreuu-org-switcher-btn');
    const userMenu = document.getElementById('kreuu-user-menu');
    const userBtn = document.getElementById('kreuu-user-menu-btn');

    orgBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      const willOpen = !orgSwitcher.classList.contains('open');
      orgSwitcher.classList.toggle('open', willOpen);
      orgBtn.setAttribute('aria-expanded', String(willOpen));
      userMenu.classList.remove('open');
    });

    userBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      const willOpen = !userMenu.classList.contains('open');
      userMenu.classList.toggle('open', willOpen);
      userBtn.setAttribute('aria-expanded', String(willOpen));
      orgSwitcher.classList.remove('open');
    });

    document.addEventListener('click', function () {
      orgSwitcher.classList.remove('open');
      orgBtn.setAttribute('aria-expanded', 'false');
      userMenu.classList.remove('open');
      userBtn.setAttribute('aria-expanded', 'false');
    });

    document.getElementById('kreuu-new-org-shortcut').addEventListener('click', function () {
      orgSwitcher.classList.remove('open');
      openCreateOrgModal();
    });

    document.getElementById('kreuu-health-pill').addEventListener('click', async function () {
      await refreshHealth();
      toast(
        state.backendOnline ? 'Backend API is healthy' : 'Running with local multi-org fallback',
        state.backendOnline ? 'success' : 'info'
      );
    });

    document.getElementById('kreuu-logout-btn').addEventListener('click', logout);

    // Initial render of shell dynamic pieces
    renderOrgSwitcher();
    updateIsolationFooter();
    renderUserMenu();
    renderHealthPill();
  }

  /* --------------------------------------------------------------------------
     Bootstrap & Export window.KreuuApp
     -------------------------------------------------------------------------- */

  let resolveReady;
  const readyPromise = new Promise(function (resolve) {
    resolveReady = resolve;
  });

  const KreuuApp = {
    API_BASE,
    ready: false,
    readyPromise,
    api,
    getState,
    getOrgs,
    saveOrgs,
    getActiveOrg,
    setActiveOrg,
    createOrg,
    refreshOrgs,
    getHealth,
    refreshHealth,
    getUser,
    getToken,
    isAuthenticated,
    setSession,
    enterDemoMode,
    logout,
    toast,
    escapeHtml,
    formatRelativeTime,
    slugify,
    initials,
    copyText,
    openCreateOrgModal,
  };

  window.KreuuApp = KreuuApp;

  async function init() {
    injectSvgSprite();
    mountAppShell();
    await Promise.allSettled([refreshOrgs(), refreshHealth()]);
    state.ready = true;
    KreuuApp.ready = true;
    const snapshot = getState();
    resolveReady(snapshot);
    window.dispatchEvent(new CustomEvent('kreuu:ready', { detail: snapshot }));
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
