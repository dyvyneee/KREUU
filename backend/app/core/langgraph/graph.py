"""The KREUU Core LangGraph workflow.

v1 flow:  START -> build_prompt -> generate -> remember -> END

Memory lives in the graph state and is saved by the checkpointer under the
group's thread ID, so each group only ever loads its own memory.
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.core.ai.contracts import ChatMessage
from app.core.ai.prompts import SYSTEM_PROMPT, build_prompt
from app.core.ai.router import ModelProvider

# How many past exchanges (messages) each group keeps in memory.
# Older ones drop off so prompts stay short, fast and cheap.
MAX_MEMORY_MESSAGES = 20


def keep_recent(existing: list[dict] | None, new: list[dict] | None) -> list[dict]:
    """State reducer: append new memory entries and keep only the most recent ones."""
    combined = (existing or []) + (new or [])
    return combined[-MAX_MEMORY_MESSAGES:]


class KreuuState(TypedDict, total=False):
    # Input for this turn (replaced every turn)
    trigger: dict
    recent_messages: list[dict]
    # Working values (replaced every turn)
    prompt: str
    reply: str
    model: str
    # Saved across turns by the checkpointer, per group
    memory: Annotated[list[dict], keep_recent]


def build_graph(provider: ModelProvider, checkpointer: Any = None):
    """Compile the KREUU workflow with the given model provider and checkpointer."""

    async def build_prompt_node(state: KreuuState) -> dict:
        trigger = ChatMessage.model_validate(state["trigger"])
        recent = [ChatMessage.model_validate(m) for m in state.get("recent_messages", [])]
        memory = [ChatMessage.model_validate(m) for m in state.get("memory", [])]
        return {"prompt": build_prompt(trigger, recent, memory)}

    async def generate_node(state: KreuuState) -> dict:
        result = await provider.generate(system=SYSTEM_PROMPT, prompt=state["prompt"])
        return {"reply": result.text, "model": result.model}

    async def remember_node(state: KreuuState) -> dict:
        bot_turn = ChatMessage(
            sender_id="kreuu", sender_name="KREUU", text=state["reply"], is_bot=True
        )
        return {"memory": [state["trigger"], bot_turn.model_dump(mode="json")]}

    graph = StateGraph(KreuuState)
    graph.add_node("build_prompt", build_prompt_node)
    graph.add_node("generate", generate_node)
    graph.add_node("remember", remember_node)
    graph.add_edge(START, "build_prompt")
    graph.add_edge("build_prompt", "generate")
    graph.add_edge("generate", "remember")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer)
