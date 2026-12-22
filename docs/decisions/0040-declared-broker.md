# ADR 0040 — Declare a broker once

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked
for a connection that names the broker and the environment once. Updates the credential rule
in [ADR 0013](0013-public-fetch-ticker-surface.md) and the device rule in
[ADR 0026](0026-six-broker-tickers.md).

## Context

Every user had to copy about 80 lines that read key files, find the MAC address for Meritz and set
the opt-in flags. Copied code does not receive fixes.

## Decision

```python
broker = ktradelink.open_broker("kiwoom", "paper", account="1234")
broker.fetch_ticker("005930")
```

- **`open_broker(broker, environment, ...)`** returns the existing `BrokerClient`, so later calls do
  not repeat the broker. `connect()` and `BrokerEngine` keep their behavior.
- **The environment is a required argument** with no default. Paper and live keys live in separate
  folders, `~/.ktradelink/<broker>-<environment>`. Neither is ever used in place of the other.
- **Opt-ins.** The call itself accepts network access and the `documented_candidate` state for that
  client. Opening sends nothing. `allow_account` and `allow_orders` stay off by default. Live
  orders need one more, see [ADR 0041](0041-kiwoom-live-account-and-orders.md).
- **`load_credentials()`** reads the same files for use with `connect()` or `BrokerEngine`. Files are
  read only in these two calls, only from the documented folder or `key_dir`, never from the
  environment. Meritz has no paper environment, so `~/.ktradelink/meritz` is accepted too. If both
  Meritz folders exist, the call stops.
- **Loaded keys stay with their declaration.** `load_credentials("kiwoom", "live")` returns an object that
  `connect()` and `BrokerEngine` refuse for any other broker or environment, before any request. A
  `Credentials` object that the caller builds has no such record and works as before.
- **The key folder must not be a link.** A symbolic link, or a Windows junction or other reparse
  point, could make the live folder return paper keys. The default folders and `key_dir` are both
  checked, before listing and again after reading. Links higher in the path are followed.
- **Selecting an account.** `account` is matched against the end of the account number in the file
  names. No match, several matches, a missing half, a duplicate, a link or a file replaced between
  check and read stops the call. Errors carry a fixed reason, never a path, file name or number.
- **MAC address.** Meritz requires it on every request. These two calls look it up with
  `uuid.getnode()`, only for `"meritz"`, and refuse a value that `uuid` invented. `connect()`,
  importing the package and other brokers never look it up. It is sent to Meritz only.
- Local pacing is on, with a 10 second deadline per call, as in `BrokerEngine`.

## Limits

- The SDK cannot tell whether a key is a paper or a live key. A key in the wrong folder is sent to
  that folder's environment, where the broker decides.
- Key files stay in plain text on the user's disk. A keychain is not covered.
- A computer with several network adapters may report another address than the user expects.
- KIS and DB need their existing options, passed through to `connect()`.
