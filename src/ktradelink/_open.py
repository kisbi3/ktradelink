"""Declare a broker once and read its keys from a local folder (ADR 0040).

Only an explicit call reads files or this computer's network address. Nothing
here runs on import, reads the environment or sends anything. Errors carry
fixed reasons only, because key file names contain account numbers.
"""

import os
import re
import stat
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from ktradelink._public_client import (
    DOCUMENTED_CANDIDATE,
    ENVIRONMENTS,
    KNOWN_BROKERS,
    BrokerClient,
    Credentials,
    _capability,
    connect,
)
from ktradelink.errors import InvalidParameter, UnsupportedCapability

# <account>_appkey.txt and <account>_secretkey.txt, the names Kiwoom gives its downloads.
_KEY_FILE = re.compile(r"([0-9][0-9-]*)_(appkey|secretkey)\.txt", re.ASCII | re.IGNORECASE)
_KEY = re.compile(r"[!-~]{1,4096}")
_MAX_BYTES = 8192


def _linked(info: os.stat_result) -> bool:
    """A symbolic link, or on Windows a junction or another reparse point."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _plain(info: os.stat_result) -> bool:
    """A regular file with one name. A link could supply another account's key."""
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_ino != 0
            and not _linked(info))


def _read_pair(app_path: Path, secret_path: Path) -> list[str] | str:
    """Both keys, or a reason. Both files are checked before either is read."""
    listed = [app_path.lstat(), secret_path.lstat()]
    if not all(_plain(info) for info in listed):
        return "key_file_unsafe"
    with app_path.open("rb") as app, secret_path.open("rb") as secret:
        for before, file in zip(listed, (app, secret), strict=True):
            opened = os.fstat(file.fileno())
            if not _plain(opened) or not os.path.samestat(before, opened):
                return "key_file_unsafe"
        raw = [file.read(_MAX_BYTES + 1) for file in (app, secret)]
    if any(len(data) > _MAX_BYTES for data in raw):
        return "key_file_unreadable"
    keys = [data.decode("utf-8-sig").strip() for data in raw]
    return keys if all(_KEY.fullmatch(key) for key in keys) else "key_file_unreadable"


def _find_pair(folders: list[Path], account: str) -> list[str] | str:
    try:
        # A linked folder could supply another environment's keys.
        present = [folder for folder in folders if folder.is_dir() or folder.is_symlink()]
        if len(present) != 1:
            return "key_folder_ambiguous" if present else "key_folder_unavailable"
        before = present[0].lstat()
        if _linked(before):
            return "key_folder_unsafe"
        accounts: dict[str, list[tuple[str, Path]]] = {}
        for path in present[0].iterdir():
            if match := _KEY_FILE.fullmatch(path.name):
                accounts.setdefault(match[1], []).append((match[2].lower(), path))
        found = [files for name, files in accounts.items()
                 if name.replace("-", "").endswith(account)]
        if len(found) != 1:
            return "key_account_not_selected" if accounts else "key_pair_missing"
        files = dict(found[0])
        if len(found[0]) != 2 or len(files) != 2:
            return "key_pair_missing"
        pair = _read_pair(files["appkey"], files["secretkey"])
        after = present[0].lstat()
        if _linked(after) or not os.path.samestat(before, after):
            return "key_folder_unsafe"
        return pair
    except (OSError, RuntimeError, ValueError):
        return "key_file_unreadable"


def _this_device() -> str | None:
    """This computer's MAC address, or None if ``uuid`` had to invent a value."""
    node = uuid.getnode()
    return None if node >> 40 & 1 else f"{node:012X}"


