//! Offline Rust tests for daily (`1d`) candle decoder candidates (ADR 0020).

use ktradelink_core::{Adjustment, Venue};
use ktradelink_decoders::{decode_daily_candles_candidate, Broker, DecodeKind};

const KIWOOM_PAYLOAD: &str = r#"{
  "return_code": 0,
  "stk_dt_pole_chart_qry": [
    {"dt": "20250908", "open_pric": "70000", "high_pric": "71000", "low_pric": "69500", "cur_prc": "70500", "trde_qty": "1200"},
    {"dt": "20250905", "open_pric": "69000", "high_pric": "70200", "low_pric": "68800", "cur_prc": "70100", "trde_qty": "950"}
  ]
}"#;

const LS_PAYLOAD: &str = r#"{
  "rsp_cd": "00000",
  "t8451OutBlock": {"shcode": "005930"},
  "t8451OutBlock1": [
    {"date": "20260901", "open": 70000, "high": 71500, "low": 69800, "close": 71200, "jdiff_vol": 5000},
    {"date": "20260831", "open": "69500", "high": "70100", "low": "69000", "close": "70000", "jdiff_vol": "4200"}
  ]
}"#;

const DB_PAYLOAD: &str = r#"{
  "rsp_cd": "00000",
  "Out": [
    {"Date": "20260902", "Oprc": "55000", "Hprc": "56000", "Lprc": "54800", "Prpr": "55550", "AcmlVol": "7240324"},
    {"Date": "20260901", "Oprc": "54000", "Hprc": "55100", "Lprc": "53900", "Prpr": "54900", "AcmlVol": "6100000"}
  ]
}"#;

#[test]
fn only_kiwoom_daily_volume_rejects_the_saturation_marker() {
    let page = KIWOOM_PAYLOAD.replace("1200", "4294967295");
    let error = decode_daily_candles_candidate(
        Broker::Kiwoom, "005930", Venue::Krx, Adjustment::Adjusted, &page,
    ).unwrap_err();
    assert_eq!(error.to_string(), "trde_qty: SaturatedVolume");
    let page = LS_PAYLOAD.replace("5000", "4294967295");
    let bars = decode_daily_candles_candidate(
        Broker::Ls, "005930", Venue::Krx, Adjustment::Raw, &page,
    ).unwrap();
    assert_eq!(bars[1].input().volume, Some(4_294_967_295));
}

#[test]
fn kiwoom_daily_candles_decode_and_sort_ascending() {
    let bars = decode_daily_candles_candidate(
        Broker::Kiwoom, "005930", Venue::Krx, Adjustment::Adjusted, KIWOOM_PAYLOAD,
    )
    .expect("valid kiwoom payload");
    assert_eq!(bars.len(), 2);
    assert_eq!(bars[0].input().session_date, "2025-09-05");
    assert_eq!(bars[1].input().session_date, "2025-09-08");
    assert_eq!(bars[1].input().close.as_str(), "70500");
    assert_eq!(bars[1].input().volume, Some(1200));
}

#[test]
fn ls_daily_candles_accept_int_and_string_and_check_shcode() {
    let bars = decode_daily_candles_candidate(
        Broker::Ls, "005930", Venue::Krx, Adjustment::Raw, LS_PAYLOAD,
    )
    .expect("valid ls payload");
    assert_eq!(bars.len(), 2);
    assert_eq!(bars[0].input().session_date, "2026-08-31");
    assert_eq!(bars[1].input().session_date, "2026-09-01");
    assert_eq!(bars[0].input().adjustment, Adjustment::Raw);

    let err = decode_daily_candles_candidate(
        Broker::Ls, "000660", Venue::Krx, Adjustment::Raw, LS_PAYLOAD,
    )
    .unwrap_err();
    assert_eq!(err.kind, DecodeKind::AmbiguousSymbol);
}

#[test]
fn ls_optional_summary_must_be_an_object_and_cannot_hide_a_wrong_echo() {
    let decode = |text: &str| {
        decode_daily_candles_candidate(
            Broker::Ls, "005930", Venue::Krx, Adjustment::Raw, text,
        )
    };
    let empty = r#"{"rsp_cd":"00000","t8451OutBlock1":[]}"#;
    assert!(decode(empty).unwrap().is_empty());
    let with_summary = |summary: &str| {
        let text = format!(
            r#"{{"rsp_cd":"00000","t8451OutBlock":{summary},"t8451OutBlock1":[]}}"#
        );
        decode(&text)
    };
    assert!(with_summary("{}").unwrap().is_empty());
    for value in ["null", "false", "0", r#""005930""#, r#"[{"shcode":"000660"}]"#] {
        let err = with_summary(value).unwrap_err();
        assert_eq!(err.field, "t8451OutBlock");
        assert_eq!(err.kind, DecodeKind::InvalidEnvelope);
    }
    for value in [r#"{"shcode":null}"#, r#"{"shcode":5930}"#, r#"{"shcode":"000660"}"#] {
        assert_eq!(with_summary(value).unwrap_err().field, "shcode");
    }
}

#[test]
fn db_daily_candles_decode_alphanumeric_and_reject_blank_volume() {
    let bars = decode_daily_candles_candidate(
        Broker::Db, "0000D0", Venue::Krx, Adjustment::Adjusted, DB_PAYLOAD,
    )
    .expect("valid db payload");
    assert_eq!(bars.len(), 2);
    assert_eq!(bars[0].input().session_date, "2026-09-01");
    assert_eq!(bars[1].input().session_date, "2026-09-02");
    assert_eq!(bars[1].input().volume, Some(7_240_324));

    let blank_vol = r#"{"rsp_cd":"00000","Out":[{"Date":"20260902","Oprc":"55000","Hprc":"56000","Lprc":"54800","Prpr":"55550","CntgVol":""}]}"#;
    let err = decode_daily_candles_candidate(
        Broker::Db, "005930", Venue::Krx, Adjustment::Adjusted, blank_vol,
    )
    .unwrap_err();
    assert_eq!(err.kind, DecodeKind::InvalidField);
}

#[test]
fn rejects_duplicate_dates_bad_ohlc_and_blocked_brokers() {
    let dup = r#"{"rsp_cd":"00000","Out":[
      {"Date":"20260901","Oprc":"55000","Hprc":"56000","Lprc":"54800","Prpr":"55550"},
      {"Date":"20260901","Oprc":"55000","Hprc":"56000","Lprc":"54800","Prpr":"55550"}
    ]}"#;
    assert_eq!(
        decode_daily_candles_candidate(Broker::Db, "005930", Venue::Krx, Adjustment::Raw, dup)
            .unwrap_err()
            .kind,
        DecodeKind::CoreValidation
    );

    let bad_ohlc = r#"{"rsp_cd":"00000","Out":[
      {"Date":"20260901","Oprc":"55000","Hprc":"54000","Lprc":"54800","Prpr":"55550"}
    ]}"#;
    assert_eq!(
        decode_daily_candles_candidate(Broker::Db, "005930", Venue::Krx, Adjustment::Raw, bad_ohlc)
            .unwrap_err()
            .kind,
        DecodeKind::CoreValidation
    );

    for broker in [Broker::Kis, Broker::Toss, Broker::Meritz] {
        assert_eq!(
            decode_daily_candles_candidate(broker, "005930", Venue::Krx, Adjustment::Adjusted, "{}")
                .unwrap_err()
                .kind,
            DecodeKind::UnsupportedBroker
        );
    }
}
