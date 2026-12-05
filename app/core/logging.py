"""Logging setup. Logs carry ids, counts, codes and timings, never record text, prompts or secrets."""

from __future__ import annotations

import logging
import re

_SECRET = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|v1\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}|g1\.[A-Za-z0-9_.-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._-]{10,})"
)


class RedactSecrets(logging.Filter):
    """Last line of defence: masks API keys and signed tokens if one slips into a log line."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str) and _SECRET.search(record.msg):
            record.msg = _SECRET.sub("[redacted]", record.msg)
        if record.args:
            record.args = tuple(
                _SECRET.sub("[redacted]", a) if isinstance(a, str) else a
                for a in (record.args if isinstance(record.args, tuple) else (record.args,))
            )
        return True


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if getattr(root, "_gaprio_configured", False):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(RedactSecrets())
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Third-party libraries are chatty and can log request bodies
    for noisy in ("httpx", "httpcore", "LiteLLM", "litellm", "neo4j"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._gaprio_configured = True  # type: ignore[attr-defined]


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"gaprio.{name}")
