"""Context Manager for KREUU (`app/services/`).

Implements PDF 2 (Section 2.3: Context Manager):
"Provides the AI with relevant information from previous conversations. For example,
if a team discussed a business idea yesterday, KREUU can retrieve relevant information
from that discussion when answering a related question today."

Combines:
1. Relevant older messages from the SAME isolated `(platform, group_id)` matched
   by keyword overlap with the triggering query, and
2. The most recent chronological conversation window,
all bounded by a character budget and strictly preserving chronological order and
group isolation.
"""

from __future__ import annotations

import re

from app.core.ai.contracts import ChatMessage, Platform
from app.services.interfaces import ConversationStoreProtocol

_WORD_RE = re.compile(r"[A-Za-z0-9]{3,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "have",
        "what",
        "when",
        "where",
        "which",
        "about",
        "into",
        "your",
        "our",
        "are",
        "was",
        "were",
        "can",
        "could",
        "would",
        "should",
        "please",
        "kreuu",
    }
)


def _extract_keywords(text: str) -> set[str]:
    tokens = {m.group(0).lower() for m in _WORD_RE.finditer(text)}
    return tokens - _STOPWORDS


class ContextManager:
    """Builds bounded, relevance-aware conversation context strictly scoped per group."""

    def __init__(
        self,
        store: ConversationStoreProtocol,
        *,
        recent_limit: int = 15,
        relevant_older_limit: int = 5,
        max_total_chars: int = 12_000,
    ) -> None:
        self._store = store
        self._recent_limit = recent_limit
        self._relevant_older_limit = relevant_older_limit
        self._max_total_chars = max_total_chars

    async def build_context(
        self,
        platform: Platform,
        group_id: str,
        *,
        query_text: str,
    ) -> list[ChatMessage]:
        """Assemble relevant older messages + recent window for one isolated group.

        Returns messages oldest-first without duplicates, capped at `max_total_chars`.
        """
        get_all = getattr(self._store, "get_all_messages", None)
        if get_all is not None:
            # Search the group's whole retained history (in-memory or Redis).
            all_messages = await get_all(platform, group_id)
        else:  # a minimal store without full-history access
            all_messages = await self._store.get_recent_messages(
                platform,
                group_id,
                limit=self._recent_limit,
            )

        if not all_messages:
            return []

        if len(all_messages) <= self._recent_limit:
            selected = list(all_messages)
        else:
            split_idx = len(all_messages) - self._recent_limit
            older = all_messages[:split_idx]
            recent = all_messages[split_idx:]

            keywords = _extract_keywords(query_text)
            matched_older: list[tuple[int, int, ChatMessage]] = []
            if keywords and self._relevant_older_limit > 0:
                for idx, msg in enumerate(older):
                    msg_tokens = _extract_keywords(msg.text)
                    overlap = len(keywords & msg_tokens)
                    if overlap > 0:
                        matched_older.append((overlap, idx, msg))

            # Pick top-N by keyword overlap (tie-breaking by recency), then restore chronological order.
            matched_older.sort(key=lambda item: (item[0], item[1]), reverse=True)
            top_older = sorted(
                matched_older[: self._relevant_older_limit],
                key=lambda item: item[1],
            )
            selected = [item[2] for item in top_older] + recent

        # Recall older archived discussions from PostgreSQL (beyond Redis's rolling window).
        search_archive = getattr(self._store, "search_archived_messages", None)
        if search_archive is not None and query_text.strip() and self._relevant_older_limit > 0:
            archived_hits = await search_archive(
                platform, group_id, query_text, limit=self._relevant_older_limit
            )
            if archived_hits:
                seen_keys = {(m.sender_id, m.text) for m in selected}
                extra = [m for m in archived_hits if (m.sender_id, m.text) not in seen_keys]
                if extra:
                    selected = extra + selected

        return self._apply_char_budget(selected)

    def _apply_char_budget(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        if self._max_total_chars <= 0:
            return []
        kept_reversed: list[ChatMessage] = []
        total = 0
        for msg in reversed(messages):
            cost = len(msg.sender_name) + len(msg.text) + 6
            if kept_reversed and total + cost > self._max_total_chars:
                break
            kept_reversed.append(msg)
            total += cost
        kept_reversed.reverse()
        return kept_reversed
