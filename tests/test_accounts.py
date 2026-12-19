"""Handwritten fragments only. No identifiers, secrets, account access or transport."""

import copy
import socket
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal, localcontext

import pytest

import ktradelink as kt
from ktradelink.accounts import AccountPage, AccountSource, Holding, decode_account_page

KIS = AccountSource("kis", "paper", "VTTC8434R", "02")
BUY = AccountSource("kis", "paper", "VTTC8908R", "01", requested_symbol="005930")
KIWOOM = AccountSource("kiwoom", "paper", "kt00018", "1", requested_venue="KRX")
CASH = AccountSource("kiwoom", "paper", "kt00001", "2")
MARKER = "SYNTHETIC_PRIVATE_TEXT"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("an account projection attempted network access")
    monkeypatch.setattr(kt, "connect", fail)
    monkeypatch.setattr(socket, "socket", fail)


def balance(*rows):
    return {"rt_cd": "0", "output1": list(rows), "output2": [{"dnca_tot_amt": "0.00"}]}


def positions(*rows):
    return {"return_code": 0, "acnt_evlt_remn_indv_tot": list(rows)}


@pytest.mark.parametrize("env,code", [("paper", "VTTC8434R"), ("live", "TTTC8434R")])
def test_kis_preserves_zero_separate_rows_and_optional_fields(env, code):
    source = AccountSource("kis", env, code, "01")
    raw = balance({"pdno": "0101N0", "hldg_qty": "0"},
                  {"pdno": "0101N0", "hldg_qty": "5", "ord_psbl_qty": "0"})
    page = decode_account_page(source, raw)
    assert page.source == source
    assert page.holdings == (Holding("0101N0", 0, None),
                             Holding("0101N0", 5, 0))
    assert page.deposit.as_tuple() == Decimal("0.00").as_tuple()
    assert page.orderable_cash is page.orderable_amount is None
    raw["output1"].clear()
    assert len(page.holdings) == 2
    with pytest.raises(FrozenInstanceError):
        page.holdings = ()
    with pytest.raises(FrozenInstanceError):
        page.holdings[0].quantity = 2
    assert not hasattr(page, "__dict__") and not hasattr(page.holdings[0], "__dict__")
    assert "0101N0" not in repr(page.holdings[0]) + repr(page)


def test_explicit_empty_list_does_not_mean_a_complete_account():
    assert decode_account_page(KIS, balance()).holdings == ()
    assert decode_account_page(KIWOOM, positions()).holdings == ()
    page = decode_account_page(KIS, dict(balance(), output2=[{"tot_evlu_amt": "77"}]))
    assert page.deposit is None


@pytest.mark.parametrize("source,make_page,symbol,amount,available", [
    (KIS, balance, {"pdno": "005930"}, "hldg_qty", "ord_psbl_qty"),
    (KIWOOM, positions, {"stk_cd": "A005930"}, "rmnd_qty", "trde_able_qty"),
])
def test_late_bad_row_and_repeated_page_cannot_mutate_prior_projection(
    source, make_page, symbol, amount, available,
):
    first = symbol | {amount: "8", available: "3"}
    before = decode_account_page(source, make_page(first))
    changed = symbol | {amount: "5", available: "0"}
    with pytest.raises(kt.ResponseSchemaError):
        decode_account_page(source, make_page(changed, symbol | {amount: "1.5"}))
    after = decode_account_page(source, make_page(changed))
    repeated = decode_account_page(source, make_page(first))
    assert before == repeated and before != after
    assert (before.holdings[0].quantity, before.holdings[0].available_quantity) == (8, 3)
    assert (after.holdings[0].quantity, after.holdings[0].available_quantity) == (5, 0)
    # No page aggregation or attribution of this difference to a fill.
    assert len(before.holdings) == len(after.holdings) == 1


