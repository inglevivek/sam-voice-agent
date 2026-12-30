"""Which LLM answers calls. Needs the staff token: choosing Groq sends callers' words to a cloud service.

The Groq key comes only from the environment. It is never accepted or returned here.
"""

import json
import logging
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.agent import prompt
from app.agent.state import Call
from app.core.exceptions import NotFound, ProviderError, StorageUnavailable, ValidationFailed
from app.providers.llm.groq import MODELS
from app.providers.llm.switch import LlmSwitch
from app.routes.staff import require_staff

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/settings", dependencies=[Depends(require_staff)])


def get_switch(request: Request) -> LlmSwitch:
    llm = request.app.state.llm
    if not isinstance(llm, LlmSwitch):  # the scripted LLM used by tests
        raise NotFound("The language model can't be changed here.")
    return llm


Switch = Annotated[LlmSwitch, Depends(get_switch)]


class LlmChoice(BaseModel):
    provider: Literal["lm_studio", "groq"]
    groqModel: Literal["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    localModel: str | None = None  # None: keep the current one


async def _view(request: Request, switch: LlmSwitch) -> dict[str, Any]:
    try:
        found = await switch.lm_studio.models() if switch.lm_studio else []
    except ProviderError:
        found = []  # the status below says why
    return {
        "provider": switch.provider,
        "groqModel": switch.groq_model,
        "groqModels": list(MODELS),
        "groqKeySet": switch.groq is not None,
        "localModel": switch.lm_studio.model if switch.lm_studio else request.app.state.settings.llm_model,
        "localModels": [
            {"id": m["id"], "name": m["name"], "sizeBytes": m["sizeBytes"], "loaded": bool(m["instances"])}
            for m in found
        ],
        "status": {"lm_studio": await switch.local.health(), "groq": await switch.groq_health()},
    }


@router.get("/llm")
async def read(request: Request, switch: Switch) -> dict[str, Any]:
    return await _view(request, switch)


@router.put("/llm")
async def choose(request: Request, switch: Switch, choice: LlmChoice) -> dict[str, Any]:
    if choice.provider == "groq" and switch.groq is None:
        raise ValidationFailed("Set GROQ_API_KEY in .env and restart the backend first.")
    lm_studio = switch.lm_studio
    if lm_studio and choice.localModel and choice.localModel != lm_studio.model:
        if request.app.state.staff.active_calls:
            raise ValidationFailed("A call is in progress. Change the LM Studio model when it has ended.")
        await lm_studio.use(choice.localModel)
    try:
        switch.choose(choice.provider, choice.groqModel)
    except OSError as exc:
        raise StorageUnavailable("The setting could not be saved.") from exc
    log.info("llm chosen", extra={"provider": choice.provider, "model": choice.groqModel, "local": choice.localModel})
    return await _view(request, switch)


@router.post("/llm/test")
async def test(switch: Switch) -> dict[str, Any]:
    """One made-up caller turn on the provider in use, with no fallback, so a failure shows."""
    llm = switch.groq if switch.provider == "groq" and switch.groq else switch.local
    call = Call()
    call.history.append(("caller", "Hello, can you hear me?"))
    t = time.perf_counter()
    try:
        raw = "".join([c async for c in llm.stream_json(prompt.build(call), prompt.speak_schema(call))])
        reply = json.loads(raw)["say"]
    except ProviderError as exc:
        return {"ok": False, "provider": switch.provider, "message": exc.message, "status": await llm.health()}
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "provider": switch.provider, "message": "The reply was not usable.", "status": "ok"}
    return {"ok": True, "provider": switch.provider, "ms": round((time.perf_counter() - t) * 1000), "reply": reply}
