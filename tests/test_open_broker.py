"""Declared connections with synthetic key files. Nothing here reaches a network."""

import subprocess
import sys
import traceback
import uuid
from pathlib import Path

import pytest

import ktradelink as kt
from ktradelink.diagnostics import diagnose, recovery_hint
from tests.test_meritz_wire import DEVICE


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def reject(*args, **kwargs):
        pytest.fail("unexpected network or device lookup")
    monkeypatch.setattr("http.client.HTTPSConnection", reject)
    monkeypatch.setattr(uuid, "getnode", reject)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)


def keys(folder, account="555501234", mark=""):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{account}_appkey.txt").write_text(f"{mark}KEY\n", encoding="utf-8")
    (folder / f"{account}_secretkey.txt").write_text(f"{mark}SECRET\n", encoding="utf-8")


def pair(credentials):
    return credentials._pair.client_key, credentials._pair.client_secret


@pytest.fixture
def home(tmp_path):
    return tmp_path / ".ktradelink"


@pytest.fixture
def device(monkeypatch):
    monkeypatch.setattr(uuid, "getnode", lambda: int(DEVICE, 16))


@pytest.mark.parametrize("args", [(), ("kiwoom",)])
@pytest.mark.parametrize("call", [kt.open_broker, kt.load_credentials])
def test_environment_has_no_default(home, call, args):
    keys(home / "kiwoom-paper")
    with pytest.raises(TypeError, match="environment"):
        call(*args)


@pytest.mark.parametrize("environment", ["paper", "live"])
def test_each_environment_reads_only_its_own_folder(home, environment):
    other = {"paper": "live", "live": "paper"}[environment]
    keys(home / f"kiwoom-{other}", mark="WRONG")
    with pytest.raises(kt.InvalidParameter, match="key_folder_unavailable"):
        kt.open_broker("kiwoom", environment)
    keys(home / f"kiwoom-{environment}", mark=environment)
    assert pair(kt.load_credentials("kiwoom", environment)) == (f"{environment}KEY", f"{environment}SECRET")
    with kt.open_broker("kiwoom", environment) as broker:
        assert (broker.broker, broker.environment, broker.network_enabled) == (
            "kiwoom", environment, True)
    assert broker.closed


def test_changing_only_the_environment_never_opens_live_orders(home):
    keys(home / "kiwoom-live")
    keys(home / "kiwoom-paper")
    flags = {"allow_account": True, "allow_orders": True}
    kt.open_broker("kiwoom", "paper", **flags).close()
    with pytest.raises(kt.InvalidParameter, match="live_orders_not_acknowledged"):
        kt.open_broker("kiwoom", "live", **flags)
    flags["allow_live_orders"] = True
    kt.open_broker("kiwoom", "live", **flags).close()
    with pytest.raises(kt.InvalidParameter, match="live_orders_opt_in_without_live_orders"):
        kt.open_broker("kiwoom", "paper", **flags)


def test_account_and_orders_stay_separate_opt_ins(home):
    keys(home / "kiwoom-paper")
    with kt.open_broker("kiwoom", "paper") as broker:
        with pytest.raises(kt.KTradeLinkError, match="account_access_not_enabled"):
            broker.fetch_balance()
    with kt.open_broker("kiwoom", "paper", allow_account=True) as broker:
        with pytest.raises(kt.KTradeLinkError, match="order_access_not_enabled"):
            broker.create_order("005930", "buy", 1, order_type="market")
    with pytest.raises(kt.InvalidParameter, match="orders_require_account_access"):
        kt.open_broker("kiwoom", "paper", allow_orders=True)


def test_meritz_live_only_with_this_computers_address(home, device):
    keys(home / "meritz-live")
    assert kt.load_credentials("meritz", "live")._pair.meritz_mac_address == DEVICE
    with kt.open_broker("meritz", "live", allow_account=True, meritz_client_name="my-app/1.0") as broker:
        assert broker.environment == "live"
    with pytest.raises(kt.UnsupportedCapability, match="order_route_not_enabled"):
        kt.open_broker("meritz", "live", allow_account=True, allow_orders=True)
    with pytest.raises(kt.UnsupportedCapability, match="broker_or_environment_not_enabled"):
        kt.open_broker("meritz", "paper")


def test_meritz_short_folder_is_accepted_unless_both_exist(home, device):
    keys(home / "meritz")
    assert pair(kt.load_credentials("meritz", "live")) == ("KEY", "SECRET")
    keys(home / "meritz-live", mark="OTHER")
    with pytest.raises(kt.InvalidParameter, match="key_folder_ambiguous"):
        kt.load_credentials("meritz", "live")
    keys(home / "kiwoom")
    with pytest.raises(kt.InvalidParameter, match="key_folder_unavailable"):
        kt.load_credentials("kiwoom", "paper")


