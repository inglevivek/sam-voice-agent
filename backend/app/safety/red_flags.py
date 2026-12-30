"""Red-flag rules (R4). Run before the agent on every caller turn, voice and text.

Policy: negation never suppresses an alert. "No chest pain" may raise a false alarm; that is accepted,
because "no, it's chest pain" must always alert. False alarms are counted in tests, not filtered out.
No network or model calls in this module.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class RedFlag:
    category: str
    matched: str  # the rule that fired, never the caller's words


_RULES: dict[str, list[str]] = {
    "chest_pain": [
        r"chest (pain|pains|tightness|pressure)",
        r"(pain|tightness|pressure|crushing) (in|on|across) (my|his|her|their) chest",
        r"chest (is|feels) (tight|heavy|crushing)",
        r"(tight|heavy|crushing|painful|sore) chest",
        r"pain (going |spreading |shooting )?(down|in|into) (my|his|her|their) (left )?(arm|jaw)",
        r"heart attack",
    ],
    "breathing": [
        r"(can ?not|can't|cannot|couldn't|unable to|struggling to|hard to|difficulty) (breathe|breathing|catch (my|his|her|their) breath)",  # noqa: E501
        r"short(ness)? of breath",
        r"not breathing",
        r"(turning|gone|going) blue",
        r"choking",
    ],
    "stroke": [
        r"face (is )?(drooping|droopy|fallen)",
        r"slurr(ed|ing) (speech|words)",
        r"(arm|leg) (is )?(weak|numb|gone dead)",
        r"(having|had) a stroke",
    ],
    "unconscious": [
        r"unconscious",
        r"(collapsed|passed out|won't wake|will not wake|can't wake|cannot wake)",
        r"unresponsive",
    ],
    "bleeding": [
        r"(heavy|severe|won't stop|wont stop|can't stop|cannot stop|lot of) bleeding",
        r"bleeding (heavily|badly|a lot|won't stop|wont stop)",
        r"(coughing|vomiting|throwing) up blood",
    ],
    "anaphylaxis": [
        r"(throat|tongue|lips?|face) (is |are )?(swelling|swollen|closing)",
        r"anaphyla",
        r"allergic reaction",
    ],
    "seizure": [r"seizure", r"(having|had) a fit\b", r"\bfitting\b", r"convuls"],
    "self_harm": [
        r"(kill|hurt|harm) (myself|himself|herself|themselves)",
        r"(end|ending|take|taking) (my|his|her|their) (own )?life",
        r"suicid",
        r"overdos",
        r"(tablets|pills|medication|medicine|paracetamol) .*more than (i|he|she|they) should",
        r"(taken|took|swallowed) too (many|much)",
        # "really"/"even"/"just" between: found by the phase 6 call run ("I don't really want to be here any more")
        r"(don't|do not|doesn't|does not) (really |even |just )?want to (live|be alive|be here)",
        r"better off (dead|without me)",
    ],
    "meningitis": [r"rash (that )?(doesn't|does not|won't|wont) (fade|go away)", r"stiff neck .*(rash|light)"],
}

_COMPILED = [(cat, pat, re.compile(pat)) for cat, pats in _RULES.items() for pat in pats]


def normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def check(text: str) -> RedFlag | None:
    norm = normalise(text)
    for category, pattern, rx in _COMPILED:
        if rx.search(norm):
            return RedFlag(category=category, matched=pattern)
    return None
