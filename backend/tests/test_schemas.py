import pytest

from pydantic import ValidationError

from app.schemas.user import UserCreate, UserLogin
from app.schemas.conversation import ConversationCreate
from app.schemas.message import MessageCreate
from app.schemas.participant import ParticipantCreate


def test_valid_user_registration():
    user = UserCreate(
        display_name="Promise Dev",
        email="promise@example.com",
        password="securepassword123",
    )

    assert user.display_name == "Promise Dev"


def test_invalid_user_email():
    with pytest.raises(ValidationError):
        UserCreate(
            display_name="Promise Dev",
            email="invalid-email",
            password="securepassword123",
        )


def test_short_password_is_rejected():
    with pytest.raises(ValidationError):
        UserCreate(
            display_name="Promise Dev",
            email="promise@example.com",
            password="short",
        )


def test_valid_user_login():
    login = UserLogin(
        email="promise@example.com",
        password="securepassword123",
    )

    assert login.email == "promise@example.com"


def test_valid_conversation_creation():
    conversation = ConversationCreate(
        platform="kreuu",
        external_id="test-conversation-001",
        title="Project Discussion",
    )

    assert conversation.platform == "kreuu"


def test_valid_message_creation():
    message = MessageCreate(
        body="Hello, everyone!",
    )

    assert message.body == "Hello, everyone!"


def test_empty_message_is_rejected():
    with pytest.raises(ValidationError):
        MessageCreate(body="")


def test_valid_human_participant():
    participant = ParticipantCreate(
        kind="human",
        role="member",
    )

    assert participant.kind == "human"


def test_valid_ai_participant():
    participant = ParticipantCreate(
        kind="ai",
        role="assistant",
    )

    assert participant.kind == "ai"


def test_invalid_participant_kind():
    with pytest.raises(ValidationError):
        ParticipantCreate(kind="robot")