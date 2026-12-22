"""Run every Python example in the Korean user guide against fake HTTPS."""

import datetime as clock
import http.client
import json
import re
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ktradelink._krx_calendar import known_closure
from tests.test_public_fetch_order_book import payload
from tests.test_public_fetch_ticker import QUOTE_BODIES

GUIDE = Path(__file__).resolve().parents[1] / "docs/usage/guide.ko.md"
BLOCKS = re.findall(r"^```python\n(.*?)^```$", GUIDE.read_text(encoding="utf-8"),
                    re.MULTILINE | re.DOTALL)
KST = clock.timezone(clock.timedelta(hours=9))
NOW = clock.datetime(2026, 12, 22, 10, tzinfo=KST)
SECRETS = ("GUIDEKEY", "GUIDESECRET", "GUIDETOKEN", "555501234")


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

    def connect(host, **_options):
        assert host == "mockapi.kiwoom.com"
        conn = MagicMock()

        def request(_method, _path, body=None, headers=None):
            headers = {key.lower(): value for key, value in headers.items()}
            sent = json.loads(body)
            api = headers.get("api-id", "au10001")
            calls.append((api, sent.get("stk_cd")))
            data = {
                "au10001": lambda: {"token": "GUIDETOKEN", "token_type": "Bearer",
                                    "return_code": 0, "expires_dt": "20261223100000"},
                "ka10001": lambda: {**QUOTE_BODIES["kiwoom"], "stk_cd": sent["stk_cd"]},
                "ka10004": lambda: payload("kiwoom"),
                "ka11081": lambda: _daily(sent["base_dt"]),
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
    (tmp_path / "common.py").write_text(BLOCKS[0], encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.delitem(sys.modules, "common", raising=False)
    monkeypatch.setattr(http.client, "HTTPSConnection", connect)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms",
                        lambda: int(NOW.timestamp() * 1000))
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("guide", 0))
    monkeypatch.setattr(clock, "datetime", FixedDatetime)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    def execute(index):
        exec(compile(BLOCKS[index], f"guide block {index}", "exec"), {"__name__": "__main__"})
        output = capsys.readouterr().out
        assert not any(secret in output for secret in SECRETS)
        return output.splitlines(), calls

    yield execute
    sys.modules.pop("common", None)


TOKEN = ("au10001", None)


def test_guide_has_only_the_tested_examples():
    assert len(BLOCKS) == 7


@pytest.mark.parametrize("index,expected", [
    (1, [("ka10001", "005930")]),
    (2, [("ka10001", code) for code in ("005930", "000660", "069500")]),
    (3, [("ka10004", "005930")]),
    (4, [("ka11081", "005930")]),
    (5, [("ka11081", "005930")]),
    (6, [("ka10001", "005930")]),
])
def test_guide_example_runs_with_one_token(run, index, expected):
    output, calls = run(index)
    assert calls == [TOKEN, *expected]
    assert output and not any(line.startswith("실패") for line in output)
    if index == 4:
        assert (output[0][:10], output[-1][:10]) == ("2026-12-08", "2026-12-21")
    if index == 5:
        assert output == ["단기 상승"]


def test_guide_credentials_need_one_matching_account(run):
    from common import load_credentials

    for ending in ("0000", ""):
        with pytest.raises(SystemExit):
            load_credentials(ending)