def test_an_invented_address_is_refused(home, monkeypatch):
    keys(home / "meritz")
    monkeypatch.setattr(uuid, "getnode", lambda: 1 << 40)
    with pytest.raises(kt.UnsupportedCapability, match="meritz_device_not_found"):
        kt.open_broker("meritz", "live")


def test_account_ending_selects_one_account(home):
    for account, mark in (("555501234", "A"), ("5555-0999-9", "B"), ("777701234", "C")):
        keys(home / "kiwoom-paper", account, mark)
    read = kt.load_credentials
    assert pair(read("kiwoom", "paper", account="501234")) == ("AKEY", "ASECRET")
    assert pair(read("kiwoom", "paper", account="09999")) == ("BKEY", "BSECRET")
    for ending in ("", "1234", "0000"):
        with pytest.raises(kt.InvalidParameter, match="key_account_not_selected"):
            read("kiwoom", "paper", account=ending)


def test_key_dir_names_another_folder(tmp_path):
    keys(tmp_path / "elsewhere")
    for folder in (tmp_path / "elsewhere", str(tmp_path / "elsewhere")):
        assert pair(kt.load_credentials("kiwoom", "paper", key_dir=folder)) == ("KEY", "SECRET")


@pytest.mark.parametrize("change,reason", [
    ({"broker": "unknown"}, "unknown_broker"), ({"environment": "PAPER"}, "unknown_environment"),
    ({"environment": None}, "unknown_environment"), ({"account": 1234}, "invalid_account_ending"),
    ({"account": "x1234"}, "invalid_account_ending"), ({"account": "1234\n"}, "invalid_account_ending"),
    ({"key_dir": ""}, "invalid_key_folder"), ({"key_dir": 1}, "invalid_key_folder"),
    ({"key_dir": "bad\0name"}, "key_f"), ({"meritz_client_name": "a"}, "client_name_only_for_meritz"),
])
def test_invalid_declarations(home, change, reason):
    keys(home / "kiwoom-paper")
    args = {"broker": "kiwoom", "environment": "paper"} | change
    with pytest.raises(kt.InvalidParameter, match=reason):
        kt.open_broker(**args)


def test_misspelled_or_repeated_options_fail(home):
    keys(home / "kiwoom-paper")
    for option in ({"allow_acount": True}, {"allow_network": False}, {"credentials": None}):
        with pytest.raises(TypeError):
            kt.open_broker("kiwoom", "paper", **option)


def _drop(kind):
    return lambda folder: (folder / f"555501234_{kind}.txt").unlink()


def _write(kind, data):
    return lambda folder: (folder / f"555501234_{kind}.txt").write_bytes(data)


@pytest.mark.parametrize("change,reason", [
    (_drop("appkey"), "key_pair_missing"), (_drop("secretkey"), "key_pair_missing"),
    (_write("appkey", b""), "key_file_unreadable"), (_write("secretkey", b"two words"), "key_file_unreadable"),
    (_write("secretkey", b"K" * 4097), "key_file_unreadable"), (_write("appkey", b"K" * 9000), "key_file_unreadable"),
    (_write("appkey", b"\xffKEY"), "key_file_unreadable"),
])
def test_refusal_names_no_path_or_account(home, change, reason):
    keys(home / "kiwoom-paper")
    change(home / "kiwoom-paper")
    with pytest.raises(kt.InvalidParameter) as refused:
        kt.open_broker("kiwoom", "paper", account="1234")
    error = refused.value
    assert error.reason == reason and error.__cause__ is error.__context__ is None
    assert recovery_hint(diagnose(error)) == "check_key_files"
    shown = "".join(traceback.format_exception(error)) + repr(vars(error))
    assert "555501234" not in shown and str(home) not in shown


def test_bom_and_line_ending_are_accepted(home):
    keys(home / "kiwoom-paper")
    _write("appkey", b"\xef\xbb\xbfKEY\r\n")(home / "kiwoom-paper")
    assert pair(kt.load_credentials("kiwoom", "paper")) == ("KEY", "SECRET")


def test_import_and_connect_read_no_file_and_no_address(home, monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("unexpected file access")
    monkeypatch.setattr(Path, "iterdir", reject)
    kt.connect("kiwoom", environment="paper", credentials=kt.Credentials("K", "S")).close()
    code = ("import uuid, pathlib\n"
            "def no(*a, **k): raise SystemExit('lookup')\n"
            "uuid.getnode = no; pathlib.Path.home = no\nimport ktradelink")
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
