from app.core.config import Settings
from app.providers.llm.base import LlmProvider


def build_llm(settings: Settings) -> LlmProvider:
    if settings.llm_provider == "fake":
        from app.providers.llm.fake import FakeLlmProvider

        return FakeLlmProvider()
    from app.providers.llm.lm_studio import LmStudioProvider
    from app.providers.llm.resilient import ResilientLlmProvider
    from app.providers.llm.switch import LlmSwitch

    lm_studio = LmStudioProvider(
        settings.llm_base_url, settings.llm_model, settings.llm_timeout_s, temperature=settings.llm_temperature
    )
    local = ResilientLlmProvider(
        lm_studio,
        settings.llm_first_token_s,
        settings.llm_breaker_failures,
        settings.llm_breaker_cooldown_s,
    )
    return LlmSwitch(settings, local, lm_studio=lm_studio)
