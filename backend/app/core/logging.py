"""JSON-line logging with a request ID on every line and redaction of caller details.

Rule one is: never log caller details. Redaction here is the second line of defence.
"""

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# Extra keys whose values are always dropped. ("name" itself is reserved by LogRecord, so use caller_name.)
SENSITIVE_KEYS = frozenset(
    {
        "caller_name",
        "first_name",
        "surname",
        "phone",
        "dob",
        "date_of_birth",
        "transcript",
        "text",
        "details",
        "address",
        "nhs_number",
    }
)
_DIGIT_RUN = re.compile(r"\d[\d\s\-/]{3,}\d")  # 5+ chars of digits: phone, NHS number or date
REDACTED = "[redacted]"

_STD_ATTRS = frozenset(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


def redact(value: object) -> object:
    if isinstance(value, str):
        return _DIGIT_RUN.sub(REDACTED, value)
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get(),
            "msg": redact(record.getMessage()),
        }
        for key, value in vars(record).items():
            if key in _STD_ATTRS or key.startswith("_"):
                continue
            line[key] = REDACTED if key in SENSITIVE_KEYS else redact(value)
        if record.exc_info:
            line["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(line, default=str)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # uvicorn's own access log would print paths without our redaction or request ID.
    logging.getLogger("uvicorn.access").disabled = True
    # httpx logs every request URL with its query string at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
