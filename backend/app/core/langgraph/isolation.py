"""Group isolation: every group gets exactly one memory thread.

The thread ID is built here, from the platform and the group ID the adapter
sends. It is never taken from message text or from the model. Two different
groups can never produce the same thread ID.
"""

from __future__ import annotations

import re

ALLOWED_PLATFORMS = frozenset({"discord", "telegram", "slack"})

# Letters, digits, underscore and hyphen only. No ":" so a group ID can't
# imitate the "platform:" prefix of another thread.
_GROUP_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class InvalidGroupError(ValueError):
    """Raised when a platform or group ID can't be safely turned into a thread ID."""


def make_thread_id(platform: str, group_id: str) -> str:
    """Return the memory thread ID for one group, e.g. 'discord:123-456'."""
    if platform not in ALLOWED_PLATFORMS:
        raise InvalidGroupError(f"Unknown platform: {platform!r}")
    if not _GROUP_ID.fullmatch(group_id or ""):
        raise InvalidGroupError(
            "group_id must be 1-128 characters of letters, digits, '_' or '-'"
        )
    return f"{platform}:{group_id}"
