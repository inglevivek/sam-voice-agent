"""Whole calls as typed conversations. Each caller turn takes two scripted LLM replies: listen, then speak."""

from datetime import date

import pytest

from app.agent import prompt
from app.agent.agent import Agent
from app.agent.state import Call, Emergency, EndCall, Handoff, Say, State, Submit
from app.agent.wording import HANDOFF_ERROR, TROUBLE
from app.core.exceptions import ProviderTimeout
from app.providers.llm.fake import FakeLlmProvider
from app.safety.messages import EMERGENCY_999


def listen(emergency: bool = False, **details: str) -> dict:
    return {"emergency": emergency, "update_details": details}


def speak(say: str, action: str = "none") -> dict:
    return {"say": say, "action": action}


COLLECT = [
    ("My name is Jane Smith", listen(full_name="Jane Smith"), speak("Thanks, Jane. What's your date of birth?")),
    ("first of February nineteen eighty", listen(date_of_birth="1980-02-01"), speak("And your phone number?")),
    ("oh seven seven oh oh, nine oh oh, one two three", listen(phone="07700900123"), speak("And what's it for?")),
    ("I've had a cough for a week", listen(reason="cough"), speak("Jane Smith, for a cough. Is that right?")),
]


class Conversation:
    def __init__(self, *replies) -> None:
        self.llm = FakeLlmProvider(replies=list(replies))
        self.agent = Agent(self.llm)
        self.call = Call()

    async def say(self, text: str) -> list:
        return [a async for a in self.agent.respond(self.call, text)]

    async def saved(self, ok: bool = True) -> list:
        return [a async for a in self.agent.submitted(self.call, ok)]

    def told(self) -> str:
        """Everything code told the LLM about its tools and the call."""
        return " | ".join(text for role, text in self.call.history if role in ("tool", "event"))


async def collected(*replies) -> Conversation:
    c = Conversation(*[r for _, *pair in COLLECT for r in pair], *replies)
    for text, *_ in COLLECT:
        await c.say(text)
    return c


def spoken(actions: list) -> str:
    return " ".join(a.text for a in actions if isinstance(a, Say))


async def test_the_llm_writes_the_greeting():
    c = Conversation(speak("Hello, I'm Sam, an automated assistant. How can I help?"))
    actions = [a async for a in c.agent.start(c.call)]
    assert spoken(actions) == "Hello, I'm Sam, an automated assistant. How can I help?"


async def test_a_request_is_collected_sent_once_and_the_call_ended():
    c = await collected(
        listen(), speak("Sending that now.", "submit_request"), speak("That's gone through. Anything else?")
    )
    assert c.call.state == State.CONFIRM
    actions = await c.say("yes that's right")
    assert isinstance(actions[-1], Submit)
    d = actions[-1].details
    assert (d.full_name, d.date_of_birth, d.phone, d.reason) == (
        "Jane Smith",
        date(1980, 2, 1),
        "07700900123",
        "cough",
    )
    assert spoken(await c.saved()) == "That's gone through. Anything else?"
    assert c.call.state == State.CLOSE

    c.llm.replies = [listen(), speak("Sending it.", "submit_request"), listen(), speak("Bye for now.", "end_call")]
    assert not any(isinstance(a, Submit) for a in await c.say("yes please"))  # already sent
    assert (await c.say("no that's all, bye"))[-1] == EndCall()


async def test_speech_comes_before_the_action():
    c = Conversation(listen(), speak("Of course. Putting you through.", "transfer_to_staff"))
    actions = await c.say("can I just talk to someone please")
    assert actions == [Say("Of course."), Say("Putting you through."), Handoff("caller_asked"), EndCall()]
    assert c.call.state == State.HANDOFF


async def test_submit_with_details_missing_is_refused():
    c = Conversation(
        listen(full_name="Jane Smith"), speak("Sending it.", "submit_request"), speak("What's your date of birth?")
    )
    actions = await c.say("Jane Smith, just send it")
    assert not any(isinstance(a, Submit) for a in actions)
    assert "still missing: date_of_birth, phone, reason" in c.told()


async def test_hanging_up_with_an_unsent_request_is_refused_once():
    c = await collected(listen(), speak("Goodbye.", "end_call"), speak("Shall I send it first?"))
    assert EndCall() not in await c.say("bye then")
    c.llm.replies = [listen(), speak("No problem, bye.", "end_call")]
    assert EndCall() in await c.say("no, leave it")


async def test_save_failure_is_passed_to_the_llm():
    c = await collected(
        listen(), speak("Sending it.", "submit_request"), speak("Sorry, I'll put you through.", "transfer_to_staff")
    )
    await c.say("yes")
    actions = await c.saved(ok=False)
    assert Handoff("caller_asked") in actions and actions[-1] == EndCall()
    assert "nothing was saved" in c.told()


# --- details are checked before they are recorded ---------------------------------------------------------------


async def test_invented_phone_digits_are_refused():
    c = Conversation(listen(phone="07700900999"), speak("Could you repeat the number?"))
    await c.say("it's oh seven seven oh oh nine oh oh one two three")
    assert c.call.details.phone is None and "those digits were not said" in c.told()


async def test_any_country_phone_number_is_accepted():
    c = Conversation(listen(phone="9876543210"), speak("Thanks."))
    await c.say("nine eight seven six five four three two one zero")
    assert c.call.details.phone == "9876543210"


