"""Classify what a KREUU request asks for, so per-group action allowlists apply.

`GroupPermissionService.can_perform_action` checks the result against the
group's allowed actions (default: chat, summarise, research, brainstorm,
extract_actions). Classification is keyword-based and deliberately simple: it
only decides which permission a request needs, not how KREUU Core answers it.
"""

from __future__ import annotations

import re

KNOWN_ACTIONS: frozenset[str] = frozenset(
    {"chat", "summarise", "research", "brainstorm", "extract_actions"}
)

# Checked in order; the first match wins. Patterns match whole words only.
_ACTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "extract_actions",
        re.compile(
            r"\b(action items?|to-?dos?|next steps|who (?:is|was) (?:doing|responsible)|"
            r"assign(?:ed|ments)?|deadlines?|tasks?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "summarise",
        re.compile(
            r"\b(summari[sz]e|summari[sz]ing|summary|summaries|tl;?dr|recap|catch me up|"
            r"what did i miss)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "brainstorm",
        re.compile(r"\b(brainstorm(?:ing)?|ideas?|ideate|suggestions?)\b", re.IGNORECASE),
    ),
    (
        "research",
        re.compile(
            r"\b(research|look up|look into|find out|investigate|sources?|compare)\b",
            re.IGNORECASE,
        ),
    ),
)


def classify_action(text: str) -> str:
    """Return the action a request needs permission for (defaults to `chat`)."""
    for action, pattern in _ACTION_PATTERNS:
        if pattern.search(text or ""):
            return action
    return "chat"
