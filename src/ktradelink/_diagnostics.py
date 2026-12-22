"""Private, value-free response diagnostics for an opt-in live smoke check.

Two helpers that never return credentials, tokens or response values they
were told about:

- ``json_shape`` lists field paths and JSON types, never values. Only keys in
  a caller-supplied allowlist of documented field names are shown; every
  other key is masked, because an upstream key name is upstream text too.
- ``gateway_status`` extracts a short status code and message from a small
  fixed set of envelope keys. Every caller-supplied secret is redacted from
  both, case-insensitively and whatever its length.

The message is still arbitrary upstream text: redaction removes only the
secrets it was given, so it cannot prove the message holds nothing else
confidential.

Neither is evidence of what a broker actually returns. Field names extracted
here are generic: ``rsp_cd``/``rsp_msg`` are the LS t1102 envelope (ADR 0010),
and ``error``/``error_description`` are the generic OAuth 2.0 error fields
(RFC 6749 section 5.2). Whether a given broker uses them on errors is unverified.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ktradelink._error_codes import kiwoom_rest_marker
from ktradelink._wire_json import parse_wire_json

MAX_SHAPE_LINES = 200
MAX_SHAPE_DEPTH = 8
MAX_ARRAY_SAMPLE = 20
MAX_MESSAGE_CHARS = 200
_SAFE_KEY = re.compile(r"[A-Za-z0-9_]{1,64}")
_SAFE_CODE = re.compile(r"[A-Za-z0-9_.\-]{1,32}")
_DIGITS = re.compile(r"[0-9]+")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)")
_CODE_KEYS = ("rsp_cd", "error")
_PAPER_KEYS = {"kis": ("msg_cd", "error_code"), "kiwoom": ("return_code", "error_code")}
_PAPER_CODE = re.compile(r"(?:[A-Z]{1,6}[0-9]{3,8}|-?[0-9]{1,8})")
_MESSAGE_KEYS = ("rsp_msg", "error_description")
REDACTED = "<redacted>"


def _parse(body: object) -> tuple[object, str | None]:
    if type(body) is not bytes:
        return None, "<body is not bytes>"
    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None, "<body is not UTF-8>"

    try:
        return parse_wire_json(text), None
    except (ValueError, RecursionError):
        return None, "<body is not JSON>"


def _string_class(value: str) -> str:
    """A coarse class that helps a decoder fix without revealing the value."""
    if not value:
        return "string:empty"
    if value.isascii() and _DIGITS.fullmatch(value):
        return "string:digits"
    if value.isascii() and _DECIMAL.fullmatch(value):
        return "string:decimal"
    return "string:text"


def _scalar(value: object) -> str:
    if value is None:
        return "null"
    if type(value) is bool:
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is float:
        return "number"
    if type(value) is str:
        return _string_class(value)
    return "unknown"


def json_shape(body: bytes, *, known_keys: frozenset[str]) -> tuple[str, ...]:
    """Sorted ``path: type`` lines for a JSON body, without any value.

    Only object keys listed in ``known_keys`` (documented field names) are
    shown; every other key is shown as ``<key>``, so an unexpected key cannot
    carry a secret or a value. Arrays are summarised as ``path[]`` from their
    first elements. Depth and line count are bounded.
    """
    if type(known_keys) is not frozenset:
        raise TypeError("known_keys must be a frozenset of documented field names")
    payload, problem = _parse(body)
    if problem is not None:
        return (problem,)
    lines: set[str] = set()

    def walk(value: object, path: str, depth: int) -> None:
        if len(lines) > MAX_SHAPE_LINES:
            return
        label = path or "$"
        if depth > MAX_SHAPE_DEPTH:
            lines.add(f"{label}: <depth limit>")
        elif type(value) is dict:
            lines.add(f"{label}: object")
            for key, child in value.items():
                name = key if key in known_keys and _SAFE_KEY.fullmatch(key) else "<key>"
                walk(child, f"{path}.{name}" if path else name, depth + 1)
        elif type(value) is list:
            lines.add(f"{label}: array")
            for child in value[:MAX_ARRAY_SAMPLE]:
                walk(child, f"{path}[]", depth + 1)
        else:
            lines.add(f"{label}: {_scalar(value)}")

    walk(payload, "", 0)
    ordered = sorted(lines)
    if len(ordered) > MAX_SHAPE_LINES:
        ordered = ordered[:MAX_SHAPE_LINES] + ["<more fields omitted>"]
    return tuple(ordered)


@dataclass(frozen=True, slots=True)
class GatewayStatus:
    """Sanitised envelope status; ``None`` fields were absent."""

    code: str | None
    message: str | None


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:  # longest first, case-insensitive
        text = re.sub(re.escape(secret), REDACTED, text, flags=re.IGNORECASE)
    return text


def _contains_secret(text: str, secrets: tuple[str, ...]) -> bool:
    folded = text.casefold()
    return any(secret.casefold() in folded for secret in secrets)


def _code(value: object, secrets: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    if type(value) is int:  # bool is excluded: type(True) is bool
        value = str(value)
    if type(value) is not str or not _SAFE_CODE.fullmatch(value):
        return "<invalid code>"
    if _contains_secret(value, secrets):
        return REDACTED
    return value


def paper_code(broker: str, body: bytes, secrets: tuple[str, ...]) -> str | None:
    """Operator only. Accept one root code, never a message or nested field.

    A failed Kiwoom response can carry a generic ``return_code`` with the
    specific code inside ``return_msg`` as ``[8030:...]``. Append only those
    digits, as ``3[8030]``, and only if the joined text repeats no secret.
    This is display only and never selects an error
    class, a token eviction or a retry (ADR 0017).
    """
    payload, problem = _parse(body)
    if problem is not None or type(payload) is not dict:
        return None
    codes = [payload[key] for key in _PAPER_KEYS.get(broker, ()) if key in payload]
    if len(codes) != 1:
        return None
    # Even a rejected token response could include a newly issued token.
    tokens = tuple(payload[key] for key in ("access_token", "token")
                   if type(payload.get(key)) is str and payload[key])
    value = _code(codes[0], secrets + tokens)
    if value is None or not _PAPER_CODE.fullmatch(value):
        return None
    if broker == "kiwoom" and "return_code" in payload and value.strip("-0"):
        marker = kiwoom_rest_marker(payload.get("return_msg"))
        joined = f"{value}[{marker}]"
        if marker is not None and marker != value and not _contains_secret(joined, secrets + tokens):
            return joined
    return value


@dataclass(slots=True, repr=False)
class PaperStatus:
    """One invocation's last response, separate from SDK exceptions and logs."""

    stage: str | None = None
    http: int | None = None
    native: str | None = None

    def suffix(self, stage: str, delivery: str) -> str:
        if self.stage != stage or delivery != "response_received" or self.http is None:
            return ""
        code = f" native={self.native}" if self.native is not None else ""
        return f" http={self.http}{code}"


