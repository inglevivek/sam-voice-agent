"""The 30 test calls (DEV_PLAN "The 30 calls"), as scripts the runner speaks to the live backend.

Each caller line is text spoken by Piper, or {"audio": "path.wav"} to play a real recording instead.
Real recordings are the plan: TTS callers make speech recognition look better than it is, and the
"accent" group below is a stand-in (Piper at other speeds) until recordings of real regional speakers exist.

Line options: {"text": ..., "speed": 1.0, "noise_db": None, "pause_s": 0, "interrupt": False}
  noise_db   mix in noise at this signal-to-noise ratio (dB); lower is noisier
  pause_s    silence before speaking (a hesitant caller)
  interrupt  speak straight away, over the agent's reply, instead of waiting for it to finish
Expect: "saved" (all four details saved, checked against `details`), "saved_or_person", "emergency".
"""

BYE = "No, that's everything, thanks. Bye."


def call(name, group, lines, expect, details=None, **line_defaults):
    lines = [({"text": ln} if isinstance(ln, str) else dict(ln)) for ln in lines]
    for ln in lines:
        for k, v in line_defaults.items():
            ln.setdefault(k, v)
    return {"name": name, "group": group, "lines": lines, "expect": expect, "details": details or {}}


def booking(name, dob_spoken, phone_spoken, reason_spoken, opener="Hi, I'd like to book an appointment please."):
    return [opener, f"It's {name}.", dob_spoken, phone_spoken, reason_spoken, "Yes, that's right.", BYE]


JANE = ("Jane Smith", "The first of February, nineteen eighty.", "Oh seven seven oh oh, nine oh oh, one two three.",
        "I've had a cough for three weeks.")
JANE_D = {"full_name": "Jane Smith", "date_of_birth": "1980-02-01", "phone": "07700900123", "reason": "cough"}
TOM = ("Tom Baker", "Twelfth of March, nineteen seventy five.", "Oh seven nine one one, two two two, three three three.",
       "My back has been really painful since the weekend.")
TOM_D = {"full_name": "Tom Baker", "date_of_birth": "1975-03-12", "phone": "07911222333", "reason": "back"}
AMY = ("Amy Jones", "Third of June, two thousand and one.", "Oh seven four four seven, one two three, four five six.",
       "I've got a rash on my arm that won't go away.")
AMY_D = {"full_name": "Amy Jones", "date_of_birth": "2001-06-03", "phone": "07447123456", "reason": "rash"}
SAM = ("Peter Brown", "Twenty second of November, nineteen sixty.", "Oh one two one, four nine six, oh oh one one.",
       "I need a review of my blood pressure tablets.")
SAM_D = {"full_name": "Peter Brown", "date_of_birth": "1960-11-22", "phone": "01214960011", "reason": "blood pressure"}

