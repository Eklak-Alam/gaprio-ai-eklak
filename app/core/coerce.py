"""Model output is untrusted: coerce a value into an allowed set (typed), never trust it as-is."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeVar

T = TypeVar("T")


def one_of(value: Any, allowed: Iterable[T], default: T) -> T:
    for option in allowed:
        if value == option:
            return option
    return default
