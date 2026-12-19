"""Check a fixed KRX ticker or order book route offline. Sending requires separate approval."""

import argparse
import getpass
import os
import re
import sys
import warnings
from datetime import timedelta, timezone
from decimal import Decimal
from typing import Never

import ktradelink as kt
from ktradelink import simulation
from ktradelink._order_book_plan import plan_order_book_request
from ktradelink._paper import paper_profile
from ktradelink._public_client import _book_decoder_preflight, _decoder_preflight
from ktradelink._request_plan import authentication_requirements, plan_ticker_request
from ktradelink.diagnostics import diagnose
from ktradelink.models import OrderBook, OrderBookLevel, Ticker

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


class _UsageError(ValueError):
    pass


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


def _options(argv: list[str] | None) -> tuple[str, bool, timezone | None, bool]:
    parser = _Parser(prog="paper_smoke.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--broker", choices=tuple(_ORIGINS), action="append", required=True)
    parser.add_argument("--book", action="count", default=0,
                        help="check one book and match locally instead of checking a ticker")
    parser.add_argument("--send-paper", action="count", default=0,
                        help="request an interactive paper-only run after authorization")
    parser.add_argument("--kis-expiry-offset", action="append", default=[], metavar="±HH:MM",
                        help="operator-confirmed UTC offset for KIS token expiry")
    args = parser.parse_args(argv)
    if (len(args.broker) != 1 or args.send_paper > 1 or args.book > 1
            or len(args.kis_expiry_offset) > 1):
        raise _UsageError
    broker = args.broker[0]
    zone = _offset(args.kis_expiry_offset[0]) if args.kis_expiry_offset else None
    if (broker == "kiwoom" and zone is not None) or (
        broker == "kis" and args.send_paper and zone is None
    ):
        raise _UsageError
    return broker, bool(args.send_paper), zone, bool(args.book)


def _route_ready(broker: str) -> bool:
    profile = paper_profile(broker)
    plan = plan_ticker_request(broker, "005930", venue="KRX", environment="paper")
    auth = authentication_requirements(broker, environment="paper")
    origin = _ORIGINS[broker]
    if (
        (profile.broker, profile.method, profile.environment, profile.state, profile.origin)
        != (broker, "fetch_ticker", "paper", "documented_candidate", origin)
        or (plan.broker, plan.symbol, plan.venue, plan.environment, plan.origin)
        != (broker, "005930", "KRX", "paper", origin)
        or plan.auth != auth
        or (auth.broker, auth.environment, auth.token_origin, auth.token_request_format)
        != (broker, "paper", origin, "json")
    ):
        return False
    if broker == "kis":
        return (
            auth.token_path == "/oauth2/tokenP"
            and plan.method == "GET"
            and plan.path == "/uapi/domestic-stock/v1/quotations/inquire-price"
            and plan.query == (("fid_cond_mrkt_div_code", "J"), ("fid_input_iscd", "005930"))
            and plan.public_headers == (("tr_id", "FHKST01010100"),)
            and plan.json_body is None
        )
    return (
        auth.token_path == "/oauth2/token"
        and plan.method == "POST" and plan.path == "/api/dostk/stkinfo"
        and plan.query == ()
        and plan.public_headers == (
            ("api-id", "ka10001"), ("content-type", "application/json;charset=UTF-8")
        )
        and plan.json_body == '{"stk_cd":"005930"}'
    )


def _book_route_ready(broker: str) -> bool:
    # Also pin the common token path via the existing same-origin ticker guard.
    if not _route_ready(broker):
        return False
    profile = paper_profile(broker, "fetch_order_book")
    plan = plan_order_book_request(broker, "005930", venue="KRX", environment="paper", limit=1)
    origin = _ORIGINS[broker]
    if (
        (profile.broker, profile.method, profile.environment, profile.state, profile.origin)
        != (broker, "fetch_order_book", "paper", "documented_candidate", origin)
        or (plan.broker, plan.symbol, plan.venue, plan.environment, plan.origin, plan.limit)
        != (broker, "005930", "KRX", "paper", origin, 1)
        or plan.auth != authentication_requirements(broker, environment="paper")
    ):
        return False
    if broker == "kis":
        return (
            plan.method == "GET"
            and plan.path == "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn"
            and plan.query == (("FID_COND_MRKT_DIV_CODE", "J"), ("FID_INPUT_ISCD", "005930"))
            and plan.public_headers == (
                ("tr_id", "FHKST01010200"), ("custtype", "P"), ("tr_cont", ""),
            )
            and plan.json_body is None
        )
    return (
        plan.method == "POST" and plan.path == "/api/dostk/mrkcond" and plan.query == ()
        and plan.public_headers == (
            ("api-id", "ka10004"), ("content-type", "application/json;charset=UTF-8")
        )
        and plan.json_body == '{"stk_cd":"005930"}'
    )


