# ADR 0051 — Real-time trades and order books

**Accepted 2026-12-23** for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer approved the design and short
market-data connections. The [server record](../brokers/real-time-quotes-2026-12-23.md) says what was seen. It builds on the
[2026-11-05 evidence and its gates](../brokers/websocket-evidence-2026-11-05.md#10-implementation-gates) and on
[ADR 0030](0030-bounded-async-and-stream-state.md).

> **Extended by [ADR 0055](0055-real-time-market-choice.md):** Korean shares can also be streamed from NXT or both markets combined.

## Scope of the first version

Trades and ten-level order books, for KRX and US symbols, at Kiwoom and Meritz. Market data only.

| | Kiwoom | Meritz |
| --- | --- | --- |
| Servers | live and paper | live only |
| Address | `wss://api.kiwoom.com:10000`, `wss://mockapi.kiwoom.com:10000` | `wss://openapi.imeritz.com:29443/websocket` |
| Sign-in | a `LOGIN` message with the access token | the access token in every subscription |
| KRX trades, book | `0B`, `0D` on `/api/dostk/websocket` | `ohhts_stck_cntg`, `ohhts_stck_aspr` |
| US trades | `FE` on `/api/us/websocket` | `ohhts_exst_cntd` (Korean daytime), `ohhts_exst_cntg` (regular), `ohhts_exst_cnta` (after) |
| US book | `FT` | `ohhts_exst_aspr` |
| Connections | **one per account**, KRX and US together | two per HTS ID |
| Subscriptions | not published | 20 per connection |

Sources: Kiwoom's
[specification and client](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/tree/9234fda16a6631588e210a608cabf66186dc40ef) and the notes in its
[plugin](https://github.com/Kiwoom-Securities/kiwoom-plugin/tree/7dcf8218f2fc791082decd48932dfdc4276a769e); Meritz's specification export of 2026-12-22
17:59:01 (SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df`) and its
[limit notice](https://openapi.imeritz.com/api/forums/10000000-0000-0011-0000-000000000001/posts/3dc11098-4ce4-4695-abf5-4c7aa194cb9d), all read 2026-12-23.

What the plugin's authors measured matters here:

- A second Kiwoom connection of the same account **closes the first one** with code 1000 and the text `Bye`. This also
  happens between the KRX and the US address.
- A Kiwoom connection once stayed open and silent for 49 minutes. An open socket does not prove fresh data.

## Use

```text
with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    with broker.stream(["005930", "000660"], channels=("trades", "order_book")) as stream:
        for event in stream:
            ...
```

- The symbols, channels and `venue` are fixed for one stream. Another selection is another stream.
- `event` is a `StreamTrade`, a `StreamBook` or a `StreamGap`. `stream.read(timeout=5)` returns `None` when nothing came.
- `AsyncBrokerEngine` gets the same as an async iterator.
- `StreamTrade` has the price, the volume of this trade, the cumulative volume, the reported clock time and `received_at`, the
  time at which this computer got it. `delayed` shows Meritz's own flag for US quotes.
- **`side` is set only for Korean trades.** At Kiwoom it comes from the documented sign of the volume. At Meritz it follows the observed meaning
  of the code since [ADR 0055](0055-real-time-market-choice.md), and `side_code` has the code itself. The sign
  of Kiwoom's US volumes, which the specification does not explain, is passed on unnamed as `side_code`.
- **`timestamp` is set only when the broker sends a date.** KRX messages have none at either broker, and Kiwoom's US books
  have none either, so it is `None` there.
- A stream needs the same network consent as other quotes, and no account or order opt-in.

## Safety rules

1. **A lost connection is always visible.** The stream yields `StreamGap` before any later data. An attempt that delivers quotes and
   then fails before every subscription is confirmed gets a gap of its own. Missing trades are not filled in, and nothing is taken from
   another source.
2. **Reconnecting is limited.** Three attempts, after 2, 4 and 8 seconds. The count starts again when a connection lasted a minute. Then
   the stream ends with an error. The same subscriptions are sent again; nothing else ever is.
3. **Only a loss that may pass by itself is followed by an attempt:** a dropped line, no answer, an HTTP 5xx, or one of the closing codes 1001,
   1005, 1006, 1011 to 1014. Everything else ends the stream at once: any refusal, other HTTP statuses, other closing codes, a certificate that
   is not trusted, a failed token request, and a message that breaks the protocol or exceeds 1 MiB. An HTTP status counts as soon as it has
   arrived, even when the rest of the answer is cut off. A beginning that is not HTTP ends the stream too.
4. **No fight over the one connection.** Kiwoom's 1000 means that another connection took over, so the stream ends. Reconnecting would throw
   that one out, and it would do the same. What Meritz means by 1000 is not known. There it counts as a lost line.
5. **Silence is shown, not judged.** Meritz says that quiet periods are normal. `last_received_at` tells how old the last message is.
6. **A slow program loses data visibly.** Messages wait in a queue of fixed size. When it is full, the oldest are dropped and a
   `StreamGap` says how many. A lost connection stays visible even then.
7. **An unreadable message ends the stream** with an error. That includes a book with a missing rank, which is not an empty one. Unknown
   message kinds are counted and never shown as data.
8. **An answer must fit its request.** Meritz's must have `tr_type` 1 and may name the share. Kiwoom's must have a `return_code`. Another
   action, another share, an answer to nothing, such as a removal, and quotes with a failure code end the stream. Meritz's `rsp_cd` counts at the root, in the
   header and in the body, and Kiwoom's `return_code` at the root. A failure there wins over a success code elsewhere and over a message that calls itself a ping. Each connection starts
   with nothing confirmed. Quotes of a request without its answer wait for it and are dropped if it is refused. Meritz's
   three feeds for the trades of a US share are separate requests here. Quotes of something not
   requested yet on this connection end the stream.
9. **Meritz acknowledges symbols that do not exist.** A stream therefore checks each symbol with one ordinary quote first.
10. **Tokens stay secret.** The library's own message log is switched off, because it would contain them. Errors carry no message
    text, a side code longer than one character is refused, and a finished stream keeps no exception, whose frames would hold the token. Redirects, proxies from the environment and
    compression are off. TLS is verified as for other requests.
11. **One Kiwoom stream per client.** A second one is refused before connecting. The place is free again only when the first one's thread
    has ended.
12. **A cancelled opening sends nothing more.** A request already written is finished. No other one is written, and nothing connects,
    also when the cancellation comes while a request is connecting. On the WebSocket the last check is where the library writes to the
    connection. It covers the handshake, sign-in, registrations and answers to the broker's ping messages. Only WebSocket control frames of the closing are
    still sent: the close frame and, if the server's own ping came just before it, the pong that the protocol requires. `close()` waits up to five seconds. If a token request takes longer, `closed` stays `False` until the thread has ended.
    `AsyncBrokerEngine.aclose()` waits the same way without holding up the event loop.

## Dependency

[`websockets`](https://pypi.org/project/websockets/) (BSD-3-Clause, no dependencies of its own, Python 3.11 or newer). Kiwoom's own client uses
it. Writing the protocol again would be riskier. It becomes a normal dependency, so that nothing extra must be installed.

**Its asyncio client is used, in the stream's own thread.** Its threaded client was tried first and one CI run failed. Over TLS
to a local server, 4 of 3,000 connections of version 17.4 and 49 of about 2,100 of version 15.0 failed, nearly all because the answer to
the handshake was never seen. The asyncio client had none in 6,000, and the finished stream none in 13,026. The cause inside the
library was not traced.

## What the servers settled

1. **Path.** `/api/dostk/websocket` and `/api/us/websocket` work. The [portal page](https://openapi.kiwoom.com/guide/apiGuideContents/14/0B)'s
   `/api/websocket` was not tried.
2. **Kiwoom's messages** are as in its client: an answer to `LOGIN`, one to `REG`, and a `PING` about every ten seconds that goes back
   unchanged.
3. **US trade times at Kiwoom.** `22` and `51020` are the New York date and time, in whole minutes.
4. **Meritz needs one registration at a time.** Six at once were all confirmed under the last name and no data came. The stream
   sends the next one after the answer to the one before.
5. **Meritz** needed no `mac_address`, sent no ping, and shows after-market KRX trades in the ordinary feed. A row whose
   `hour_cls_code` is not `"0"` announces an expected price and is counted in `ignored`.
6. **US quotes at Meritz** were marked as not delayed.
7. **A Kiwoom price can have a blank in place of the sign.** Exactly one blank before the digits is accepted, in prices only.

Still unknown: how Meritz ends a connection, how long either server keeps one, and what either does at the opening and the close.

## Limits of this library

- At most 100 Kiwoom subscriptions, because no number is published. Meritz: 20, of which a US share takes three for trades, because
  each session has its own feed.
- One Kiwoom stream and two Meritz streams per client. Other clients and programs cannot be seen.
- The check of each share before a Kiwoom stream waits 1.2 seconds between shares. At the usual 0.334 seconds the paper server
  answered HTTP 429 during the checks of six KRX shares.
- `stream()` returns after the server accepted every subscription, so a refusal is raised there and not later.

## Not in the first version

Notices of the user's own orders and fills, NXT and combined venues (added by ADR 0055), expected prices, changing the symbols of an open stream, and the
other four brokers. KIS stays closed: it documents an unencrypted address only.
