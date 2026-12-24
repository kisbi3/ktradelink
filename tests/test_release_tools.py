"""Checks that stop a release: license texts and the protection of the PyPI environment."""

import importlib.util
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"tools/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REVIEWER = {"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"login": "owner"}}]}
STRANGER = {"type": "User", "reviewer": {"login": "stranger"}}
CUSTOM = {"protected_branches": False, "custom_branch_policies": True}
MAIN = {"branch_policies": [{"name": "main", "type": "branch"}]}


@pytest.mark.parametrize("environment,branches,count", [
    ({"protection_rules": [REVIEWER, {"type": "branch_policy"}], "deployment_branch_policy": CUSTOM}, MAIN, 0),
    ({"protection_rules": [], "deployment_branch_policy": None}, {"branch_policies": []}, 2),  # As GitHub creates it.
    ({"protection_rules": [{**REVIEWER, "reviewers": []}], "deployment_branch_policy": CUSTOM}, MAIN, 1),
    ({"protection_rules": [{**REVIEWER, "reviewers": [STRANGER]}], "deployment_branch_policy": CUSTOM}, MAIN, 1),
    ({"protection_rules": [{**REVIEWER, "reviewers": [*REVIEWER["reviewers"], STRANGER]}],
      "deployment_branch_policy": CUSTOM}, MAIN, 1),
    ({"protection_rules": [REVIEWER], "deployment_branch_policy": {**CUSTOM, "custom_branch_policies": False}}, MAIN, 1),
    ({"protection_rules": [REVIEWER], "deployment_branch_policy": CUSTOM},
     {"branch_policies": [*MAIN["branch_policies"], {"name": "*", "type": "branch"}]}, 1),
    ({"protection_rules": [REVIEWER], "deployment_branch_policy": CUSTOM},
     {"branch_policies": [{"name": "main", "type": "tag"}]}, 1),
    ({}, {}, 2),
])
def test_an_unprotected_environment_stops_the_release(environment, branches, count):
    assert len(tool("check_publish_environment").problems("owner", environment, branches)) == count


def test_a_linked_crate_without_its_license_text_stops_the_build(tmp_path):
    build, module = tool("build_release_wheel"), tmp_path / "module"
    notices = build.STD_NOTICES.read_text("utf-8")
    module.write_bytes(b"\0/x/gimli-0.34.0/src/read.rs\0C:\\x\\miniz_oxide-0.9.1\\src\\lib.rs\0")
    build.check_covered(module, notices)
    for content in (b"/x/gimli-0.34.1/src/read.rs", b"/x/unknown-1.0.0/src/lib.rs", b"nothing"):
        module.write_bytes(content)
        with pytest.raises(SystemExit):
            build.check_covered(module, notices)


def test_the_notices_belong_to_the_pinned_rust():
    build, update = tool("build_release_wheel"), tool("update_rust_std_notices")
    notices = build.STD_NOTICES.read_text("utf-8")
    rust = tomllib.loads((ROOT / "rust-toolchain.toml").read_text("utf-8"))["toolchain"]["channel"]
    assert f"standard library of Rust {rust} contains" in notices
    assert [name for name, _ in build.SECTION.findall(notices)] == list(update.CRATES)
