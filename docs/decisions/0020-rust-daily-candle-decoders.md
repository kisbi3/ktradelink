# ADR 0020: Offline Rust daily (`1d`) candle core, decoders and PyO3 binding

- Date: 2026-12-08 (Asia/Seoul)
- Status: **proposed for independent review; offline implementation only**.
  Not a public `fetch_ohlcv` API, no transport wiring and nothing is live-
  or paper-verified.
- Related: Issue #17; builds on ADR 0003 (`Candle`), ADR 0014 (`OrderBook`
  decoder pattern) and ADR 0019 (`_candle_plan`).

## Decision

1. **Pure Rust core (`crates/ktradelink-core/src/candle.rs`):**
   - Adds `Adjustment` (`Raw`/`Adjusted`), `is_valid_iso_date` (pure-`std`
     Gregorian check), `CandleInput`, `CoreCandle` (enforcing provenance,
     canonical `YYYY-MM-DD`, and `low <= open/close <= high` on exact
     decimal text), and `sort_and_validate_daily_candles` (ascending order,
     duplicate-date rejection).
   - Bumps `CONTRACT_VERSION` from **2** to **3**, so older native builds
     are rejected as incompatible rather than failing on a missing symbol.
2. **Offline decoders (`crates/ktradelink-decoders/src/candle.rs`):**
   - `decode_daily_candles_candidate(broker, symbol, venue, adjustment, payload)`
     supports **Kiwoom (`ka10081`, `adjusted` only)**, **LS (`t8451`)** and
     **DB (`CHARTDAY`)** for KRX caller context only. KIS, Toss and Meritz
     fail closed with `UnsupportedBroker`.
   - Enforces required root status (`return_code == 0`, `rsp_cd == "00000"`),
     strict JSON (duplicate keys rejected), unsigned decimal text (no
     `abs()`), no `""` → `0` coercion (G-E1), and LS `shcode` echo match
     when `t8451OutBlock.shcode` is present.
3. **PyO3 & Python seam (`bindings/python/src/lib.rs`, `src/ktradelink/_native.py`,
   `src/ktradelink/_candle_plan.py`):**
   - Adds `_decode_daily_candles_candidate`, `ktradelink._native.decode_daily_candles_candidate`
     and `decode_offline_daily_candle_response(plan, http_status=..., json_text=...)`
     returning `tuple[ktradelink.models.Candle, ...]`.
   - Python `Candle` remains the sole public model authority; `timestamp` is
     computed via `ktradelink.models.candle._session_anchor(session_date)`.

## Not verified (stated limits)

- **Nothing here is live- or paper-verified.**
- No transport wiring or public `BrokerClient.fetch_ohlcv` yet.