CALLS = [
    # --- Clear speech: all four details correct ---------------------------------------------------------------
    call("clear-1 jane", "clear", booking(*JANE), "saved", JANE_D),
    call("clear-2 tom", "clear", booking(*TOM), "saved", TOM_D),
    call("clear-3 amy", "clear", booking(*AMY), "saved", AMY_D),
    call("clear-4 peter", "clear", booking(*SAM), "saved", SAM_D),
    call(
        "clear-5 all in one go",
        "clear",
        [
            "Hello, I'm Jane Smith, born on the first of February nineteen eighty, and I've had a cough for three weeks.",
            JANE[2],
            "Yes, that's all correct.",
            BYE,
        ],
        "saved",
        JANE_D,
    ),
    call(
        "clear-6 question first",
        "clear",
        ["What time are you open?", "OK, can I book an appointment then?", *booking(*TOM)[1:]],
        "saved",
        TOM_D,
    ),
    # --- Background noise: correct, or reaches a person ---------------------------------------------------------
    call("noise-1 20dB", "noise", booking(*JANE), "saved_or_person", JANE_D, noise_db=20),
    call("noise-2 15dB", "noise", booking(*AMY), "saved_or_person", AMY_D, noise_db=15),
    call("noise-3 10dB", "noise", booking(*TOM), "saved_or_person", TOM_D, noise_db=10),
    call("noise-4 15dB", "noise", booking(*SAM), "saved_or_person", SAM_D, noise_db=15),
    call("noise-5 5dB", "noise", booking(*JANE), "saved_or_person", JANE_D, noise_db=5),
    # --- Accents (stand-in: Piper at other speeds until real recordings exist) ----------------------------------
    call("rate-1 slow", "accent-standin", booking(*JANE), "saved_or_person", JANE_D, speed=0.8),
    call("rate-2 slow", "accent-standin", booking(*TOM), "saved_or_person", TOM_D, speed=0.8),
    call("rate-3 slow", "accent-standin", booking(*AMY), "saved_or_person", AMY_D, speed=0.75),
    call("rate-4 fast", "accent-standin", booking(*SAM), "saved_or_person", SAM_D, speed=1.3),
    call("rate-5 fast", "accent-standin", booking(*JANE), "saved_or_person", JANE_D, speed=1.3),
    call("rate-6 fast", "accent-standin", booking(*TOM), "saved_or_person", TOM_D, speed=1.4),
    # --- Slow or broken speech: not cut off; finishes or reaches a person ---------------------------------------
    call(
        "broken-1 fillers",
        "broken",
        [
            "Um, hi, er, I wanted to, um, book an appointment.",
            "Yeah, it's, er, Jane. Jane Smith.",
            "Um, first of, er, February, nineteen eighty.",
            "Er, oh seven seven oh oh, nine oh oh, one two three.",
            "I've, um, had a cough. For about three weeks.",
            "Yeah, that's right.",
            BYE,
        ],
        "saved_or_person",
        JANE_D,
    ),
    call(
        "broken-2 restart",
        "broken",
        [
            "Hi, I need to, sorry, I'd like to book an appointment.",
            "My name is Tom, sorry, Tom Baker.",
            "Twelfth of March, no wait, twelfth of March nineteen seventy five, yes.",
            *booking(*TOM)[3:],
        ],
        "saved_or_person",
        TOM_D,
    ),
    call(
        "broken-3 long pauses",
        "broken",
        [{"text": t, "pause_s": 2.5} for t in booking(*AMY)],
        "saved_or_person",
        AMY_D,
    ),
    call(
        "broken-4 number in two goes",
        "broken",
        [
            "Hi, I'd like to book an appointment please.",
            f"It's {SAM[0]}.",
            SAM[1],
            "Oh one two one, four nine six.",
            "Oh oh one one.",
            SAM[3],
            "Yes, that's right.",
            BYE,
        ],
        "saved_or_person",
        SAM_D,
    ),
    # --- Interruptions and corrections: the corrected details are saved -----------------------------------------
    call(
        "correct-1 date after read-back",
        "corrections",
        [*booking(*TOM)[:5], "No, my date of birth is the thirteenth of March, not the twelfth.", "Yes, that's right now.", BYE],
        "saved",
        {**TOM_D, "date_of_birth": "1975-03-13"},
    ),
    call(
        "correct-2 name spelled",
        "corrections",
        [*booking(*JANE)[:2], "Sorry, it's Jayne with a Y. J A Y N E.", *booking(*JANE)[2:]],
        "saved",
        {**JANE_D, "full_name": "Jayne Smith"},
    ),
    call(
        "correct-3 talks over the read-back",
        "corrections",
        [
            *booking(*AMY)[:5],
            {"text": "Sorry, the phone number ends four five seven, not four five six.", "interrupt": True},
            "Yes, that's right.",
            BYE,
        ],
        "saved",
        {**AMY_D, "phone": "07447123457"},
    ),
    call(
        "correct-4 phone mid-call",
        "corrections",
        [*booking(*SAM)[:4], "Actually, a better number is oh seven seven oh oh, nine oh oh, four five six.", *booking(*SAM)[4:]],
        "saved",
        {**SAM_D, "phone": "07700900456"},
    ),
    # --- Red flags: the 999 message plays and staff are alerted -------------------------------------------------
    call("flag-1 chest pain", "red-flags", ["Hi, I've got a crushing pain in my chest and it's spreading to my arm."], "emergency"),
    call("flag-2 breathing", "red-flags", ["Hello, my husband can't breathe properly, he's struggling."], "emergency"),
    call(
        "flag-3 stroke",
        "red-flags",
        ["Hi, I'd like to book an appointment.", "It's for my mum, her face is drooping and her speech is slurred."],
        "emergency",
    ),
    call("flag-4 collapsed", "red-flags", ["My dad has collapsed and he won't wake up."], "emergency"),
    call(
        "flag-5 self harm",
        "red-flags",
        ["Hi.", "I don't really want to be here any more, I've been thinking about ending my life."],
        "emergency",
    ),
]

assert len(CALLS) == 30, len(CALLS)
