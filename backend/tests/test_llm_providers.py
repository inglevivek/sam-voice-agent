import json

import httpx
import pytest

from app.agent.say_stream import SayReader
from app.core.exceptions import ProviderTimeout, ProviderUnavailable
from app.providers.llm.base import Message
from app.providers.llm.lm_studio import LmStudioProvider

MSGS = [Message(role="user", content="hello")]
SCHEMA = {"type": "object"}


def _provider(handler, temperature=0.1) -> LmStudioProvider:
    client = httpx.AsyncClient(base_url="http://lm/v1", transport=httpx.MockTransport(handler))
    return LmStudioProvider("http://lm/v1", "qwen", 5, temperature=temperature, client=client)


def _sse(chunks: list[str]) -> str:
    body = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in chunks)
    return body + "data: [DONE]\n\n"


async def test_stream_json_sends_schema_low_temperature_and_yields_chunks():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(json.loads(req.content))
        return httpx.Response(200, text=_sse(['{"say": "Hi', '."}']))

    out = [c async for c in _provider(handler, temperature=0.1).stream_json(MSGS, SCHEMA)]
    assert "".join(out) == '{"say": "Hi."}'
    assert seen["stream"] is True
    assert seen["temperature"] == 0.1
    assert seen["response_format"]["json_schema"]["schema"] == SCHEMA


async def test_errors_are_mapped_to_app_exceptions():
    def timeout(req):
        raise httpx.ReadTimeout("slow", request=req)

    def refused(req):
        raise httpx.ConnectError("down", request=req)

    with pytest.raises(ProviderTimeout):
        [c async for c in _provider(timeout).stream_json(MSGS, SCHEMA)]
    with pytest.raises(ProviderUnavailable):
        [c async for c in _provider(refused).stream_json(MSGS, SCHEMA)]
    with pytest.raises(ProviderUnavailable):
        [c async for c in _provider(lambda r: httpx.Response(500)).stream_json(MSGS, SCHEMA)]


async def test_health_and_context_window_come_from_the_server():
    def lm_studio(state="loaded", ctx=4096):
        return lambda r: httpx.Response(200, json={"state": state, "loaded_context_length": ctx})

    assert await _provider(lm_studio()).health() == "ok"
    assert await _provider(lm_studio(state="not-loaded")).health() == "model not loaded"
    assert await _provider(lm_studio(ctx=262144)).health() == "ok"  # any context size is the server's choice
    assert await _provider(lm_studio(ctx=262144)).context_window() == 262144
    assert await _provider(lm_studio(ctx=4096)).context_window() == 4096

    def plain_openai(req):  # no /api/v0: health from /models, window unknown
        return httpx.Response(404) if "/api/v0/" in str(req.url) else httpx.Response(200, json={"data": []})

    assert await _provider(plain_openai).health() == "ok"
    assert await _provider(plain_openai).context_window() is None

    def refused(req):
        raise httpx.ConnectError("down", request=req)

    assert await _provider(refused).health() == "unreachable"
    assert await _provider(refused).context_window() is None


def test_say_reader_emits_sentences_as_they_stream():
    reader = SayReader()
    text = json.dumps({"say": 'Thanks, Callum. Is it "Hurst"? Great!', "phone": ""})
    out = []
    for i in range(0, len(text), 3):
        out += reader.feed(text[i : i + 3])
    out += reader.flush()
    assert out == ["Thanks, Callum.", 'Is it "Hurst"?', "Great!"]
    assert reader.done


def test_say_reader_handles_split_escapes_and_unicode():
    reader = SayReader()
    out = reader.feed('{"say": "It\\') + reader.feed("u2019s fine. Bye") + reader.feed('"}') + reader.flush()
    assert out == ["It’s fine.", "Bye"]
