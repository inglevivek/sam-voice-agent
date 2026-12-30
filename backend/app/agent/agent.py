"""The receptionist agent. The LLM runs the whole conversation, from the greeting on, and acts through tools.

Each caller turn is two LLM steps. Listen: it records what the caller said and judges whether it is an emergency.
Speak: it streams what it says (spoken sentence by sentence as it arrives), then one action. Code runs these as tools
and puts the results back into the conversation, so the LLM knows what happened. A tool fails only when it cannot do
the job (a date that doesn't exist, a request with a detail missing); the LLM then gets another step to put it right.

Code never chooses words or steers the call, with two exceptions, both for safety:
- a silent keyword check alerts staff to a possible emergency and tells the LLM, which decides what to say;
- if the LLM cannot answer, a recorded apology plays (or the 999 message, if the caller may need it).
Never imports voice/, so whole calls run as text.
"""

import logging
import re
import time
from collections.abc import AsyncIterator, Iterable
from dataclasses import replace
from datetime import date

from app.agent import parsing, prompt
from app.agent.say_stream import SayReader
from app.agent.state import SLOTS, Action, Call, Emergency, EndCall, Handoff, Say, State, Submit
from app.agent.wording import HANDOFF_ERROR, TROUBLE
from app.core.devtrace import trace
from app.core.exceptions import InvalidModelOutput, ProviderError
from app.providers.llm.base import LlmProvider
from app.safety import red_flags
from app.safety.messages import EMERGENCY_999

log = logging.getLogger(__name__)

MAX_STEPS = 3  # speak steps per caller turn: the reply, plus retries after a failed tool or a failed reply
MAX_FAILED_TURNS = 2  # turns in a row the LLM could not answer: hand off rather than apologise for ever


def _speakable(sentence: str) -> str:
    """Long digit runs (phone numbers) are spoken digit by digit, not as one big number."""
    return re.sub(r"\d{5,}", lambda m: " ".join(m.group(0)), sentence)