@pytest.mark.parametrize("env,code", [("paper", "VTTC8908R"), ("live", "TTTC8908R")])
def test_purchasing_power_keeps_distinct_fields_and_symbol_context(env, code):
    source = replace(BUY, environment=env, tr_id=code)
    page = decode_account_page(source, {
        "rt_cd": "0", "output": {"ord_psbl_cash": "0", "nrcvb_buy_amt": "1.20",
                                "max_buy_amt": "25"},
    })
    assert page.source.requested_symbol == "005930"
    assert page.orderable_cash == Decimal(0)
    assert page.non_receivable_buy_amount.as_tuple() == Decimal("1.20").as_tuple()
    assert page.deposit is page.holdings is page.orderable_amount is None


@pytest.mark.parametrize("env", ["paper", "live"])
def test_kiwoom_explicit_prefix_preserved(env):
    source = replace(KIWOOM, environment=env)
    row = {"stk_cd": "A005930", "rmnd_qty": "000000000000003", "trde_able_qty": "+00001"}
    raw = positions(row)
    raw.update({"next-key": MARKER, "return_msg": MARKER})
    page = decode_account_page(source, raw)
    assert page.source.requested_venue == "KRX"
    assert page.holdings == (Holding("A005930", 3, 1),)
    assert page.deposit is None
    assert MARKER not in repr(page)
    assert not hasattr(page, "info")


@pytest.mark.parametrize("env", ["paper", "live"])
def test_deposit_is_neither_an_estimate_field_nor_the_orderable_amount(env):
    amount = "-000012345678.0123400"
    data = {"return_code": 0, "entr": amount, "ord_alow_amt": "0000", "d2_entra": "123"}
    before = copy.deepcopy(data)
    with localcontext() as ctx:
        ctx.prec = 2
        page = decode_account_page(replace(CASH, environment=env), data)
    assert data == before and page.deposit.as_tuple() == Decimal(amount).as_tuple()
    assert page.orderable_amount == Decimal(0)
    assert page.holdings is page.orderable_cash is None
    assert amount not in repr(page)
    assert decode_account_page(CASH, {"return_code": 0, "entr": "0"}).orderable_amount is None


@pytest.mark.parametrize("broker", ["ls", "db", "toss", "meritz", "other"])
@pytest.mark.parametrize("env", ["paper", "live"])
def test_no_unevidenced_broker_fallback(broker, env):
    with pytest.raises(kt.UnsupportedCapability):
        AccountSource(broker, env, "kt00001", "2")


@pytest.mark.parametrize("source,changes", [
    (KIS, {"tr_id": "TTTC8434R"}), (BUY, {"environment": "live"}),
    (KIS, {"environment": "simulation"}), (KIS, {"query_type": "1"}),
    (KIWOOM, {"requested_venue": "NXT"}), (KIWOOM, {"requested_venue": None}),
    (CASH, {"requested_symbol": "005930"}), (BUY, {"requested_symbol": None}),
    (BUY, {"requested_symbol": "005930_NX"}), (BUY, {"query_type": "00"}),
    (KIS, {"requested_venue": "KRX"}), (CASH, {"query_type": True}),
])
def test_environment_tr_and_request_context_must_match(source, changes):
    with pytest.raises((kt.InvalidParameter, kt.UnsupportedCapability)):
        replace(source, **changes)


@pytest.mark.parametrize("key,value,error", [
    ("tr_id", MARKER, kt.UnsupportedCapability),
    ("environment", "live", kt.UnsupportedCapability),
    ("broker", "ls", kt.UnsupportedCapability),
    ("query_type", "00", kt.InvalidParameter),
    ("requested_symbol", None, kt.InvalidParameter),
    ("requested_venue", "KRX", kt.InvalidParameter),
])
def test_account_context_rechecked_at_both_page_boundaries(key, value, error):
    # Simulate invalid saved state that bypassed the frozen constructor.
    source = replace(BUY)
    object.__setattr__(source, key, value)
    with pytest.raises(error) as caught:
        decode_account_page(source, {"rt_cd": "0", "output": {"ord_psbl_cash": "0"}})
    assert MARKER not in repr(caught.value)
    with pytest.raises(error):
        AccountPage(source, orderable_cash=Decimal("0"))


