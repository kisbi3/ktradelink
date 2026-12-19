"""Check quote envelopes, symbol echoes and ambiguous prices before decoding."""

import re
from dataclasses import dataclass

from ktradelink._error_codes import classify_quote_body_error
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


def status_failure(
    broker: str, profile: QuoteStatus, text: str, *, ticker_symbol: str | None,
    order_book: bool, quote_api_matched: bool,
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
    if value != profile.status_ok:
        decision = classify_quote_body_error(broker, root)
        return (decision.error_cls(decision.reason, delivery=received, stage="quote"),
                decision.drop_token)
    if ticker_symbol is not None and broker in ("kis", "kiwoom"):
        if broker == "kis":
            output = root.get("output")
            if type(output) is not dict:
                return None  # The native decoder rejects a missing or malformed block.
            echo = output.get("stck_shrn_iscd")
        else:
            echo = root.get("stk_cd")
        if type(echo) is not str or echo != ticker_symbol:
            return (ResponseSchemaError("quote_symbol_unverified", delivery=received,
                                        stage="quote"), False)
    if broker == "kiwoom" and quote_api_matched is True:
        # The field tables allow signed text but do not define its meaning.
        # Check the entire source depth, including levels beyond the output cap.
        fields: tuple[str, ...]
        if ticker_symbol is not None:
            fields = _KIWOOM_TICKER_PRICES
        elif order_book:
            fields = _KIWOOM_BOOK_PRICES
        else:
            return None
        for field in fields:
            price = root.get(field)
            if (type(price) is str and price.startswith(("+", "-"))
                    and _SIGNED_PRICE.fullmatch(price)):
                reason = "quote_signed_zero" if _SIGNED_ZERO.fullmatch(price) else "quote_signed_price"
                return (ResponseSchemaError(reason, delivery=received, stage="quote",
                                            detail=f"{field}: InvalidPrice"), False)
    return None
