"""Rule parsers for details a caller says (R2). UK conventions: day before month, numbers starting 0 or +44."""

import re
from datetime import date

_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ]
    )
    for m in names
}

_UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_ORDINALS = {
    w: i + 1
    for i, w in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
        "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split()
    )
}
_ORDINALS |= {f"twenty {w}": 20 + n for w, n in list(_ORDINALS.items())[:9]}
_ORDINALS |= {"thirtieth": 30, "thirty first": 31}


_SMALL = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}


def _small_number(toks: list[str], i: int) -> tuple[int, int] | None:
    """A number 0-99 in words at toks[i]: (value, tokens used)."""
    if toks[i] in _TENS:
        if i + 1 < len(toks) and toks[i + 1] in _SMALL and 0 < _SMALL[toks[i + 1]] < 10:
            return _TENS[toks[i]] + _SMALL[toks[i + 1]], 2
        return _TENS[toks[i]], 1
    if toks[i] in _SMALL:
        return _SMALL[toks[i]], 1
    return None


def numbers_to_digits(text: str) -> str:
    """Spoken numbers to digits: 'two thousand and five' -> 2005, 'nineteen eighty five' -> 1985,
    'twenty oh five' -> 2005, 'three one' -> '3 1'. Other words pass through unchanged."""
    toks = re.sub(r"[.,](?=\s|$)", " ", text).replace("-", " ").split()
    out: list[str] = []
    i = 0
    while i < len(toks):
        first = _small_number(toks, i)
        if first is None:
            out.append(toks[i])
            i += 1
            continue
        value, used = first
        i += used
        if i < len(toks) and toks[i] == "thousand":  # two thousand (and) five
            value *= 1000
            i += 1
            if i < len(toks) and toks[i] == "and":
                i += 1
            if i < len(toks) and (rest := _small_number(toks, i)):
                value += rest[0]
                i += rest[1]
        elif value in (19, 20) and i < len(toks):  # year said as two pairs: nineteen eighty five, twenty oh five
            if toks[i] in ("oh", "o") and i + 1 < len(toks) and toks[i + 1] in _SMALL and _SMALL[toks[i + 1]] < 10:
                value, i = value * 100 + _SMALL[toks[i + 1]], i + 2
            elif (pair := _small_number(toks, i)) and pair[0] >= 10:
                value, i = value * 100 + pair[0], i + pair[1]
        out.append(str(value))
    return " ".join(out)


_DIGIT_TOKEN = re.compile(r"^(\d|oh|o|double|triple)$")


def for_llm(text: str) -> str:
    """Caller words as the LLM should see them: spoken numbers as digits, and a digit-by-digit number
    ('oh seven seven double oh nine ...') as one digit string. The 4B model misreads both otherwise."""
    text = re.sub(r"\b([Uu]m+|[Uu]h|[Ee]r|[Ee]rm)\b[,.]?\s*", "", text)  # the model took "Er Jane" as a name
    text = re.sub(r"\b([A-Z][a-z]+)[,.] \1\b", r"\1", text)  # "Jane. Jane Smith"
    text = re.sub(r"\bwith an? ([A-Z])\b", r"with the letter \1 in it:", text)  # "with a Y, J A Y N E": not one word
    toks = numbers_to_digits(re.sub(r"(?<=\w),(?=\s)", " ", text)).split()
    out: list[str] = []
    i = 0
    while i < len(toks):
        j = i
        while j < len(toks) and _DIGIT_TOKEN.match(toks[j].lower().strip(".,")):
            j += 1
        run = toks[i:j]
        if sum(1 for t in run if not t.lower().startswith(("double", "triple"))) >= 4:
            out.append(spoken_digits(" ".join(run)))
            i = j
        else:
            out.append(toks[i])
            i += 1
    return _join_spelled(" ".join(out))


# A spelling as speech-to-text writes it: letters one by one ("H U R S T", "H-U-R-S-T", "H, U, R, S, T"), letters
# partly merged ("HUR S T", three or more chunks), or one all-caps word ("HURST"). Each chunk must stand alone,
# so the "s" of "that's" or the "a" of "am" never starts or joins a spelling.
_CHUNK = r"(?:[A-Z]{1,3}|[a-z])"
_SPELLED_RUN = re.compile(rf"(?<![\w'’]){_CHUNK}(?:[\s.,-]+{_CHUNK}(?![\w'’]))+")
_CAPS_WORD = re.compile(r"(?<![\w'’])[A-Z]{4,}(?![\w'’])")
_NOT_SPELLINGS = {"NHS", "ASAP", "COVID", "HTTP"}


def _spelling(m: re.Match[str]) -> str | None:
    """The spelled word for a match, or None if it isn't one (e.g. "OK I" is two words, not a spelling)."""
    raw = m.group(0)
    chunks = re.split(r"[\s.,-]+", raw.strip(" .,-"))
    word = "".join(chunks)
    if raw.isupper() and len(chunks) == 1:
        return None if word in _NOT_SPELLINGS else word.capitalize()
    if len(chunks) < 2 or (len(chunks) < 3 and any(len(c) > 1 for c in chunks)) or len(word) < 2:
        return None
    return word.capitalize()


def _join_spelled(text: str) -> str:
    """Spellings become one word with a clear note: the 4B model ignores letters one by one, and given a misheard
    word and its spelling in one sentence it kept the misheard one unless told plainly."""

    def mark(m: re.Match[str]) -> str:
        word = _spelling(m)
        return f"{word} (spelled out by the caller: use this exact spelling)" if word else m.group(0)

    marked = _CAPS_WORD.sub(mark, _SPELLED_RUN.sub(mark, text))
    # "Siobhan, S I O B H A N" is one name, not two: the model recorded it twice
    return re.sub(r"\b(\w+)[\s,.]+(?=\1 \(spelled out)", "", marked, flags=re.I)


