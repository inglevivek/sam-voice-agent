import json
import logging

from app.core.logging import JsonFormatter, request_id_var


def _format(msg: str, **extra: object) -> dict:
    record = logging.makeLogRecord({"name": "t", "levelname": "INFO", "msg": msg, **extra})
    return json.loads(JsonFormatter().format(record))


def test_sensitive_extra_keys_are_dropped():
    line = _format(
        "captured", caller_name="Jane Smith", phone="07700 900123", transcript="my chest hurts", state="collect"
    )
    assert line["caller_name"] == line["phone"] == line["transcript"] == "[redacted]"
    assert line["state"] == "collect"


def test_digit_runs_in_messages_are_masked():
    line = _format("caller said 07700 900123 and 01/02/1980")
    assert "07700" not in line["msg"]
    assert "1980" not in line["msg"]


def test_numbers_like_durations_survive():
    line = _format("turn", duration_ms=1234.5, status=200)
    assert line["duration_ms"] == 1234.5
    assert line["status"] == 200


def test_request_id_attached():
    token = request_id_var.set("rid-9")
    try:
        assert _format("x")["request_id"] == "rid-9"
    finally:
        request_id_var.reset(token)
