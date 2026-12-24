# Publishing a release to PyPI

An upload cannot be undone. PyPI never accepts the same file name twice, not even after a deletion. So each upload needs the
maintainer's explicit approval for that version, separate from the approval of a merge.

## Once, before the first upload

1. On GitHub, open Settings, Environments, New environment and create `pypi`. GitHub would otherwise
   [create it without any protection](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments).
   - **Required reviewers:** the maintainer and nobody else, because one approval is enough. Leave "Prevent self-review" off, because the maintainer also starts the workflow.
   - **Deployment branches and tags:** "Selected branches and tags" with the single branch rule `main`. The check of the branch in the workflow is not enough,
     because someone with write access could run a changed copy from another branch.
2. On PyPI, a [pending publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) for the project `ktradelink` names the
   owner `kisbi3`, the repository `ktradelink`, the workflow `publish.yml` and the environment `pypi`. It does not reserve the name. Set it up after the environment, or check it again then.

The workflow stops before building if the reviewer or the branch rule is not exactly like this.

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
   [trusted publishing](https://docs.pypi.org/trusted-publishers/), without a stored token. Before the upload it waits until the maintainer approves the
   deployment to `pypi`.
3. Install the version in a clean environment outside the checkout and run the check in the [guide](../usage/guide.ko.md#2-설치).
4. Record the run, the version and the commit on the pull request.

There is no source distribution. It would need Rust and would not contain the compiled module, so a platform without a wheel gets a clear error from pip instead.

## A bad release

Yank it on PyPI, which keeps it available only to those who pinned it, and publish the fix as a new version.

## What a wheel contains

`tools/build_release_wheel.py` puts the Python package and the compiled decoders into one wheel, with an SBOM and these texts:

| File | Covers |
| --- | --- |
| `LICENSE` | KTradeLink |
| `THIRD_PARTY_LICENSES.txt` | Every crate in `Cargo.lock`, read from its source |
| `COPYRIGHT-library.html` | Rust's standard library, as shipped with the toolchain |
| `RUST_STD_NOTICES.txt` | The outside crates linked into that library. Rust 1.99.1's own file lacks some of these versions, for example `addr2line` 0.27.1 |

The build stops if a Python file differs from `src/`, if the toolchain links a crate without a notice, or if the compiled module names a crate version
without one. After a change of `rust-toolchain.toml`, run `tools/update_rust_std_notices.py`. This is a check for completeness, not legal advice.
