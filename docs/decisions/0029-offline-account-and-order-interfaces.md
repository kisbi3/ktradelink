# ADR 0029 — Account pages and external reports before account access

Proposed 2026-12-19 KST for #58. Pending independent review and maintainer
approval. No account authorization or expansion of network capabilities.

## Separate inputs from reported facts

Accept synthetic, already parsed pages only. A caller supplies the broker,
environment, TR and query context. Validate exact status and distinguish
absent values, empty holdings and zero. Keep deposit, orderable amount and
symbol-dependent capacity separate. Do not aggregate pages, infer a venue
or silently convert a holding identifier to a market-data symbol. Raw
wire parsing and account identity checks remain outside this interface.

Recheck the supplied source at each account page boundary. After a successful
status, accept each recognized account field only in its projection and at
its defined level. Reject the whole page on a conflict, even for an empty
or null field. Ignore unrelated metadata without traversing it. This local
fixture rule cannot identify the originating request or distinguish two
responses with the same shape.

Represent intentions independently of observations. Local references are
correlation labels. Recheck the broker, environment, venue, symbol and
nonzero UUID at each input boundary, including amendment and cancellation
targets. Each observation requires the caller to have established
its order and source identity. Do not convert missing data, zero remaining
or a transport outcome into a fill or an authorization to resubmit. Keep
unsupported statuses unknown. No broker request builder, persistence,
matching or account access is added.

See the [account page guide](../brokers/prepaper-accounts-2026-12-19.md)
and [order observations](../brokers/prepaper-orders-2026-12-19.md) for the
publisher fields, restrictions and reproducible synthetic examples.
