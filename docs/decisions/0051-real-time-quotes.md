# ADR 0051 — Real-time trades and order books

**Proposed 2026-12-23** for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for this design. **Nothing here is
implemented, and no WebSocket has been opened.** It builds on the
[2026-11-05 evidence and its gates](../brokers/websocket-evidence-2026-11-05.md#10-implementation-gates) and on
[ADR 0030](0030-bounded-async-and-stream-state.md).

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

## Proposed use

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
  time at which this computer got it. `side` is set only where the publisher documents it. `delayed` shows Meritz's
  own flag for US quotes.
- **`timestamp` is set only when the broker sends a date.** KRX messages have none at either broker, so it is `None` there.
- A stream needs the same network consent as other quotes, and no account or order opt-in.

## Safety rules

1. **A lost connection is always visible.** The stream yields `StreamGap` before any later data. Missing trades are not filled
   in, and nothing is taken from another source.
2. **Reconnecting is limited.** Three attempts, after 2, 4 and 8 seconds. The count starts again after a minute of data. Then the
   stream ends with an error. The same subscriptions are sent again; nothing else ever is.
3. **No fight over the one connection.** When Kiwoom closes with 1000, or Meritz reports too many sessions (`WSC00110`), the
   stream ends at once. Reconnecting would throw out another program, which would do the same.
4. **Silence is shown, not judged.** Meritz says that quiet periods are normal. `last_received_at` tells how old the last message is.
5. **A slow program loses data visibly.** Messages wait in a queue of fixed size. When it is full, the oldest are dropped and a
   `StreamGap` says how many.
6. **An unreadable message ends the stream** with an error. Unknown message kinds are counted and never shown as data.
7. **Meritz acknowledges symbols that do not exist.** A stream therefore checks each symbol with one ordinary quote first.
8. **Tokens stay secret.** The library's own message log is switched off, because it would contain them. Errors carry no message
   text. Redirects, proxies from the environment and compression are off. TLS is verified as for other requests.
9. **One Kiwoom stream per client.** A second one is refused before connecting.

## Dependency

[`websockets`](https://pypi.org/project/websockets/) (BSD-3-Clause, no dependencies of its own, Python 3.11 or newer). Kiwoom's own client uses
it. Writing the protocol again would be riskier. It becomes a normal dependency, so that nothing extra must be installed.

## To find out on the servers first

Each needs the maintainer's permission. The rules above are checked against the answers before the methods are written.

1. Kiwoom's path. The specification and the client say `/api/dostk/websocket`; the
   [portal page](https://openapi.kiwoom.com/guide/apiGuideContents/14/0B) says `/api/websocket`. The first is tried. The second is not tried by
   itself.
2. Whether Kiwoom's `LOGIN`, `PING` and acknowledgements look as in its client, and how often `PING` comes.
3. The meaning of `20`, `22` and `51020` in Kiwoom's US trades, whose names are only time, trade date and local trade time.
4. Whether Meritz needs `mac_address` here, sends anything while quiet, and shows after-market KRX trades.
5. Whether US quotes at Meritz are marked as delayed.
6. How both servers end a connection.

## Not in the first version

Notices of the user's own orders and fills, NXT and combined venues, expected prices, changing the symbols of an open stream, and the
other four brokers. KIS stays closed: it documents an unencrypted address only.
