# Offline CI and dependency updates

The SDK's `dev` extra bounds direct test, lint, build and type tools.
This permits maintenance updates within each range. Transitive dependencies,
build isolation, runner images and the historical parser experiment's stable
compiler can move. Record tool versions with measurements. The native workspace
pins Rust in `rust-toolchain.toml`, checks in Cargo.lock and pins maturin in
the binding project and workflows.

Run Ruff and pytest on Python 3.11–3.13. Run mypy with
`--follow-imports=silent --check-untyped-defs` on the models package,
`errors.py`, `engine.py` and `async_engine.py` under `src/ktradelink`.
Imported code contributes types but has no independent coverage claim.
The native jobs run Clippy with warnings denied on the core, decoders
and PyO3 crate, with the binding lint on Linux and Python 3.12.

For a local rebuild, first build the SDK wheel, the locked native wheel and
the native sdist with the same commands as the native workflow. Install the
dev extra and the pinned maturin in the build environment. Use three separate
output directories. Run `tools/check_native_install.py` with `--python-dist`,
`--native-dist` and `--native-sdist` pointing to them. Each wheel gets a fresh
venv outside the checkout. The initial SDK install can download tzdata.
Native dependency resolution uses no package index. The sdist rebuild
uses the cached Cargo dependencies and the already installed build tools.
It requires a Python with tar extraction filters (3.11.4 or newer on 3.11).

## Update procedure

1. At a release or dependency advisory, review upstream changes, the
   official owner and the release tag's resolved commit. Compare the tagged
   code and bundled action entry point against the previous pin. Check
   permissions, runner and runtime compatibility, install hooks and artifacts.
2. Update every affected workflow's full commit SHA and adjacent version
   comment together. Keep actions read-only unless separately justified.
   For tool changes, update the matching constraints, build backend and lockfile
   where applicable. Record the versions and rationale in a dedicated PR.
3. Re-run all affected matrices and inspect the standalone source rebuild,
   Python-only install and native checks before independent review. Use only
   synthetic fixtures. Keep personal credentials out of runners and artifacts.

## Engine parity

`tests/test_engine_parity.py` gives both engines fresh synthetic process
registries and the same reply sequence. It compares typed results and
checks error class, stage, delivery and selected safe reason codes. A
cancelled async waiter receives `CancelledError`. A worker already inside
a send still owns its slot until it exits. Closing waits for cleanup.
Unexpected worker exceptions and unlisted reasons remain sanitized.