async def test_part_of_a_phone_number_can_be_corrected():
    c = await collected(listen(phone="07700900456"), speak("Sorry about that."))
    await c.say("no, it ends four five six")
    assert c.call.details.phone == "07700900456"


async def test_a_guessed_birth_day_is_refused():
    c = Conversation(listen(date_of_birth="2001-06-01"), speak("Sorry, I missed the day."))
    await c.say("Heard of June two thousand and one")
    assert c.call.details.date_of_birth is None and "day of the month was not heard" in c.told()


async def test_a_recorded_birth_date_is_not_overwritten_by_an_unrelated_turn():
    c = await collected(listen(date_of_birth="1980-02-09"), speak("Thanks."))
    await c.say("yes that's right")
    assert c.call.details.date_of_birth == date(1980, 2, 1)


async def test_a_name_can_be_corrected_at_any_time():
    c = await collected(listen(full_name="Jane Smyth"), speak("Sorry, Jane Smyth."))
    await c.say("it's Smyth, S M Y T H")
    assert c.call.details.full_name == "Jane Smyth"


async def test_json_punctuation_leaking_into_a_value_is_stripped():
    c = Conversation(listen(full_name="Jane Smith'},."), speak("Thanks."))
    await c.say("Jane Smith")
    assert c.call.details.full_name == "Jane Smith"


# --- emergencies ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["I've got crushing chest pain", "No, it's chest pain", "my wife has collapsed"])
async def test_keywords_alert_staff_first_and_warn_the_llm(text):
    c = Conversation(listen(emergency=True), speak("Please hang up and call 999 now."))
    actions = await c.say(text)
    assert isinstance(actions[0], Emergency) and "999" in spoken(actions)
    assert sum(isinstance(a, Emergency) for a in actions) == 1  # one alert, though both noticed it
    assert "may describe an emergency" in c.told() and c.call.state == State.EMERGENCY


async def test_an_emergency_reply_without_999_is_tried_again():
    c = Conversation(listen(emergency=True), speak("Oh dear, that sounds awful."), speak("Please call 999 now."))
    assert "999" in spoken(await c.say("he has gone all floppy and blue"))


async def test_the_999_message_plays_if_the_llm_is_down():
    c = Conversation()
    actions = await c.say("I've got crushing chest pain")
    assert isinstance(actions[0], Emergency) and actions[-1] == Say(EMERGENCY_999)


# --- the LLM failing --------------------------------------------------------------------------------------------


async def test_a_failed_reply_is_tried_again():
    c = Conversation(ProviderTimeout(), '{"say": "Thanks, Ja', speak("What's your name?"))
    assert (await c.say("hello"))[-1] == Say("What's your name?")


async def test_llm_down_apologises_then_hands_off():
    c = Conversation()
    assert await c.say("hello") == [Say(TROUBLE)]
    assert await c.say("hello?") == [Handoff("error"), Say(HANDOFF_ERROR), EndCall()]


async def test_an_unknown_action_is_dropped_and_the_llm_is_told():
    c = Conversation(listen(), speak("Thanks.", "dance"), speak("And your date of birth?"))
    assert spoken(await c.say("Jane Smith")) == "Thanks. And your date of birth?"
    assert "unknown action was ignored" in c.told()


# --- what the LLM sees, and what is spoken ----------------------------------------------------------------------


async def test_phone_numbers_are_spoken_digit_by_digit():
    c = Conversation(listen(), speak("I'll call 07700 900123, is that right?"))
    assert spoken(await c.say("ok")) == "I'll call 0 7 7 0 0 9 0 0 1 2 3, is that right?"


async def test_llm_sees_numbers_as_digits_and_spellings_as_words():
    c = Conversation(listen(), speak("Thanks."), listen(), speak("Thanks."))
    await c.say("oh seven seven double oh nine double oh one two three")
    await c.say("it's Smyth, S M Y T H")
    heard = [m.content for m in c.llm.calls[-1] if m.role == "user"]
    assert heard[0] == "07700900123" and "Smyth (spelled out by the caller" in heard[1]


def _long_call() -> Call:
    call = Call()
    for i in range(40):
        call.history.append(("caller", f"message {i} " + "blah " * 100))
        call.history.append(("agent", "blah " * 100))
    return call


def test_prompt_fits_the_window_the_model_server_reports():
    call = _long_call()
    for window in (4096, 8192, 32768):
        messages = prompt.build(call, window)
        assert prompt.estimate_tokens(messages) <= window - prompt.REPLY_TOKENS
        assert "message 39" in [m.content for m in messages if m.role == "user"][-1]  # newest kept, oldest dropped
    assert len(prompt.build(call, 32768)) > len(prompt.build(call, 4096))  # a bigger window keeps more


def test_whole_conversation_is_sent_when_the_window_is_unknown():
    call = _long_call()
    assert len(prompt.build(call, None)) == len(call.history) + 2


async def test_agent_uses_the_window_the_provider_reports():
    c = Conversation(listen(), speak("Thanks."))
    c.llm.context = 4096
    c.call.history = _long_call().history
    await c.say("hello")
    assert all(prompt.estimate_tokens(m) <= 4096 - prompt.REPLY_TOKENS for m in c.llm.calls)
