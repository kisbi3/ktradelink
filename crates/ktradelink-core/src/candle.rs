//! Normalized daily (`1d`) regular-session equity candles.
//! Mirrors `ktradelink.models.Candle`: canonical `YYYY-MM-DD`, unsigned
//! fixed-decimal OHLC satisfying `low <= open/close <= high`, optional share
//! volume, explicit `raw`/`adjusted` provenance, ascending date order with no
//! duplicate session dates.

use std::cmp::Ordering;

use crate::{validate_provenance, CoreError, ErrorKind, Price, Venue};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Adjustment {
    Raw,
    Adjusted,
}

impl Adjustment {
    pub fn parse(value: &str) -> Result<Self, CoreError> {
        match value {
            "raw" => Ok(Self::Raw),
            "adjusted" => Ok(Self::Adjusted),
            _ => Err(CoreError { field: "adjustment", kind: ErrorKind::InvalidAdjustment }),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Raw => "raw",
            Self::Adjusted => "adjusted",
        }
    }
}

/// Pure-std Gregorian calendar check for canonical `YYYY-MM-DD`.
pub fn is_valid_iso_date(text: &str) -> bool {
    let bytes = text.as_bytes();
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return false;
    }
    let digits = |slice: &[u8]| -> Option<u32> {
        if !slice.iter().all(u8::is_ascii_digit) {
            return None;
        }
        std::str::from_utf8(slice).ok()?.parse::<u32>().ok()
    };
    let (Some(year), Some(month), Some(day)) =
        (digits(&bytes[0..4]), digits(&bytes[5..7]), digits(&bytes[8..10]))
    else {
        return false;
    };
    if year == 0 || !(1..=12).contains(&month) || day == 0 {
        return false;
    }
    let leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
    let max_day = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => return false,
    };
    day <= max_day
}

#[derive(Debug, Clone)]
pub struct CandleInput {
    pub symbol: String,
    pub venue: Venue,
    pub broker: String,
    pub session_date: String,
    pub open: Price,
    pub high: Price,
    pub low: Price,
    pub close: Price,
    pub volume: Option<u64>,
    pub adjustment: Adjustment,
    pub scope_description: Option<String>,
}

#[derive(Debug, Clone)]
pub struct CoreCandle(CandleInput);

impl CoreCandle {
    pub fn new(input: CandleInput) -> Result<Self, CoreError> {
        validate_provenance(
            &input.symbol,
            &input.broker,
            input.venue,
            input.scope_description.as_deref(),
        )?;
        // The public model requires nonnegative UTC milliseconds. The first
        // midnight in Asia/Seoul after the Unix epoch is 1970-01-02.
        if !is_valid_iso_date(&input.session_date) || input.session_date.as_str() < "1970-01-02" {
            return Err(CoreError { field: "session_date", kind: ErrorKind::InvalidDate });
        }
        let within = |value: &Price| {
            input.low.numeric_cmp(value) != Ordering::Greater
                && value.numeric_cmp(&input.high) != Ordering::Greater
        };
        if !within(&input.open) || !within(&input.close) {
            return Err(CoreError { field: "ohlc", kind: ErrorKind::InvalidOhlc });
        }
        Ok(Self(input))
    }

    pub fn input(&self) -> &CandleInput {
        &self.0
    }
}

/// Sort validated daily candles ascending by `session_date` and reject duplicates.
pub fn sort_and_validate_daily_candles(
    mut candles: Vec<CoreCandle>,
) -> Result<Vec<CoreCandle>, CoreError> {
    candles.sort_by(|a, b| a.input().session_date.cmp(&b.input().session_date));
    for pair in candles.windows(2) {
        if pair[0].input().session_date == pair[1].input().session_date {
            return Err(CoreError { field: "session_date", kind: ErrorKind::DuplicateDate });
        }
    }
    Ok(candles)
}
