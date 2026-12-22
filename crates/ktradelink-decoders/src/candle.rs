//! Daily (`1d`) candle decoders. Keep Kiwoom regular-session ka11081 separate
//! from the offline ka10081, LS t8451 and DB CHARTDAY candidates (ADR 0020).
//! See docs/brokers for the route-specific evidence. No HTTP, auth,
//! pagination, venue inference, float conversion or `""` -> 0 coercion.

mod source;
pub use source::{decode_source_days, SourceDay};

use ktradelink_core::{
    is_valid_iso_date, sort_and_validate_daily_candles, Adjustment, CandleInput, CoreCandle,
    Price, Venue,
};
use serde_json::{Map, Value};

use super::{
    error, kiwoom_volume, object, required_identifier, required_status, Broker, DecodeError, DecodeKind,
    StrictJson, MAX_JSON_BYTES,
};

type Row = Map<String, Value>;

fn required_integer_zero(record: &Row, key: &'static str) -> Result<(), DecodeError> {
    match record.get(key) {
        None | Some(Value::Null) => Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::Number(n)) if n.as_u64() == Some(0) => Ok(()),
        Some(_) => Err(error(key, DecodeKind::SourceStatus)),
    }
}

fn child_array<'a>(record: &'a Row, key: &'static str) -> Result<&'a [Value], DecodeError> {
    match record.get(key) {
        None | Some(Value::Null) => Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::Array(items)) => Ok(items.as_slice()),
        Some(_) => Err(error(key, DecodeKind::InvalidEnvelope)),
    }
}

/// Convert `YYYYMMDD` ASCII digits into canonical `YYYY-MM-DD`.
fn yyyymmdd_date(row: &Row, key: &'static str) -> Result<String, DecodeError> {
    let raw = match row.get(key) {
        None | Some(Value::Null) => return Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::String(s)) => s.as_str(),
        Some(_) => return Err(error(key, DecodeKind::InvalidField)),
    };
    if raw.len() != 8 || !raw.bytes().all(|b| b.is_ascii_digit()) {
        return Err(error(key, DecodeKind::InvalidField));
    }
    let iso = format!("{}-{}-{}", &raw[0..4], &raw[4..6], &raw[6..8]);
    if !is_valid_iso_date(&iso) {
        return Err(error(key, DecodeKind::InvalidField));
    }
    Ok(iso)
}

fn strict_text_price(row: &Row, key: &'static str) -> Result<Price, DecodeError> {
    let raw = match row.get(key) {
        None | Some(Value::Null) => return Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::String(s)) => s.as_str(),
        Some(_) => return Err(error(key, DecodeKind::InvalidPrice)),
    };
    Price::parse(raw, key).map_err(|_| error(key, DecodeKind::InvalidPrice))
}

/// LS `t8451` field table specifies String while publisher examples send JSON
/// integers (G-U1). Accept either unsigned integer or unsigned decimal text.
fn ls_price(row: &Row, key: &'static str) -> Result<Price, DecodeError> {
    let text = match row.get(key) {
        None | Some(Value::Null) => return Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) if n.is_u64() => n.to_string(),
        Some(_) => return Err(error(key, DecodeKind::InvalidPrice)),
    };
    Price::parse(&text, key).map_err(|_| error(key, DecodeKind::InvalidPrice))
}

fn strict_text_u64(row: &Row, key: &'static str) -> Result<u64, DecodeError> {
    match row.get(key) {
        None | Some(Value::Null) => Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::String(s)) if !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) => {
            s.parse::<u64>().map_err(|_| error(key, DecodeKind::InvalidField))
        }
        Some(_) => Err(error(key, DecodeKind::InvalidField)),
    }
}

fn ls_u64(row: &Row, key: &'static str) -> Result<u64, DecodeError> {
    match row.get(key) {
        None | Some(Value::Null) => Err(error(key, DecodeKind::MissingRequired)),
        Some(Value::String(s)) if !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) => {
            s.parse::<u64>().map_err(|_| error(key, DecodeKind::InvalidField))
        }
        Some(Value::Number(n)) => n.as_u64().ok_or_else(|| error(key, DecodeKind::InvalidField)),
        Some(_) => Err(error(key, DecodeKind::InvalidField)),
    }
}

/// DB CHARTDAY field table names `CntgVol` while the example returns `AcmlVol`.
/// Reject ambiguity when both appear; never coerce `""` to 0 (G-E1).
fn db_volume(row: &Row) -> Result<Option<u64>, DecodeError> {
    let has_cntg = row.contains_key("CntgVol");
    let has_acml = row.contains_key("AcmlVol");
    match (has_cntg, has_acml) {
        (true, true) => Err(error("CntgVol", DecodeKind::InvalidField)),
        (true, false) => strict_text_u64(row, "CntgVol").map(Some),
        (false, true) => strict_text_u64(row, "AcmlVol").map(Some),
        (false, false) => Ok(None),
    }
}

/// Offline daily (`1d`) candle decoder candidate for KRX caller context only.
///
/// Output is always sorted ascending by `session_date` with duplicate dates
/// rejected. KIS, Toss and Meritz fail closed with `UnsupportedBroker`.
pub fn decode_daily_candles_candidate(
    broker: Broker,
    symbol: &str,
    venue: Venue,
    adjustment: Adjustment,
    payload: &str,
) -> Result<Vec<CoreCandle>, DecodeError> {
    decode_page(Chart::Offline(broker), symbol, venue, adjustment, payload)
}

