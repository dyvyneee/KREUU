"""KreuuCore: the single entry point the rest of the backend calls.

    core = KreuuCore(provider=get_provider(), checkpointer=checkpointer)
    response = await core.handle(request)   # CoreRequest -> CoreResponse
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from app.core.ai.contracts import CoreRequest, CoreResponse
from app.core.ai.router import ModelProvider
from app.core.langgraph.graph import build_graph
from app.core.langgraph.isolation import make_thread_id


class KreuuCore:
    def __init__(self, provider: ModelProvider, checkpointer: Any = None) -> None:
        # InMemorySaver forgets everything on restart: fine for tests and local
        # dev only. Production passes a Postgres checkpointer (see README).
        self._graph = build_graph(provider, checkpointer or InMemorySaver())

    async def handle(self, request: CoreRequest) -> CoreResponse:
        thread_id = make_thread_id(request.platform, request.group_id)
        result = await self._graph.ainvoke(
            {
                "trigger": request.message.model_dump(mode="json"),
                "recent_messages": [m.model_dump(mode="json") for m in request.recent_messages],
            },
            config={"configurable": {"thread_id": thread_id}},
        )
        return CoreResponse(reply=result["reply"], model=result["model"], thread_id=thread_id)
