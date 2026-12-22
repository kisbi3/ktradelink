"""Synthetic scalar projections, never raw account or order payloads."""

from dataclasses import replace
from uuid import UUID

import pytest

from ktradelink.errors import InvalidParameter, InvalidSymbol, InvalidVenue
from ktradelink.orders import OrderRef, OrderStatus, kis_daily_report, kiwoom_unfilled_report

KIS = OrderRef(broker="kis", environment="paper", venue="KRX", symbol="005930", local_id=UUID(int=1))
KIWOOM = replace(KIS, broker="kiwoom")
KIS_ROW = dict(ref=KIS, rt_cd="0", pdno="005930", ord_qty="0005", tot_ccld_qty="2", rmn_qty="0")
KIWOOM_ROW = dict(ref=KIWOOM, return_code=0, stk_cd="005930", stex_tp="1", ord_stt="접수",
                  ord_qty="5", oso_qty="2")


def test_query_success_and_zero_remaining_are_not_final_order_status():
    report = kis_daily_report(**KIS_ROW)
    assert report.ref is KIS and report.status is OrderStatus.UNKNOWN
    assert (report.ordered, report.cumulative_filled, report.remaining) == (5, 2, 0)
    missing = kis_daily_report(**dict(KIS_ROW, rmn_qty=None, tot_ccld_qty="0"))
    assert missing.remaining is None and missing.cumulative_filled == 0
    assert missing.status is OrderStatus.UNKNOWN


@pytest.mark.parametrize("filled,left", [("2", "3"), ("2", None), (None, "0"), ("5", "0")])
def test_kis_quantity_patterns_do_not_create_amend_cancel_or_fill_status(filled, left):
    report = kis_daily_report(**dict(KIS_ROW, rmn_qty=left, tot_ccld_qty=filled))
    assert report.status is OrderStatus.UNKNOWN
    assert report.cumulative_filled == (None if filled is None else int(filled))
    assert report.remaining == (None if left is None else int(left))


def test_receipt_does_not_infer_any_fills():
    report = kiwoom_unfilled_report(**KIWOOM_ROW)
    assert report.ref is KIWOOM and report.status is OrderStatus.RECEIVED
    assert (report.ordered, report.cumulative_filled, report.remaining) == (5, None, 2)
    nxt = replace(KIWOOM, environment="live", venue="NXT")
    assert kiwoom_unfilled_report(**dict(KIWOOM_ROW, ref=nxt, stex_tp="2")).ref == nxt


@pytest.mark.parametrize("status", [None, "", "UNKNOWN_PRIVATE_TEXT", " 접수", "체결"])
def test_unproven_label_is_unknown_and_not_retained(status):
    report = kiwoom_unfilled_report(**dict(KIWOOM_ROW, ord_stt=status, oso_qty="0"))
    assert report.status is OrderStatus.UNKNOWN and report.cumulative_filled is None
    assert "UNKNOWN_PRIVATE_TEXT" not in repr(report)


@pytest.mark.parametrize("field", ["ord_qty", "tot_ccld_qty", "rmn_qty"])
@pytest.mark.parametrize("bad", [True, 1, 1.5, "", "-0", " 1", "１", "1.0", "0"*21, "PRIVATE_TEXT"])
def test_invalid_shares_and_redacted_errors(field, bad):
    with pytest.raises(InvalidParameter) as caught:
        kis_daily_report(**dict(KIS_ROW, **{field: bad}))
    assert "PRIVATE_TEXT" not in repr(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize("invalid", [
    {"ref": KIWOOM}, {"pdno": "A005930"}, {"pdno": "000660"}, {"rt_cd": 0},
    {"rt_cd": "1"}, {"rt_cd": None}, {"rmn_qty": "4"},
])
def test_kis_mismatch_or_no_confirmed_envelope(invalid):
    with pytest.raises(InvalidParameter):
        kis_daily_report(**dict(KIS_ROW, **invalid))


@pytest.mark.parametrize("invalid", [
    {"ref": KIS}, {"stk_cd": "000660"}, {"stex_tp": "0"}, {"stex_tp": "2"},
    {"stex_tp": 1}, {"return_code": "0"}, {"return_code": False}, {"return_code": None},
    {"return_code": 1}, {"ord_stt": False}, {"oso_qty": "6"},
])
def test_kiwoom_mismatch_or_no_confirmed_envelope(invalid):
    with pytest.raises(InvalidParameter):
        kiwoom_unfilled_report(**dict(KIWOOM_ROW, **invalid))


@pytest.mark.parametrize("project,row", [
    (kis_daily_report, KIS_ROW), (kiwoom_unfilled_report, KIWOOM_ROW),
])
@pytest.mark.parametrize("field,value,error", [
    ("environment", "demo", InvalidParameter),
    ("local_id", UUID(int=0), InvalidParameter),
    ("venue", "PRIVATE_TEXT", InvalidVenue),
    ("venue", [], InvalidVenue),
    ("venue", "NXT", InvalidVenue),
])
def test_projection_rechecks_context_before_using_reference(project, row, field, value, error):
    ref = replace(row["ref"])
    object.__setattr__(ref, field, value)
    with pytest.raises(error) as caught:
        project(**dict(row, ref=ref))
    assert "PRIVATE_TEXT" not in repr(caught.value)
    assert caught.value.__context__ is None and caught.value.__cause__ is None


def test_kiwoom_matching_fields_do_not_override_symbol_policy():
    ref = replace(KIWOOM)
    object.__setattr__(ref, "symbol", "0101N0")
    # ADR 0036 enabled letters for Kiwoom. The rest of the symbol policy still applies.
    assert kiwoom_unfilled_report(**dict(KIWOOM_ROW, ref=ref, stk_cd=ref.symbol)).ref is ref
    object.__setattr__(ref, "symbol", "A005930")
    with pytest.raises(InvalidSymbol):
        kiwoom_unfilled_report(**dict(KIWOOM_ROW, ref=ref, stk_cd=ref.symbol))


def test_missing_broker_is_rejected_before_reading_report_fields():
    ref = replace(KIS)
    object.__delattr__(ref, "broker")
    with pytest.raises(InvalidParameter, match="wrong_order_report_broker"):
        kis_daily_report(**dict(KIS_ROW, ref=ref, rt_cd="1"))
