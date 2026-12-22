# Offline order-book (호가) decoder candidates

For the client method see [`fetch_order_book`](public-fetch-order-book.md).
The offline path here sends no requests and reads no credentials. It parses JSON **you** supply, shaped like
the publisher examples pinned in
[the evidence ledger](../brokers/order-book-evidence-2026-11-05.md), into the
existing `ktradelink.models.OrderBook`. Design: [ADR 0014](../decisions/0014-offline-order-book-candidates.md).

| Broker | Source shape | Decoder | Offline plan |
| --- | --- | --- | --- |
| `kis` | `FHKST01010200` `output1`, string values | yes | yes (live/paper) |
| `kiwoom` | `ka10004` root, strings, one optional sign on prices | yes | yes (live/mock) |
| `ls` | `t1101` `t1101OutBlock`, JSON integers, `shcode` echo | yes | **no**: t1101 has no venue selector |
| `db` | HOGA Out, five ranks, strings | yes | yes (live) |
| `toss` | variable-depth result, BROKER_COMPOSITE | yes | yes (live) |
| `meritz` | data, ten ranks, numeric, mandatory symbol | yes | yes (live) |

See [additional source evidence](../brokers/market-data-controls-2026-12-19.md).

## Requirements

The decoder lives in the optional native extension (contract version 7):

```bash
python -m pip install -e ".[dev]" "maturin==1.16.0"
python -m maturin develop --release --manifest-path bindings/python/Cargo.toml
```

## Decode a synthetic payload

```python
from pathlib import Path
from ktradelink._native import decode_order_book_candidate

text = Path("tests/fixtures/order_book/kis-fhkst01010200-synthetic.json").read_text()
book = decode_order_book_candidate("kis", "005930", "KRX", text, limit=5)
book.bids[0]        # OrderBookLevel(price=Decimal('70000'), quantity=12)
len(book.asks)      # 5
book.timestamp      # None: no source documents an absolute event time
```

## Plan, then decode a caller-supplied response

```python
from ktradelink._order_book_plan import (
    decode_offline_order_book_response, plan_order_book_request,
)

from pathlib import Path

text = Path("tests/fixtures/order_book/kiwoom-ka10004-synthetic.json").read_text(encoding="utf-8")
plan = plan_order_book_request("kiwoom", "005930", venue="KRX", environment="live")
plan.path, plan.json_body   # ('/api/dostk/mrkcond', '{"stk_cd":"005930"}')
book = decode_offline_order_book_response(plan, http_status=200, json_text=text)
```

`plan_order_book_request("ls", ...)` raises `QuotePlanUnavailable`.
A tampered plan, a status other than integer 200 or a non-text body is rejected before the
decoder runs.

## What the decoder guarantees

- Bids are strictly descending and asks strictly ascending. Toss asks sent
  wholly highest first are turned around ([ADR 0044](../decisions/0044-first-connection-gaps.md)).
  Other unordered or duplicate levels are errors and are never sorted. Crossed and locked books are kept.
- A level with a positive price keeps its quantity, even `0`.
- Fixed-depth routes omit trailing zero-price, zero-size pairs on each side
  ([ADR 0044](../decisions/0044-first-connection-gaps.md)). Only Kiwoom and Meritz have sent them so far.
  A side can be empty. A gap before a populated rank is `UnverifiedEmptyLevel`. Zero price with positive size is
  `InvalidPrice`. Toss arrays may be empty and reject zero prices.
- Only ka10004 prices may have a leading `+` or `-` ([ADR 0031](../decisions/0031-kiwoom-quote-prices.md)).
  The decoder checks magnitudes at every rank. Missing, `null`, blank,
  malformed or wrongly typed fields fail. Quantities stay unsigned.
- `limit` is per side, `1..10` (DB `1..5`). Above that cap it raises `DepthExceeded` and is
  never clamped. Ordering is checked on the full book first.
- A status is required: KIS `rt_cd "0"`, Kiwoom `return_code 0`, LS and DB
  `rsp_cd "00000"`, Meritz `rsp_cd "0000"`. Toss requires a KRW result
  object with no error.
- Error messages name a field and a kind only. They never include values.

## What it does not tell you

- That the JSON came from a broker, or which venue's book it is. `KRX` is
  the caller's context. KIS and Kiwoom responses do not echo the symbol.
- Real gateway types, empty-rank encoding or Kiwoom sign semantics. All are
  open questions in the ledger.
