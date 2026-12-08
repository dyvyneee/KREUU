"""Tests for the multi-organisation REST API (`/api/orgs/*`) and `/app/` static mount."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.organizations import reset_org_store
from app.main import create_app


@pytest.fixture(autouse=True)
def _clean_org_store():
    reset_org_store()
    yield
    reset_org_store()


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    monkeypatch.setenv("KREUU_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("KREUU_CHECKPOINTER", "memory")
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


def test_root_and_openapi_routes_intact(client: TestClient):
    root = client.get("/")
    assert root.status_code == 200
    assert root.json() == {
        "message": "Welcome to KREUU",
        "status": "Backend is running",
    }

    paths = set(client.app.openapi()["paths"].keys())
    assert {
        "/api/orgs",
        "/api/orgs/{org_id}",
        "/api/orgs/{org_id}/members",
        "/api/orgs/{org_id}/members/{member_id}",
        "/api/orgs/{org_id}/integrations",
        "/api/orgs/{org_id}/integrations/{integration_id}",
        "/api/orgs/{org_id}/integrations/slack/install-url",
        "/api/orgs/{org_id}/conversations",
        "/api/orgs/{org_id}/conversations/{conv_id}/messages",
        "/api/orgs/{org_id}/decisions",
        "/api/orgs/{org_id}/agents",
        "/api/orgs/{org_id}/agents/{agent_id}",
        "/api/orgs/{org_id}/permissions",
        "/api/orgs/{org_id}/permissions/{group_id}",
        "/api/orgs/{org_id}/usage",
    }.issubset(paths)


def test_org_crud_and_validation(client: TestClient):
    # List seeded organisations
    listing = client.get("/api/orgs")
    assert listing.status_code == 200
    orgs = listing.json()
    slugs = {o["slug"] for o in orgs}
    assert {"chowkart", "acme-labs"}.issubset(slugs)

    chowkart = next(o for o in orgs if o["slug"] == "chowkart")
    assert chowkart["plan"] == "pro"
    assert chowkart["counts"]["members"] >= 3
    assert chowkart["counts"]["integrations"] >= 2
    assert chowkart["counts"]["conversations"] >= 2
    assert chowkart["member_count"] == chowkart["counts"]["members"]

    # Create a new organisation
    created = client.post(
        "/api/orgs",
        json={
            "name": "Nova Robotics",
            "slug": "nova-robotics",
            "plan": "pro",
            "domain": "novarobotics.io",
        },
    )
    assert created.status_code == 201
    nova = created.json()
    assert nova["name"] == "Nova Robotics"
    assert nova["slug"] == "nova-robotics"
    assert nova["plan"] == "pro"
    assert nova["domain"] == "novarobotics.io"

    # Duplicate slug rejected with 409
    dup = client.post(
        "/api/orgs",
        json={"name": "Nova Duplicate", "slug": "nova-robotics", "plan": "free"},
    )
    assert dup.status_code == 409

    # Invalid slug rejected with 422
    bad_slug = client.post(
        "/api/orgs",
        json={"name": "Bad Slug Co", "slug": "Invalid Slug!", "plan": "free"},
    )
    assert bad_slug.status_code == 422

    # Invalid plan rejected with 422
    bad_plan = client.post(
        "/api/orgs",
        json={"name": "Bad Plan Co", "slug": "bad-plan", "plan": "platinum"},
    )
    assert bad_plan.status_code == 422

    # Get organisation details
    detail = client.get(f"/api/orgs/{nova['id']}")
    assert detail.status_code == 200
    assert detail.json()["slug"] == "nova-robotics"

    # Update organisation settings
    patched = client.patch(
        f"/api/orgs/{nova['id']}",
        json={
            "name": "Nova Robotics Inc",
            "plan": "enterprise",
            "domain": "nova.ai",
            "default_provider": "openai",
            "default_model": "gpt-4o",
            "sso_enabled": True,
            "data_retention_days": 365,
            "daily_reply_limit": 2500,
            "byo_api_key_configured": True,
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["name"] == "Nova Robotics Inc"
    assert body["plan"] == "enterprise"
    assert body["domain"] == "nova.ai"
    assert body["default_provider"] == "openai"
    assert body["default_model"] == "gpt-4o"
    assert body["sso_enabled"] is True
    assert body["data_retention_days"] == 365
    assert body["daily_reply_limit"] == 2500
    assert body["byo_api_key_configured"] is True

    # Unknown org returns 404
    assert client.get("/api/orgs/org_does_not_exist").status_code == 404

    # Delete created organisation
    deleted = client.delete(f"/api/orgs/{nova['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": nova["id"]}
    assert client.get(f"/api/orgs/{nova['id']}").status_code == 404
    remaining_ids = {o["id"] for o in client.get("/api/orgs").json()}
    assert nova["id"] not in remaining_ids

    # Deleting unknown org returns 404
    assert client.delete("/api/orgs/org_does_not_exist").status_code == 404

    # Cannot delete the sole remaining organisation (409 Conflict)
    for oid in list(remaining_ids)[:-1]:
        assert client.delete(f"/api/orgs/{oid}").status_code == 200
    sole_org_id = client.get("/api/orgs").json()[0]["id"]
    last_del = client.delete(f"/api/orgs/{sole_org_id}")
    assert last_del.status_code == 409


def test_member_rbac_invite_update_delete(client: TestClient):
    org_id = "org_chowkart"
    initial = client.get(f"/api/orgs/{org_id}/members")
    assert initial.status_code == 200
    initial_count = len(initial.json())

    # Invite member
    invited = client.post(
        f"/api/orgs/{org_id}/members",
        json={
            "email": "zara@chowkart.io",
            "display_name": "Zara Bello",
            "role": "member",
        },
    )
    assert invited.status_code == 201
    member = invited.json()
    assert member["org_id"] == org_id
    assert member["role"] == "member"
    assert member["status"] == "invited"

    # Duplicate email within same org rejected
    dup = client.post(
        f"/api/orgs/{org_id}/members",
        json={
            "email": "zara@chowkart.io",
            "display_name": "Zara Duplicate",
            "role": "viewer",
        },
    )
    assert dup.status_code == 409

    # Same email IS allowed in a different org (true multi-org membership)
    other_org_invite = client.post(
        "/api/orgs/org_acmelabs/members",
        json={
            "email": "zara@chowkart.io",
            "display_name": "Zara Bello",
            "role": "viewer",
        },
    )
    assert other_org_invite.status_code == 201

    # Promote member to admin & mark active
    promoted = client.patch(
        f"/api/orgs/{org_id}/members/{member['id']}",
        json={"role": "admin", "status": "active"},
    )
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "admin"
    assert promoted.json()["status"] == "active"

    # Invalid role rejected
    bad_role = client.patch(
        f"/api/orgs/{org_id}/members/{member['id']}",
        json={"role": "supergod"},
    )
    assert bad_role.status_code == 422

    # Remove member
    removed = client.delete(f"/api/orgs/{org_id}/members/{member['id']}")
    assert removed.status_code == 200
    assert removed.json() == {"deleted": True, "id": member["id"]}

    after = client.get(f"/api/orgs/{org_id}/members").json()
    assert len(after) == initial_count


def test_integrations_and_slack_install_url(client: TestClient, monkeypatch):
    org_id = "org_chowkart"

    # Setup preview mode when SLACK_CLIENT_ID is unset
    monkeypatch.delenv("SLACK_CLIENT_ID", raising=False)
    preview = client.get(f"/api/orgs/{org_id}/integrations/slack/install-url")
    assert preview.status_code == 200
    p_body = preview.json()
    assert p_body["configured"] is False
    assert p_body["mode"] == "setup_preview"
    assert "https://slack.com/oauth/v2/authorize?" in p_body["install_url"]
    assert "app_mentions:read" in p_body["required_scopes"]
    assert f"/api/orgs/{org_id}/integrations/slack/callback" in p_body["redirect_uri"]
    assert org_id in p_body["state"]

    # Live mode when SLACK_CLIENT_ID is configured
    monkeypatch.setenv("SLACK_CLIENT_ID", "111222333.444555666")
    live = client.get(f"/api/orgs/{org_id}/integrations/slack/install-url")
    assert live.status_code == 200
    l_body = live.json()
    assert l_body["configured"] is True
    assert l_body["mode"] == "live"
    assert "client_id=111222333.444555666" in l_body["install_url"]

    # Create a Discord integration
    created = client.post(
        f"/api/orgs/{org_id}/integrations",
        json={
            "platform": "discord",
            "label": "ChowKart Community Guild",
            "external_workspace_id": "118402938471203840",
            "webhook_verified": False,
        },
    )
    assert created.status_code == 201
    integ = created.json()
    assert integ["platform"] == "discord"
    assert integ["status"] == "pending_verification"
    assert integ["webhook_path"] == "/webhooks/discord"

    # Delete integration
    deleted = client.delete(f"/api/orgs/{org_id}/integrations/{integ['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_strict_cross_org_isolation(client: TestClient):
    org_a = "org_chowkart"
    org_b = "org_acmelabs"

    b_convs = client.get(f"/api/orgs/{org_b}/conversations").json()
    b_members = client.get(f"/api/orgs/{org_b}/members").json()
    b_integrations = client.get(f"/api/orgs/{org_b}/integrations").json()
    b_agents = client.get(f"/api/orgs/{org_b}/agents").json()
    b_perms = client.get(f"/api/orgs/{org_b}/permissions").json()

    assert len(b_convs) > 0
    assert len(b_members) > 0
    assert len(b_integrations) > 0
    assert len(b_agents) > 0
    assert len(b_perms) > 0

    b_conv_id = b_convs[0]["id"]
    b_member_id = b_members[0]["id"]
    b_integ_id = b_integrations[0]["id"]
    b_agent_id = b_agents[0]["id"]
    b_group_id = b_perms[0]["group_id"]

    # Org B can read its own conversation messages
    assert client.get(f"/api/orgs/{org_b}/conversations/{b_conv_id}/messages").status_code == 200

    # Org A CANNOT read Org B conversation messages or filter decisions by it
    assert client.get(f"/api/orgs/{org_a}/conversations/{b_conv_id}/messages").status_code == 404
    assert (
        client.get(f"/api/orgs/{org_a}/decisions", params={"conversation_id": b_conv_id}).status_code
        == 404
    )

    # Org A CANNOT mutate or delete Org B members
    assert (
        client.patch(
            f"/api/orgs/{org_a}/members/{b_member_id}", json={"role": "viewer"}
        ).status_code
        == 404
    )
    assert client.delete(f"/api/orgs/{org_a}/members/{b_member_id}").status_code == 404

    # Org A CANNOT delete Org B integrations
    assert client.delete(f"/api/orgs/{org_a}/integrations/{b_integ_id}").status_code == 404

    # Org A CANNOT mutate Org B agents
    assert (
        client.patch(
            f"/api/orgs/{org_a}/agents/{b_agent_id}", json={"active": False}
        ).status_code
        == 404
    )

    # Org A CANNOT overwrite Org B group permissions
    assert (
        client.put(
            f"/api/orgs/{org_a}/permissions/{b_group_id}",
            json={
                "enabled": False,
                "is_private": False,
                "allowed_actions": ["chat"],
                "admin_ids": [],
            },
        ).status_code
        == 404
    )
    # Confirm Org B permission remained intact
    b_perms_after = client.get(f"/api/orgs/{org_b}/permissions").json()
    b_perm_after = next(p for p in b_perms_after if p["group_id"] == b_group_id)
    assert b_perm_after["enabled"] is True


def test_conversations_decisions_agents_permissions_and_usage(client: TestClient):
    org_id = "org_chowkart"

    # Conversations filtering
    slack_convs = client.get(
        f"/api/orgs/{org_id}/conversations", params={"platform": "slack"}
    )
    assert slack_convs.status_code == 200
    convs = slack_convs.json()
    assert len(convs) == 1
    assert convs[0]["thread_id"].startswith("slack:")

    conv_id = convs[0]["id"]
    msgs = client.get(f"/api/orgs/{org_id}/conversations/{conv_id}/messages")
    assert msgs.status_code == 200
    assert len(msgs.json()) >= 2

    decisions = client.get(
        f"/api/orgs/{org_id}/decisions", params={"conversation_id": conv_id}
    )
    assert decisions.status_code == 200
    assert len(decisions.json()) >= 1

    # Agents CRUD
    created_agent = client.post(
        f"/api/orgs/{org_id}/agents",
        json={
            "key": "release_captain",
            "display_name": "Release Captain",
            "system_prompt": "Track deployment blockers and sign-off checklists.",
            "model_tier": "reasoning",
            "tool_allowlist": ["summarise", "extract_actions"],
            "limits": {"max_tokens": 1500},
            "active": True,
        },
    )
    assert created_agent.status_code == 201
    agent = created_agent.json()
    assert agent["key"] == "release_captain"

    # Duplicate agent key within same org -> 409
    dup_agent = client.post(
        f"/api/orgs/{org_id}/agents",
        json={
            "key": "release_captain",
            "display_name": "Duplicate",
            "system_prompt": "Duplicate agent prompt text.",
        },
    )
    assert dup_agent.status_code == 409

    # Update agent
    updated_agent = client.patch(
        f"/api/orgs/{org_id}/agents/{agent['id']}",
        json={"active": False, "model_tier": "fast"},
    )
    assert updated_agent.status_code == 200
    assert updated_agent.json()["active"] is False
    assert updated_agent.json()["model_tier"] == "fast"

    # Permissions update syncs with conversation
    group_id = convs[0]["external_id"]
    perm_resp = client.put(
        f"/api/orgs/{org_id}/permissions/{group_id}",
        json={
            "enabled": False,
            "is_private": True,
            "allowed_actions": ["chat", "summarise"],
            "admin_ids": ["U01QUADRI"],
        },
    )
    assert perm_resp.status_code == 200
    perm = perm_resp.json()
    assert perm["enabled"] is False
    assert perm["is_private"] is True
    assert perm["allowed_actions"] == ["chat", "summarise"]
    assert perm["admin_ids"] == ["U01QUADRI"]

    synced_conv = client.get(
        f"/api/orgs/{org_id}/conversations", params={"platform": "slack"}
    ).json()[0]
    assert synced_conv["ai_enabled"] is False
    assert synced_conv["is_private"] is True

    # Invalid action rejected with 422
    bad_perm = client.put(
        f"/api/orgs/{org_id}/permissions/{group_id}",
        json={
            "enabled": True,
            "is_private": False,
            "allowed_actions": ["drop_database"],
            "admin_ids": [],
        },
    )
    assert bad_perm.status_code == 422

    # Usage endpoint reflects org settings & plan
    usage = client.get(f"/api/orgs/{org_id}/usage")
    assert usage.status_code == 200
    u_body = usage.json()
    assert u_body["org_id"] == org_id
    assert u_body["plan"] == "pro"
    assert u_body["monthly_reply_limit"] == 10000
    assert u_body["seats_used"] >= 3
    assert u_body["active_channels"] >= 2
    assert len(u_body["invoices"]) >= 1

    # Upgrading plan updates usage quotas immediately
    client.patch(f"/api/orgs/{org_id}", json={"plan": "enterprise"})
    upgraded_usage = client.get(f"/api/orgs/{org_id}/usage").json()
    assert upgraded_usage["plan"] == "enterprise"
    assert upgraded_usage["monthly_reply_limit"] == 100000


def test_frontend_static_files_served_at_app_mount(client: TestClient):
    resp = client.get("/app/kreuu-website.html")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    assert "KREUU" in resp.text
