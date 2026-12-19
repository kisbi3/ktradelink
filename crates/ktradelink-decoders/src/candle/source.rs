//! Daily observations outside the public regular-session contract.
//! Retain request selectors without promoting ambiguous adjustment/session semantics.

use super::{child_array, strict_text_price, strict_text_u64, yyyymmdd_date, Row};
use crate::{
    child_object, error, object, required_identifier, required_status, required_str, Broker,
    DecodeError, DecodeKind, StrictJson, MAX_JSON_BYTES,
};
use ktradelink_core::{is_valid_iso_date, Price, Venue};
use serde_json::Value;
use std::cmp::Ordering;

#[derive(Debug)]
pub struct SourceDay {
    pub date: String,
    pub open: Price,
    pub high: Price,
    pub low: Price,
    pub close: Price,
    pub volume: u64,
}

fn toss_day(row: &Row) -> Result<String, DecodeError> {
    let s = required_str(row, "timestamp")?;
    if !s.is_ascii()
        || s.len() < 10
        || !is_valid_iso_date(&s[..10])
        || !matches!(&s[10..], "T00:00:00+09:00" | "T00:00:00.000+09:00")
    {
        return Err(error("timestamp", DecodeKind::InvalidField));
    }
    Ok(s[..10].into())
}

fn number(row: &Row, key: &'static str) -> Result<u64, DecodeError> {
    row.get(key)
        .and_then(Value::as_u64)
        .ok_or_else(|| error(key, DecodeKind::InvalidField))
}

pub fn decode_source_days(
    broker: Broker,
    symbol: &str,
    venue: Venue,
    selector: &str,
    payload: &str,
) -> Result<Vec<SourceDay>, DecodeError> {
    if symbol.len() != 6
        || !symbol
            .bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    {
        return Err(error("symbol", DecodeKind::CoreValidation));
    }
    match (broker, venue, selector) {
        (Broker::Kis | Broker::Meritz, Venue::Krx, "0" | "1")
        | (Broker::Toss, Venue::BrokerComposite, "true" | "false") => {}
        _ => return Err(error("source", DecodeKind::InvalidField)),
    }
    if payload.len() > MAX_JSON_BYTES {
        return Err(error("payload", DecodeKind::OversizedInput));
    }
    let StrictJson(raw) = serde_json::from_str::<StrictJson>(payload)
        .map_err(|_| error("payload", DecodeKind::InvalidJson))?;
    let root = object(&raw, "payload")?;
    let rows = match broker {
        Broker::Kis => {
            required_status(root, "rt_cd", "0")?;
            required_identifier(child_object(root, "output1")?, "stck_shrn_iscd", symbol)?;
            let rows = child_array(root, "output2")?;
            if rows.len() > 100 {
                return Err(error("output2", DecodeKind::OversizedInput));
            }
            rows
        }
        Broker::Meritz => {
            required_status(root, "rsp_cd", "0000")?;
            child_array(root, "data")?
        }
        Broker::Toss => {
            if root.contains_key("error") {
                return Err(error("error", DecodeKind::SourceStatus));
            }
            let result = child_object(root, "result")?;
            if result.contains_key("symbol") {
                required_identifier(result, "symbol", symbol)?
            }
            let rows = child_array(result, "candles")?;
            if rows.len() > 200 {
                return Err(error("candles", DecodeKind::OversizedInput));
            }
            rows
        }
        _ => return Err(error("broker", DecodeKind::UnsupportedBroker)),
    };
    let mut result: Vec<SourceDay> = Vec::with_capacity(rows.len());
    for item in rows {
        let row = object(item, "row")?;
        let day = match broker {
            Broker::Kis => SourceDay {
                date: yyyymmdd_date(row, "stck_bsop_date")?,
                open: strict_text_price(row, "stck_oprc")?,
                high: strict_text_price(row, "stck_hgpr")?,
                low: strict_text_price(row, "stck_lwpr")?,
                close: strict_text_price(row, "stck_clpr")?,
                volume: strict_text_u64(row, "acml_vol")?,
            },
            Broker::Meritz => {
                let price =
                    |k| Price::parse(&number(row, k)?.to_string(), k).map_err(DecodeError::from);
                SourceDay {
                    date: yyyymmdd_date(row, "date")?,
                    open: price("oprc")?,
                    high: price("hprc")?,
                    low: price("lprc")?,
                    close: price("stck_clpr")?,
                    volume: number(row, "acml_vol")?,
                }
            }
            Broker::Toss => {
                required_status(row, "currency", "KRW")?;
                SourceDay {
                    date: toss_day(row)?,
                    open: strict_text_price(row, "openPrice")?,
                    high: strict_text_price(row, "highPrice")?,
                    low: strict_text_price(row, "lowPrice")?,
                    close: strict_text_price(row, "closePrice")?,
                    volume: strict_text_u64(row, "volume")?,
                }
            }
            _ => return Err(error("broker", DecodeKind::UnsupportedBroker)),
        };
        for p in [&day.open, &day.close] {
            if day.low.numeric_cmp(p) == Ordering::Greater
                || day.high.numeric_cmp(p) == Ordering::Less
            {
                return Err(error("ohlc", DecodeKind::InvalidField));
            }
        }
        if broker != Broker::Kis && result.last().is_some_and(|prev| prev.date <= day.date) {
            return Err(error("date", DecodeKind::InvalidField));
        }
        result.push(day)
    }
    result.sort_by(|a, b| a.date.cmp(&b.date));
    if result.windows(2).any(|pair| pair[0].date == pair[1].date) {
        return Err(error("date", DecodeKind::InvalidField));
    }
    Ok(result)
}
