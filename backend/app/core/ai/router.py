"""Model router: one interface in front of every AI provider.

The rest of Core only calls `provider.generate(...)`. Swapping Claude for
another model, or adding one, means adding a provider class here and nothing else.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ModelReply:
    text: str
    model: str


class ModelProvider(Protocol):
    """Anything that can turn a system prompt and a user prompt into a reply."""

    name: str

    async def generate(self, system: str, prompt: str) -> ModelReply: ...


class ClaudeProvider:
    """Anthropic Claude, via the official `anthropic` SDK."""

    name = "claude"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        max_tokens: int = 1024,
    ) -> None:
        # Imported here so tests and other providers don't need the SDK installed.
        from anthropic import AsyncAnthropic

        key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set. Put it in your .env file.")
        self.model = model or os.getenv("KREUU_CLAUDE_MODEL", "claude-sonnet-5-5")
        self.max_tokens = max_tokens
        self._client = AsyncAnthropic(api_key=key)

    async def generate(self, system: str, prompt: str) -> ModelReply:
        response = await self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        return ModelReply(text=text.strip(), model=self.model)


@dataclass
class FakeProvider:
    """Offline stand-in for tests and for teammates without an API key.

    Records every prompt it receives, so tests can check exactly what the model saw.
    """

    name: str = "fake"
    reply_text: str = "This is a test reply from KREUU."
    prompts: list[str] = field(default_factory=list)

    async def generate(self, system: str, prompt: str) -> ModelReply:
        self.prompts.append(prompt)
        return ModelReply(text=self.reply_text, model="fake-model")


def get_provider(name: str | None = None) -> ModelProvider:
    """Pick a provider by name, defaulting to the KREUU_MODEL_PROVIDER env var."""
    choice = (name or os.getenv("KREUU_MODEL_PROVIDER", "claude")).lower()
    if choice == "claude":
        return ClaudeProvider()
    if choice == "fake":
        return FakeProvider()
    raise ValueError(f"Unknown model provider: {choice!r}")
