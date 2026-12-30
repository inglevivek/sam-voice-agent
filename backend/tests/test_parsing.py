from datetime import date

import pytest

from app.agent.parsing import (
    birth_day_said,
    date_change_said,
    for_llm,
    numbers_to_digits,
    parse_date,
    parse_date_of_birth,
    parse_phone,
    phone_correction_said,
    phone_said,
    spoken_digits,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("01/02/1980", date(1980, 2, 1)),  # day first
        ("1.2.80", date(1980, 2, 1)),
        ("the 1st of February 1980", date(1980, 2, 1)),
        ("first of feb 1980", date(1980, 2, 1)),
        ("twenty third of March 1975", date(1975, 3, 23)),
        ("March 23rd, 1975", date(1975, 3, 23)),
        ("31/02/1980", None),
        ("some time in the eighties", None),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text) == expected


def test_date_of_birth_rejects_future_and_impossible_age():
    today = date(2026, 12, 22)
    assert parse_date_of_birth("1/1/2030", today) is None
    assert parse_date_of_birth("1/1/1890", today) is None
    assert parse_date_of_birth("1/1/1990", today) == date(1990, 1, 1)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("07700 900123", "07700900123"),
        ("+44 7700 900123", "07700900123"),
        ("oh seven seven double oh nine double oh one two three", "07700900123"),
        ("zero 7 7 0 0 9 0 0 1 2 3", "07700900123"),
        ("12345", None),
        ("0770090012", None),  # an 07 number with a digit lost
    ],
)
def test_parse_phone(text, expected):
    assert parse_phone(text) == expected


def test_spoken_digits_triple():
    assert spoken_digits("triple five") == "555"


# Said in the first real microphone call (the date was lost three times and the call handed off).
@pytest.mark.parametrize(
    "text",
    [
        "My date of birth is uh fourth of March of two thousand seven.",
        "fourth of march two thousand seven.",
        "four three two thousand seven",
    ],
)
def test_spoken_dates_from_real_call(text):
    assert parse_date(text) == date(2007, 3, 4)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("the first of February nineteen eighty", date(1980, 2, 1)),
        ("twenty third of March nineteen seventy-five", date(1975, 3, 23)),
        ("fifth of May twenty oh five", date(2005, 5, 5)),
        ("second of June two thousand and twelve", date(2012, 6, 2)),
        ("June the 2nd, 2012", date(2012, 6, 2)),
    ],
)
def test_spoken_years(text, expected):
    assert parse_date(text) == expected


def test_numbers_to_digits():
    assert numbers_to_digits("two thousand and five") == "2005"
    assert numbers_to_digits("nineteen eighty five") == "1985"
    assert numbers_to_digits("twenty twenty five") == "2025"
    assert numbers_to_digits("three one") == "3 1"


@pytest.mark.parametrize(
    ("text", "spelled"),
    [
        ("My full name is Callum James Hirsch, that is H-U-R-S-T.", "Hurst"),
        ("that is HURST", "Hurst"),  # speech-to-text writes a spelling as one all-caps word
        ("that is HUR S T", "Hurst"),  # or with letters partly merged
        ("Hurst, that's H, U, R, S, T.", "Hurst"),  # the "s" of "that's" is not a letter
        ("OK I think so", None),
        ("I am a cat", None),
        ("I need a GP", None),
        ("my NHS number", None),
    ],
)
def test_spellings_are_marked_for_the_llm(text, spelled):
    seen = for_llm(text)
    assert f"{spelled} (spelled out" in seen if spelled else "spelled out" not in seen


def test_fillers_are_removed_for_the_llm():
    assert for_llm("Er, Jane. Jane Smith") == "Jane Smith"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("the third of June two thousand and one", True),
        ("03/06/2001", True),
        ("03062001", True),
        ("Heard of June 2001", False),  # misheard "third": the LLM guessed a day
        ("the twenty-third of June 2001", False),
    ],
)
def test_birth_day_said(text, said):
    assert birth_day_said(date(2001, 6, 3), text) is said


def test_date_change_needs_the_changed_part_said():
    old = date(1980, 2, 1)
    assert date_change_said(old, date(1980, 2, 9), "no, the ninth")
    assert not date_change_said(old, date(1980, 2, 9), "my number is 07700 900123")


def test_phone_said_across_turns():
    assert phone_said("07700900123", ["oh seven seven double oh", "nine double oh one two three"])
    assert not phone_said("07700900999", ["07700 900123"])


def test_phone_correction_covers_every_changed_digit():
    assert phone_correction_said("07700900456", "07700900457", "it ends 457, not 456")
    assert not phone_correction_said("07700900456", "07700900999", "it ends 457, not 456")
