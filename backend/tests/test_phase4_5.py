"""Staff API, call limit, TTS failure, the LLM breaker and latency metrics."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.exceptions import ProviderUnavailable
from app.main import create_app
from app.providers.fake_speech import FakeStt, FakeTts, FakeVadFactory
from app.providers.llm.fake import FakeLlmProvider
from app.providers.llm.resilient import ResilientLlmProvider
from app.providers.speech_loader import Speech
from app.services.staff import EventBus, StaffService
from tests.test_call_session import GREETING, ORIGIN, FakeRequests, _listen, _say, _speak, _until_state

AUTH = {"Authorization": "Bearer test-staff-token"}


def _app(settings, llm=None, stt=None, tts=None):
    app = create_app(
        settings, llm=llm or FakeLlmProvider(), speech=Speech(FakeVadFactory(), stt or FakeStt(), tts or FakeTts())
    )
    return app


# --- staff API -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "test-staff-token"}])
def test_staff_routes_need_the_token(client, headers):
    for path in ("/api/staff/requests", "/api/staff/handoffs", "/api/staff/alerts", "/api/staff/events"):
        r = client.get(path, headers=headers)
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "unauthorised"


def test_staff_routes_refused_when_no_token_is_configured(settings, llm):
    with TestClient(create_app(settings.model_copy(update={"staff_token": ""}), llm=llm)) as c:
        assert c.get("/api/staff/requests", headers={"Authorization": "Bearer "}).status_code == 401


def test_staff_list_reports_storage_down_in_the_one_error_shape(client):
    r = client.get("/api/staff/alerts?page=1&pageSize=10", headers=AUTH)
    assert r.status_code == 503 and r.json()["error"]["code"] == "storage_unavailable"


def test_page_size_is_capped(client):
    assert client.get("/api/staff/requests?pageSize=500", headers=AUTH).status_code == 422


async def test_events_are_pushed_live_even_when_postgres_is_down(settings):
    from app.core.db import make_engine

    engine = make_engine(settings.database_url)
    staff = StaffService(engine, EventBus())
    q = staff.bus.subscribe()
    await staff.record("c" * 32, "alert", "chest_pain")
    staff.call_started()
    assert (await q.get()) == {"type": "alert", "call_id": "c" * 32, "detail": "chest_pain"}
    assert (await q.get()) == {"type": "calls", "active": 1}
    await engine.dispose()


def test_red_flag_call_alerts_staff(settings):
    stt = FakeStt(transcripts=["I've got crushing chest pain"])
    with TestClient(_app(settings, stt=stt)) as c:
        c.app.state.requests = FakeRequests()
        q = c.app.state.staff.bus.subscribe()
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)
            _until_state(ws)
        events = [q.get_nowait() for _ in range(q.qsize())]
    assert any(e["type"] == "alert" and e["detail"] == "chest_pain" for e in events)


# --- call limit, TTS failure, metrics ------------------------------------------------------------------


def test_extra_calls_are_refused_clearly(settings):
    with TestClient(_app(settings.model_copy(update={"max_calls": 1}))) as c:
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as first:
            first.receive_text()
            with pytest.raises(WebSocketDisconnect) as exc:
                with c.websocket_connect("/ws/calls", headers=ORIGIN) as second:
                    second.receive_text()
            assert exc.value.code == 4429


def test_tts_failure_plays_the_recorded_apology(settings):
    from app.agent.wording import TROUBLE
    from app.core.exceptions import ProviderTimeout

    tts = FakeTts()
    llm = FakeLlmProvider(replies=[GREETING, _listen(), _speak("A sentence that was never recorded.")])
    with TestClient(_app(settings, llm=llm, stt=FakeStt(transcripts=["hello"]), tts=tts)) as c:
        c.app.state.requests = FakeRequests()
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            tts.fail_with = ProviderTimeout()  # after startup: the fixed phrases are already cached
            _say(ws)
            events, _ = _until_state(ws)
    assert TROUBLE in [e["text"] for e in events if e.get("role") == "agent"]


def test_latency_metrics_after_a_turn(settings):
    with TestClient(_app(settings, llm=FakeLlmProvider(replies=[GREETING, _listen(), _speak("Hi.")]))) as c:
        c.app.state.requests = FakeRequests()
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)
            _until_state(ws)
        summary = c.get("/api/metrics/latency").json()
    assert summary["turns"] == 1 and summary["stt_ms"]["p50"] is not None


# --- LLM breaker -----------------------------------------------------------------------------------------------


async def _drain(llm):
    return "".join([c async for c in llm.stream_json([], {})])


async def test_no_first_token_in_time_is_a_timeout():
    from app.core.exceptions import ProviderTimeout

    slow = ResilientLlmProvider(FakeLlmProvider(replies=[{"say": "hi"}], delay_s=0.5), 0.05, 3, 30)
    with pytest.raises(ProviderTimeout):
        await _drain(slow)


async def test_breaker_opens_after_repeated_failures_then_recovers(monkeypatch):
    inner = FakeLlmProvider(replies=[ProviderUnavailable()] * 3 + [{"say": "back"}])
    llm = ResilientLlmProvider(inner, 1.0, 3, 30)
    for _ in range(3):
        with pytest.raises(ProviderUnavailable):
            await _drain(llm)
    assert llm.is_open
    with pytest.raises(ProviderUnavailable):
        await _drain(llm)
    assert len(inner.calls) == 3  # the open breaker did not call the model
    monkeypatch.setattr(llm, "_open_until", 0.0)  # cooldown over
    assert json.loads(await _drain(llm)) == {"say": "back"}
    await asyncio.sleep(0)