def _local_order(broker: str) -> simulation.PaperEngine:
    budget = Decimal("1000000")
    engine = simulation.PaperEngine(broker, initial_cash=budget)
    engine.submit("005930", "buy", 1, client_order_id="local", max_spend=budget)
    return engine


def _match(engine: simulation.PaperEngine, book: OrderBook, *, synthetic: bool) -> int:
    if (type(book) is not OrderBook
            or (book.broker, book.symbol, book.venue) != (engine.broker, "005930", "KRX")
            or len(book.asks) != 1 or len(book.bids) != 1):
        print("failed book_contract")
        return 1
    engine.on_book(book, sequence=1)
    status = engine.order("local").status
    if status not in ("filled", "expired") or (synthetic and status != "filled"):
        print("failed local_match")
        return 1
    label = "dry_run source=synthetic sent=no" if synthetic else "passed source=paper"
    print(f"{label} broker={engine.broker} environment=paper book_contract=ok "
          f"order_route=local local_status={status}")
    return 0


def _interactive() -> bool:
    return not any(key in os.environ for key in _CI_MARKERS) and all(
        stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)
    )


def _credentials() -> kt.Credentials:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Paper app key (hidden): ")
        secret = getpass.getpass("Paper app secret (hidden): ")
    if key != key.strip() or secret != secret.strip():
        raise _UsageError
    return kt.Credentials(key, secret)


def _run(broker: str, send: bool, zone: timezone | None, book: bool = False) -> int:
    if send and not _interactive():
        print("blocked interactive_terminal_required_outside_ci")
        return 2
    route_ready = _book_route_ready if book else _route_ready
    decoder_ready = _book_decoder_preflight if book else _decoder_preflight
    if not route_ready(broker):
        print("blocked paper_route_mismatch")
        return 1
    if not decoder_ready(broker):
        print("blocked native_decoder_unavailable")
        return 1
    engine = _local_order(broker) if book else None
    if not send:
        if engine is not None:
            fixture = OrderBook("005930", "KRX", broker, (OrderBookLevel(Decimal(99), 1),),
                                (OrderBookLevel(Decimal(100), 1),))
            return _match(engine, fixture, synthetic=True)
        print(f"dry_run broker={broker} environment=paper route=ok decoder=ok sent=no")
        return 0

    phrase = f"READ PAPER BOOK {broker} 005930" if book else f"SEND PAPER {broker} 005930"
    print("Separate approval required. At most one paper token request and one KRX quote.")
    if book:
        print("Read one book. The simulated order is local only.")
    if input(f"Type {phrase} to confirm: ") != phrase:
        print("blocked confirmation_required")
        return 2
    credentials = _credentials()
    if not route_ready(broker):
        print("blocked paper_route_mismatch")
        return 1
    with kt.connect(
        broker, environment="paper", credentials=credentials, kis_expiry_timezone=zone,
        allow_network=True, accept_unverified=True, rate_limit=True, deadline_ms=10_000,
    ) as client:
        if client.broker != broker or client.environment != "paper" or not client.network_enabled:
            print("blocked client_mismatch")
            return 1
        if engine is not None:
            snapshot = client.fetch_order_book("005930", venue="KRX", limit=1)
        else:
            quote = client.fetch_ticker("005930", venue="KRX")
    if engine is not None:
        return _match(engine, snapshot, synthetic=False)
    if (type(quote) is not Ticker
            or (quote.broker, quote.symbol, quote.venue) != (broker, "005930", "KRX")
            or type(quote.last) is not Decimal or not quote.last.is_finite() or quote.last <= 0):
        print("failed ticker_contract")
        return 1
    print(f"passed broker={broker} environment=paper ticker_contract=ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return _run(*_options(argv))
    except _UsageError:
        print("Invalid input. See --help. Never put credentials in arguments.")
        return 2
    except (EOFError, getpass.GetPassWarning):
        print("blocked secure_input_unavailable")
        return 2
    except KeyboardInterrupt:
        print("interrupted delivery=unknown")
        return 1
    except Exception as error:
        report = diagnose(error)
        print(f"failed category={report.category} stage={report.stage} "
              f"delivery={report.delivery} code={report.code or 'unknown'}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
