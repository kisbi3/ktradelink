"""Check quote envelopes and symbol echoes before native price decoding."""

from dataclasses import dataclass, field

from ktradelink._error_codes import BodyErrorDecision, classify_quote_body_error, kis_quote_failure
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import BrokerRejected, ResponseSchemaError


@dataclass(frozen=True, slots=True)
class QuoteStatus:
    status_field: str | None  # root quote status field (None for Toss result/error)
    status_ok: str | int | None  # exact accepted value and JSON type
    # further documented non-error codes
    also_ok: tuple[str, ...] = field(default=(), kw_only=True)


def _symbol_conflict(broker: str, root: dict, symbol: str, *, order_book: bool,
                     success: bool) -> bool:
    # Successful tickers and daily pages require an echo. A book's optional
    # extra field cannot prove identity, but reject a direct contradiction.
    if broker == "kis":
        row = root.get("output1" if order_book else "output")
        field = "stck_shrn_iscd"
    else:
        row = root
        field = "stk_cd"
    if type(row) is not dict:
        # Preserve the native decoder's InvalidEnvelope for a missing KIS block.
        return False
    if field not in row:
        return success and not order_book
    return type(row[field]) is not str or row[field] != symbol


def status_failure(
    broker: str, profile: QuoteStatus, text: str, *, symbol: str | None, order_book: bool,
    damaged_code_ok: bool = True,
) -> BodyErrorDecision | None:
    """Root status check plus pinned HTTP-200 body error mapping (ADR 0017)."""
    try:
        root = parse_wire_json(text)
    except (ValueError, TypeError, RecursionError):
        root = None
    if type(root) is not dict:
        return BodyErrorDecision(ResponseSchemaError, "quote_response_not_a_json_object")
    if profile.status_field is None:
        # Toss success uses a typed result envelope with no status code
        # field and states ``result`` and ``error`` never co-occur (ADR 0018).
        if "error" in root:
            if "result" in root:
                return BodyErrorDecision(ResponseSchemaError, "quote_ambiguous_result_and_error")
            return BodyErrorDecision(BrokerRejected, "quote_status_not_success")
        if "result" not in root:
            return BodyErrorDecision(ResponseSchemaError, "quote_status_missing")
        expected_shape = dict if order_book else list
        if type(root["result"]) is not expected_shape:
            return BodyErrorDecision(ResponseSchemaError, "quote_status_invalid")
        return None
    if profile.status_field not in root:
        return BodyErrorDecision(ResponseSchemaError, "quote_status_missing")
    value = root[profile.status_field]
    if type(value) is not type(profile.status_ok):  # includes an explicit null
        return BodyErrorDecision(ResponseSchemaError, "quote_status_invalid")
    # Meritz quotes can carry NUL bytes in the code next to valid data (ADR 0037).
    # The native decoder then decides from the symbol echo and the prices.
    # The publisher reports this damage for domestic quotes only, not for US quotes or accounts.
    # An empty list proves nothing, so it needs a readable code.
    success = value == profile.status_ok or value in profile.also_ok or (
        damaged_code_ok and root.get("data") != [] and broker == "meritz" and profile.status_ok == "0000"
        and type(value) is str and "\0" in value)
    if success and broker == "kis" and kis_quote_failure(root.get("msg_cd")) is not None:
        return BodyErrorDecision(ResponseSchemaError, "quote_status_conflict")
    if (symbol is not None and broker in ("kis", "kiwoom")
            and _symbol_conflict(broker, root, symbol, order_book=order_book, success=success)):
        return BodyErrorDecision(ResponseSchemaError, "quote_symbol_unverified")
    if not success:
        return classify_quote_body_error(broker, root)
    return None
