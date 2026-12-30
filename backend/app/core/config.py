from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    web_origin: str = "http://localhost:3000"

    llm_provider: Literal["lm_studio", "groq", "fake"] = "lm_studio"
    llm_base_url: str = "http://host.docker.internal:1234/v1"
    llm_model: str = "qwen/qwen3-4b-2507"
    llm_timeout_s: float = 20.0
    groq_api_key: str = ""  # empty: Groq can't be chosen
    groq_model: Literal["openai/gpt-oss-120b", "openai/gpt-oss-20b"] = "openai/gpt-oss-120b"
    groq_timeout_s: float = 8.0  # then LM Studio answers instead
    settings_path: str = "/data/settings.json"  # what the settings page chose; wins over the environment
    llm_temperature: float = 0.4  # warm enough to vary its wording, low enough to record details exactly

    database_url: str = "postgresql+asyncpg://gp:gp@postgres:5432/gp"
    models_dir: str = "/models"
    stt_threads: int = 8  # Parakeet: 2 -> 266 ms, 8 -> 128 ms median per turn on the dev laptop
    tts_threads: int = 6  # Piper: 4 -> 180 ms, 6 -> 130 ms for a normal sentence; 8 is no faster

    staff_token: str = ""  # empty: staff routes are refused. Demo machine only (see README)
    max_calls: int = 2  # R12: calls at once; more are refused clearly. The laptop runs 2 with headroom
    llm_first_token_s: float = 15.0  # no first token by then: retry, then a recorded apology. Allows a model reload
    llm_breaker_failures: int = 3  # this many LLM failures in a row: skip the LLM ...
    llm_breaker_cooldown_s: float = 30.0  # ... for this long, then try it again
    spool_path: str = "/data/spool.jsonl"  # confirmed requests wait here while Postgres is down (R8)


@lru_cache
def get_settings() -> Settings:
    return Settings()