def load_credentials(
    broker: str, environment: str, *, account: str = "", key_dir: str | os.PathLike[str] | None = None,
    meritz_client_name: str | None = None,
) -> Credentials:
    """Read one key pair from ``~/.ktradelink/<broker>-<environment>``. Nothing is sent.

    - The folder holds ``<account number>_appkey.txt`` and
      ``<account number>_secretkey.txt``. ``key_dir`` names another folder. For
      Meritz, which has only live accounts, ``~/.ktradelink/meritz`` works too.
    - ``account`` is the last digits of the account number. It may be left out
      when the folder holds one account. Anything ambiguous is refused.
    - Meritz requires the caller's MAC address on every request. Only for
      ``"meritz"``, this call looks up this computer's address and adds it.
    - The result works only with this broker and environment. ``connect()``
      refuses it for any other.
    """
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise InvalidParameter("unknown_broker")
    if type(environment) is not str or environment not in ENVIRONMENTS:
        raise InvalidParameter("unknown_environment")
    if _capability(broker, environment, "fetch_ticker").state != DOCUMENTED_CANDIDATE:
        raise UnsupportedCapability("broker_or_environment_not_enabled")
    if type(account) is not str or not re.fullmatch(r"[0-9]*", account):
        raise InvalidParameter("invalid_account_ending")
    if key_dir is not None and (not isinstance(key_dir, str | os.PathLike) or not os.fspath(key_dir)):
        raise InvalidParameter("invalid_key_folder")
    if meritz_client_name is not None and broker != "meritz":
        raise InvalidParameter("client_name_only_for_meritz")
    try:
        if key_dir is not None:
            folders = [Path(os.fsdecode(key_dir)).expanduser()]
        else:
            base = Path.home() / ".ktradelink"
            folders = [base / f"{broker}-{environment}"]
            if broker == "meritz":
                folders.append(base / broker)
    except (RuntimeError, ValueError):
        folders = []
    pair = _find_pair(folders, account)
    if isinstance(pair, str):  # Raised outside any handler: no path in a chained error.
        raise InvalidParameter(pair)
    device = _this_device() if broker == "meritz" else None
    if broker == "meritz" and device is None:
        raise UnsupportedCapability("meritz_device_not_found")
    credentials = Credentials(*pair, meritz_mac_address=device, meritz_client_name=meritz_client_name)
    credentials._declared = (broker, environment)
    return credentials


def open_broker(
    broker: str, environment: str, *, account: str = "",
    key_dir: str | os.PathLike[str] | None = None, meritz_client_name: str | None = None,
    allow_account: bool = False, allow_orders: bool = False, allow_live_orders: bool = False,
    max_order_quantity: int | None = None, max_order_value: int | Decimal | None = None,
    max_order_value_usd: int | Decimal | None = None,
    deadline_ms: int = 10_000, **options: Any,
) -> BrokerClient:
    """Declare a broker once, then call its methods without naming it again.

        with ktradelink.open_broker("kiwoom", "paper", account="1234") as broker:
            print(broker.fetch_ticker("005930").last)

    Calling this accepts network access and the ``documented_candidate`` state
    for this client. Nothing is sent until a method is called. ``environment``
    is never guessed. Account reads and orders still need
    ``allow_account`` and ``allow_orders``. Live orders also need ``allow_live_orders``.
    ``max_order_quantity``, ``max_order_value`` (won) and ``max_order_value_usd``
    cap one order, see ``connect()``.

    Keys come from ``load_credentials()``. Local pacing is on. Broker-specific
    ``options`` are passed to ``connect()``, which stays available for callers
    that manage keys themselves.
    """
    credentials = load_credentials(broker, environment, account=account, key_dir=key_dir,
                                   meritz_client_name=meritz_client_name)
    return connect(
        broker, environment=environment, credentials=credentials, allow_network=True,
        accept_unverified=True, rate_limit=True, deadline_ms=deadline_ms,
        allow_account=allow_account, allow_orders=allow_orders,
        allow_live_orders=allow_live_orders,
        max_order_quantity=max_order_quantity, max_order_value=max_order_value,
        max_order_value_usd=max_order_value_usd, **options,
    )
