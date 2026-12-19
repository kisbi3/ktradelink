"""Shared JSON syntax checks for broker responses, before schema checks."""

import json
import math
from typing import Never


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _nonfinite(_value: str) -> Never:
    raise ValueError("non-finite JSON number")


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        _nonfinite(value)
    return number


def parse_wire_json(text: str) -> object:
    """Reject ambiguous objects and non-finite numbers at every nesting level."""
    return json.loads(text, object_pairs_hook=_unique, parse_constant=_nonfinite,
                      parse_float=_finite)
