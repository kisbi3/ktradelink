"""Run every Python example in the Korean user guide against fake HTTPS."""

import datetime as clock
import http.client
import json
import re
import time
import traceback
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import ktradelink as kt
from ktradelink._krx_calendar import known_closure
from tests.test_account_reads import CASH, ROW, holdings
from tests.test_kiwoom_bundle import BAR, CHANGED, FILL, LISTED, OK, OPEN
from tests.test_meritz_client import QUOTE, book_payload
from tests.test_meritz_reads import BAR as READ_BAR
from tests.test_meritz_reads import DATA as READ_DATA
from tests.test_meritz_reads import answer
from tests.test_meritz_wire import DEVICE
from tests.test_meritz_wire import TOKEN as TOKEN_BODY
from tests.test_public_fetch_order_book import payload
from tests.test_public_fetch_ticker import QUOTE_BODIES, body, connection, serve
from tests.test_trades import TRADE
from tests.test_us_equity import QUOTE as US_QUOTE
from tests.test_us_equity import bars as us_bars
from tests.test_us_equity import book as us_book
from tests.test_us_equity_meritz import BAR as MERITZ_US_BAR
from tests.test_us_equity_meritz import DATA as MERITZ_US
from tests.test_us_equity_meritz import book as meritz_us_book
from tests.test_us_orders import ACCEPTED as US_ACCEPTED
from tests.test_us_orders import CASH as US_CASH
from tests.test_us_orders import ROW as US_ROW

GUIDE = Path(__file__).resolve().parents[1] / "docs/usage/guide.ko.md"
BLOCKS = re.findall(r"^```python\n(.*?)^```$", GUIDE.read_text(encoding="utf-8"),
                    re.MULTILINE | re.DOTALL)
MINE = {**OPEN, "stk_cd": "A005930", "ord_qty": "1", "oso_qty": "1",
        "ord_pric": "+000070000"}
US_MINE = {**US_ROW, "stk_cd": "NVDA", "ord_qty": "000000000001", "cntr_qty": "0",
           "ord_remnq": "000000000001", "ord_uv": "94.2900"}
KST = clock.timezone(clock.timedelta(hours=9))
NOW = clock.datetime(2026, 12, 22, 10, tzinfo=KST)
SECRETS = ("GUIDEKEY", "GUIDESECRET", "GUIDETOKEN", "555501234", "555509999", "kiwoom-paper")
PAIR = {"appkey": "GUIDEKEY", "secretkey": "GUIDESECRET"}


