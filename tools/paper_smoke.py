"""Check a fixed KRX ticker or book route offline. Sending requires separate approval."""

import argparse
import getpass
import os
import re
import stat
import sys
import warnings
from datetime import timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO, Never

import ktradelink as kt
from ktradelink._diagnostics import PaperStatus, _contains_secret
from ktradelink._order_book_plan import OrderBookRequestPlan, plan_order_book_request
from ktradelink._paper import paper_profile
from ktradelink._public_client import _book_decoder_preflight, _decoder_preflight, _now_ms
from ktradelink._request_plan import (
    QuoteRequestPlan,
    authentication_requirements,
    plan_ticker_request,
)
from ktradelink.diagnostics import diagnose, recovery_hint
from ktradelink.engine import BrokerEngine
from ktradelink.models import OrderBook, Ticker

# Deliberately narrower than SDK discovery. Review any route change against
# docs/brokers/paper-readiness-2026-12-19.md before updating these pins.
_ORIGINS = {
    "kis": "https://openapivts.koreainvestment.com:29443",
    "kiwoom": "https://mockapi.kiwoom.com",
}
_CI_MARKERS = (
    "CI", "GITHUB_ACTIONS", "GITLAB_CI", "JENKINS_URL", "CIRCLECI", "BUILDKITE",
    "TF_BUILD", "TRAVIS", "BITBUCKET_BUILD_NUMBER", "TEAMCITY_VERSION", "CODEBUILD_BUILD_ID",
)
_PROJECT = Path(__file__).resolve().parents[1]
# The names Kiwoom gives its downloads: <account>_appkey.txt and <account>_secretkey.txt.
# Any letter case, because Windows opens every variant as the same file.
_KEY_FILE = re.compile(r"([0-9][0-9-]*)_(appkey|secretkey)\.txt", re.ASCII | re.IGNORECASE)
_KEY_FILE_MAX_BYTES = 1024


class _UsageError(ValueError):
    pass


class _KeyFileError(Exception):
    """Carries a fixed reason only, never a path, file name or account number."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # argparse's default message can reflect unexpected arguments.
        raise _UsageError


def _offset(text: str) -> timezone:
    """Require an explicit civil UTC offset, with +00:00 for UTC."""
    if not re.fullmatch(r"[+-][0-9]{2}:[0-5][0-9]", text) or text == "-00:00":
        raise _UsageError
    minutes = (int(text[1:3]) * 60 + int(text[4:])) * (-1 if text[0] == "-" else 1)
    if not -12 * 60 <= minutes <= 14 * 60:
        raise _UsageError
    return timezone(timedelta(minutes=minutes))


def _options(
    argv: list[str] | None,
) -> tuple[str, bool, timezone | None, bool, bool, str | None]:
    parser = _Parser(prog="paper_smoke.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--broker", choices=tuple(_ORIGINS), action="append", required=True)
    parser.add_argument("--book", action="count", default=0,
                        help="select one order book read instead of the default ticker")
    parser.add_argument("--send-paper", action="count", default=0,
                        help="request an interactive paper-only run after authorization")
    parser.add_argument("--show-price", action="count", default=0,
                        help="with --send-paper, print decoded prices to compare with the broker's screen")
    parser.add_argument("--kis-expiry-offset", action="append", default=[], metavar="±HH:MM",
                        help="operator-confirmed UTC offset for KIS token expiry")
    parser.add_argument("--key-dir", action="append", default=[], metavar="FOLDER",
                        help="with --send-paper, read Kiwoom's downloaded key files from this "
                             "folder outside the project instead of prompting for the keys")
    args = parser.parse_args(argv)
    if (len(args.broker) != 1 or args.send_paper > 1 or args.book > 1
            or args.show_price > 1 or (args.show_price and not args.send_paper)
            or len(args.kis_expiry_offset) > 1 or len(args.key_dir) > 1):
        raise _UsageError
    broker = args.broker[0]
    if args.key_dir and (broker != "kiwoom" or not args.send_paper or not args.key_dir[0].strip()):
        raise _UsageError
    zone = _offset(args.kis_expiry_offset[0]) if args.kis_expiry_offset else None
    if (broker == "kiwoom" and zone is not None) or (
        broker == "kis" and args.send_paper and zone is None
    ):
        raise _UsageError
    return (broker, bool(args.send_paper), zone, bool(args.book), bool(args.show_price),
            args.key_dir[0] if args.key_dir else None)


def _route_ready(broker: str, book: bool) -> bool:
    method = "fetch_order_book" if book else "fetch_ticker"
    profile = paper_profile(broker, method)
    plan: OrderBookRequestPlan | QuoteRequestPlan
    if book:
        plan = plan_order_book_request(broker, "005930", venue="KRX", environment="paper", limit=1)
        if type(plan.limit) is not int or plan.limit != 1:
            return False
    else:
        plan = plan_ticker_request(broker, "005930", venue="KRX", environment="paper")
    auth = authentication_requirements(broker, environment="paper")
    origin = _ORIGINS[broker]
    if (
        (profile.broker, profile.method, profile.environment, profile.state, profile.origin)
        != (broker, method, "paper", "documented_candidate", origin)
        or (plan.broker, plan.symbol, plan.venue, plan.environment, plan.origin)
        != (broker, "005930", "KRX", "paper", origin)
        or plan.auth != auth
        or (auth.broker, auth.environment, auth.token_origin, auth.token_request_format)
        != (broker, "paper", origin, "json")
    ):
        return False
    if broker == "kis":
        route = "inquire-asking-price-exp-ccn" if book else "inquire-price"
        tr_id = "FHKST01010200" if book else "FHKST01010100"
        return (
            auth.token_path == "/oauth2/tokenP"
            and plan.method == "GET"
            and plan.path == f"/uapi/domestic-stock/v1/quotations/{route}"
            and plan.query == (("FID_COND_MRKT_DIV_CODE", "J"), ("FID_INPUT_ISCD", "005930"))
            and plan.public_headers == (("tr_id", tr_id), ("custtype", "P"), ("tr_cont", ""))
            and plan.json_body is None
        )
    return (
        auth.token_path == "/oauth2/token"
        and plan.method == "POST"
        and plan.path == ("/api/dostk/mrkcond" if book else "/api/dostk/stkinfo")
        and plan.query == ()
        and plan.public_headers == (
            ("api-id", "ka10004" if book else "ka10001"),
            ("content-type", "application/json;charset=UTF-8"),
        )
        and plan.json_body == '{"stk_cd":"005930"}'
    )


def _interactive() -> bool:
    return not any(key in os.environ for key in _CI_MARKERS) and all(
        stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)
    )


def _hidden(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt)


def _plain(info: os.stat_result) -> bool:
    """A regular file with one name: no symlink, reparse point or hard link."""
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_ino != 0
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _open_plain(path: Path) -> BinaryIO:
    """Open the entry itself, so a link cannot supply another account's key."""
    listed = path.lstat()
    if not _plain(listed):
        raise _KeyFileError("key_file_unsafe")
    stream = path.open("rb")
    try:
        opened = os.fstat(stream.fileno())
        if not _plain(opened) or not os.path.samestat(listed, opened):
            raise _KeyFileError("key_file_unsafe")
    except BaseException:
        stream.close()
        raise
    return stream


