"""Logging utilities — secret redaction filter and helpers.

Install once at startup:

    import logging
    from audi_connect.logging_utils import RedactingFilter
    for h in logging.getLogger().handlers:
        h.addFilter(RedactingFilter())
"""

import logging
import re
from typing import Any

_JSON_KEY_PATTERN = re.compile(
    r'("(?:access_token|refresh_token|id_token|securityToken|'
    r'securityPinHash|hmac|password|spin|client_secret|code_verifier)"\s*:\s*")'
    r'[^"]+(")',
    re.IGNORECASE,
)
_BEARER_PATTERN = re.compile(r'(Bearer\s+)[A-Za-z0-9._\-]+', re.IGNORECASE)
_QMAUTH_PATTERN = re.compile(r'(v1:[a-f0-9]+:)[a-f0-9]{8,}', re.IGNORECASE)
_EMAIL_PATTERN = re.compile(
    r'([A-Za-z0-9._%+\-]{1,3})[A-Za-z0-9._%+\-]*(@[A-Za-z0-9.\-]+)'
)


_PRIVATE = re.compile(
    r"""(?i)(['"]?(?:vin|position|latitude|longitude|title|device_code|spin|password|"""
    r"""user[ _]code|verification_uri(?:_complete)?|[?&]code|"""
    r"""access_token|refresh_token|id_token|securityToken|securityPinHash|hmac|"""
    r"""client_secret|code_verifier|X-API-Key|X-Audi-Signature)['"]?\s*[:=]\s*)"""
    r"""(?:\[[^\]]*\]|\([^)]*\)|"[^"]*"|'[^']*'|[^\s,}]+)"""
)
_VIN = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b", re.IGNORECASE)


def redact(value: Any) -> Any:
    """Redact sensitive substrings in a value's string form.
    Non-strings are returned untouched."""
    if not isinstance(value, str):
        return value
    s = _JSON_KEY_PATTERN.sub(r'\1***\2', value)
    s = _BEARER_PATTERN.sub(r'\1***', s)
    s = _QMAUTH_PATTERN.sub(r'\1***', s)
    s = _EMAIL_PATTERN.sub(r'\1***\2', s)
    return _VIN.sub("***", s)


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secrets from message and args.

    Keep the positional arguments required by Uvicorn's access formatter.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if record.name == "uvicorn.access" and len(record.args) == 5:
                _, method, _, version, status = record.args
                record.args = ("***", method, "***", version, status)
                return True
            record.msg = redact(record.msg)
            if record.exc_info:
                record.exc_text = record.exc_info[0].__name__
                record.exc_info = None

            def safe(arg):
                if isinstance(arg, dict):
                    return {k: "***" if _PRIVATE.fullmatch(f"{k}: value") else safe(v)
                            for k, v in arg.items()}
                if isinstance(arg, (list, tuple)):
                    return type(arg)(safe(v) for v in arg)
                return type(arg).__name__ if isinstance(arg, BaseException) else redact(arg)

            if record.args:
                if isinstance(record.args, dict):
                    record.args = safe(record.args)
                else:
                    record.args = tuple(safe(a) for a in record.args)
            rendered = record.getMessage()
            clean = _PRIVATE.sub(
                lambda m: m[0] if m[0].endswith('"***"') else m[1] + "***",
                redact(rendered),
            )
            if clean != rendered:
                record.msg, record.args = clean, ()
        except Exception:
            record.msg, record.args = "[redacted]", ()
            record.exc_info = record.exc_text = None
        return True
