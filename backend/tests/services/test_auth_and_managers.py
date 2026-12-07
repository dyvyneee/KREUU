"""Tests for AuthService, ConversationManager, ContextManager, and PermissionManager."""

import asyncio

import pytest

from app.core.ai.contracts import ChatMessage
from app.services import (
    AuthenticationError,
    AuthService,
    ContextManager,
    ConversationManager,
    PermissionManager,
    UserAlreadyExistsError,
    hash_password,
    verify_password,
)


def run(coro):
    return asyncio.run(coro)


def _msg(sender: str, text: str, *, is_bot: bool = False) -> ChatMessage:
    return ChatMessage(sender_id=sender.lower(), sender_name=sender, text=text, is_bot=is_bot)


# --- AuthService ------------------------------------------------------------


def test_password_hashing_and_verification():
    hashed = hash_password("correct-horse-battery-staple")
    assert hashed.startswith("scrypt$")
    assert verify_password("correct-horse-battery-staple", hashed) is True
    assert verify_password("wrong-password-1234", hashed) is False


def test_auth_service_register_login_and_jwt_lifecycle():
    now = [1700000000.0]
    auth = AuthService(secret_key="super-secret-signing-key", token_ttl_seconds=60, clock=lambda: now[0])

    user = run(
        auth.register_user(
            email="Express@Kreuu.dev",
            display_name="Express Dev",
            password="very-strong-password-123",
        )
    )
    assert user.email == "express@kreuu.dev"
    assert user.display_name == "Express Dev"
    assert user.hashed_password != "very-strong-password-123"

    # Duplicate email rejected
    with pytest.raises(UserAlreadyExistsError):
        run(
            auth.register_user(
                email="express@kreuu.dev",
                display_name="Duplicate",
                password="very-strong-password-123",
            )
        )

    # Authenticate succeeds with right password, returns None with wrong password
    assert run(auth.authenticate_user(email="express@kreuu.dev", password="very-strong-password-123")) is not None
    assert run(auth.authenticate_user(email="express@kreuu.dev", password="wrong-password-1234")) is None

    # Issue and verify token
    token = auth.create_access_token(user)
    claims = auth.verify_access_token(token)
    assert claims.user_id == user.id
    assert claims.email == "express@kreuu.dev"
    assert claims.roles == ("member",)

    # Tampered token rejected
    with pytest.raises(AuthenticationError):
        auth.verify_access_token(token + "x")

    # Expired token rejected
    now[0] += 61.0
    with pytest.raises(AuthenticationError) as exc_info:
        auth.verify_access_token(token)
    assert exc_info.value.code == "token_expired"


# --- ConversationManager & ContextManager -----------------------------------


def test_conversation_manager_groups_edits_and_deletes():
    mgr = ConversationManager()

    run(mgr.add_member("slack", "T1-C1", "u1", is_admin=True))
    run(mgr.append_message("slack", "T1-C1", _msg("Ada", "Initial draft"), message_id="m1"))
    run(mgr.append_message("slack", "T1-C1", _msg("Tee", "Delete me later"), message_id="m2"))

    assert run(mgr.edit_message("slack", "T1-C1", "m1", "Updated draft")) is True
    assert run(mgr.delete_message("slack", "T1-C1", "m2")) is True

    recent = run(mgr.get_recent_messages("slack", "T1-C1", limit=10))
    assert len(recent) == 1
    assert recent[0].text == "Updated draft"

    group = run(mgr.get_group("slack", "T1-C1"))
    assert group is not None
    assert "u1" in group.admins


def test_context_manager_retrieves_relevant_older_messages_isolated_to_group():
    store = ConversationManager()

    # Older discussion in group A about pricing
    run(store.append_message("telegram", "-1001", _msg("Ada", "Our SaaS pricing tier should start at 20 dollars.")))
    # Fill 6 unrelated recent messages so the pricing message falls outside recent_limit=4
    for i in range(6):
        run(store.append_message("telegram", "-1001", _msg("Tee", f"Unrelated chatter number {i}")))

    # Another group discusses pricing too — must NEVER appear in group -1001's context
    run(store.append_message("telegram", "-1002", _msg("Mallory", "Secret pricing for group two is 999 dollars.")))

    ctx = ContextManager(store, recent_limit=4, relevant_older_limit=2)
    assembled = run(ctx.build_context("telegram", "-1001", query_text="What did we decide about pricing tier?"))

    texts = [m.text for m in assembled]
    assert "Our SaaS pricing tier should start at 20 dollars." in texts
    assert "Secret pricing for group two is 999 dollars." not in texts
    # Relevant older message comes before the recent window (chronological order)
    assert texts[0] == "Our SaaS pricing tier should start at 20 dollars."
    assert len(texts) == 5


# --- PermissionManager ------------------------------------------------------


def test_permission_manager_private_groups_actions_and_admins():
    perms = PermissionManager(default_enabled=True)
    perms.set_private_group("discord", "100-200", allowed_members={"u_ada", "u_tee"})
    perms.grant_admin("discord", "100-200", "u_tee")
    perms.set_allowed_actions("discord", "100-200", {"chat", "summarise"})

    # Private group enforcement
    assert run(perms.can_respond("discord", "100-200", "u_ada")) is True
    assert run(perms.can_respond("discord", "100-200", "u_intruder")) is False
    assert run(perms.can_record_context("discord", "100-200", "u_intruder")) is False

    # Action enforcement
    assert run(perms.can_perform_action("discord", "100-200", "u_ada", "summarise")) is True
    assert run(perms.can_perform_action("discord", "100-200", "u_ada", "research")) is False
    assert run(perms.can_perform_action("discord", "100-200", "u_ada", "admin")) is False
    assert run(perms.can_perform_action("discord", "100-200", "u_tee", "admin")) is True