class Agent:
    def __init__(self, llm: LlmProvider) -> None:
        self.llm = llm

    async def start(self, call: Call) -> AsyncIterator[Action]:
        async for action in self.note(call, "The call has just connected. Greet the caller."):
            yield action

    async def note(self, call: Call, event: str) -> AsyncIterator[Action]:
        """Something happened that the caller didn't say in words: tell the LLM and let it respond."""
        if call.state == State.SUBMIT:
            return
        call.history.append(("event", event))
        call.changed = call.just_sent = False
        async for action in self._run(call):
            yield action

    async def respond(self, call: Call, text: str) -> AsyncIterator[Action]:
        call.history.append(("caller", text))
        if call.state == State.SUBMIT:
            return
        flag = red_flags.check(text)
        if flag:
            log.warning("red flag", extra={"category": flag.category})
            trace("agent", f"possible emergency ({flag.category}): staff alerted, LLM told")
            if not call.alerted:
                call.alerted = True
                yield Emergency(flag.category)
            call.history.append(
                (
                    "event",
                    f"The caller's words may describe an emergency ({flag.category.replace('_', ' ')}). Unless they "
                    "clearly said it is not happening, emergency is true: tell them to call 999 before anything else.",
                )
            )
        for action in await self._listen(call):
            yield action
        async for action in self._run(call, maybe_emergency=flag is not None):
            yield action

    async def submitted(self, call: Call, ok: bool) -> AsyncIterator[Action]:
        """Called by the session once the request is saved (or not)."""
        if ok:
            call.state = State.CLOSE
            call.just_sent = True
            result = "the request was sent. Tell the caller it has gone through."
        else:
            call.state = State.CONFIRM
            result = (
                "submit_request: FAILED, nothing was saved. Apologise, say you will put them through to the team "
                "instead, and use transfer_to_staff."
            )
        call.history.append(("tool", result))
        # The 4B model sometimes announces it as it submits: don't let it say the same sentence twice.
        last = next((text for role, text in reversed(call.history) if role == "agent"), "")
        async for action in self._run(call, already_said=re.split(r"(?<=[.?!])\s+", last)):
            yield action

    async def _listen(self, call: Call) -> list[Action]:
        """Record what the caller just said. If the LLM fails here it still gets to speak, and can ask again."""
        call.changed = call.just_sent = False
        messages = prompt.build(call, await self.llm.context_window(), listening=True)
        t = time.perf_counter()
        try:
            raw = "".join([chunk async for chunk in self.llm.stream_json(messages, prompt.LISTEN_SCHEMA)])
            turn = prompt.Turn.parse(raw)
        except (ProviderError, ValueError) as exc:
            log.warning("listen step failed", extra={"error": type(exc).__name__})
            trace("llm", f"listen failed: {type(exc).__name__}")
            return []
        trace("llm", "listen", total_ms=round((time.perf_counter() - t) * 1000), json=raw)
        before = replace(call.details)
        actions, results, _ = self._tools(call, turn)
        call.changed = call.details != before
        if results:
            call.history.append(("tool", "; ".join(results)))
        return actions

    # --- the agent loop -----------------------------------------------------------------------------------------

    async def _run(
        self, call: Call, maybe_emergency: bool = False, already_said: Iterable[str] = ()
    ) -> AsyncIterator[Action]:
        said = set(already_said)  # sentences already spoken this caller turn: a retry must not repeat them
        for step in range(MAX_STEPS):
            last_step = step == MAX_STEPS - 1
            spoken: list[str] = []
            reader = SayReader()
            raw = ""
            window = await self.llm.context_window()
            messages = prompt.build(call, window)
            trace(
                "llm",
                "POST /v1/chat/completions" + (f" (step {step + 1})" if step else ""),
                messages=len(messages),
                prompt_tokens_est=prompt.estimate_tokens(messages),
                context_window=window or "not reported: whole conversation sent",
                last_message=messages[-2].content[:200] if len(messages) > 1 else "",
            )
            t = time.perf_counter()
            first_ms: float | None = None
            finished = False  # False in `finally` means the reply was cancelled (barge-in)
            failed: ProviderError | None = None
            try:
                async for chunk in self.llm.stream_json(messages, prompt.speak_schema(call)):
                    if first_ms is None:
                        first_ms = round((time.perf_counter() - t) * 1000)
                    raw += chunk
                    for sentence in reader.feed(chunk):
                        if sentence not in said:
                            spoken.append(sentence)
                            yield Say(_speakable(sentence))
                try:
                    turn = prompt.Turn.parse(raw)
                except ValueError as exc:  # includes JSON and pydantic errors
                    raise InvalidModelOutput() from exc
                finished = True
                trace(
                    "llm", "reply", first_token_ms=first_ms, total_ms=round((time.perf_counter() - t) * 1000), json=raw
                )
            except ProviderError as exc:
                finished, failed = True, exc
            finally:
                if not finished and spoken:  # so the LLM knows how far it got before the interruption
                    call.history.append(("agent", " ".join(spoken) + " ..."))
            if failed:
                log.warning("llm failed", extra={"code": failed.code})
                trace("llm", f"failed: {failed.code}", raw=raw[:300], next="recorded line" if last_step else "retry")
                said.update(spoken)
                if spoken:
                    call.history.append(("agent", " ".join(spoken) + " ..."))
                if last_step:
                    for action in self._recorded(call, maybe_emergency):
                        yield action
                continue
            call.failed_turns = 0
            for sentence in reader.flush():
                if sentence not in said:
                    spoken.append(sentence)
                    yield Say(_speakable(sentence))
            said.update(spoken)
            if spoken:
                call.history.append(("agent", " ".join(spoken)))

            actions, results, retry = self._tools(call, turn)
            if call.state == State.EMERGENCY and not call.told_999:
                call.told_999 = "999" in " ".join(said)
                if not call.told_999:
                    results.append("you have not told them to call 999 yet: tell them now")
                    retry = True
            if not said and not actions and not last_step:
                results.append("you said nothing, so the caller hears silence: say something")
                retry = True
            for action in actions:
                yield action
            if results:
                call.history.append(("tool", "; ".join(results)))
            if not retry:
                return

    @staticmethod
    def _recorded(call: Call, maybe_emergency: bool) -> list[Action]:
        """The LLM could not answer this turn: a recorded line, never silence."""
        call.failed_turns += 1
        if maybe_emergency or call.state == State.EMERGENCY:
            call.state = State.EMERGENCY
            call.history.append(("agent", EMERGENCY_999))
            return [Say(EMERGENCY_999)]
        if call.failed_turns >= MAX_FAILED_TURNS:
            call.state = State.HANDOFF
            return [Handoff("error"), Say(HANDOFF_ERROR), EndCall()]
        call.history.append(("agent", TROUBLE))
        return [Say(TROUBLE)]

    def _tools(self, call: Call, turn: prompt.Turn) -> tuple[list[Action], list[str], bool]:
        """Run the tool calls. Returns the actions, result lines for the LLM, and whether it must try again."""
        actions: list[Action] = []
        results = ["an unknown action was ignored; use only the listed actions"] if turn.ignored else []
        failed = bool(turn.ignored)
        for tool in turn.tools:
            result = ""
            if tool.name == "update_details":
                ok, result = self._update(call, tool.field, tool.value)
                failed |= not ok
            elif tool.name == "submit_request":
                if missing := call.details.missing():
                    failed, result = True, f"submit_request: not sent, still missing: {', '.join(missing)}. Ask for it."
                elif call.sent == call.details:
                    result = "submit_request: this request was already sent."
                else:
                    call.state = State.SUBMIT
                    call.sent = replace(call.details)
                    actions.append(Submit(replace(call.details)))  # the session saves, then calls submitted()
            elif tool.name == "alert_emergency":
                call.state = State.EMERGENCY
                if not call.alerted:
                    call.alerted = True
                    actions.append(Emergency("raised_by_agent"))
            elif tool.name == "transfer_to_staff":
                if call.state != State.EMERGENCY:
                    call.state = State.HANDOFF
                actions += [Handoff("caller_asked"), EndCall()]
            elif tool.name == "end_call":
                turn_no = sum(role == "caller" for role, _ in call.history)
                unsent = (call.details.phone or call.details.reason) and not call.sent and call.state != State.EMERGENCY
                if unsent and call.warned_at in (None, turn_no):  # until they speak again: they may not want it sent
                    call.warned_at, failed = turn_no, True
                    if missing := call.details.missing():
                        result = (
                            "end_call: still on the line. NOTHING has been sent, whatever you told them. Say sorry, "
                            f"you still need their {missing[0].replace('_', ' ')} before you can send it."
                        )
                    else:
                        result = (
                            "end_call: still on the line, because the request has NOT been sent. If they agreed to the "
                            "details, use submit_request now. If not, ask if they still want it sent."
                        )
                else:
                    actions.append(EndCall())
            if result:
                results.append(result)
            args = f"{tool.field}={tool.value!r}" if tool.field else ""
            trace("tool", f"{tool.name}({args})", result=result or "ok")
        return actions, results, failed

    def _update(self, call: Call, field: str, raw: str) -> tuple[bool, str]:
        """Returns (recorded, result line for the LLM; "" when nothing changed)."""
        if field not in SLOTS:
            return False, f"update_details: there is no field {field!r}."
        raw = raw.strip().strip("'\"{}[],.;: ")  # the 4B model sometimes leaks JSON punctuation into a value
        value: object | None = raw[:120] or None
        if raw.lower() in ("unknown", "none", "n/a", "not given"):
            return True, ""
        if field == "date_of_birth":
            try:
                value = date.fromisoformat(raw)
            except ValueError:
                value = parsing.parse_date_of_birth(raw)
            if value is None or value > date.today() or date.today().year - value.year > 120:
                return False, f"update_details(date_of_birth): {raw!r} is not a possible date of birth. Ask again."
        elif field == "phone":
            value = parsing.parse_phone(raw)
            if value is None:
                part = parsing.spoken_digits(raw)
                return (
                    False,
                    f"update_details(phone): not complete, only {part!r} so far. Ask for the rest of the number.",
                )
            # The LLM has made numbers up when none was given: the callback would go to a stranger.
            callers = [text for role, text in call.history if role == "caller"]
            old = call.details.phone
            if (
                value != old
                and not parsing.phone_said(value, callers)
                and not (old and callers and parsing.phone_correction_said(old, value, callers[-1]))
            ):
                log.warning("phone digits not said by caller")
                still = f" It is still recorded as {old}." if old and old != value else ""
                return (
                    False,
                    f"update_details(phone): not recorded, those digits were not said.{still} Ask them to repeat it.",
                )
        if value is None or getattr(call.details, field) == value:
            return True, ""
        # Once recorded, a detail changes only on the caller's new words: the LLM sometimes rewords the reason on a
        # plain "yes", and has overwritten a correct date of birth while recording the phone number.
        heard = next((text for role, text in reversed(call.history) if role == "caller"), "")
        if field == "date_of_birth" and (old := call.details.date_of_birth):
            if not parsing.date_change_said(old, value, heard):
                log.warning("date of birth change not said by caller")
                return True, ""
        elif field == "date_of_birth":
            # "Third of June" misheard as "Heard of June": the LLM fills in a day of its own.
            if not any(parsing.birth_day_said(value, text) for role, text in call.history if role == "caller"):
                log.warning("birth day not said by caller")
                return (
                    False,
                    "update_details(date_of_birth): not recorded, the day of the month was not heard clearly. "
                    "Say you missed the day and ask for their full date of birth again.",
                )
        if field == "reason" and call.details.reason:
            if not set(re.findall(r"[a-z]{4,}", raw.lower())) & set(re.findall(r"[a-z]{4,}", heard.lower())):
                return True, ""
        setattr(call.details, field, value)
        if call.state in (State.COLLECT, State.CONFIRM, State.CLOSE):  # shown on screen only
            call.state = State.COLLECT if call.details.missing() else State.CONFIRM
        return True, f"update_details({field}): recorded {value}."


async def warm_up(llm: LlmProvider) -> None:
    """One throwaway turn at startup, so the model loads and caches the system prompt before the first caller."""
    call = Call()
    call.history.append(("caller", "Hello"))
    try:
        async for _ in llm.stream_json(prompt.build(call), prompt.speak_schema(call)):
            pass
    except ProviderError:
        log.warning("llm warm-up failed; the first call may be slow")
    status = await llm.health()
    if status != "ok":
        log.warning("llm not ready for calls", extra={"llm_status": status})
