import json
from array import array
from dataclasses import dataclass, field

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.agent.state import Details
from app.core.exceptions import ProviderTimeout, StorageUnavailable
from app.main import create_app
from app.providers.fake_speech import FakeStt, FakeTts, FakeVadFactory
from app.providers.llm.fake import FakeLlmProvider
from app.providers.speech_loader import Speech
from app.services.requests import SaveResult, request_key
from app.voice import call_session

ORIGIN = {"origin": "http://localhost:3000"}
SPEECH = array("h", [8000] * 320).tobytes()  # one 20 ms frame of "speech"
SILENCE = bytes(640)
HAPPY = ["My name is Jane Smith", "1st of February 1980", "07700 900123", "I've had a cough for three weeks"]


def _listen(emergency=False, **details) -> dict:
    return {"emergency": emergency, "update_details": details}


def _speak(say, action="none") -> dict:
    return {"say": say, "action": action}


# Every call: a greeting, then a listen reply and a speak reply for each caller turn.
GREETING = _speak("Hello, I'm Sam, an automated assistant.")
HAPPY_REPLIES = [
    GREETING,
    *(_listen(full_name="Jane Smith"), _speak("And your date of birth?")),
    *(_listen(date_of_birth="1980-02-01"), _speak("And your phone number?")),
    *(_listen(phone="07700900123"), _speak("And what is it for?")),
    *(_listen(reason="cough"), _speak("Jane Smith, about a cough. Is that right?")),
    *(_listen(), _speak("Sending that now.", "submit_request")),
]


@dataclass
class FakeRequests:
    saved: list[tuple[str, Details]] = field(default_factory=list)
    fail: bool = False

    async def save(self, call_id: str, seq: int, details: Details) -> SaveResult:
        if self.fail:
            raise StorageUnavailable()
        key = request_key(call_id, seq)
        self.saved.append((key, details))
        return SaveResult(len(self.saved), key, created=True)


@pytest.fixture
def stt() -> FakeStt:
    return FakeStt()


@pytest.fixture
def tts() -> FakeTts:
    return FakeTts()


@pytest.fixture
def store() -> FakeRequests:
    return FakeRequests()


@pytest.fixture
def call_client(settings, llm, stt, tts, store):
    with TestClient(create_app(settings, llm=llm, speech=Speech(FakeVadFactory(), stt, tts))) as c:
        c.app.state.requests = store
        yield c


def _say(ws) -> None:
    ws.send_bytes(SPEECH)
    ws.send_bytes(SPEECH)
    ws.send_bytes(SILENCE)


def _until_caller_text(ws) -> None:
    """The turn has started: speech from here on interrupts it."""
    while json.loads(ws.receive_text()).get("role") != "caller":
        pass


def _until_state(ws) -> tuple[list[dict], dict]:
    """Collect JSON events up to the next state event; skip audio frames."""
    events = []
    while True:
        msg = ws.receive()
        if msg.get("text"):
            event = json.loads(msg["text"])
            if event["type"] == "state":
                return events, event
            events.append(event)


def test_a_full_request_is_saved_and_the_agent_hangs_up(call_client, llm, stt, store):
    llm.replies = [*HAPPY_REPLIES, _speak("That has gone through."), _listen(), _speak("Bye for now.", "end_call")]
    stt.transcripts = [*HAPPY, "yes that's right", "no that's all, bye"]
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        started = json.loads(ws.receive_text())
        assert started["type"] == "call_started" and started["sample_rate"] == 22_050
        events, state = _until_state(ws)
        assert "automated assistant" in events[0]["text"]  # R1
        for _ in HAPPY:
            _say(ws)
            events, state = _until_state(ws)
        assert state["state"] == "confirm"
        assert state["details"]["phone"] == "07700900123"  # R11: live captured details
        _say(ws)
        events, state = _until_state(ws)
        assert state["state"] == "close" and events[-1]["text"] == "That has gone through."
        _say(ws)
        ended = None
        while (msg := ws.receive())["type"] != "websocket.close":  # the agent hangs up after its goodbye
            if msg.get("text") and json.loads(msg["text"])["type"] == "call_ended":
                ended = json.loads(msg["text"])["reason"]
    assert ended == "agent_ended"  # the browser is told why
    [(key, details)] = store.saved
    assert key == f"request:v1:{started['call_id']}:1"
    assert details.full_name == "Jane Smith"