def _read_key(stream: BinaryIO) -> str:
    raw = stream.read(_KEY_FILE_MAX_BYTES + 1)
    text = raw.decode("utf-8-sig").strip()
    if len(raw) > _KEY_FILE_MAX_BYTES or not re.fullmatch(r"[!-~]+", text):
        raise ValueError
    return text


def _file_credentials(directory: str, accounts: list[str]) -> kt.Credentials:
    """Read one complete key pair from a folder the operator named.

    Adds every account number in the folder's file names to ``accounts``, so
    that later output can be checked against them.
    """
    try:
        folder = Path(directory).expanduser().resolve(strict=True)
        inside = any(parent.samefile(_PROJECT) for parent in (folder, *folder.parents))
        names = [] if inside else [entry.name for entry in folder.iterdir()]
    except (OSError, RuntimeError, ValueError):
        raise _KeyFileError("key_dir_unavailable") from None
    if inside:  # One `git add` away from being published.
        raise _KeyFileError("key_dir_inside_project")
    found: dict[str, dict[str, str]] = {}
    for name in names:
        if match := _KEY_FILE.fullmatch(name):
            accounts += [match[1], match[1].replace("-", "")]
            pair = found.setdefault(match[1], {})
            if pair.setdefault(match[2].lower(), name) != name:
                raise _KeyFileError("key_file_ambiguous")
    if not found or any(len(pair) != 2 for pair in found.values()):
        raise _KeyFileError("key_pair_missing")
    print(f"key_files accounts={len(found)}")
    selected = list(found)
    if len(found) > 1:
        # Hidden, so the account number stays out of the terminal's scrollback.
        answer = _hidden("Last digits of the account to use (hidden): ").strip()
        if not re.fullmatch(r"[0-9]+", answer):
            raise _KeyFileError("key_account_not_selected")
        selected = [name for name in found if name.replace("-", "").endswith(answer)]
        if len(selected) != 1:
            raise _KeyFileError("key_account_not_selected")
    pair = found[selected[0]]
    try:
        # Both files must pass before either key is read.
        with (_open_plain(folder / pair["appkey"]) as key_file,
              _open_plain(folder / pair["secretkey"]) as secret_file):
            key, secret = _read_key(key_file), _read_key(secret_file)
    except (OSError, ValueError):
        raise _KeyFileError("key_file_unreadable") from None
    return kt.Credentials(key, secret)


def _credentials() -> kt.Credentials:
    key = _hidden("Paper app key (hidden): ")
    secret = _hidden("Paper app secret (hidden): ")
    if key != key.strip() or secret != secret.strip():
        raise _UsageError
    return kt.Credentials(key, secret)


