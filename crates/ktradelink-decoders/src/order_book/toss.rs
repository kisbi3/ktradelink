//! Explicit variable-depth Toss domestic composite snapshots.

use super::{level_price, level_quantity, Row, Wire};
use crate::{
    child_object, error, object, required_identifier, required_status, DecodeError, DecodeKind,
    StrictJson, MAX_JSON_BYTES,
};
use std::cmp::Ordering;

use ktradelink_core::{is_valid_iso_date, BookLevel, CoreOrderBook, OrderBookInput, Venue};
use serde_json::Value;

// Narrow ISO subset: explicit KST or UTC, seconds through milliseconds only.
fn timestamp(row: &Row) -> Result<Option<u64>, DecodeError> {
    let bad = || error("timestamp", DecodeKind::InvalidField);
    let text = match row.get("timestamp") {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(s)) if s.is_ascii() => s,
        _ => return Err(bad()),
    };
    let (t, offset) = if let Some(s) = text.strip_suffix("+09:00") {
        (s, 9 * 3600)
    } else {
        (text.strip_suffix('Z').ok_or_else(bad)?, 0)
    };
    if t.len() < 19
        || !is_valid_iso_date(&t[..10])
        || &t[10..11] != "T"
        || &t[13..14] != ":"
        || &t[16..17] != ":"
    {
        return Err(bad());
    }
    let digits = |s: &str| -> Result<u64, DecodeError> {
        if !s.bytes().all(|b| b.is_ascii_digit()) {
            return Err(bad());
        }
        s.parse().map_err(|_| bad())
    };
    let ms = match &t[19..] {
        "" => 0,
        tail if tail.starts_with('.') && (2..=4).contains(&tail.len()) => {
            digits(&tail[1..])? * 10u64.pow((4 - tail.len()) as u32)
        }
        _ => return Err(bad()),
    };
    let (year, month, day) = (digits(&t[..4])?, digits(&t[5..7])?, digits(&t[8..10])?);
    let (h, m, s) = (
        digits(&t[11..13])?,
        digits(&t[14..16])?,
        digits(&t[17..19])?,
    );
    if year < 1970 || h > 23 || m > 59 || s > 59 {
        return Err(bad());
    }
    let leaps = |y: u64| y / 4 - y / 100 + y / 400;
    let before = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334][month as usize - 1];
    let days = (year - 1970) * 365 + leaps(year - 1) - leaps(1969) + before + day - 1
        + u64::from(month > 2 && leaps(year) > leaps(year - 1));
    let seconds = (days * 86400 + h * 3600 + m * 60 + s)
        .checked_sub(offset)
        .ok_or_else(bad)?;
    Ok(Some(seconds * 1000 + ms))
}

fn levels(row: &Row, key: &'static str) -> Result<Vec<BookLevel>, DecodeError> {
    let values = row
        .get(key)
        .and_then(Value::as_array)
        .ok_or_else(|| error(key, DecodeKind::InvalidField))?;
    let mut levels = values
        .iter()
        .map(|v| {
            let rank = object(v, key)?;
            let price = level_price(rank, "price", Wire::Text)?;
            let size = level_quantity(rank, "volume", Wire::Text)?;
            if price.is_zero() {
                return Err(error("price", DecodeKind::InvalidPrice));
            }
            Ok(BookLevel::new(price, size, "price")?)
        })
        .collect::<Result<Vec<_>, DecodeError>>()?;
    // The schema puts the lowest ask first, the publisher's examples the highest.
    // Only a whole reversed side is turned around. The core refuses any other order.
    let falling = matches!((levels.first(), levels.last()), (Some(first), Some(last))
        if first.price().numeric_cmp(last.price()) == Ordering::Greater);
    if key == "asks" && falling {
        levels.reverse();
    }
    Ok(levels)
}

pub(super) fn decode(
    symbol: &str,
    venue: Venue,
    payload: &str,
    limit: Option<usize>,
) -> Result<CoreOrderBook, DecodeError> {
    if venue != Venue::BrokerComposite {
        return Err(error("venue", DecodeKind::UnsupportedVenue));
    }
    if symbol.len() != 6
        || !symbol
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    {
        return Err(error("symbol", DecodeKind::CoreValidation));
    }
    if limit == Some(0) {
        return Err(error("limit", DecodeKind::InvalidLimit));
    }
    if limit.is_some_and(|n| n > 10) {
        return Err(error("limit", DecodeKind::DepthExceeded));
    }
    if payload.len() > MAX_JSON_BYTES {
        return Err(error("payload", DecodeKind::OversizedInput));
    }
    let StrictJson(raw) = serde_json::from_str::<StrictJson>(payload)
        .map_err(|_| error("payload", DecodeKind::InvalidJson))?;
    let root = object(&raw, "payload")?;
    if root.contains_key("error") {
        return Err(error("error", DecodeKind::SourceStatus));
    }
    let row = child_object(root, "result")?;
    required_status(row, "currency", "KRW")?;
    if row.contains_key("symbol") {
        required_identifier(row, "symbol", symbol)?
    }
    let full = CoreOrderBook::new(OrderBookInput {
        symbol: symbol.to_owned(),
        broker: "toss".into(),
        venue,
        bids: levels(row, "bids")?,
        asks: levels(row, "asks")?,
        timestamp: timestamp(row)?,
        retrieved_at: None,
        scope_description: Some("Toss domestic KRX + NXT price-aggregated book".into()),
    })?;
    let Some(n) = limit else { return Ok(full) };
    let mut capped = full.input().clone();
    capped.asks.truncate(n);
    capped.bids.truncate(n);
    CoreOrderBook::new(capped).map_err(Into::into)
}
