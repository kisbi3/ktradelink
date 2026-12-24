# Publishing a release to PyPI

An upload cannot be undone. PyPI never accepts the same file name twice, not even after a deletion. So each upload needs the
maintainer's explicit approval for that version, separate from the approval of a merge.

## Prepare, in a normal pull request

1. Set the version in `pyproject.toml`, in `src/ktradelink/__init__.py` and in the dependency of `bindings/python/pyproject.toml`.
   Use `0.1.0a1`, `0.1.0a2` and so on while the interface can still change.
2. Add the changes to `CHANGELOG.md`, breaking ones first.
3. [Release wheels](../../.github/workflows/release-wheels.yml) builds the four wheels, installs each and runs the tests on it. All must pass.
4. Review and merge as [AGENTS.md](../../AGENTS.md) requires. Wait for the checks of `main`.

## Upload

1. After the approval, open Actions, Publish, Run workflow on `main` and type the version.
   [The workflow](../../.github/workflows/publish.yml) refuses another branch, another version and `.dev` versions.
2. It builds and tests the wheels again. Then it uploads them through
   [trusted publishing](https://docs.pypi.org/trusted-publishers/), without a stored token. If the `pypi` environment of the repository requires a reviewer, it waits for
   the approval there.
3. Install the version in a clean environment outside the checkout and run the check in the [guide](../usage/guide.ko.md#2-설치).
4. Record the run, the version and the commit on the pull request.

There is no source distribution. It would need Rust and would not contain the compiled module, so a platform without a wheel gets a clear error from pip instead.

## A bad release

Yank it on PyPI, which keeps it available only to those who pinned it, and publish the fix as a new version.

## What a wheel contains

`tools/build_release_wheel.py` puts the Python package and the compiled decoders into one wheel, with an SBOM and the license texts of the Rust crates
(`THIRD_PARTY_LICENSES.txt`). It stops if the wheel does not have exactly the modules in `src/`.
