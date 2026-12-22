"""The six-broker decoding seam is optional, not a fake Python fallback."""

from types import ModuleType

import pytest

from ktradelink import _native
from ktradelink.models import Ticker


def test_legacy_kiwoom_marker_is_not_an_offline_volume(monkeypatch):
    module = ModuleType("fake_native")
    module.CONTRACT_VERSION = _native._CONTRACT_VERSION
    module._decode_ticker_candidate = lambda broker, *args: Ticker(
        "005930", "KRX", broker, None, volume=4_294_967_295,
    )
    monkeypatch.setattr(_native, "import_module", lambda name: module)
    with pytest.raises(_native.NativeCoreUnavailable, match="volume decoder"):
        _native.decode_ticker_candidate("kiwoom", "005930", "KRX", "{}")
    assert _native.decode_ticker_candidate("kis", "005930", "KRX", "{}").volume == 4_294_967_295


def test_offline_candidate_missing_extension_fails_explicitly(monkeypatch) -> None:
    def missing(name: str):
        raise ModuleNotFoundError("synthetic absent", name=name)

    monkeypatch.setattr(_native, "import_module", missing)
    with pytest.raises(_native.NativeCoreUnavailable, match="not installed"):
        _native.decode_ticker_candidate("kis", "005930", "KRX", "{}")


def test_offline_candidate_malformed_native_return_is_rejected(monkeypatch) -> None:
    module = ModuleType("fake_native")
    module.CONTRACT_VERSION = _native._CONTRACT_VERSION
    module._decode_ticker_candidate = lambda *args, **kwargs: {"last": "1"}
    monkeypatch.setattr(_native, "import_module", lambda name: module)
    with pytest.raises(RuntimeError, match="model type"):
        _native.decode_ticker_candidate("kis", "005930", "KRX", "{}")


def test_offline_candidate_broken_native_import_not_hidden(monkeypatch) -> None:
    def broken(name: str):
        raise ModuleNotFoundError("synthetic missing underlying dependency", name="another_module")

    monkeypatch.setattr(_native, "import_module", broken)
    with pytest.raises(ModuleNotFoundError) as caught:
        _native.decode_ticker_candidate("kis", "005930", "KRX", "{}")
    assert caught.value.name == "another_module"
