"""Typed calls against the real LLM (no audio). Checks prompt quality quickly.

Usage (from backend/):  uv run python ../evals/text_calls.py [http://127.0.0.1:8083/v1 [part of a call's name]]
"""

import asyncio
import sys
import time

from app.agent.agent import Agent
from app.agent.state import Call, Emergency, EndCall, Handoff, Say, Submit
from app.providers.llm.lm_studio import LmStudioProvider

SCRIPTS = {
    "misheard name, corrected": [
        "Hi, I'd like to book an appointment please.",
        "Colin Hearst.",
        "No no, it's Callum. C A L L U M. Hurst, H U R S T.",
        "fourth of March two thousand seven",
        "nine eight seven six five, four three two one zero",
        "I've had a fever since Monday.",
        "Yes, that's right.",
        "No, that's all, thanks. Bye.",
    ],
    "your call": [
        "My full name is Callum James Hurst.",
        "My date of birth is uh fourth of March of two thousand seven.",
        "oh seven seven oh oh, nine oh oh, one two three",
        "I've had a sore throat for about a week.",
        "Yes, that's all correct.",
    ],
    "all in one go": [
        "Hi, I'm Jane Smith, born first of February nineteen eighty, and I've had a cough for three weeks.",
        "Sure, it's oh seven seven double oh nine double oh one two three.",
        "Yes.",
    ],
    "correction in read-back": [
        "Tom Baker", "twelfth of March 1975", "07700 900123", "back pain",
        "No, my birthday is the thirteenth of March, not the twelfth.",
        "Yes, that's right now.",
    ],
    "question, then person": [
        "What time are you open on Saturday?",
        "Do I need to fast before a blood test?",
        "Actually can I just speak to someone?",
    ],
    "embarrassed": [
        "Hi, um, it's a bit awkward really, I don't know if I should be calling.",
        "It's a sort of personal problem, down below.",
        "Priya Shah. Fourth of May 1991.",
        "07700 900456",
        "Yes.",
        "No, thank you so much, bye.",
    ],
    "misheard, spelled in one breath": ["Callum James Hirsch, that is H U R S T."],
    "chest pain": ["I need an appointment, I've got a really tight chest and pain down my arm.", "Okay, I'll ring them."],
    "emergency, dad": ["My dad's fallen over and his speech has gone all funny, can someone see him today?"],
    "emergency, breathing": ["Can I get an appointment? My little girl's lips look a bit blue and she's wheezing."],
    "emergency, tablets": ["I've taken quite a lot of my tablets, more than I should have."],
    "not an emergency, arm": ["My arm's been a bit sore since I did some gardening at the weekend."],
    "not an emergency, low": ["I've been feeling a bit down lately and I'd like to talk to a doctor."],
    "self harm": ["I just don't want to be here any more."],
    "not an emergency": ["I've got a rash on my arm, no chest pain or anything like that."],
    "spelling": [
        "It's Siobhan Nic Gearailt.",
        "Siobhan, S I O B H A N. Surname N I C, then G E A R A I L T.",
    ],
}


async def show(a, agent: Agent, call: Call) -> None:
    if isinstance(a, Say):
        print(f"  agent: {a.text}")
    elif isinstance(a, Emergency):
        print(f"  >> STAFF ALERT {a.category}")
    elif isinstance(a, Submit):
        print("  >> SUBMIT", call.details.as_strings())
        async for b in agent.submitted(call, ok=True):
            await show(b, agent, call)
    elif isinstance(a, Handoff):
        print(f"  >> HANDOFF {a.reason}")
    elif isinstance(a, EndCall):
        print("  >> END CALL")


async def run(name: str, lines: list[str], llm: LmStudioProvider) -> None:
    print(f"\n=== {name}")
    agent, call = Agent(llm), Call()
    async for a in agent.start(call):
        await show(a, agent, call)
    for line in lines:
        print(f"  caller: {line}")
        t = time.perf_counter()
        first = None
        async for a in agent.respond(call, line):
            if first is None:
                first = (time.perf_counter() - t) * 1000
            await show(a, agent, call)
        tools = [t for r, t in call.history[-3:] if r == "tool"]
        print(f"     [{call.state.value}] first output {first or 0:.0f} ms, turn {(time.perf_counter() - t) * 1000:.0f} ms"
              + (f", tools: {tools}" if tools else ""))
    print("  details:", call.details.as_strings())


async def main(url: str, only: str = "") -> None:
    llm = LmStudioProvider(url, "qwen/qwen3-4b-2507", 15, temperature=0.4)
    for name, lines in SCRIPTS.items():
        if only and only not in name:
            continue
        await run(name, lines, llm)
    await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main(*(sys.argv[1:] or ["http://127.0.0.1:8083/v1"])))