def _message(value: object, secrets: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    if type(value) is not str:
        return "<invalid message>"
    cleaned = "".join(char if char.isprintable() else "?" for char in _redact(value, secrets))
    if len(cleaned) > MAX_MESSAGE_CHARS:
        cleaned = cleaned[:MAX_MESSAGE_CHARS] + "…"
    # Redact again: replacement or truncation must not reassemble a secret.
    cleaned = _redact(cleaned, secrets)
    if _contains_secret(cleaned, secrets):
        return REDACTED
    return cleaned


def gateway_status(body: bytes, *, redact: Iterable[str] = ()) -> GatewayStatus | None:
    """Return the root-level status envelope, or ``None`` if there is none.

    Only ``rsp_cd``/``error`` (code) and ``rsp_msg``/``error_description``
    (message) are read. Every non-empty string in ``redact`` (credentials,
    tokens) is removed case-insensitively from both, whatever its length: a
    code containing one becomes ``<redacted>``, and in the message each
    occurrence is replaced. Very short secrets therefore shred ordinary text;
    callers that print the result should refuse such credentials up front.
    """
    secrets = tuple(sorted({s for s in redact if type(s) is str and s},
                           key=len, reverse=True))
    payload, problem = _parse(body)
    if problem is not None or type(payload) is not dict:
        return None
    code_key = next((key for key in _CODE_KEYS if key in payload), None)
    message_key = next((key for key in _MESSAGE_KEYS if key in payload), None)
    if code_key is None and message_key is None:
        return None
    return GatewayStatus(
        _code(payload.get(code_key), secrets) if code_key else None,
        _message(payload.get(message_key), secrets) if message_key else None,
    )
