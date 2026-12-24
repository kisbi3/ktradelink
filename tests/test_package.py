"""Smoke tests for the installable KTradeLink package."""

import importlib
from importlib.metadata import version


def test_package_imports() -> None:
    module = importlib.import_module("ktradelink")
    assert module.__name__ == "ktradelink"


def test_distribution_version_matches_package_version() -> None:
    from ktradelink import __version__

    assert version("ktradelink") == __version__


def test_no_unimplemented_brokers_are_exposed() -> None:
    import ktradelink

    assert not hasattr(ktradelink, "kis")
    assert not hasattr(ktradelink, "kiwoom")


def test_every_place_names_the_same_version() -> None:
    import tomllib
    from pathlib import Path

    from ktradelink import __version__

    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]
    native = tomllib.loads((root / "bindings/python/pyproject.toml").read_text("utf-8"))["project"]
    assert project["version"] == __version__
    assert native["dependencies"] == [f"ktradelink=={__version__}"]
    assert f"\n## {__version__}\n" in (root / "CHANGELOG.md").read_text("utf-8")
    assert f"`ktradelink=={__version__}`" in (root / "docs/usage/guide.ko.md").read_text("utf-8")
