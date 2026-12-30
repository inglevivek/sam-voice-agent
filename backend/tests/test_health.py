from app.providers.fake_speech import FakeStt, FakeTts, FakeVadFactory
from app.providers.speech_loader import Speech
from app.services.health import HealthService


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_readyz_fails_without_models_or_db(client):
    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["ready"] is False
    assert body["checks"] == {"vad": "missing", "stt": "missing", "tts": "missing", "db": "down", "llm": "ok"}


async def test_ready_when_models_and_db_ok_even_if_llm_down(llm, monkeypatch):
    llm.healthy = False
    service = HealthService(Speech(FakeVadFactory(), FakeStt(), FakeTts()), engine=None, llm=llm)

    async def db_up() -> bool:
        return True

    monkeypatch.setattr(service, "_db_ok", db_up)
    result = await service.readiness()
    assert result.ready is True  # R9: the LLM being down never makes the app unready
    assert result.checks["llm"] == "unreachable"
