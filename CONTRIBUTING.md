# Contributing to KTradeLink

Thank you for helping unify Korean securities broker APIs.

## Workflow

1. Discuss a user-facing interface change in an issue or specification draft.
2. Create a focused branch (`feat/...`, `fix/...`, or `docs/...`).
3. Implement one complete, testable change at a time and **commit immediately**.
4. Run `python -m pytest -q` and `python -m ruff check .` locally or in an
   equivalent cloud environment.
5. Open a PR that describes the behavior, tests, official broker-doc evidence,
   and changes to the capability matrix.
6. Obtain an independent review verdict from someone other than the author,
   pinned to the exact HEAD, for every PR (see [AGENTS.md](AGENTS.md)).
   Broker-specific parsing and all order paths need particular scrutiny.
7. The maintainer merges after CI and reviews pass; preserve atomic commits.

Use Conventional Commits:

```text
feat(kis): normalize domestic-equity ticker
fix(core): reject unsupported venues
test(kiwoom): cover missing market price
docs(spec): clarify ticker timestamps
ci: enforce Python lint and tests
```

## New broker adapters

Broker contributions should provide the official documentation links, supported
capability declaration, sanitized response fixtures, normalization examples,
and failure-mode tests. Do not commit credentials or personal financial data.

## 처음 기여한다면

버그 신고와 문서 수정도 환영합니다. 이슈에 먼저 남겨 주시면 겹치는 작업을 줄일 수 있습니다.
실제 키, 토큰, 계좌번호, 증권사 응답 원문은 이슈, 코드, 테스트에 넣지 마세요. 테스트에는 가짜 값만 씁니다.

## Development setup

Python 3.11 or newer.

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
```

These run the Python checks. Tests that need the Rust decoders are skipped until the
[native module](docs/usage/guide.ko.md#소스에서-설치) is built.

## Current state

The pre-alpha package has experimental market-data clients. Run the
[offline preflight](docs/usage/preflight.ko.md) with synthetic inputs only.
See `docs/specifications/` for draft designs before coding to them.
