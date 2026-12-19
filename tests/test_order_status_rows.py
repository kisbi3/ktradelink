"""Synthetic scalar projections, never raw account or order payloads."""

from dataclasses import replace
from uuid import UUID

import pytest

from ktradelink.errors import InvalidParameter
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