class FixedDatetime(clock.datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def _daily(base):
    day = clock.date(int(base[:4]), int(base[4:6]), int(base[6:]))
    rows = []
    while len(rows) < 60:
        if not known_closure(day):
            price = str(1000 - len(rows))  # Rising toward the newest bar.
            rows.append({"dt": f"{day:%Y%m%d}", "open_pric": price, "high_pric": price,
                         "low_pric": price, "cur_prc": price, "trde_qty": "7"})
        day -= clock.timedelta(days=1)
    return {"return_code": 0, "stk_cd": "005930", "result_list": rows}


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    pytest.importorskip("_ktradelink_native")
    calls = []
    open_rows, us_rows = [MINE], [US_MINE]
    server = {"host": "mockapi.kiwoom.com"}

    def connect(host, **_options):
        assert host == server["host"]
        conn = MagicMock()

        def request(_method, _path, body=None, headers=None):
            headers = {key.lower(): value for key, value in headers.items()}
            sent = json.loads(body)
            api = headers.get("api-id", "au10001")
            calls.append((api, sent.get("stk_cd")))
            if api == "au10001":
                assert {name: sent[name] for name in PAIR} == PAIR
            data = {
                "au10001": lambda: {"token": "GUIDETOKEN", "token_type": "Bearer",
                                    "return_code": 0, "expires_dt": "20261223100000"},
                "ka10001": lambda: {**QUOTE_BODIES["kiwoom"], "stk_cd": sent["stk_cd"]},
                "ka10004": lambda: payload("kiwoom"),
                "ka11081": lambda: _daily(sent["base_dt"]),
                "kt00001": lambda: CASH,
                "kt00018": lambda: holdings(ROW),
                "ka10080": lambda: {**OK, "stk_cd": "005930", "stk_min_pole_chart_qry": [BAR]},
                "ka10099": lambda: {**OK, "list": [LISTED]},
                "ka10084": lambda: {**OK, "tdy_pred_cntr": [TRADE]},
                "usa10098": lambda: {**OK, "list": [{"stk_cd": sent["stk_cd"], "stex_tp": "ND"}]},
                "usa20100": lambda: US_QUOTE,
                "usa20101": us_book,
                "usa06012": lambda: us_bars("20261218", "20261217"),
                "ust21110": lambda: {**OK, "result_list": [US_CASH]},
                "ust20000": lambda: US_ACCEPTED,
                "ust20003": lambda: US_ACCEPTED,
                "ust21050": lambda: {**OK, "result_list": us_rows},
                "kt10000": lambda: {**OK, "ord_no": OPEN["ord_no"]},
                "kt10003": lambda: CHANGED,
                "ka10075": lambda: {**OK, "oso": open_rows},
                "ka10076": lambda: {**OK, "cntr": [{**FILL, "ord_no": OPEN["ord_no"]}] if open_rows else []},
            }[api]()
            response = conn.getresponse.return_value
            response.status, response.length = 200, None
            response.read.return_value = json.dumps(data).encode()
            response.getheader.side_effect = {"api-id": api}.get

        conn.request.side_effect = request
        return conn

    keys = tmp_path / "home/.ktradelink/kiwoom-paper"
    keys.mkdir(parents=True)
    for account, mark in (("555501234", ""), ("555509999", "OTHER")):
        (keys / f"{account}_appkey.txt").write_text(f"{mark}GUIDEKEY\n", encoding="utf-8")
        (keys / f"{account}_secretkey.txt").write_text(f"{mark}GUIDESECRET\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(http.client, "HTTPSConnection", connect)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms",
                        lambda: int(NOW.timestamp() * 1000))
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("guide", 0))
    monkeypatch.setattr(clock, "datetime", FixedDatetime)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    def execute(index, ending="1234"):
        source = BLOCKS[index].replace('"1234"', repr(ending))
        shown = ""
        try:
            exec(compile(source, f"guide block {index}", "exec"), {"__name__": "__main__"})
        except kt.InvalidParameter as stop:
            shown = "".join(traceback.format_exception(stop))
            assert stop.reason.startswith("key_") or stop.reason == "invalid_account_ending"
            assert stop.__cause__ is stop.__context__ is None
        output = capsys.readouterr()
        assert not any(secret in text for secret in SECRETS
                       for text in (output.out, output.err, shown))
        return output.out.splitlines(), calls, bool(shown)

    execute.keys = keys
    execute.server = server
    execute.open_rows, execute.us_rows = open_rows, us_rows
    return execute


TOKEN = ("au10001", None)
CHECK = "증권사 화면에서 확인하세요."


