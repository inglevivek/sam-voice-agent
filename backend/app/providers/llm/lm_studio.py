"""LM Studio over its OpenAI-compatible API: schema-constrained JSON, streamed, at low temperature."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.exceptions import InvalidModelOutput, ProviderTimeout, ProviderUnavailable, ValidationFailed
from app.providers.llm.base import Message

log = logging.getLogger(__name__)

LOAD_TIMEOUT_S = 180.0  # a large model from a slow disk
# LM Studio's API otherwise loads a model at its maximum, which can need far more memory than the GPU has
# (36 GB for Qwen3-4B). Fits the prompt and a long call; a model already loaded keeps the size it has.
LOAD_CONTEXT = 8192
INFO_TTL_S = 30.0  # how long the model's load state and context size are cached


class LmStudioProvider:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_s: float,
        temperature: float = 0.1,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self.temperature = temperature
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout_s)
        self._loading = asyncio.Lock()  # one load at a time: the settings page and the keep-warm check both do it
        self._info: tuple[float, dict[str, Any] | None] = (0.0, None)

    async def stream_json(self, messages: list[Message], schema: dict[str, Any]) -> AsyncIterator[str]:
        payload = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": self.temperature,
            "stream": True,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "turn", "strict": True, "schema": schema},
            },
        }
        try:
            async with self._client.stream("POST", "/chat/completions", json=payload) as resp:
                if resp.status_code != 200:
                    raise ProviderUnavailable()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    try:
                        delta = json.loads(line[6:])["choices"][0]["delta"].get("content")
                    except (KeyError, IndexError, json.JSONDecodeError) as exc:
                        raise InvalidModelOutput() from exc
                    if delta:
                        yield delta
        except httpx.TimeoutException as exc:
            raise ProviderTimeout() from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable() from exc

    async def _api(self, method: str, path: str, body: dict[str, Any] | None = None, timeout_s: float = 5.0) -> Any:
        """LM Studio's own API (/api/v1), which lists, loads and unloads models."""
        root = str(self._client.base_url).rstrip("/").removesuffix("/v1")
        try:
            resp = await self._client.request(method, f"{root}/api/v1{path}", json=body, timeout=timeout_s)
            data = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderTimeout("LM Studio took too long.") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderUnavailable("LM Studio can't be reached.") from exc
        if resp.status_code != 200:
            error = data.get("error") if isinstance(data, dict) else None
            reason = error.get("message") if isinstance(error, dict) else error
            raise ProviderUnavailable(f"LM Studio refused: {str(reason or resp.status_code)[:300]}")
        return data

    async def models(self) -> list[dict[str, Any]]:
        """The language models downloaded in LM Studio, loaded or not."""
        data = await self._api("GET", "/models")
        try:
            return [
                {
                    "id": m["key"],
                    "name": m.get("display_name") or m["key"],
                    "sizeBytes": m.get("size_bytes"),
                    "maxContext": m.get("max_context_length") or LOAD_CONTEXT,
                    "instances": {
                        i["id"]: i.get("config", {}).get("context_length") for i in m.get("loaded_instances", [])
                    },
                }
                for m in data["models"]
                if m["type"] == "llm" and m.get("architecture") != "asr"  # speech models are listed as "llm" too
            ]
        except (KeyError, TypeError, AttributeError) as exc:
            raise ProviderUnavailable("LM Studio's model list was not usable.") from exc

    async def use(self, model: str) -> None:
        """Switch to `model`, loading it if needed. The old one is unloaded first: both rarely fit on the GPU.
        If loading fails, the old one is put back and the error is raised."""
        async with self._loading:
            await self._use(model)

    async def ensure_loaded(self) -> None:
        """Load the chosen model if it was unloaded. LM Studio's own reload asks for the maximum context and fails."""
        async with self._loading:
            await self._use(self.model)

    async def _use(self, model: str) -> None:
        found = {m["id"]: m for m in await self.models()}
        if model not in found:
            raise ValidationFailed("That model isn't downloaded in LM Studio.")
        old = self.model
        self._select(model)  # first, so nothing asks for the old one, and so reloads it, meanwhile
        if found[model]["instances"]:
            return
        unloaded: dict[str, Any] | None = None  # how to load the old one again
        try:
            for instance, context in found.get(old, {}).get("instances", {}).items():
                await self._api("POST", "/models/unload", {"instance_id": instance}, timeout_s=30.0)
                unloaded = {"model": old, "context_length": context or LOAD_CONTEXT}
            wanted = {"model": model, "context_length": min(LOAD_CONTEXT, found[model]["maxContext"])}
            await self._api("POST", "/models/load", wanted, timeout_s=LOAD_TIMEOUT_S)
        except (ProviderTimeout, ProviderUnavailable):
            self._select(old)
            if unloaded:
                try:
                    await self._api("POST", "/models/load", unloaded, timeout_s=LOAD_TIMEOUT_S)
                except (ProviderTimeout, ProviderUnavailable):
                    log.warning("the previous model could not be reloaded")
            raise
        self._info = (0.0, None)  # read the new model's context size, not what was cached during loading

    def _select(self, model: str) -> None:
        self.model = model
        self._info = (0.0, None)

    async def _model_info(self) -> dict[str, Any] | None:
        """LM Studio's /api/v0 view of the model (load state, context size). None: not available (not LM Studio,
        or an older one). Raises httpx.HTTPError when the server can't be reached."""
        at, info = self._info
        if time.monotonic() - at < INFO_TTL_S:
            return info
        root = str(self._client.base_url).rstrip("/").removesuffix("/v1")
        resp = await self._client.get(f"{root}/api/v0/models/{self.model}", timeout=2.0)
        try:
            info = resp.json() if resp.status_code == 200 else None
        except ValueError:
            info = None
        self._info = (time.monotonic(), info)
        return info

    async def context_window(self) -> int | None:
        """The context size the server loaded the model with, or None if it doesn't say. The server decides it."""
        try:
            info = await self._model_info()
        except httpx.HTTPError:
            return None
        ctx = (info or {}).get("loaded_context_length")
        return ctx if isinstance(ctx, int) and ctx > 0 else None

    async def health(self) -> str:
        """ "ok", "model not loaded" or "unreachable"."""
        try:
            info = await self._model_info()
            if info is None:  # no /api/v0: only check that it answers
                resp = await self._client.get("/models", timeout=2.0)
                return "ok" if resp.status_code == 200 else "unreachable"
        except httpx.HTTPError:
            return "unreachable"
        return "ok" if info.get("state") == "loaded" else "model not loaded"

    async def aclose(self) -> None:
        await self._client.aclose()
