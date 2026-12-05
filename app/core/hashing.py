"""Deterministic ids and hashes (canonical JSON, so the same input always gives the same id)."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(*parts: Any) -> str:
    return hashlib.sha256(canonical_json(list(parts)).encode("utf-8")).hexdigest()


def short_id(prefix: str, *parts: Any, length: int = 20) -> str:
    """A stable id like `ev_3f2a…` from its inputs."""
    return f"{prefix}_{sha256_hex(*parts)[:length]}"


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"