def test_holdings_require_valid_quantities_even_when_supplied_separately():
    holding = Holding("A005930", 4, 1)
    object.__setattr__(holding, "quantity", False)
    with pytest.raises(kt.InvalidParameter):
        AccountPage(KIWOOM, holdings=(holding,))


def test_incomplete_value_objects_raise_sdk_errors():
    source = replace(KIWOOM)
    object.__delattr__(source, "requested_venue")
    with pytest.raises(kt.InvalidParameter):
        decode_account_page(source, positions())
    holding = Holding("005930", 0, None)
    object.__delattr__(holding, "available_quantity")
    with pytest.raises(kt.InvalidParameter):
        AccountPage(KIS, holdings=(holding,))


@pytest.mark.parametrize("source,body", [
    (KIS, {}), (KIWOOM, {}), (KIWOOM, {"return_code": False}),
    (KIWOOM, {"return_code": "0"}), (KIS, {"rt_cd": 0}),
    (KIS, dict(balance(), return_code=0)), (CASH, {"return_code": 0}),
    (BUY, {"rt_cd": "0", "output": {"max_buy_amt": "6"}}),
    (KIS, {"rt_cd": "0", "output1": []}), (KIS, dict(balance(), output2=[{}, {}])),
    (KIS, dict(balance(), output1=None)), (KIS, dict(balance(), output1=(1,))),
    (KIWOOM, {"return_code": 0}), (KIWOOM, positions(None)),
    (KIWOOM, positions({"stk_cd": "A005930", "rmnd_qty": "-1"})),
    (KIWOOM, positions({"stk_cd": "A005930", "rmnd_qty": "3", "trde_able_qty": None})),
    (KIS, balance({"pdno": "005930", "hldg_qty": "5"},
                  {"pdno": "000660", "hldg_qty": "4.0"})),
])
def test_bad_or_incomplete_envelope_never_produces_partial_result(source, body):
    with pytest.raises(kt.ResponseSchemaError):
        decode_account_page(source, body)


@pytest.mark.parametrize("env", ["paper", "live"])
def test_one_body_cannot_supply_two_different_queries(env):
    prefix = "V" if env == "paper" else "T"
    cases = [
        (replace(KIS, environment=env, tr_id=prefix + "TTC8434R"),
         replace(BUY, environment=env, tr_id=prefix + "TTC8908R"),
         dict(balance(), output={"ord_psbl_cash": "0"})),
        (replace(KIWOOM, environment=env), replace(CASH, environment=env),
         dict(positions(), entr="0")),
    ]
    for first, second, body in cases:
        before = copy.deepcopy(body)
        for source in (first, second):
            with pytest.raises(kt.ResponseSchemaError, match="ambiguous_account_fields"):
                decode_account_page(source, body)
        assert body == before


@pytest.mark.parametrize("source,body", [
    (KIS, dict(balance(), output=None)),
    (KIS, dict(balance(), entr=MARKER)),
    (BUY, {"rt_cd": "0", "output": {"nrcvb_buy_amt": "0"}, "output1": []}),
    (KIWOOM, dict(positions(), ord_alow_amt=None)),
    (CASH, {"return_code": 0, "ord_alow_amt": "0", "output2": []}),
    (CASH, {"return_code": 0, "entr": "0", "acnt_evlt_remn_indv_tot": None}),
    (KIS, dict(balance(), output2=[{"dnca_tot_amt": "0", "ord_psbl_cash": "9"}])),
    (BUY, {"rt_cd": "0", "output": {"ord_psbl_cash": "0", "entr": "0"}}),
    (KIS, balance({"pdno": "005930", "hldg_qty": "1"},
                  {"pdno": "000660", "hldg_qty": "2", "stk_cd": MARKER, "rmnd_qty": "3"})),
    (KIWOOM, positions({"stk_cd": "A005930", "rmnd_qty": "1", "ord_psbl_qty": "0"})),
    (KIWOOM, positions({"stk_cd": "A005930", "rmnd_qty": "1", "return_code": -1})),
    (KIS, balance({"pdno": "005930", "hldg_qty": "1", "dnca_tot_amt": "0"})),
])
def test_misplaced_account_fields_invalidate_the_whole_page(source, body):
    with pytest.raises(kt.ResponseSchemaError, match="ambiguous_account_fields") as error:
        decode_account_page(source, body)
    assert MARKER not in repr(error.value)
    assert error.value.__context__ is None and error.value.__cause__ is None


