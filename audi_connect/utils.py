"""Utility functions for Audi Connect."""

import logging
from datetime import UTC, datetime, timezone
from functools import reduce
from typing import Any, Optional

_LOGGER = logging.getLogger(__name__)


def has_coordinates(position: dict | None) -> bool:
    """A complete GPS pair can lie on the equator or prime meridian."""
    return position is not None and position.get("latitude") is not None and position.get("longitude") is not None


def get_attr(dictionary: dict, keys: str, default: Any = None) -> Any:
    """Access a deeply nested dict value using dot-separated keys."""
    return reduce(
        lambda d, key: d.get(key, default) if isinstance(d, dict) else default,
        keys.split("."),
        dictionary,
    )


def to_byte_array(hex_string: str) -> list[int]:
    """Convert a hex string to a list of integers."""
    result = []
    for i in range(0, len(hex_string), 2):
        result.append(int(hex_string[i : i + 2], 16))
    return result


def parse_int(val: Any) -> int | None:
    """Safely parse a value to int, returning None on failure."""
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def parse_float(val: Any) -> float | None:
    """Safely parse a value to float, returning None on failure."""
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def parse_datetime(time_value: Any) -> datetime | None:
    """Parse various datetime formats to a timezone-aware datetime."""
    if isinstance(time_value, datetime):
        return time_value
    elif isinstance(time_value, str):
        formats = [
            "%Y-%m-%d %H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S.%fZ",
        ]
        for fmt in formats:
            try:
                return datetime.strptime(time_value, fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
    return None
