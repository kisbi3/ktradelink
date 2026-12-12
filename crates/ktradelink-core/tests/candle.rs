//! Session labels are a subset of valid Gregorian dates.
use ktradelink_core::{
    is_valid_iso_date, Adjustment, CandleInput, CoreCandle, ErrorKind, Price, Venue,
};

fn input(day: &str) -> CandleInput {
    let price = Price::parse("1.00", "price").unwrap();
    CandleInput {
        symbol: "005930".into(),
        venue: Venue::Krx,
        broker: "synthetic".into(),
        session_date: day.into(),
        open: price.clone(),
        high: price.clone(),
        low: price.clone(),
        close: price,
        volume: None,
        adjustment: Adjustment::Raw,
        scope_description: None,
    }
}

#[test]
fn daily_anchor_must_fit_nonnegative_utc_milliseconds() {
    for day in ["0001-01-01", "1969-12-31", "1970-01-01"] {
        assert!(is_valid_iso_date(day));
        let error = CoreCandle::new(input(day)).unwrap_err();
        assert_eq!(error.field, "session_date");
        assert_eq!(error.kind, ErrorKind::InvalidDate);
    }
    for day in ["1970-01-02", "2000-02-29", "9999-12-31"] {
        assert!(CoreCandle::new(input(day)).is_ok());
    }
    for day in ["2026-W44-3", "2100-02-29", "2000-02-30", "2026-1-01"] {
        assert!(!is_valid_iso_date(day));
        assert_eq!(
            CoreCandle::new(input(day)).unwrap_err().kind,
            ErrorKind::InvalidDate
        );
    }
}