def _clean(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/.\-+ ]", " ", text)).strip()


def _valid(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _year(raw: str) -> int:
    y = int(raw)
    if len(raw) == 2:  # "80" -> 1980, "05" -> 2005: date-of-birth context
        y += 2000 if y <= date.today().year % 100 else 1900
    return y


def normalise_numbers(text: str) -> str:
    """Lower case, ordinals and spoken numbers as digits, fillers removed: 'Uh, the third of two thousand five'
    -> 'the 3 of 2005'."""
    t = _clean(text)
    for word, n in sorted(_ORDINALS.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(rf"\b{word}\b", str(n), t)
    return re.sub(r"\b(uh|um|erm|er)\b ?", "", numbers_to_digits(t))


def _date_words(text: str) -> set[str]:
    text = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", text.lower())  # "twenty-second" is 22, not 20 and 2
    return set(re.sub(r"[.,/\-]", " ", normalise_numbers(text)).split())


def birth_day_said(born: date, text: str) -> bool:
    """The day of the month was said: '3rd', 'third', '03/06/2001' or '03062001'."""
    toks = _date_words(text)
    run = f"{born.day:02d}{born.month:02d}"
    return bool({str(born.day), f"{born.day:02d}"} & toks) or bool(
        {f"{run}{born.year}", f"{run}{born.year % 100:02d}"} & toks
    )


def date_change_said(old: date, new: date, text: str) -> bool:
    """Every part of the date that differs (day, month, year) appears in what was said."""
    toks = _date_words(text)
    month = {str(new.month), f"{new.month:02d}"} | {name for name, m in _MONTHS.items() if m == new.month}
    return (
        (old.day == new.day or bool({str(new.day), f"{new.day:02d}"} & toks))
        and (old.month == new.month or bool(month & toks))
        and (old.year == new.year or bool({str(new.year), f"{new.year % 100:02d}"} & toks))
    )


def parse_date(text: str) -> date | None:
    """Day first, UK style: 01/02/1980, 1st of February 1980, fourth of March of two thousand seven,
    four three two thousand seven."""
    if m := re.search(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})\b", _clean(text)):
        return _valid(_year(m[3]), int(m[2]), int(m[1]))
    t = normalise_numbers(text)
    month_rx = "|".join(sorted(_MONTHS, key=len, reverse=True))
    if m := re.search(rf"\b(\d{{1,2}}) (?:of )?({month_rx})\b,? (?:of |in )?(\d{{4}}|\d{{2}})\b", t):
        return _valid(_year(m[3]), _MONTHS[m[2]], int(m[1]))
    if m := re.search(rf"\b({month_rx}) (?:the )?(\d{{1,2}}),? (?:of |in )?(\d{{4}}|\d{{2}})\b", t):
        return _valid(_year(m[3]), _MONTHS[m[1]], int(m[2]))
    if m := re.search(r"\b(\d{1,2}) (\d{1,2}) (\d{4})\b", t):  # four three two thousand seven
        return _valid(int(m[3]), int(m[2]), int(m[1]))
    return None


def parse_date_of_birth(text: str, today: date | None = None) -> date | None:
    today = today or date.today()
    d = parse_date(text)
    if d is None or d > today or today.year - d.year > 120:
        return None
    return d


def spoken_digits(text: str) -> str:
    """'oh seven seven double oh 9' -> '077009'. Keeps digit order; ignores other words."""
    out: list[str] = []
    repeat = 1
    for tok in re.findall(r"[a-z]+|\d", text.lower()):
        if tok in ("double", "triple"):
            repeat = 2 if tok == "double" else 3
            continue
        digit = tok if tok.isdigit() else "0" if tok in ("oh", "o", "nought") else None
        if digit is None and tok in _UNITS:
            digit = str(_UNITS.index(tok))
        if digit is not None:
            out.append(digit * repeat)
        repeat = 1
    return "".join(out)


def phone_said(phone: str, caller_turns: list[str]) -> bool:
    """The digits appear, in order, in what the caller said (a number may be split across turns)."""
    said = "".join(spoken_digits(t.replace("+", " ")) for t in caller_turns)
    national = "0" + phone[2:] if phone.startswith("44") else phone
    return phone in said or national in said or (phone.startswith("0") and phone[1:] in said)


def phone_correction_said(old: str, new: str, text: str) -> bool:
    """A correction to part of a number ("it ends 457, not 456"): digits just said cover everything that changed."""
    if len(old) != len(new):
        return False
    changed = [i for i in range(len(new)) if old[i] != new[i]]
    for run in re.findall(r"\d{2,}", for_llm(re.sub(r"(?<=\d) (?=\d)", "", numbers_to_digits(text)))):
        for m in re.finditer(f"(?={run})", new):
            if changed and m.start() <= changed[0] and changed[-1] < m.start() + len(run):
                return True
    return False


def parse_phone(text: str) -> str | None:
    """A phone number as 10 to 15 digits, any country. UK +44 becomes 0. Accepts spoken digits."""
    digits = spoken_digits(text.replace("+", " "))
    if digits.startswith("44") and len(digits) == 12:
        digits = "0" + digits[2:]
    if digits.startswith("07") and len(digits) == 10:  # a digit was lost: these have 11
        return None
    return digits if 10 <= len(digits) <= 15 else None
