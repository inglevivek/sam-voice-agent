"""Call state and the actions the agent returns. Plain data: no I/O, no voice, no HTTP."""

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Literal


class State(StrEnum):
    COLLECT = "collect"
    CONFIRM = "confirm"
    SUBMIT = "submit"
    CLOSE = "close"
    HANDOFF = "handoff"
    EMERGENCY = "emergency"


Slot = Literal["full_name", "date_of_birth", "phone", "reason"]
SLOTS: tuple[Slot, ...] = ("full_name", "date_of_birth", "phone", "reason")
SLOT_LABELS: dict[Slot, str] = {
    "full_name": "name",
    "date_of_birth": "date of birth",
    "phone": "phone number",
    "reason": "reason for the appointment",
}


@dataclass
class Details:
    full_name: str | None = None
    date_of_birth: date | None = None
    phone: str | None = None
    reason: str | None = None

    def missing(self) -> list[Slot]:
        return [s for s in SLOTS if getattr(self, s) is None]

    def as_strings(self) -> dict[str, str]:
        return {s: str(v) for s in SLOTS if (v := getattr(self, s)) is not None}


@dataclass
class Call:
    state: State = State.COLLECT
    details: Details = field(default_factory=Details)
    history: list[tuple[str, str]] = field(default_factory=list)  # (role, text) for the LLM context
    # history roles: "caller", "agent", "tool" (results of the agent's tool calls), "event" (e.g. an interruption)
    sent: Details | None = None  # the details last submitted, so the same request is not sent twice
    changed: bool = False  # the caller's latest turn changed the details
    just_sent: bool = False  # telling the caller it was sent: they get to answer before any hang-up
    alerted: bool = False  # staff already alerted to a possible emergency
    told_999: bool = False
    warned_at: int | None = None  # caller turn when hanging up was refused because the request is unsent
    failed_turns: int = 0  # turns in a row the LLM could not answer


# Actions the agent returns; the call session carries them out.
@dataclass(frozen=True)
class Say:
    text: str


@dataclass(frozen=True)
class Submit:
    details: Details


@dataclass(frozen=True)
class Handoff:
    reason: Literal["caller_asked", "repeated_failure", "unanswered_question", "error"]


@dataclass(frozen=True)
class Emergency:
    category: str


@dataclass(frozen=True)
class EndCall:
    """Hang up once queued speech has played."""


Action = Say | Submit | Handoff | Emergency | EndCall
