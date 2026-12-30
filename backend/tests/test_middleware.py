import io
import json
import logging

import pytest
from fastapi import WebSocket

from app.core.logging import JsonFormatter


@pytest.fixture
def log_lines(client):
    """JSON log lines written while the test runs (after the app has set up logging)."""
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    logging.getLogger().addHandler(handler)
    yield lambda: [json.loads(line) for line in buf.getvalue().splitlines()]
    logging.getLogger().removeHandler(handler)


def test_request_id_is_created_and_returned(client):
    rid = client.get("/healthz").headers["x-request-id"]
    assert len(rid) == 32


def test_valid_request_id_is_kept_invalid_is_replaced(client):
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"] == "abc-123"
    assert client.get("/healthz", headers={"X-Request-ID": "bad id\n"}).headers["x-request-id"] != "bad id\n"


def test_access_log_has_route_status_duration_and_request_id(client, log_lines):
    client.get("/healthz?name=Jane", headers={"X-Request-ID": "rid-1"})
    lines = log_lines()
    access = [line for line in lines if line["logger"] == "access"][-1]
    assert access["request_id"] == "rid-1"
    assert access["path"] == "/healthz"  # never the query string
    assert access["status"] == 200
    assert isinstance(access["duration_ms"], float)
    assert "Jane" not in json.dumps(lines)


def test_middleware_runs_for_websockets(client, log_lines):
    app = client.app

    @app.websocket("/ws/echo")
    async def echo(ws: WebSocket) -> None:
        await ws.accept()
        await ws.send_text(await ws.receive_text())
        await ws.close()

    with client.websocket_connect("/ws/echo", headers={"X-Request-ID": "ws-1"}) as ws:
        ws.send_text("hi")
        assert ws.receive_text() == "hi"

    lines = log_lines()
    access = [line for line in lines if line["logger"] == "access" and line["kind"] == "websocket"][-1]
    assert access["request_id"] == "ws-1"
    assert access["status"] == 1000


def test_cors_allows_only_web_origin(client):
    ok = client.options("/healthz", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"})
    bad = client.options("/healthz", headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "access-control-allow-origin" not in bad.headers


def test_unhandled_error_returns_safe_500(settings, llm):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(settings, llm=llm)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail 07700900123")

    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/boom")
    assert resp.status_code == 500
    assert resp.json() == {"error": {"code": "internal_error", "message": "Something went wrong."}}
