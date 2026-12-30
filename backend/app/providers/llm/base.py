"""The contract the agent depends on. No provider's own errors or types cross it."""

from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol

from pydantic import BaseModel


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class LlmProvider(Protocol):
    def stream_json(self, messages: list[Message], schema: dict[str, Any]) -> AsyncIterator[str]:
        """Stream the text of one JSON object that matches `schema`, chunk by chunk.

        Raises ProviderTimeout or ProviderUnavailable. Closing the iterator (barge-in) stops the request.
        """
        ...

    async def context_window(self) -> int | None:
        """Tokens the loaded model accepts (prompt and reply), as the server reports it; None if unknown."""
        ...

    async def health(self) -> str:
        """ "ok", or a short reason the model can't serve calls (shown on the overview page)."""
        ...

    async def aclose(self) -> None: ...
