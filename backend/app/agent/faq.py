"""Practice facts the LLM may use to answer questions (R10).

EXAMPLE TEXT for the demo: the practice must approve every fact before real use.
"""

FACTS: dict[str, str] = {
    "opening hours": (
        "The surgery is open Monday to Friday, 8 am to 6:30 pm. It is closed at weekends and on bank holidays."
    ),
    "address": "The surgery is at 1 Example Street. There is free parking behind the building.",
    "repeat prescription": (
        "Repeat prescriptions can be ordered through the NHS App or by dropping your request slip at reception. "
        "Please allow two working days."
    ),
    "test results": "Test results are available in the NHS App, or you can call after 2 pm to speak to reception.",
}
