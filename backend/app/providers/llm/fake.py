"""Scripted LLM for tests: streams prepared JSON replies, and can be slow or broken on purpose.

With no replies left it raises ProviderUnavailable, so the agent falls back to rules.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.core.exceptions import AppError, ProviderUnavailable
from app.providers.llm.base import Message

Reply = dict[str, Any] | str | AppError


@dataclass
class FakeLlmProvider:
    replies: list[Reply] = field(default_factory=list)
    delay_s: float = 0.0  # before the first chunk
    chunk_chars: int = 8
    chunk_delay_s: float = 0.0  # between chunks
    healthy: bool = True
    context: int | None = None  # what context_window() reports
    calls: list[list[Message]] = field(default_factory=list)

    async def stream_json(self, messages: list[Message], schema: dict[str, Any]) -> AsyncIterator[str]:
        self.calls.append(messages)
        reply = self.replies.pop(0) if self.replies else None  # taken on request, like a server receiving it
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if reply is None:
            raise ProviderUnavailable()
        if isinstance(reply, AppError):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        for i in range(0, len(text), self.chunk_chars):
            if self.chunk_delay_s and i:
                await asyncio.sleep(self.chunk_delay_s)
            yield text[i : i + self.chunk_chars]

    async def context_window(self) -> int | None:
        return self.context

    async def health(self) -> str:
        return "ok" if self.healthy else "unreachable"

    async def aclose(self) -> None:
        return None