/// Decode only the regular-session ka11081 shape. The caller separately
/// binds the HTTP api-id, the environment and the requested date interval.
pub fn decode_kiwoom_regular_daily_candidate(
    symbol: &str,
    venue: Venue,
    adjustment: Adjustment,
    payload: &str,
) -> Result<Vec<CoreCandle>, DecodeError> {
    if symbol.len() != 6 || !symbol.bytes().all(|b| b.is_ascii_digit()) {
        return Err(error("symbol", DecodeKind::CoreValidation));
    }
    decode_page(Chart::KiwoomRegular, symbol, venue, adjustment, payload)
}

#[derive(Clone, Copy)]
enum Chart {
    Offline(Broker),
    KiwoomRegular,
}

fn decode_page(
    chart: Chart,
    symbol: &str,
    venue: Venue,
    adjustment: Adjustment,
    payload: &str,
) -> Result<Vec<CoreCandle>, DecodeError> {
    let broker = match chart {
        Chart::Offline(broker) => broker,
        Chart::KiwoomRegular => Broker::Kiwoom,
    };
    match broker {
        Broker::Kiwoom | Broker::Ls | Broker::Db => {}
        Broker::Kis | Broker::Toss | Broker::Meritz => {
            return Err(error("broker", DecodeKind::UnsupportedBroker));
        }
    }
    if venue != Venue::Krx {
        return Err(error("venue", DecodeKind::UnsupportedVenue));
    }
    if symbol.is_empty() || !symbol.bytes().all(|b| b.is_ascii_graphic()) {
        return Err(error("symbol", DecodeKind::CoreValidation));
    }
    if broker == Broker::Kiwoom && adjustment != Adjustment::Adjusted {
        return Err(error("adjustment", DecodeKind::CoreValidation));
    }
    if payload.len() > MAX_JSON_BYTES {
        return Err(error("payload", DecodeKind::OversizedInput));
    }
    let StrictJson(raw) = serde_json::from_str::<StrictJson>(payload)
        .map_err(|_| error("payload", DecodeKind::InvalidJson))?;
    let root = object(&raw, "payload")?;

    let rows = match broker {
        Broker::Kiwoom => {
            required_integer_zero(root, "return_code")?;
            match chart {
                Chart::Offline(_) => child_array(root, "stk_dt_pole_chart_qry")?,
                Chart::KiwoomRegular => {
                    required_identifier(root, "stk_cd", symbol)?;
                    if root.contains_key("stk_dt_pole_chart_qry") {
                        return Err(error("result_list", DecodeKind::InvalidEnvelope));
                    }
                    child_array(root, "result_list")?
                }
            }
        }
        Broker::Ls => {
            required_status(root, "rsp_cd", "00000")?;
            // Absence is allowed for these offline candidates. A present
            // malformed summary must not bypass the optional symbol check.
            if let Some(value) = root.get("t8451OutBlock") {
                let summary = object(value, "t8451OutBlock")?;
                if summary.contains_key("shcode") {
                    required_identifier(summary, "shcode", symbol)?;
                }
            }
            child_array(root, "t8451OutBlock1")?
        }
        Broker::Db => {
            required_status(root, "rsp_cd", "00000")?;
            child_array(root, "Out")?
        }
        _ => unreachable!(),
    };

    let mut candles = Vec::with_capacity(rows.len());
    for item in rows {
        let row = object(item, "row")?;
        let (session_date, open, high, low, close, volume) = match broker {
            Broker::Kiwoom => (
                yyyymmdd_date(row, "dt")?,
                strict_text_price(row, "open_pric")?,
                strict_text_price(row, "high_pric")?,
                strict_text_price(row, "low_pric")?,
                strict_text_price(row, "cur_prc")?,
                Some(kiwoom_volume(strict_text_u64(row, "trde_qty")?)
                    .ok_or_else(|| error("trde_qty", DecodeKind::SaturatedVolume))?),
            ),
            Broker::Ls => (
                yyyymmdd_date(row, "date")?,
                ls_price(row, "open")?,
                ls_price(row, "high")?,
                ls_price(row, "low")?,
                ls_price(row, "close")?,
                Some(ls_u64(row, "jdiff_vol")?),
            ),
            Broker::Db => (
                yyyymmdd_date(row, "Date")?,
                strict_text_price(row, "Oprc")?,
                strict_text_price(row, "Hprc")?,
                strict_text_price(row, "Lprc")?,
                strict_text_price(row, "Prpr")?,
                db_volume(row)?,
            ),
            _ => unreachable!(),
        };
        if matches!(chart, Chart::KiwoomRegular) {
            // Nonnegative Seoul midnight labels only. Until zero-price
            // semantics are documented, reject them without changing volume.
            if session_date.as_str() < "1970-01-02" {
                return Err(error("dt", DecodeKind::InvalidField));
            }
            for (key, price) in [
                ("open_pric", &open), ("high_pric", &high),
                ("low_pric", &low), ("cur_prc", &close),
            ] {
                if price.is_zero() {
                    return Err(error(key, DecodeKind::InvalidPrice));
                }
            }
        }
        let candle = CoreCandle::new(CandleInput {
            symbol: symbol.to_owned(),
            venue,
            broker: broker.as_str().to_owned(),
            session_date,
            open,
            high,
            low,
            close,
            volume,
            adjustment,
            scope_description: None,
        })?;
        candles.push(candle);
    }

    sort_and_validate_daily_candles(candles).map_err(Into::into)
}
