# Broker evidence and verification status

These files record publisher documentation and examples. The
[usage guide](../usage/README.md) lists experimental client methods.
Gateway evidence is limited to the dated Kiwoom and Meritz read records
listed first. The only verified orders are of one share: KRX and US on Kiwoom's paper server, and US at Meritz.

- [Kiwoom paper reads, 2026-12-22, and KRX orders, 2026-12-23](kiwoom-paper-reads-2026-12-22.md)
- [Kiwoom US quotes, account reads and orders on the paper server, 2026-12-22](kiwoom-us-reads-2026-12-22.md)
- [Meritz US quotes on the live server, 2026-12-22](meritz-us-reads-2026-12-22.md)
- [US symbols and exchanges at six brokers, 2026-12-22](us-symbol-names-2026-12-22.md)
- [US quotes at KIS, LS, DB and Toss, documents only, 2026-12-22](us-quotes-four-brokers-2026-12-22.md)
- [Minute and tick bars at Kiwoom and Meritz, 2026-12-23](minute-and-tick-reads-2026-12-23.md)
- [KRX daily bars by market and session, 2026-12-23](daily-sessions-2026-12-23.md)
- [Trade lists, and trades and bars by market, 2026-12-23](trade-lists-2026-12-23.md)
- [Price and order book by market, 2026-12-23](quote-markets-2026-12-23.md)
- [Real-time trades and order books at Kiwoom and Meritz, 2026-12-23](real-time-quotes-2026-12-23.md)
- [Korean quotes of each market in market hours, 2026-12-24](market-hours-2026-12-24.md)
- [First live orders at Meritz, 2026-12-24](meritz-orders-2026-12-24.md)
- [Meritz token, ticker and HTTP 500 handling](meritz-ticker-2026-12-19.md)
- [Meritz order book, daily bars, account reads and error codes](meritz-reads-2026-12-22.md)
- [Six-broker ticker identity and response IDs](ticker-identity-2026-12-19.md)
- [Token failures and process ownership](auth-failures-2026-12-19.md)
- [Paper REST evidence and restrictions](paper-readiness-2026-12-19.md)

- [KIS market-data evidence](kis-market-data.md)
- [Kiwoom REST market-data evidence](kiwoom-market-data.md)
- [Original six-broker comparison](six-broker-common-surface.md)
- [Six-broker offline ticker evidence ledger](six-broker-ticker-decoders.md)
- [Six-broker quote request and authentication evidence](six-broker-quote-request-auth.md)
- [Order-book evidence and 2026-12-12 recheck](order-book-evidence-2026-11-05.md)
- [Six-broker candle (minute/day/week/month/year) evidence, 2026-11-05](candle-evidence-2026-11-05.md)
- [Six-broker market-operations (tick size, price limits, sessions, holidays, status) evidence, 2026-11-05](market-operations-evidence-2026-11-05.md)
- [Six-broker rate-limit and error-code evidence, 2026-11-05](rate-limit-error-evidence-2026-11-05.md)
- [Private offline request planner usage](../usage/offline-six-broker-request-plans.md)

The next step is to verify exact response schema/field-level semantics with
the current official specification and sanitized authorized responses. See
[Issue #2](https://github.com/kisbi3/ktradelink/issues/2).

## Offline account and order interfaces

- [Single-page account projections and evidence](prepaper-accounts-2026-12-19.md)
- [Cash-equity intent and external status evidence](prepaper-orders-2026-12-19.md)

These contracts use synthetic inputs. They do not grant account access
or introduce an order transport. The opt-in Kiwoom paper balance reads are
described in [ADR 0034](../decisions/0034-kiwoom-paper-account-reads.md), the paper orders in
[ADR 0035](../decisions/0035-kiwoom-paper-orders.md) and US paper orders in
[ADR 0045](../decisions/0045-kiwoom-us-paper-orders.md). Meritz account reads are in
[ADR 0038](../decisions/0038-meritz-daily-and-account-reads.md) and [ADR 0046](../decisions/0046-meritz-us-account-reads.md),
its order lookups and US minute bars in [ADR 0047](../decisions/0047-meritz-order-lookups-and-us-minutes.md)
and its live limit orders in [ADR 0048](../decisions/0048-meritz-limit-orders.md).
