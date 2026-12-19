"""Tests for audi_connect.logging_utils — secret redaction."""

import logging

import pytest

from audi_connect.logging_utils import RedactingFilter, redact


class TestRedact:
    def test_redact_bearer_token(self):
        out = redact("Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.payload.sig")
        assert "Bearer ***" in out
        assert "eyJhbGciOiJSUzI1NiJ9" not in out

    def test_redact_json_access_token(self):
        out = redact('{"access_token": "abc123secret", "expires_in": 3600}')
        assert '"access_token": "***"' in out
        assert "abc123secret" not in out
        # Non-secret value left alone.
        assert "3600" in out

    def test_redact_json_refresh_token(self):
        out = redact('{"refresh_token":"r3fr3sh_v4lue"}')
        assert '"refresh_token":"***"' in out
        assert "r3fr3sh_v4lue" not in out

    def test_redact_json_password_case_insensitive(self):
        out = redact('{"PASSWORD": "hunter2"}')
        assert "hunter2" not in out
        assert "***" in out

    def test_redact_qmauth(self):
        out = redact("X-QMAuth: v1:01da27b0:abcdef0123456789deadbeef")
        assert "abcdef0123456789deadbeef" not in out
        assert "v1:01da27b0:***" in out

    def test_redact_email_keeps_first_3_chars(self):
        out = redact("Connecting as jaerts085@gmail.com to server")
        assert "jae***@gmail.com" in out
        assert "jaerts085" not in out

    def test_redact_non_string_passthrough(self):
        assert redact(42) == 42
        assert redact(None) is None
        # Dicts pass through unchanged — only string fields get redacted.
        d = {"x": "Bearer abc"}
        assert redact(d) is d

    def test_redact_combined_in_one_string(self):
        msg = (
            'POST {"access_token":"sekret"} '
            "Authorization: Bearer eyJabc.def "
            "user=jaerts085@gmail.com"
        )
        out = redact(msg)
        assert "sekret" not in out
        assert "eyJabc" not in out
        assert "jaerts085" not in out
        assert '"access_token":"***"' in out
        assert "Bearer ***" in out
        assert "jae***@gmail.com" in out


class TestRedactingFilter:
    def test_filter_returns_true_always(self):
        f = RedactingFilter()
        record = logging.LogRecord(
            name="t", level=logging.INFO, pathname="", lineno=0,
            msg="hello", args=(), exc_info=None,
        )
        assert f.filter(record) is True

    def test_filter_redacts_record_msg_and_args(self):
        f = RedactingFilter()
        record = logging.LogRecord(
            name="t", level=logging.INFO, pathname="", lineno=0,
            msg='Authorization=%s body=%s',
            args=("Bearer eyJsecret.value", '{"access_token":"abc"}'),
            exc_info=None,
        )
        f.filter(record)
        # Each arg should have been redacted independently in place.
        assert record.args[0] == "Bearer ***"
        assert record.args[1] == '{"access_token":"***"}'

    def test_formatted_exception_and_nested_payload(self):
        try:
            raise RuntimeError("https://example.invalid/private-marker")
        except RuntimeError as exc:
            record = logging.LogRecord(
                "test", logging.ERROR, "", 0, "HTTP %d: %s (%s)",
                (503, {"data": [{"spin": "pin-marker", "position": [123.456, 789.123],
                                 "vin": "car-marker", "device_code": "code-marker"}]}, exc),
                (type(exc), exc, exc.__traceback__),
            )
            logging.Formatter().format(record)  # previous handler cached exc_text
            RedactingFilter().filter(record)
            output = logging.Formatter().format(record)
            assert "503" in output and "RuntimeError" in output
            assert "marker" not in output and "123.456" not in output

    def test_access_log_preserves_uvicorn_format(self):
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
            ("client-marker", "POST", "/car-marker/lock?key=query-marker", "1.1", 200), None,
        )
        RedactingFilter().filter(record)
        assert len(record.args) == 5
        assert "marker" not in record.getMessage()
        assert "POST" in record.getMessage() and "200" in record.getMessage()

    @pytest.mark.parametrize("value", [
        {"user_code": "private-marker", "verification_uri": "https://private-marker.invalid"},
        {"verification_uri_complete": "https://private-marker.invalid/approval"},
        "user code: private-marker",
        "https://issuer.invalid/approve?code=private-marker",
        "https://issuer.invalid/approve?x=1&USER_CODE=private-marker",
        '{"device_code":"private-marker","user_code":"private-marker"}',
    ])
    def test_device_approval_details_are_redacted(self, value):
        record = logging.LogRecord("test", 20, "", 0, "approval %s", (value,), None)
        RedactingFilter().filter(record)
        assert "private-marker" not in record.getMessage()
        assert "approval" in record.getMessage()

    def test_split_secret_header(self):
        record = logging.LogRecord("test", 20, "", 0, "X-API-Key: %s", ("key-marker",), None)
        RedactingFilter().filter(record)
        assert "key-marker" not in record.getMessage()
