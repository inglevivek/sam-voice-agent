"""Groq's cloud API. What callers say, including their details, is sent to Groq while this provider is in use.

The whole reply comes back as one chunk: Groq is fast enough not to need streaming.
"""

import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.exceptions import InvalidModelOutput, ProviderTimeout, ProviderUnavailable
from app.providers.llm.base import Message

log = logging.getLogger(__name__)

BASE_URL = "https://api.groq.com/openai/v1"
# Only these accept a strict schema. Groq has retired Llama 3.1, Llama 3.2 and Compound Mini.
MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
REPLY = "take_turn"
HEALTH_TTL_S = 30.0
MAX_PAUSE_S = 60.0


class GroqProvider:
    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_s: float,
        temperature: float,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self.temperature = temperature
        self._client = client or httpx.AsyncClient(
            base_url=BASE_URL, timeout=timeout_s, headers={"Authorization": f"Bearer {api_key}"}
        )
        self._paused_until = 0.0  # over the rate limit, or too slow, until then
        self._health: tuple[float, str] | None = None

    async def stream_json(self, messages: list[Message], schema: dict[str, Any]) -> AsyncIterator[str]:
        if time.monotonic() < self._paused_until:
            raise ProviderUnavailable()
        # GPT-OSS takes the tools described in the prompt for functions and calls them, which Groq rejects when only
        # a JSON answer was asked for. So the whole reply is one real function that it must call.
        rule = f"The only function is `{REPLY}`. Call it once. Everything else described above goes in its arguments."
        payload = {
            "model": self.model,
            "messages": [*(m.model_dump() for m in messages), {"role": "system", "content": rule}],
            "temperature": self.temperature,
            "reasoning_effort": "low",
            "include_reasoning": False,
            "max_completion_tokens": 1024,  # includes the hidden reasoning
            "tools": [
                {
                    "type": "function",
                    "function": {"name": REPLY, "description": "Your turn.", "parameters": schema, "strict": True},
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": REPLY}},
        }
        try:
            resp = await self._client.post("/chat/completions", json=payload)
            if resp.status_code == 400:  # now and then it still calls a made-up function: a second try usually works
                resp = await self._client.post("/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            self._pause("30")  # LM Studio answers meanwhile, rather than every step waiting this long
            raise ProviderTimeout() from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable() from exc
        if resp.status_code == 429:
            self._pause(resp.headers.get("retry-after"))
        if resp.status_code != 200:
            try:
                reason = resp.json()["error"].get("code")  # only the code: the message can quote the caller
            except (ValueError, KeyError, TypeError, AttributeError):
                reason = None
            log.warning("groq refused the request", extra={"status": resp.status_code, "reason": reason})
            raise ProviderUnavailable()
        try:
            content = resp.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise InvalidModelOutput() from exc
        if not content:
            raise InvalidModelOutput()
        yield content

    def _pause(self, retry_after: str | None) -> None:
        try:
            wait = float(retry_after or 10)
        except ValueError:
            wait = 10.0
        self._paused_until = time.monotonic() + min(wait, MAX_PAUSE_S)

    async def context_window(self) -> int | None:
        return None  # 131,072 tokens: far more than a call

    async def health(self) -> str:
        if time.monotonic() < self._paused_until:
            return "paused: rate limit reached or too slow"
        if self._health and time.monotonic() - self._health[0] < HEALTH_TTL_S:
            return self._health[1]
        try:
            resp = await self._client.get(f"/models/{self.model}", timeout=4.0)
        except httpx.HTTPError:
            status = "unreachable"
        else:
            status = {200: "ok", 401: "API key not accepted", 404: "model not available"}.get(
                resp.status_code, f"error {resp.status_code}"
            )
        self._health = (time.monotonic(), status)
        return status

    def forget_health(self) -> None:
        self._health = None

    async def aclose(self) -> None:
        await self._client.aclose()