@pytest.mark.parametrize("rows,said", [
    ([MINE, MINE], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "io_tp_nm": "-매도"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "io_tp_nm": "+-매수"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "ord_qty": "5"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "ord_pric": "-000000900"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "ord_pric": "0"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "io_tp_nm": "+매수취소"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "oso_qty": "3"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([{**MINE, "oso_qty": "0"}], f"미체결 내용이 주문과 다릅니다. {CHECK}"),
    ([], f"미체결에도 체결에도 없습니다. {CHECK}"),
])
def test_order_example_never_cancels_on_doubt(run, rows, said):
    run.open_rows[:] = rows
    output, calls, stopped = run(9)
    assert not stopped and said in output
    assert [api for api, _ in calls] == ["au10001", "ka10004", "kt10000", "ka10075", "ka10076"]


@pytest.mark.parametrize("row", [MINE, {**MINE, "ord_qty": "", "ord_pric": ""}])
def test_order_example_cancels_a_matching_order_once(run, row):
    run.open_rows[:] = [row]
    output, calls, stopped = run(9)
    assert not stopped and "취소 접수 1 주" in output
    assert [api for api, _ in calls].count("kt10003") == 1


def test_order_example_stops_at_another_symbol(run):
    run.open_rows[:] = [{**MINE, "stk_cd": "0101N0"}]
    with pytest.raises(kt.ResponseSchemaError, match="SymbolMismatch"):
        run(9)


def test_guide_has_only_the_tested_examples():
    assert len(BLOCKS) == 17


def test_real_time_example(run, monkeypatch):
    from tests.test_stream import K_TRADE, Server, k_book, real
    server = Server(monkeypatch, [real("0B", K_TRADE), real("0D", k_book()), ("close", 1006)],
                    [real("0B", {**K_TRADE, "15": "+9"}) for _ in range(17)])
    lines, calls, _ = run(15)
    assert lines[:3] == ["체결 005930 17:20:24 181300 3", "호가 005930 100 101", "빠진 구간 connection_lost 0"]
    assert lines[3:] == ["체결 005930 17:20:24 181300 9"] * 17
    assert calls == [TOKEN, ("ka10001", "005930"), ("ka10001", "000660")]
    assert all(link.closed.is_set() for link in server.links[1:])


def test_real_time_example_of_both_markets(run, monkeypatch):
    from tests.test_stream import K_TRADE, Server, real
    server = Server(monkeypatch, [real("0B", {**K_TRADE, "9081": "KRX"}, "005930_AL"),
                                  real("0B", {**K_TRADE, "9081": "NXT"}, "005930_AL")] * 10)
    lines, calls, _ = run(16)
    assert lines == ["KRX 17:20:24 181300 3", "NXT 17:20:24 181300 3"] * 10
    assert calls == [TOKEN, ("ka10001", "005930_AL")]
    assert '"005930_AL"' in server.links[0].sent[1]


def test_live_balance_example_uses_only_the_live_folder_and_server(run):
    run.server["host"] = "api.kiwoom.com"
    assert run(12)[1:] == ([], True)
    run.keys.rename(run.keys.with_name("kiwoom-live"))
    output, calls, stopped = run(12)
    assert [api for api, _symbol in calls] == ["au10001", "kt00001", "kt00018"]
    assert len(output) == 2 and not stopped


def test_declaring_a_broker_sends_nothing(run):
    assert run(0) == (["kiwoom paper"], [], False)


def test_us_example(run):
    output, calls, stopped = run(13)
    assert not stopped
    assert output == ["201.4700 USD", "101.5000 99.2500", "2026-12-17 201.3612 431663", "2026-12-18 201.3612 431663"]
    assert calls == [TOKEN, ("usa10098", "NVDA"), ("usa20100", "NVDA"), ("usa20101", "NVDA"), ("usa06012", "NVDA")]


US_ORDER = [TOKEN, ("ust21110", None), ("usa10098", "NVDA"), ("usa20101", "NVDA"), ("ust20000", "NVDA"),
            ("ust21050", "")]


def test_us_order_example_cancels_its_own_order_once(run):
    output, calls, stopped = run(14)
    assert not stopped and calls == [*US_ORDER, ("ust20003", "NVDA")]
    assert output == ["주문가능 1200.11 USD", "접수 000000282", "취소 접수"]


@pytest.mark.parametrize("rows", [
    [], [US_MINE, US_MINE], *([{**US_MINE, **change}] for change in (
        {"stk_cd": "KO"}, {"slby_tp": "1"}, {"ord_qty": "2"}, {"ord_uv": "94.3"}, {"ord_remnq": "0"},
        {"ord_no": "000000283"}))])
def test_us_order_example_never_cancels_on_doubt(run, rows):
    run.us_rows[:] = rows
    output, calls, stopped = run(14)
    assert not stopped and calls == US_ORDER
    assert output[-1] == "미체결 내용을 증권사 화면에서 확인하세요."


MERITZ = {"555501234_appkey.txt": "TEST_KEY\n", "555501234_secretkey.txt": "TEST_SECRET\n"}


def _meritz(monkeypatch, tmp_path, files, *answers, node=int(DEVICE, 16), change=None, block=10):
    folder = tmp_path / ".ktradelink/meritz-live"
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    if change:
        change(folder)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(uuid, "getnode", lambda: node)
    factory = serve(monkeypatch, *answers)
    exec(compile(BLOCKS[block], f"guide block {block}", "exec"), {"__name__": "__main__"})
    return factory


def test_meritz_example_reads_once_each(monkeypatch, tmp_path, capsys):
    pytest.importorskip("_ktradelink_native")
    quote, book = connection(data=body(QUOTE)), connection(data=body(book_payload()))
    factory = _meritz(monkeypatch, tmp_path, MERITZ, connection(data=body(TOKEN_BODY)), quote, book)
    assert capsys.readouterr().out.splitlines() == [
        "현재가 71000 시가 None 고가 None 저가 None", "매도 71100 매수 70900"]
    assert quote.request.call_args.kwargs["headers"]["mac_address"] == DEVICE
    assert [call.args for call in factory.call_args_list] == [("openapi.imeritz.com",)] * 3


def test_meritz_daily_and_account_example(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(clock, "datetime", FixedDatetime)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("guide", 0))
    days = [f"202612{day}" for day in (21, 18, 17, 16, 15)]
    payloads = (answer([{**READ_BAR, "date": day} for day in days]), *READ_DATA.values())
    factory = _meritz(monkeypatch, tmp_path, MERITZ, connection(data=body(TOKEN_BODY)),
                      *(connection(data=body(data)) for data in payloads), block=11)
    lines = capsys.readouterr().out.splitlines()
    assert [line[:10] for line in lines[:5]] == [
        "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]
    assert lines[5:] == ["예수금 17534 D+2 12550", "주문가능 85341 출금가능 0",
                         "005930 가상전자 3 주", "  매입가 1000.50 평가손익 -310"]
    assert factory.call_count == 4


def test_us_example_also_runs_on_meritz(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(clock, "datetime", FixedDatetime)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("guide", 0))
    call = 'kt.open_broker("kiwoom", "paper", account="1234")'
    assert BLOCKS[13].count(call) == 1 and 'kt.open_broker("meritz", "live")' in GUIDE.read_text(encoding="utf-8")
    monkeypatch.setattr(f"{__name__}.BLOCKS",
                        [block.replace(call, 'kt.open_broker("meritz", "live")') for block in BLOCKS])
    bars = [{**MERITZ_US_BAR, "date": day} for day in ("20261218", "20261217", "20261127")]
    _meritz(monkeypatch, tmp_path, MERITZ, connection(data=body(TOKEN_BODY)),
            *(connection(data=body(answer(data))) for data in ({**MERITZ_US}, {**MERITZ_US}, meritz_us_book(), bars)), block=13)
    assert capsys.readouterr().out.splitlines() == [
        "201.4700 USD", "101.5000 99.2500", "2026-12-17 201.0000 5", "2026-12-18 201.0000 5"]


def test_meritz_example_shows_the_code_and_stops(monkeypatch, tmp_path, capsys):
    pytest.importorskip("_ktradelink_native")
    refusal = {"rsp_cd": "IGW50024", "rsp_msg": "PRIVATE", "rsp_sub_msg": "PRIVATE"}
    factory = _meritz(monkeypatch, tmp_path, MERITZ, connection(data=body(TOKEN_BODY)),
                      connection(500, body(refusal)))
    assert capsys.readouterr().out == "실패 quote broker_request_rejected rsp_cd: IGW50024\n"
    assert factory.call_count == 2


@pytest.mark.parametrize("change", [
    {"555501234_appkey.txt": None}, {"555501234_secretkey.txt": None}, {"555501234_appkey.txt": ""},
    {"555501234_appkey.txt": "K" * 4097}, {"555501234_secretkey.txt": "K" * 4097},
    {"555509999_appkey.txt": "OTHER"}, {"555509999_secretkey.txt": "OTHER"},
    {"555501234_secretkey.txt": None, "555509999_secretkey.txt": "OTHER"},
    *({**dict.fromkeys(MERITZ), f"{name}_appkey.txt": "K", f"{name}_secretkey.txt": "S"}
      for name in ("", "backup", "-", "live1234")),
])
def test_meritz_example_stops_without_keys(monkeypatch, tmp_path, change):
    files = {name: text for name, text in (MERITZ | change).items() if text is not None}
    with pytest.raises(kt.InvalidParameter, match="key_") as stopped:
        _meritz(monkeypatch, tmp_path, files)
    assert stopped.value.__cause__ is stopped.value.__context__ is None


@pytest.mark.parametrize("make", [Path.hardlink_to, Path.symlink_to])
@pytest.mark.parametrize("kind", ["appkey", "secretkey"])
def test_meritz_example_never_reads_a_linked_key(monkeypatch, tmp_path, kind, make):
    def link(folder):
        target, other = folder / f"555501234_{kind}.txt", tmp_path / "other.txt"
        target.replace(other)
        try:
            make(target, other)
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:  # Symlink privilege not held.
                raise
            pytest.skip("symlink privilege unavailable")
    with pytest.raises(kt.InvalidParameter, match="key_file_unsafe"):
        _meritz(monkeypatch, tmp_path, MERITZ, change=link)


def test_meritz_example_never_sends_an_invented_device(monkeypatch, tmp_path):
    with pytest.raises(kt.UnsupportedCapability, match="meritz_device_not_found"):
        _meritz(monkeypatch, tmp_path, MERITZ, node=1 << 40)


@pytest.mark.parametrize("index,expected", [
    (1, [("ka10001", "005930")]),
    (2, [("ka10001", code) for code in ("005930", "000660", "069500")]),
    (3, [("ka10004", "005930")]),
    (4, [("ka11081", "005930")]),
    (5, [("ka11081", "005930")]),
    (6, [("ka10001", "005930")]),
    (7, [("kt00001", None), ("kt00018", None)]),
    (8, [("ka10080", "005930"), ("ka10084", "005930"), ("ka10099", None)]),
    (9, [(api, "005930") for api in ("ka10004", "kt10000", "ka10075", "kt10003", "ka10076")]),
])
def test_guide_example_runs_with_one_token(run, index, expected):
    output, calls, stopped = run(index)
    assert not stopped and calls == [TOKEN, *expected]
    assert output and not any(line.startswith("실패") for line in output)
    if index == 4:
        assert (output[0][:10], output[-1][:10]) == ("2026-12-08", "2026-12-21")
    if index == 5:
        assert output == ["단기 상승"]
    if index == 7:
        assert output[0] == "예수금 17534 D+2 12550" and output[2] == "005930 가상전자 3 주"
    if index == 8:
        assert output == ["12-22 09:05 100 110 90 105 7", "15:19:59 105 7", "ETF 1 개"]
    if index == 9:
        assert output == ["접수 0000069", "취소 접수 1 주", "체결 1 주 910"]


def _link(kind, make):
    def change(keys):
        target = keys / f"555501234_{kind}.txt"
        target.unlink()
        make(target, keys / f"555509999_{kind}.txt")
    return change


def _write(name, data=b"GUIDEKEY"):
    return lambda keys: (keys / name).write_bytes(data)


def _twin(keys):
    for kind in PAIR:
        (keys / f"777701234_{kind.upper()}.TXT").write_bytes(b"OTHER")


@pytest.mark.parametrize("change,ending", [
    (None, "0000"),
    (None, "x1234"),
    (_twin, "1234"),
    (_write("777701234_appkey.txt"), "1234"),
    (_link("appkey", Path.hardlink_to), "1234"),
    (_link("secretkey", Path.hardlink_to), "1234"),
    (_link("appkey", Path.symlink_to), "1234"),
    (_link("secretkey", Path.symlink_to), "1234"),
    (lambda keys: (keys / "555501234_secretkey.txt").unlink(), "1234"),
    (lambda keys: (keys / "555501234_appkey.txt").unlink(), "1234"),
    (_write("555501234_secretkey.txt", b""), "1234"),
    (_write("555501234_secretkey.txt", b"K" * 4097), "1234"),
    (_write("555501234_secretkey.txt", b"\xffGUIDESECRET"), "1234"),
    (lambda keys: keys.rename(keys.with_name("moved")), "1234"),
], ids=["no-match", "not-digits", "uppercase-twin", "incomplete-twin",
        "hardlinked-key", "hardlinked-secret", "symlinked-key", "symlinked-secret",
        "missing-secret", "missing-key", "empty-secret", "long-secret", "undecodable-secret", "missing-folder"])
@pytest.mark.parametrize("index", [1, 6])
def test_guide_stops_before_authentication(run, index, change, ending):
    if change:
        try:
            change(run.keys)
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:  # Symlink privilege not held.
                raise
            pytest.skip("symlink privilege unavailable")
    assert run(index, ending) == ([], [], True)


@pytest.mark.parametrize("swapped,trigger", [
    (("appkey",), "appkey"),
    (("secretkey",), "appkey"),
    (("secretkey",), "secretkey"),
    (("appkey", "secretkey"), "appkey"),
], ids=["key", "secret-early", "secret", "both"])
@pytest.mark.parametrize("index", [1, 6])
def test_guide_stops_if_a_checked_file_is_replaced(run, monkeypatch, index, swapped, trigger):
    real_open, pending = Path.open, list(swapped)

    def replace_then_open(path, *args, **kwargs):
        # Swap in the other account's file after the check, just before an open.
        if path.name == f"555501234_{trigger}.txt":
            while pending:
                kind = pending.pop()
                (run.keys / f"555509999_{kind}.txt").replace(run.keys / f"555501234_{kind}.txt")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", replace_then_open)
    assert run(index) == ([], [], True)
    assert not pending


def test_guide_accepts_uppercase_suffixes_and_ignores_backups(run):
    for kind in PAIR:
        path = run.keys / f"555501234_{kind}.txt"
        path.rename(run.keys / f"555501234_{kind.upper()}.TXT")
        (run.keys / f"backup-888801234_{kind}.txt").write_bytes(b"OTHER")
    _output, calls, stopped = run(1)
    assert not stopped and calls == [TOKEN, ("ka10001", "005930")]
