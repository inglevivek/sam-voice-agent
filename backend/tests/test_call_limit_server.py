"""The call limit through a real server: TestClient hides how a refused WebSocket looks to a browser."""

import asyncio
import json

import uvicorn
import websockets

from app.main import create_app
from app.providers.fake_speech import FakeStt, FakeTts, FakeVadFactory
from app.providers.llm.fake import FakeLlmProvider
from app.providers.speech_loader import Speech


async def test_callers_arriving_together_get_the_limit_and_the_busy_code(settings):
    settings = settings.model_copy(update={"max_calls": 2})
    app = create_app(settings, llm=FakeLlmProvider(), speech=Speech(FakeVadFactory(), FakeStt(), FakeTts()))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    serving = asyncio.create_task(server.serve())
    async with asyncio.timeout(10):
        while not server.started:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
    url = f"ws://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/ws/calls"
    held = []

    async def caller() -> str | int:
        ws = await websockets.connect(url, origin=settings.web_origin)
        held.append(ws)
        try:
            return json.loads(await ws.recv())["type"]
        except websockets.ConnectionClosed as exc:
            return exc.rcvd.code

    try:
        got = await asyncio.wait_for(asyncio.gather(*(caller() for _ in range(12))), 10)
        assert got.count("call_started") == 2
        assert got.count(4429) == 10
        await asyncio.gather(*(ws.close() for ws in held))
        async with asyncio.timeout(5):  # every line is given back
            while app.state.staff.active_calls:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
    finally:
        server.should_exit = True
        await serving
