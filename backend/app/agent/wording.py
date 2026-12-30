"""The only words not written by the LLM: recorded lines for when it cannot answer or its speech cannot be made.
Audio for these is cached at startup."""

from app.safety.messages import EMERGENCY_999

TROUBLE = "Sorry, I'm having a bit of trouble. Could you say that again?"
HANDOFF_ERROR = "I'm so sorry, I'm having trouble on my end. I'm passing you to a member of the team now."


def fixed_phrases() -> list[str]:
    return [TROUBLE, HANDOFF_ERROR, EMERGENCY_999]