def _overlaps(text: str, private: tuple[str, ...]) -> bool:
    """Whether text, or its digits alone, repeats a private value.

    A long value inside a private one covers one that lost its sign or zeros.
    """
    forms = {text, re.sub(r"[^0-9]", "", text)} - {""}
    return any(_contains_secret(form, private)
               or (len(form) >= 8 and any(form in value for value in private))
               for form in forms)


def _prices(client: kt.BrokerClient, credentials: kt.Credentials, accounts: list[str],
            **values: Decimal | None) -> str:
    """Format accepted prices, or hide them all if any could repeat a secret.

    Call before the engine closes, while the bearer this run used is cached.
    """
    hidden = "price hidden=credential_overlap"
    try:
        lease = client._cache.get(client._provider, client._identity,
                                  now_ms=_now_ms("quote"), min_remaining_ms=0)
        secrets = (credentials._pair.client_key, credentials._pair.client_secret,
                   lease.access_token, *accounts)
        texts = {name: "none" if value is None else format(value, "f")
                 for name, value in values.items()}
        line = "price " + " ".join(f"{name}={text}" for name, text in texts.items())
        if _contains_secret(line, secrets) or any(
            _overlaps(text, secrets) for text in texts.values()
        ):
            return hidden
        return line
    except Exception:
        return hidden  # Unknown bearer: nothing to compare with.


def _run(broker: str, send: bool, zone: timezone | None, book: bool, show: bool,
         key_dir: str | None, accounts: list[str], status: PaperStatus) -> int:
    if send and not _interactive():
        print("blocked interactive_terminal_required_outside_ci")
        return 2
    if not _route_ready(broker, book):
        print("blocked paper_route_mismatch")
        return 1
    preflight = _book_decoder_preflight if book else _decoder_preflight
    if not preflight(broker):
        print("blocked native_decoder_unavailable")
        return 1
    if not send:
        method = "fetch_order_book" if book else "fetch_ticker"
        print(f"dry_run broker={broker} environment=paper method={method} "
              "route=ok decoder=ok sent=no")
        return 0

    phrase = f"READ PAPER BOOK {broker} 005930" if book else f"SEND PAPER {broker} 005930"
    print("Separate approval required. At most one paper token request and one KRX quote.")
    if input(f"Type {phrase} to confirm: ") != phrase:
        print("blocked confirmation_required")
        return 2
    credentials = (_credentials() if key_dir is None
                   else _file_credentials(key_dir, accounts))
    if not _route_ready(broker, book):
        print("blocked paper_route_mismatch")
        return 1
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker(
            broker, credentials=credentials, kis_expiry_timezone=zone,
            allow_network=True, accept_unverified=True,
        )
        method = "fetch_order_book" if book else "fetch_ticker"
        client = engine._client(broker, method)
        client._transport._paper_status = status
        if book:
            snapshot = engine.fetch_order_book(broker, "005930", venue="KRX", limit=1)
            if (type(snapshot) is not OrderBook
                    or (snapshot.broker, snapshot.symbol, snapshot.venue) != (broker, "005930", "KRX")
                    or len(snapshot.asks) != 1 or len(snapshot.bids) != 1):
                print("failed book_contract")
                return 1
            print(f"passed broker={broker} environment=paper book_contract=ok")
            if show:
                print(_prices(client, credentials, accounts,
                              best_bid=snapshot.bids[0].price, best_ask=snapshot.asks[0].price))
            return 0
        quote = engine.fetch_ticker(broker, "005930", venue="KRX")
        if (type(quote) is not Ticker
                or (quote.broker, quote.symbol, quote.venue) != (broker, "005930", "KRX")
                or type(quote.last) is not Decimal or not quote.last.is_finite() or quote.last <= 0):
            print("failed ticker_contract")
            return 1
        print(f"passed broker={broker} environment=paper ticker_contract=ok")
        if show:
            print(_prices(client, credentials, accounts, last=quote.last,
                          open=quote.open, high=quote.high, low=quote.low))
        return 0


def main(argv: list[str] | None = None) -> int:
    status = PaperStatus()
    accounts: list[str] = []  # From key file names; used only to hide matching output.
    try:
        return _run(*_options(argv), accounts, status)
    except _UsageError:
        print("Invalid input. See --help. Never put credentials in arguments.")
        return 2
    except _KeyFileError as error:
        print(f"blocked {error}")
        return 2
    except (EOFError, getpass.GetPassWarning):
        print("blocked secure_input_unavailable")
        return 2
    except KeyboardInterrupt:
        print("interrupted delivery=unknown")
        return 1
    except Exception as error:
        report = diagnose(error)
        if status.native is not None and _overlaps(status.native, tuple(accounts)):
            status.native = None
        print(f"failed category={report.category} stage={report.stage} "
              f"delivery={report.delivery} code={report.code or 'unknown'} "
              f"next={recovery_hint(report)}{status.suffix(report.stage, report.delivery)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
