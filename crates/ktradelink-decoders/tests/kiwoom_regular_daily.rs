//! Synthetic ka11081 pages. No published prices or account data.
use ktradelink_core::{Adjustment, Venue};
use ktradelink_decoders::{
    decode_daily_candles_candidate, decode_kiwoom_regular_daily_candidate as decode, Broker,
};

const PAGE: &str = r#"{
    "return_code":0,"stk_cd":"005930","result_list":[
        {"dt":"20261103","open_pric":"10","low_pric":"9","high_pric":"12","cur_prc":"11.0100","trde_qty":"1"},
        {"dt":"20261102","open_pric":"10","low_pric":"10","high_pric":"10","cur_prc":"10","trde_qty":"0"}
    ]}"#;

#[test]
fn ka11081_binds_adjusted_krx_and_preserves_zero_volume_and_precision() {
    let bars = decode("005930", Venue::Krx, Adjustment::Adjusted, PAGE).unwrap();
    assert_eq!(bars.len(), 2);
    let first = bars[0].input();
    assert_eq!(first.session_date, "2026-11-02");
    assert_eq!(first.broker, "kiwoom");
    assert_eq!(first.symbol, "005930");
    assert_eq!(first.venue, Venue::Krx);
    assert_eq!(first.adjustment, Adjustment::Adjusted);
    assert_eq!(first.volume, Some(0));
    assert_eq!(bars[1].input().close.as_str(), "11.0100");
}

#[test]
fn ka11081_volume_is_returned_as_received() {
    for value in [4_294_967_294_u64, 4_294_967_295, 4_294_967_296, u64::MAX] {
        let valid = PAGE.replace(r#""trde_qty":"1""#, &format!(r#""trde_qty":"{value}""#));
        let bars = decode("005930", Venue::Krx, Adjustment::Adjusted, &valid).unwrap();
        assert_eq!(bars[1].input().volume, Some(value));
    }
}

#[test]
fn ka11081_does_not_inherit_ka10001_signed_prices() {
    for sign in ["+", "-"] {
        let payload = PAGE.replace("11.0100", &format!("{sign}11.0100"));
        let error = decode("005930", Venue::Krx, Adjustment::Adjusted, &payload).unwrap_err();
        assert_eq!(error.field, "cur_prc");
    }
}

#[test]
fn ka11081_rejects_ambiguous_identifiers_and_other_routes() {
    for symbol in [
        "000001",
        "005930_AL",
        "005930_NX",
        "abcdef",
        "00593",
        "0059300",
    ] {
        assert!(decode(symbol, Venue::Krx, Adjustment::Adjusted, PAGE).is_err());
    }
    for venue in [Venue::Nxt, Venue::BrokerComposite] {
        assert!(decode("005930", venue, Adjustment::Adjusted, PAGE).is_err());
    }
    assert!(decode("005930", Venue::Krx, Adjustment::Raw, PAGE).is_err());
    assert!(decode_daily_candles_candidate(
        Broker::Kiwoom,
        "005930",
        Venue::Krx,
        Adjustment::Adjusted,
        PAGE
    )
    .is_err());
    for page in [
        PAGE.replace("result_list", "stk_dt_pole_chart_qry"),
        PAGE.replace(
            r#""result_list""#,
            r#""stk_dt_pole_chart_qry":[],"result_list""#,
        ),
        PAGE.replace("stk_cd", "missing"),
        PAGE.replace("005930", "005930_NX"),
        PAGE.replace("stk_cd", r#"stk_cd":"005930","stk_cd"#),
        PAGE.replace(r#""return_code":0"#, r#""return_code":"0""#),
    ] {
        assert!(decode("005930", Venue::Krx, Adjustment::Adjusted, &page).is_err());
    }
}

#[test]
fn ka11081_checks_every_row_before_filtering() {
    for (original, invalid) in [
        ("20261102", "20261103"),
        ("20261102", "19700101"),
        ("20261102", "20260229"),
        ("11.0100", "-11.0100"),
        ("11.0100", "13"),
        (r#""low_pric":"9""#, r#""low_pric":"0.0""#),
        (r#""trde_qty":"0""#, r#""trde_qty":0"#),
        (r#""trde_qty":"0""#, r#""trde_qty":"""#),
        (r#""trde_qty":"0""#, r#""trde_qty":"18446744073709551616""#),
        (r#""open_pric":"10""#, r#""open_pric":10"#),
    ] {
        let page = PAGE.replace(original, invalid);
        assert!(decode("005930", Venue::Krx, Adjustment::Adjusted, &page).is_err());
    }
}

#[test]
fn letter_codes_must_match_the_response() {
    let page = PAGE.replace("005930", "0101N0");
    let bars = decode("0101N0", Venue::Krx, Adjustment::Adjusted, &page).unwrap();
    assert_eq!(bars[0].input().symbol, "0101N0");
    for symbol in ["0101n0", "0101N", "A101N00"] {
        let page = PAGE.replace("005930", symbol);
        assert!(decode(symbol, Venue::Krx, Adjustment::Adjusted, &page).is_err());
    }
    assert!(decode("0101N0", Venue::Krx, Adjustment::Adjusted, PAGE).is_err());
}
