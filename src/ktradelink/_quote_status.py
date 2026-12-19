"""Check quote envelopes, symbol echoes and ambiguous prices before decoding."""

import re
from dataclasses import dataclass

from ktradelink._error_codes import classify_quote_body_error, kis_quote_failure
from ktradelink._order_book_plan import ORDER_BOOK_DEPTH
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import BrokerRejected, DeliveryState, KTradeLinkError, ResponseSchemaError

_KIWOOM_TICKER_PRICES = ("cur_prc", "open_pric", "high_pric", "low_pric")
_KIWOOM_BOOK_PRICES = ("sel_fpr_bid", "buy_fpr_bid") + tuple(
    f"{side}_{rank}th_pre_bid"
    for rank in range(2, ORDER_BOOK_DEPTH + 1)
    for side in ("sel", "buy")
)
_SIGNED_PRICE = re.compile(r"[+-][0-9]+(?:[.][0-9]+)?")
_SIGNED_ZERO = re.compile(r"[+-]0+(?:[.]0+)?")


@dataclass(frozen=True, slots=True)
class QuoteStatus:
    status_field: str | None  # root quote status field (None for Toss result/error)
    status_ok: str | int | None  # exact accepted value and JSON type


def _symbol_conflict(broker: str, root: dict, symbol: str, *, order_book: bool,
                     success: bool) -> bool:
    # Only successful tickers require an echo. Never use a book's optional
    # extra field as proof of identity, but reject a direct contradiction.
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
) -> tuple[KTradeLinkError, bool] | None:
    """Root status check plus pinned HTTP-200 body error mapping (ADR 0017)."""
    try:
        root = parse_wire_json(text)
    except (ValueError, TypeError, RecursionError):
        root = None
    received = DeliveryState.RESPONSE_RECEIVED
    if type(root) is not dict:
        return (ResponseSchemaError("quote_response_not_a_json_object",
                                    delivery=received, stage="quote"), False)
    if profile.status_field is None:
        # Toss success uses a typed result envelope with no status code
        # field and states ``result`` and ``error`` never co-occur (ADR 0018).
        if "error" in root:
            if "result" in root:
                return (ResponseSchemaError("quote_ambiguous_result_and_error",
                                            delivery=received, stage="quote"), False)
            return (BrokerRejected("quote_status_not_success",
                                   delivery=received, stage="quote"), False)
        if "result" not in root:
            return (ResponseSchemaError("quote_status_missing",
                                        delivery=received, stage="quote"), False)
        expected_shape = dict if order_book else list
        if type(root["result"]) is not expected_shape:
            return (ResponseSchemaError("quote_status_invalid",
                                        delivery=received, stage="quote"), False)
        return None
    if profile.status_field not in root:
        return (ResponseSchemaError("quote_status_missing", delivery=received, stage="quote"),
                False)
    value = root[profile.status_field]
    if type(value) is not type(profile.status_ok):  # includes an explicit null
        return (ResponseSchemaError("quote_status_invalid", delivery=received, stage="quote"),
                False)
    success = value == profile.status_ok
    if success and broker == "kis" and kis_quote_failure(root.get("msg_cd")) is not None:
        return (ResponseSchemaError("quote_status_conflict", delivery=received,
                                    stage="quote"), False)
    if (symbol is not None and broker in ("kis", "kiwoom")
            and _symbol_conflict(broker, root, symbol, order_book=order_book, success=success)):
        return (ResponseSchemaError("quote_symbol_unverified", delivery=received,
                                    stage="quote"), False)
    if not success:
        decision = classify_quote_body_error(broker, root)
        return (decision.error_cls(decision.reason, delivery=received, stage="quote"),
                decision.drop_token)
    if broker == "kiwoom" and symbol is not None:
        # The field tables allow signed text but do not define its meaning.
        # Check the entire source depth, including levels beyond the output cap.
        fields = _KIWOOM_BOOK_PRICES if order_book else _KIWOOM_TICKER_PRICES
        for field in fields:
            price = root.get(field)
            if (type(price) is str and price.startswith(("+", "-"))
                    and _SIGNED_PRICE.fullmatch(price)):
                reason = "quote_signed_zero" if _SIGNED_ZERO.fullmatch(price) else "quote_signed_price"
                return (ResponseSchemaError(reason, delivery=received, stage="quote",
                                            detail=f"{field}: InvalidPrice"), False)
    return None
