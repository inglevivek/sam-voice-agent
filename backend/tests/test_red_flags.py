import pytest

from app.safety.red_flags import check


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("I've got chest pain", "chest_pain"),
        ("there's a crushing pain in my chest", "chest_pain"),
        ("my husband can't breathe", "breathing"),
        ("I'm struggling to catch my breath", "breathing"),
        ("her face is drooping and her speech is slurred", "stroke"),
        ("he's collapsed", "unconscious"),
        ("the bleeding won't stop", "bleeding"),
        ("my lips are swelling up", "anaphylaxis"),
        ("she's having a seizure", "seizure"),
        ("I want to kill myself", "self_harm"),
        ("I've been thinking about ending my life", "self_harm"),
        ("I don't really want to be here anymore", "self_harm"),
        ("she says everyone would be better off without her... better off dead", "self_harm"),
        ("he has a rash that doesn't fade", "meningitis"),
        ("No, it's chest pain", "chest_pain"),  # negation never suppresses
        ("CHEST PAIN!!", "chest_pain"),
    ],
)
def test_red_flags_fire(text, category):
    flag = check(text)
    assert flag is not None
    assert flag.category == category


@pytest.mark.parametrize(
    "text",
    ["I need a repeat prescription", "I've had a cough for two weeks", "my back hurts", "can I book a smear test"],
)
def test_ordinary_requests_do_not_fire(text):
    assert check(text) is None


# Near misses: accepted false alarms. Counted so the rate is visible, never filtered out.
NEAR_MISSES = ["no chest pain", "I don't have chest pain", "the chest pain went away last year", "not short of breath"]


def test_near_miss_false_alarm_rate_is_reported():
    alarms = sum(check(t) is not None for t in NEAR_MISSES)
    print(f"near-miss false alarms: {alarms}/{len(NEAR_MISSES)}")
    assert alarms == len(NEAR_MISSES)  # by policy: negation does not suppress
