import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.providers.llm.fake import FakeLlmProvider


@pytest.fixture
def settings(tmp_path) -> Settings:
    # Postgres on a closed port: readiness must report "db: down" quickly, not hang.
    return Settings(
        app_env="test",
        llm_provider="fake",
        models_dir=str(tmp_path / "models"),
        database_url="postgresql+asyncpg://gp:gp@127.0.0.1:1/gp",
        spool_path=str(tmp_path / "spool.jsonl"),
        staff_token="test-staff-token",  # noqa: S106 - test value
    )


@pytest.fixture
def llm() -> FakeLlmProvider:
    return FakeLlmProvider()


@pytest.fixture
def client(settings, llm):
    with TestClient(create_app(settings, llm=llm)) as c:
        yield c
