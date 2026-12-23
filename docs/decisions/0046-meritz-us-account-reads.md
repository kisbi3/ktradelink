# ADR 0046 — US cash and shares of a Meritz account

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer approved the two reads.
Extends [ADR 0038](0038-meritz-daily-and-account-reads.md). Meritz has no paper environment, so this is a **live account**.
No order method is added for Meritz.

## Evidence

[Meritz Open API portal](https://openapi.imeritz.com/) specification export, `generatedAt` 2026-12-22 17:59:01,
SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df`.

| Method with `venue="US"` | API | Request | Values |
| --- | --- | --- | --- |
| `fetch_balance` | obtro_acnt_151r | `GET /trading/v1/overseas/orders/estimate?intg_marg_iqry_yn=N` | `stnd_deps_camt`, `oder_crnc_oder_able_camt` |
| `fetch_positions` | obtro_oder_110r | `GET /accounts/v1/me/overseas/holdings` | `iscd`, `ovrs_stck_symb_iscd`, `isnm`, `rmnd_dqty`, `seln_able_dqty`, `avrg_unpr`, `psnt_prc`, `frcr_vltn_amt`, `vltn_prls_camt`, `vltn_ert` |

On 2026-12-23 both requests were answered by the live server at `84a030be2ca6d8ba74ec3eaa2a0664af90c9f98c` and decoded
without an error, one request each. What the account contained is deliberately not recorded here.

## Decision

- **The estimate route is a read.** It takes no symbol, price or quantity and sends nothing to a market. It was chosen over
  `GET /accounts/v1/me/overseas/currencies` because it reports the deposit and the orderable dollars in one answer.
- **`intg_marg_iqry_yn=N`** asks for the general basis instead of integrated margin.
- **Dollars only.** `Balance` is the single USD row and `currency` is `USD`. Without such a row the error detail is
  `data: NoDollarRow`, also for code `5820`. It is never read as zero. The withdrawable amount is not in the answer, so it is `None`.
- **Holdings in another currency are left out.** A row without a currency refuses the whole list. `()` means that the
  broker listed no holding in dollars.
- **Two codes.** `broker_symbol` is `iscd`, such as `AAPL.OQ`. `symbol` is the plain `AAPL`, which quotes accept.
- **Fractional shares.** `rmnd_dqty` has ten decimals. A whole count is an `int`, as everywhere else. A fraction stays an exact
  `Decimal`, so the type of `Position.quantity` and `sellable_quantity` is now `int | Decimal`.
- **More than 30 rows** come in several pages. They raise `IncompleteAccountData`, as in ADR 0038.
- The opt-ins, status codes, privacy rules and single request of ADR 0038 apply unchanged.

## Not established

- Whether amounts equal the broker's own screen.
- Fractional shares and a list of several pages were tested with synthetic answers only.
- How `BRK.B` is written in `ovrs_stck_symb_iscd`.
- Orders, order lookups, continuation and integrated margin are out of scope.
