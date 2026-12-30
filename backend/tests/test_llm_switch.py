"""Groq as the LLM, LM Studio taking over when it fails, and long sentences spoken clause by clause."""

import json

import httpx
import pytest

from app.agent.say_stream import SayReader
from app.core.config import Settings
from app.core.exceptions import ProviderUnavailable
from app.providers.llm.fake import FakeLlmProvider
from app.providers.llm.groq import GroqProvider
from app.providers.llm.lm_studio import LmStudioProvider
from app.providers.llm.switch import LlmSwitch

MODEL = "openai/gpt-oss-120b"


def make(tmp_path, handler, replies=()):
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(record), base_url="http://groq.test/v1")
    settings = Settings(_env_file=None, settings_path=str(tmp_path / "settings.json"))
    local = FakeLlmProvider(replies=list(replies))
    return LlmSwitch(settings, local, GroqProvider("k", MODEL, 1.0, 0.4, client)), local, seen


async def ask(llm) -> str:
    return "".join([c async for c in llm.stream_json([], {"type": "object"})])


@pytest.mark.asyncio
async def test_groq_answers_and_the_choice_is_remembered(tmp_path):
    def ok(_):
        call = {"function": {"name": "take_turn", "arguments": '{"say": "Hi"}'}}
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [call]}}]})

    llm, local, seen = make(tmp_path, ok)
    llm.choose("groq", "openai/gpt-oss-20b")
    assert await ask(llm) == '{"say": "Hi"}'
    body = json.loads(seen[0].content)
    assert body["model"] == "openai/gpt-oss-20b" and body["tool_choice"]["function"]["name"] == "take_turn"
    assert not body.get("stream") and not local.calls
    again, _, _ = make(tmp_path, ok)
    assert (again.provider, again.groq.model) == ("groq", "openai/gpt-oss-20b")


@pytest.mark.asyncio
async def test_lm_studio_takes_over_at_the_rate_limit(tmp_path):
    llm, _, seen = make(
        tmp_path, lambda r: httpx.Response(429, headers={"retry-after": "20"}), [{"say": "a"}, {"say": "b"}]
    )
    llm.choose("groq", MODEL)
    assert json.loads(await ask(llm)) == {"say": "a"}
    assert json.loads(await ask(llm)) == {"say": "b"}
    assert len(seen) == 1  # paused: the second step did not wait on Groq
    assert "rate limit" in await llm.health()


def test_a_long_sentence_is_spoken_clause_by_clause():
    reader = SayReader()
    out = reader.feed('{"say": "Thanks, Tom. Let me check I\'ve got it all: Tom Baker, born 12 March 1975, and ')
    assert out == ["Thanks, Tom.", "Let me check I've got it all:", "Tom Baker, born 12 March 1975,"]
    assert reader.feed("that's it.\"") == ["and that's it."]


@pytest.mark.asyncio
async def test_the_lm_studio_model_is_swapped_and_put_back_if_loading_fails(tmp_path):
    loaded, steps = {"small"}, []

    def lm_studio(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            models = [
                {
                    "type": "llm",
                    "key": k,
                    "loaded_instances": [{"id": k, "config": {"context_length": 7000}}] if k in loaded else [],
                }
                for k in ("small", "big", "broken")
            ]
            speech = {"type": "llm", "key": "ears", "architecture": "asr"}
            return httpx.Response(200, json={"models": [*models, speech]})
        body, action = json.loads(request.content), request.url.path.rsplit("/", 1)[1]
        name = body.get("model") or body["instance_id"]
        steps.append((action, name, body.get("context_length")))
        if name == "broken":
            return httpx.Response(500, json={"error": {"message": "not enough memory"}})
        (loaded.add if action == "load" else loaded.discard)(name)
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(lm_studio), base_url="http://lm.test/v1")
    settings = Settings(_env_file=None, settings_path=str(tmp_path / "settings.json"))
    local = LmStudioProvider("", "small", 1.0, client=client)
    llm = LlmSwitch(settings, local, lm_studio=local)
    assert [m["id"] for m in await local.models()] == ["small", "big", "broken"]

    await local.use("big")
    llm.choose("lm_studio", MODEL)
    assert steps == [("unload", "small", None), ("load", "big", 8192)]
    with pytest.raises(ProviderUnavailable, match="not enough memory"):
        await local.use("broken")
    assert local.model == "big" and loaded == {"big"} and steps[-1] == ("load", "big", 7000)  # as it was

    again = LmStudioProvider("", "small", 1.0, client=client)
    LlmSwitch(settings, again, lm_studio=again)
    assert again.model == "big"  # remembered after a restart