def test_save_failure_hands_off_not_silent(call_client, llm, stt, store):
    store.fail = True
    llm.replies = [*HAPPY_REPLIES, _speak("Sorry, I'll put you through to the team.", "transfer_to_staff")]
    stt.transcripts = [*HAPPY, "yes"]
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        ws.receive_text()
        _until_state(ws)
        for _ in range(len(HAPPY) + 1):
            _say(ws)
            events, state = _until_state(ws)
    assert state["state"] == "handoff"
    assert "put you through" in events[-1]["text"]


def test_red_flag_in_voice_turn(call_client, llm, stt):
    llm.replies = [GREETING, _listen(emergency=True), _speak("Please hang up and call 999 now.")]
    stt.transcripts = ["I've got chest pain"]
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        ws.receive_text()
        _until_state(ws)
        _say(ws)
        events, state = _until_state(ws)
    assert state["state"] == "emergency"
    assert "999" in events[-1]["text"]


def test_stt_failure_asks_again(call_client, llm, stt):
    llm.replies = [GREETING, _speak("Sorry, I didn't catch that.")]
    stt.transcripts = [ProviderTimeout()]
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        ws.receive_text()
        _until_state(ws)
        _say(ws)
        events, _ = _until_state(ws)
    assert [e["text"] for e in events] == ["Sorry, I didn't catch that."]


def test_silence_alone_makes_no_turn_and_hangup_closes(call_client):
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        ws.receive_text()
        _until_state(ws)
        ws.send_bytes(SILENCE)
        ws.send_text(json.dumps({"type": "hangup"}))
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()


def test_unknown_message_is_rejected(call_client):
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        ws.receive_text()
        _until_state(ws)
        ws.send_text('{"type": "dance"}')
        assert json.loads(ws.receive_text())["code"] == "validation_failed"


def test_wrong_origin_is_refused(call_client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with call_client.websocket_connect("/ws/calls", headers={"origin": "http://evil.test"}) as ws:
            ws.receive_text()
    assert exc.value.code == 1008


def test_refused_when_models_missing(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
    assert exc.value.code == 1013


def test_slow_llm_gets_no_filler_word_from_code(settings, stt, tts, store):
    replies = [GREETING, _listen(full_name="Jane Smith"), _speak("Thanks, Jane. What is your date of birth?")]
    slow = FakeLlmProvider(replies=replies, delay_s=0.4)
    stt.transcripts = ["hi there, Jane Smith here"]
    with TestClient(create_app(settings, llm=slow, speech=Speech(FakeVadFactory(), stt, tts))) as c:
        c.app.state.requests = store
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)
            events, state = _until_state(ws)
    agent_lines = [e["text"] for e in events if e.get("role") == "agent"]
    assert agent_lines == ["Thanks, Jane.", "What is your date of birth?"]  # only the LLM's words
    assert state["details"]["full_name"] == "Jane Smith"


def test_caller_talking_over_a_slow_reply_cancels_it(settings, stt, tts, store, monkeypatch):
    monkeypatch.setattr(call_session, "BARGE_IN_S", 0.0)
    llm = FakeLlmProvider(
        replies=[GREETING, _listen(), _listen(full_name="Jane Smith"), _speak("Got it, Jane Smith.")], delay_s=0.5
    )
    stt.transcripts = ["my name is", "Jane Smith"]
    with TestClient(create_app(settings, llm=llm, speech=Speech(FakeVadFactory(), stt, tts))) as c:
        c.app.state.requests = store
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)  # turn 1: the LLM is slow
            _until_caller_text(ws)
            ws.send_bytes(SPEECH)  # the caller carries on talking: barge-in
            events = []
            while (e := json.loads(ws.receive_text()))["type"] != "stop_audio":
                events.append(e)
            ws.send_bytes(SILENCE)  # turn 2
            events, state = _until_state(ws)
    agent_lines = [e["text"] for e in events if e.get("role") == "agent"]
    assert agent_lines == ["Got it, Jane Smith."]  # turn 1 was dropped while the LLM was still thinking


