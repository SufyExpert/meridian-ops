"""Stderr-only logging with secret redaction. Never writes to stdout."""
import logging
import re
import sys

_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***REDACTED***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+"), "Bearer ***REDACTED***"),
    (re.compile(r"(?i)\b(api[_-]?key|token|secret|password|authorization)\b(\s*[=:]\s*)([^\s,;'\"]+)"),
     r"\1\2***REDACTED***"),
]


def redact(text: str, secrets=()) -> str:
    for s in secrets:
        if s and len(s) >= 6:
            text = text.replace(s, "***REDACTED***")
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str, secrets_provider=lambda: ()):
        super().__init__(fmt)
        self._secrets = secrets_provider

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self._secrets())  # also covers tracebacks


def setup_logging(level: str = "INFO") -> None:
    from meridian.core.config import get_settings

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", lambda: get_settings().secrets_to_redact())
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for noisy in ("httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