def test_unprojected_metadata_is_ignored_at_each_level():
    raw = balance({"pdno": "005930", "hldg_qty": "1", "extra": MARKER})
    raw["output2"][0]["extra"] = {"entr": MARKER}
    raw["extra"] = [{"output": MARKER}]
    assert decode_account_page(KIS, raw) == AccountPage(
        KIS, holdings=(Holding("005930", 1, None),), deposit=Decimal("0"),
    )


@pytest.mark.parametrize("source,body,error", [
    (KIS, dict(balance(), rt_cd="1", entr="0"), kt.BrokerRejected),
    (CASH, dict(positions(), return_code=-1, entr="0"), kt.BrokerRejected),
    (KIWOOM, dict(positions(), return_code=True, entr="0"), kt.ResponseSchemaError),
])
def test_status_checked_before_payload_fields(source, body, error):
    with pytest.raises(error) as caught:
        decode_account_page(source, body)
    assert "ambiguous_account_fields" not in str(caught.value)


@pytest.mark.parametrize("value", [None, "", True, 1.2, 0, "1e3", "NaN", "Infinity",
                                   " 1", "1 ", "１２", "1,000", "0"*33, "2.4.5", MARKER])
def test_bad_amount_never_coerced_or_echoed(value):
    with pytest.raises(kt.ResponseSchemaError) as error:
        decode_account_page(CASH, {"return_code": 0, "entr": value, "ord_alow_amt": "0"})
    assert MARKER not in repr(error.value) and error.value.__context__ is None


@pytest.mark.parametrize("symbol", ["005930", "J005930", "Q005930", "A0101N0", "A005930_NX",
                                    "A００５９３０", " A005930", MARKER, None])
def test_no_prefix_guess_or_suffix_rewrite(symbol):
    with pytest.raises(kt.ResponseSchemaError):
        decode_account_page(KIWOOM, positions({"stk_cd": symbol, "rmnd_qty": "3"}))


@pytest.mark.parametrize("source,data", [
    (KIS, dict(balance(), rt_cd="1", msg1=MARKER)),
    (CASH, {"return_code": -1, "return_msg": MARKER, "entr": "77"}),
])
def test_broker_refusal_has_no_raw_data(source, data):
    with pytest.raises(kt.BrokerRejected) as error:
        decode_account_page(source, data)
    assert MARKER not in repr(error.value)
    assert error.value.__context__ is None and error.value.__cause__ is None


def test_invalid_public_value_objects_rejected():
    with pytest.raises(kt.InvalidParameter):
        Holding("A000660_NX", 1, None)
    with pytest.raises(kt.InvalidParameter):
        Holding("005930", True, None)
    with pytest.raises(kt.InvalidParameter):
        AccountPage(CASH, deposit=Decimal("NaN"))
    with pytest.raises(kt.InvalidParameter):
        AccountPage(KIS, holdings=(Holding("A005930", 4, 1),))
    with pytest.raises(kt.InvalidParameter):
        AccountPage(CASH, deposit=Decimal(4), orderable_cash=Decimal(4))