def test_dev_mode_streams_what_the_backend_did(settings, stt, tts, store):
    llm = FakeLlmProvider(replies=[GREETING, _listen(full_name="Jane Smith"), _speak("Thanks, Jane.")])
    stt.transcripts = ["Jane Smith"]
    settings = settings.model_copy(update={"app_env": "dev"})  # dev mode is refused outside APP_ENV=dev
    with TestClient(create_app(settings, llm=llm, speech=Speech(FakeVadFactory(), stt, tts))) as c:
        c.app.state.requests = store
        with c.websocket_connect("/ws/calls?dev=1", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)
            events = []
            while not (events and events[-1].get("message") == "turn done"):  # dev events may trail the state
                events.append(json.loads(ws.receive_text()))
    dev = [(e["kind"], e["message"]) for e in events if e["type"] == "dev"]
    kinds = {k for k, _ in dev}
    assert {"stt", "llm", "tool", "tts"} <= kinds
    assert ("tool", "update_details(full_name='Jane Smith')") in dev


def test_no_dev_events_without_dev_mode(call_client, stt):
    stt.transcripts = ["Jane Smith"]
    with call_client.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
        ws.receive_text()
        events, _ = _until_state(ws)
    assert not [e for e in events if e["type"] == "dev"]


def test_dev_mode_is_refused_outside_dev_env(call_client, stt):
    stt.transcripts = ["Jane Smith"]
    with call_client.websocket_connect("/ws/calls?dev=1", headers=ORIGIN) as ws:  # settings say app_env=test
        ws.receive_text()
        events, _ = _until_state(ws)
        _say(ws)
        events += _until_state(ws)[0]
    assert not [e for e in events if e["type"] == "dev"]


def test_interrupting_mid_reply_mutes_the_rest_but_the_action_still_runs(settings, stt, tts, store, monkeypatch):
    monkeypatch.setattr(call_session, "BARGE_IN_S", 0.0)
    reply = _speak("Thanks, Jane. That's a lovely name. I'm putting you through.", "transfer_to_staff")
    llm = FakeLlmProvider(replies=[GREETING, _listen(), reply], chunk_chars=4, chunk_delay_s=0.03)
    stt.transcripts = ["Jane Smith", "sorry"]
    with TestClient(create_app(settings, llm=llm, speech=Speech(FakeVadFactory(), stt, tts))) as c:
        c.app.state.requests = store
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)
            while not ((e := json.loads(ws.receive_text())).get("role") == "agent" and e["text"] == "Thanks, Jane."):
                pass
            ws.send_bytes(SPEECH)  # talks over the reply
            events, state = _until_state(ws)
    agent_lines = [e["text"] for e in events if e.get("role") == "agent"]
    assert "I'm putting you through." not in agent_lines  # muted
    assert state["state"] == "handoff"


def test_an_empty_interruption_does_not_leave_silence(settings, stt, tts, store, monkeypatch):
    """A breath or echo stops Sam's reply; when it turns out to be nothing, Sam carries on (the stall bug)."""
    monkeypatch.setattr(call_session, "BARGE_IN_S", 0.0)
    llm = FakeLlmProvider(
        replies=[GREETING, _listen(), _speak("Sorry, I was asking for your date of birth.")],
        delay_s=0.5,
    )
    stt.transcripts = ["Jane Smith", ""]  # the interruption is transcribed as nothing
    with TestClient(create_app(settings, llm=llm, speech=Speech(FakeVadFactory(), stt, tts))) as c:
        c.app.state.requests = store
        with c.websocket_connect("/ws/calls", headers=ORIGIN) as ws:
            ws.receive_text()
            _until_state(ws)
            _say(ws)
            _until_caller_text(ws)
            ws.send_bytes(SPEECH)  # a noise while Sam is still thinking: barge-in
            while json.loads(ws.receive_text())["type"] != "stop_audio":
                pass
            ws.send_bytes(SILENCE)
            events, _ = _until_state(ws)
    agent_lines = [e["text"] for e in events if e.get("role") == "agent"]
    assert agent_lines == ["Sorry, I was asking for your date of birth."]
