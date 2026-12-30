import uuid

from fastapi import APIRouter, WebSocket

from app.agent.agent import Agent
from app.voice.call_session import CallSession

router = APIRouter()

POLICY_VIOLATION = 1008
TRY_AGAIN_LATER = 1013
LINES_BUSY = 4429  # app-defined close code: all lines busy (R12)


@router.websocket("/ws/calls")
async def call(ws: WebSocket) -> None:
    state = ws.app.state
    # CORS does not protect WebSockets, so check the Origin here.
    if ws.headers.get("origin") != state.settings.web_origin:
        await ws.close(code=POLICY_VIOLATION)
        return
    # Refusals accept first: a close before accept reaches the browser as a plain HTTP 403, without the code.
    if not state.speech.complete:
        await ws.accept()
        await ws.close(code=TRY_AGAIN_LATER)
        return
    staff = state.staff
    if staff.active_calls >= state.settings.max_calls:
        await ws.accept()
        await ws.close(code=LINES_BUSY, reason="All lines are busy")
        return
    staff.call_started()  # take the line before the first await, or callers arriving together all get in
    try:
        await ws.accept()
        await _session(ws).run()
    finally:
        staff.call_ended()


def _session(ws: WebSocket) -> CallSession:
    state = ws.app.state
    return CallSession(
        ws,
        uuid.uuid4().hex,
        state.speech.vad.create(),
        state.speech.stt,
        state.speech.tts,
        Agent(state.llm),
        state.requests,
        dev=ws.query_params.get("dev") == "1" and state.settings.app_env == "dev",
        staff=state.staff,
        metrics=state.metrics,
    )
