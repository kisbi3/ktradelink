//! Synthetic fixtures following field names from official publisher documents.
//! These are NOT real authenticated brokerage responses.

use ktradelink_core::Venue;
use ktradelink_decoders::{decode_ticker_candidate as decode, Broker, DecodeKind};

fn offline(id: &str, json: &str) -> ktradelink_core::CoreTicker {
    let broker = Broker::parse(id).unwrap();
    decode(broker, "005930", Venue::Krx, json).unwrap()
}
fn last(id: &str, json: &str) -> String {
    offline(id, json).input().prices.last.as_ref().unwrap().as_str().to_owned()
}

#[test]
fn six_brokers_have_distinct_documented_candidate_fields() {
    assert_eq!(Broker::ALL.len(), 6);
    let samples = [
        ("kis", r#"{"rt_cd":"0","output":{"stck_shrn_iscd":"005930","stck_prpr":"72000.00","stck_oprc":"71900","stck_hgpr":"72400","stck_lwpr":"71600","acml_vol":"0"}}"#),
        ("kiwoom", r#"{"return_code":0,"stk_cd":"005930","cur_prc":"72000.00","open_pric":"71900","high_pric":"72400","low_pric":"71600","trde_qty":"0"}"#),
        ("ls", r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930","hname":"synthetic","price":72000,"volume":0}}"#),
        ("db", r#"{"rsp_cd":"00000","Out":{"Prpr":"72000.00","Oprc":"71900","Hprc":"72400","Lprc":"71600","Sdpr":"70100"}}"#),
        ("toss", r#"{"result":[{"symbol":"005930","timestamp":"2026-03-25T09:30:00.123+09:00","lastPrice":"72000.00","currency":"KRW"}]}"#),
        ("meritz", r#"{"rsp_cd":"0000","data":{"shrn_iscd":"005930","stck_prpr":"72000.00","oprc":"71900","hprc":"72400","lprc":"71600","acml_vol":"0"}}"#),
    ];
    for (id, payload) in samples {
        let quote = offline(id, payload);
        assert_eq!(quote.input().broker, id);
        assert_eq!(quote.input().venue, Venue::Krx);
        assert_eq!(quote.input().timestamp, None);
        assert_eq!(quote.input().retrieved_at, None);
        assert_eq!(quote.input().prices.previous_close.as_ref().map(|p| p.as_str()), None);
        assert_eq!(quote.input().prices.bid.as_ref().map(|p| p.as_str()), None);
        assert_eq!(quote.input().prices.ask.as_ref().map(|p| p.as_str()), None);
        assert!(["72000.00", "72000"].contains(&last(id, payload).as_str()));
    }
}

#[test]
fn volume_null_and_zero_maintain_distinct_meanings() {
    let zero = offline("kis", r#"{"output":{"stck_prpr":"10","acml_vol":"0"}}"#);
    let absent = offline("kis", r#"{"output":{"stck_prpr":"10"}}"#);
    assert_eq!(zero.input().volume, Some(0));
    assert_eq!(absent.input().volume, None);
    let zero_int = offline("kiwoom", r#"{"cur_prc":"10","trde_qty":0}"#);
    assert_eq!(zero_int.input().volume, Some(0));
    assert_eq!(offline("db", r#"{"rsp_cd":"00000","Out":{"Prpr":"10"}}"#).input().volume, None);
    assert_eq!(offline("toss", r#"{"result":[{"symbol":"005930","currency":"KRW","lastPrice":"10"}]}"#).input().volume, None);
}

#[test]
fn missing_optional_and_invalid_present_field_are_not_confused() {
    assert!(offline("kis", r#"{"output":{"stck_prpr":"10"}}"#).input().prices.open.is_none());
    let bad = decode(Broker::Kis, "005930", Venue::Krx, r#"{"output":{"stck_prpr":"10","stck_oprc":""}}"#).unwrap_err();
    assert_eq!(bad.field, "stck_oprc");
    assert_eq!(bad.kind, DecodeKind::InvalidPrice);
    let null = offline("meritz", r#"{"rsp_cd":"0000","data":{"shrn_iscd":"005930","stck_prpr":"10","acml_vol":null}}"#);
    assert_eq!(null.input().volume, None);
}

#[test]
fn ka10001_volume_is_returned_as_received() {
    for raw in [r#""4294967295""#, r#""0004294967295""#, "4294967295"] {
        let payload = format!(r#"{{"cur_prc":"4294967295","trde_qty":{raw}}}"#);
        let ticker = offline("kiwoom", &payload);
        assert_eq!(ticker.input().volume, Some(4_294_967_295));
        assert_eq!(ticker.input().prices.last.as_ref().unwrap().as_str(), "4294967295");
    }
    for value in [0, 4_294_967_294, 4_294_967_296, u64::MAX] {
        let payload = format!(r#"{{"cur_prc":"1","trde_qty":"{value}"}}"#);
        assert_eq!(offline("kiwoom", &payload).input().volume, Some(value));
    }
}

#[test]
fn ka10001_uses_price_magnitudes_and_treats_optional_zero_as_absent() {
    let ticker = offline("kiwoom", r#"{"cur_prc":"-0072000.0100","open_pric":"+71000","high_pric":"-73000","low_pric":"+0.01","trde_qty":"0"}"#);
    let prices = &ticker.input().prices;
    assert_eq!(prices.last.as_ref().unwrap().as_str(), "0072000.0100");
    assert_eq!(prices.open.as_ref().unwrap().as_str(), "71000");
    assert_eq!(prices.high.as_ref().unwrap().as_str(), "73000");
    assert_eq!(prices.low.as_ref().unwrap().as_str(), "0.01");
    assert_eq!(ticker.input().volume, Some(0));
    let ticker = offline("kiwoom", r#"{"cur_prc":"+1","open_pric":"-0","high_pric":"000","low_pric":"+00.00"}"#);
    let prices = &ticker.input().prices;
    assert!(prices.open.is_none() && prices.high.is_none() && prices.low.is_none());
    for qty in ["+1", "-1"] {
        let payload = format!(r#"{{"cur_prc":"1","trde_qty":"{qty}"}}"#);
        let e = decode(Broker::Kiwoom, "005930", Venue::Krx, &payload).unwrap_err();
        assert_eq!((e.field, e.kind), ("trde_qty", DecodeKind::InvalidField));
    }
}

#[test]
fn zero_last_malformed_prices_and_floating_point_inputs_are_rejected() {
    for val in ["0", "+0.00", "-0", "000.000", "++1", "+-1", "-+1", "--1", "+", "-",
                "1e3", "NaN", "-.1", "+1.", "- 1", " +1", "-１"] {
        let payload = format!(r#"{{"cur_prc":"{val}"}}"#);
        let e = decode(Broker::Kiwoom, "005930", Venue::Krx, &payload).unwrap_err();
        assert_eq!((e.field, e.kind), ("cur_prc", DecodeKind::InvalidPrice));
        assert!(!e.to_string().contains(val));
    }
    for (id, payload) in [
        ("kiwoom", r#"{"cur_prc":100}"#),
        ("kiwoom", r#"{"cur_prc":"100","low_pric":"--0"}"#),
        ("kis", r#"{"output":{"stck_prpr":"+72000"}}"#),
        ("kis", r#"{"output":{"stck_prpr":72000.25}}"#),
        ("ls", r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930","price":72000.25}}"#),
        ("db", r#"{"rsp_cd":"00000","Out":{"Prpr":72000.25}}"#),
    ] {
        let e = decode(Broker::parse(id).unwrap(), "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!(e.kind, DecodeKind::InvalidPrice);
    }
}

#[test]
fn nested_duplicate_keys_and_malformed_envelopes_are_rejected() {
    for payload in [
        r#"{"output":{"stck_prpr":"10","stck_prpr":"11"}}"#,
        r#"{"output":{"stck_prpr":"10"},"output":{"stck_prpr":"11"}}"#,
        r#"{"output":{"stck_prpr":"10","extra":{"a":1,"a":2}}}"#,
        r#"{"output":{"stck_prpr": NaN}}"#,
        r#"{"output":[{"stck_prpr":"10"}]}"#,
        r#"[]"#,
        r#"{"output":null}"#,
    ] {
        assert!(decode(Broker::Kis, "005930", Venue::Krx, payload).is_err());
    }
}

#[test]
fn source_status_failures_do_not_leak_native_values() {
    for (id, payload) in [
        ("kis", r#"{"rt_cd":"secret-response","output":{"stck_prpr":"10"}}"#),
        ("kiwoom", r#"{"return_code":-1,"cur_prc":"10"}"#),
        ("db", r#"{"rsp_cd":"secret-response","Out":{"Prpr":"10"}}"#),
        ("meritz", r#"{"rsp_cd":"secret-response","data":{"stck_prpr":"10"}}"#),
    ] {
        let e = decode(Broker::parse(id).unwrap(), "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!(e.kind, DecodeKind::SourceStatus);
        assert!(!e.to_string().contains("secret-response"));
    }
}

#[test]
fn toss_symbol_selection_is_exact_and_unambiguous() {
    let payload = r#"{"result":[{"symbol":"000660","currency":"KRW","lastPrice":"5"},{"symbol":"005930","currency":"KRW","lastPrice":"72.00"}]}"#;
    assert_eq!(last("toss", payload), "72.00");
    for payload in [
        r#"{"result":[{"symbol":"000660","currency":"KRW","lastPrice":"5"}]}"#,
        r#"{"result":[{"symbol":"005930","currency":"KRW","lastPrice":"2"},{"symbol":"005930","currency":"KRW","lastPrice":"3"}]}"#,
        r#"{"result":[{"symbol":"005930","currency":"USD","lastPrice":"2"}]}"#,
        r#"{"result":[{"symbol":"005930","currency":"KRW","lastPrice":"2","timestamp":12}]}"#,
        r#"{"result":{"symbol":"005930","currency":"KRW","lastPrice":"2"}}"#,
    ] {
        assert!(decode(Broker::Toss, "005930", Venue::Krx, payload).is_err());
    }
}

#[test]
fn request_symbol_mismatch_and_invalid_market_context_are_errors() {
    for (id, payload) in [
        ("kis", r#"{"rt_cd":"0","output":{"stck_shrn_iscd":"000660","stck_prpr":"10"}}"#),
        ("kiwoom", r#"{"stk_cd":"000660","cur_prc":"10"}"#),
        ("ls", r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"000660","price":10}}"#),
    ] {
        let e = decode(Broker::parse(id).unwrap(), "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!(e.kind, DecodeKind::AmbiguousSymbol);
    }
    let e = decode(Broker::Kis, "005930", Venue::Nxt, r#"{"output":{"stck_prpr":"10"}}"#).unwrap_err();
    assert_eq!(e.kind, DecodeKind::UnsupportedVenue);
    let e = decode(Broker::Kis, "005930", Venue::BrokerComposite, r#"{"output":{"stck_prpr":"10"}}"#).unwrap_err();
    assert_eq!(e.kind, DecodeKind::UnsupportedVenue);
    assert!(Broker::parse("shinan").is_err());
}

#[test]
fn malformed_quantities_are_not_silently_coerced() {
    for value in [r#""-1""#, r#""1.5""#, r#"" 0""#, "true", "1.25", "-1"] {
        let payload = format!(r#"{{"output":{{"stck_prpr":"10","acml_vol":{value}}}}}"#);
        assert!(decode(Broker::Kis, "005930", Venue::Krx, &payload).is_err());
    }
    let overflow = r#"{"output":{"stck_prpr":"10","acml_vol":"18446744073709551616"}}"#;
    assert!(decode(Broker::Kis, "005930", Venue::Krx, overflow).is_err());
}

#[test]
fn oversized_input_and_untrusted_unknown_fields_do_not_enter_ticker() {
    let huge = " ".repeat(1_048_577);
    let e = decode(Broker::Kis, "005930", Venue::Krx, &huge).unwrap_err();
    assert_eq!(e.kind, DecodeKind::OversizedInput);
    let q = offline("kis", r#"{"output":{"stck_prpr":"10","access_token":"not-for-model"},"other":{"account":"not-for-model"}}"#);
    assert_eq!(q.input().prices.last.as_ref().unwrap().as_str(), "10");
    assert_eq!(q.input().prices.previous_close.as_ref().map(|p| p.as_str()), None);
}

#[test]
fn inputs_have_no_timestamp_inference_even_if_payload_has_one() {
    let quote = offline("toss", r#"{"result":[{"symbol":"005930","currency":"KRW","lastPrice":"10","timestamp":"2026-03-25T09:30:00.123+09:00"}]}"#);
    assert_eq!(quote.input().timestamp, None);
    assert_eq!(quote.input().retrieved_at, None);
}

#[test]
fn caller_symbol_validation_precedes_json_parsing_in_every_broker() {
    // Deliberately invalid JSON proves identifier validation wins before parsing.
    for broker in Broker::ALL {
        for bad in ["", "005 930", "종목", "005930\n", "\u{200b}005930"] {
            let err = decode(broker, bad, Venue::Krx, "not-valid-json").unwrap_err();
            assert_eq!(err.field, "symbol");
            assert_eq!(err.kind, DecodeKind::CoreValidation);
            assert_eq!(err.to_string(), "symbol: CoreValidation");
        }
    }
}

#[test]
fn status_codes_are_scoped_by_provider_and_endpoint() {
    // In the official Meritz sample, 0001 denotes an order ACK and 5762
    // a continuation code for order-history, NOT ticker success.
    let good = r#"{"rsp_cd":"0000","data":{"shrn_iscd":"005930","stck_prpr":"10"}}"#;
    assert_eq!(last("meritz", good), "10");
    for code in ["0001", "5762", "5766", "5820", "5822", "UNKNOWN"] {
        let payload = format!(r#"{{"rsp_cd":"{code}","data":{{"stck_prpr":"10"}}}}"#);
        let err = decode(Broker::Meritz, "005930", Venue::Krx, &payload).unwrap_err();
        assert_eq!(err.field, "rsp_cd");
        assert_eq!(err.kind, DecodeKind::SourceStatus);
        assert!(!err.to_string().contains(code));
    }
    for (broker, payload, field) in [
        (Broker::Kis, r#"{"rt_cd":0,"output":{"stck_prpr":"10"}}"#, "rt_cd"),
        (Broker::Kis, r#"{"rt_cd":null,"output":{"stck_prpr":"10"}}"#, "rt_cd"),
        (Broker::Kiwoom, r#"{"return_code":"0","cur_prc":"10"}"#, "return_code"),
        (Broker::Kiwoom, r#"{"return_code":null,"cur_prc":"10"}"#, "return_code"),
        (Broker::Db, r#"{"rsp_cd":0,"Out":{"Prpr":"10"}}"#, "rsp_cd"),
        (Broker::Meritz, r#"{"rsp_cd":0,"data":{"stck_prpr":"10"}}"#, "rsp_cd"),
    ] {
        let err = decode(broker, "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!(err.field, field);
        assert_eq!(err.kind, DecodeKind::SourceStatus);
    }
}

#[test]
fn malformed_toss_string_types_are_not_classified_as_missing() {
    let cases = [
        (r#"{"result":[]}"#, "symbol", DecodeKind::MissingRequired),
        (r#"{"result":[{"symbol":5930,"currency":"KRW","lastPrice":"10"}]}"#,
            "symbol", DecodeKind::InvalidField),
        (r#"{"result":[{"symbol":true,"currency":"KRW","lastPrice":"10"}]}"#,
            "symbol", DecodeKind::InvalidField),
        (r#"{"result":[{"symbol":null,"currency":"KRW","lastPrice":"10"}]}"#,
            "symbol", DecodeKind::MissingRequired),
        (r#"{"result":[{"symbol":"005930","currency":null,"lastPrice":"10"}]}"#,
            "currency", DecodeKind::MissingRequired),
        (r#"{"result":[{"symbol":"005930","currency":123,"lastPrice":"10"}]}"#,
            "currency", DecodeKind::InvalidField),
        (r#"{"result":[{"symbol":"005930","currency":false,"lastPrice":"10"}]}"#,
            "currency", DecodeKind::InvalidField),
        (r#"{"result":[{"symbol":"000660","currency":"KRW","lastPrice":"10"}]}"#,
            "symbol", DecodeKind::MissingRequired),
    ];
    for (payload, field, kind) in cases {
        let err = decode(Broker::Toss, "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!(err.field, field);
        assert_eq!(err.kind, kind);
    }
}

#[test]
fn optional_native_identifiers_are_malformed_only_when_present_invalid() {
    for (broker, field, last_field) in [
        (Broker::Kiwoom, "stk_cd", "cur_prc"),
    ] {
        // Missing identifier is a valid synthetic publisher-response candidate.
        let missing = format!(r#"{{"{last_field}":"10"}}"#);
        assert!(decode(broker, "005930", Venue::Krx, &missing).is_ok());

        for invalid in ["null", "5930", "false"] {
            let payload = format!(r#"{{"{field}":{invalid},"{last_field}":"10"}}"#);
            let err = decode(broker, "005930", Venue::Krx, &payload).unwrap_err();
            assert_eq!(err.field, field);
            assert_eq!(err.kind, DecodeKind::InvalidField);
        }

        let mismatch = format!(r#"{{"{field}":"000660","{last_field}":"10"}}"#);
        let err = decode(broker, "005930", Venue::Krx, &mismatch).unwrap_err();
        assert_eq!(err.field, field);
        assert_eq!(err.kind, DecodeKind::AmbiguousSymbol);
    }
}

#[test]
fn maximum_json_byte_size_accepts_exactly_boundary_not_one_more() {
    let minimal = r#"{"output":{"stck_prpr":"10"}}"#;
    let exact = format!("{minimal}{}", " ".repeat(1_048_576 - minimal.len()));
    assert_eq!(exact.len(), 1_048_576);
    assert_eq!(decode(Broker::Kis, "005930", Venue::Krx, &exact)
        .unwrap().input().prices.last.as_ref().unwrap().as_str(), "10");

    let too_large = format!("{exact} ");
    let err = decode(Broker::Kis, "005930", Venue::Krx, &too_large).unwrap_err();
    assert_eq!(err.kind, DecodeKind::OversizedInput);
}

#[test]
fn ls_t1102_maps_price_and_volume_only() {
    // Shape of the publisher's t1102 response example (values synthetic):
    // before the first trade open/high/low are 0, so they are NOT mapped.
    let payload = r#"{"t1102OutBlock":{"hname":"synthetic","price":6710,"sign":"3","change":0,"volume":0,"open":0,"high":0,"low":0,"recprice":6710,"shcode":"005930","ex_shcode":"005930"},"rsp_cd":"00000","rsp_msg":"synthetic"}"#;
    let quote = offline("ls", payload);
    assert_eq!(quote.input().prices.last.as_ref().unwrap().as_str(), "6710");
    assert_eq!(quote.input().volume, Some(0));
    assert!(quote.input().prices.open.is_none());
    assert!(quote.input().prices.high.is_none());
    assert!(quote.input().prices.low.is_none());
    assert!(quote.input().prices.previous_close.is_none());
}

#[test]
fn ls_t1102_status_block_and_symbol_are_required() {
    let cases = [
        // status must be present and exactly "00000"
        (r#"{"t1102OutBlock":{"shcode":"005930","price":10}}"#, "rsp_cd", DecodeKind::MissingRequired),
        (r#"{"rsp_cd":null,"t1102OutBlock":{"shcode":"005930","price":10}}"#, "rsp_cd", DecodeKind::MissingRequired),
        (r#"{"rsp_cd":"00001","t1102OutBlock":{"shcode":"005930","price":10}}"#, "rsp_cd", DecodeKind::SourceStatus),
        (r#"{"rsp_cd":0,"t1102OutBlock":{"shcode":"005930","price":10}}"#, "rsp_cd", DecodeKind::SourceStatus),
        // the onboarding demo's flat shape is no longer accepted
        (r#"{"rsp_cd":"00000","shcode":"005930","price":10}"#, "t1102OutBlock", DecodeKind::MissingRequired),
        (r#"{"rsp_cd":"00000","t1102OutBlock":[]}"#, "t1102OutBlock", DecodeKind::InvalidEnvelope),
        // the echoed symbol is required and must match
        (r#"{"rsp_cd":"00000","t1102OutBlock":{"price":10}}"#, "shcode", DecodeKind::MissingRequired),
        (r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":5930,"price":10}}"#, "shcode", DecodeKind::InvalidField),
        (r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"000660","price":10}}"#, "shcode", DecodeKind::AmbiguousSymbol),
        // price is unsigned; volume must be a non-negative integer
        (r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930","price":-72000}}"#, "price", DecodeKind::InvalidPrice),
        (r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930"}}"#, "price", DecodeKind::MissingRequired),
        (r#"{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930","price":10,"volume":-1}}"#, "volume", DecodeKind::InvalidField),
    ];
    for (payload, field, kind) in cases {
        let err = decode(Broker::Ls, "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!((err.field, err.kind), (field, kind), "{payload}");
    }
    let err = decode(Broker::Ls, "005930", Venue::Krx,
        r#"{"rsp_cd":"secret-response","t1102OutBlock":{"shcode":"005930","price":10}}"#).unwrap_err();
    assert!(!err.to_string().contains("secret-response"));
}

#[test]
fn db_root_status_is_required_and_exact() {
    // dbsec-open-api@564b5100 dbsec_sdk/response.py L78-85: business success is
    // rsp_cd == "00000" even on HTTP 200; a missing rsp_cd reads as "".
    let ok = r#"{"rsp_cd":"00000","Out":{"Prpr":"10"}}"#;
    assert_eq!(last("db", ok), "10");
    let cases = [
        (r#"{"Out":{"Prpr":"10"}}"#, DecodeKind::MissingRequired),
        (r#"{"rsp_cd":null,"Out":{"Prpr":"10"}}"#, DecodeKind::MissingRequired),
        (r#"{"rsp_cd":"0","Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":"00001","Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":"","Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":" 00000","Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":"IGW00121","Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":"M100","Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":0,"Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":5,"Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":true,"Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        (r#"{"rsp_cd":["00000"],"Out":{"Prpr":"10"}}"#, DecodeKind::SourceStatus),
        // a status nested only inside Out is not the root status
        (r#"{"Out":{"rsp_cd":"00000","Prpr":"10"}}"#, DecodeKind::MissingRequired),
    ];
    for (payload, kind) in cases {
        let err = decode(Broker::Db, "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!((err.field, err.kind), ("rsp_cd", kind), "{payload}");
    }
}

#[test]
fn kis_short_code_cannot_be_rewritten_or_hidden_by_a_root_match() {
    for (value, kind) in [
        (r#""""#, DecodeKind::AmbiguousSymbol),
        (r#""A005930""#, DecodeKind::AmbiguousSymbol),
        (r#""005930 ""#, DecodeKind::AmbiguousSymbol),
        ("5930", DecodeKind::InvalidField),
        ("null", DecodeKind::InvalidField),
        ("false", DecodeKind::InvalidField),
    ] {
        let payload = format!(
            r#"{{"rt_cd":"0","stck_shrn_iscd":"005930","output":{{"stck_shrn_iscd":{value},"stck_prpr":"0"}}}}"#
        );
        let err = decode(Broker::Kis, "005930", Venue::Krx, &payload).unwrap_err();
        assert_eq!(err.field, "stck_shrn_iscd");
        assert_eq!(err.kind, kind);
    }
    let payload = r#"{"rt_cd":"0","output":{"stck_shrn_iscd":"0101N0","stck_prpr":"0.00"}}"#;
    let ticker = decode(Broker::Kis, "0101N0", Venue::Krx, payload).unwrap();
    assert_eq!(ticker.input().symbol, "0101N0");
}

#[test]
fn meritz_requires_root_status_and_nested_short_code_before_price() {
    use DecodeKind::{AmbiguousSymbol, InvalidField, MissingRequired};
    let cases = [
        (r#"{"data":{"rsp_cd":"0000","shrn_iscd":"005930","stck_prpr":0}}"#, "rsp_cd", MissingRequired),
        (r#"{"rsp_cd":null,"data":{"shrn_iscd":"005930","stck_prpr":0}}"#, "rsp_cd", MissingRequired),
        (r#"{"rsp_cd":"0000","shrn_iscd":"005930","data":{"stck_prpr":0}}"#, "shrn_iscd", MissingRequired),
        (r#"{"rsp_cd":"0000","data":{"shrn_iscd":null,"stck_prpr":0}}"#, "shrn_iscd", MissingRequired),
        (r#"{"rsp_cd":"0000","data":{"shrn_iscd":5930,"stck_prpr":0}}"#, "shrn_iscd", InvalidField),
        (r#"{"rsp_cd":"0000","data":{"shrn_iscd":"","stck_prpr":0}}"#, "shrn_iscd", AmbiguousSymbol),
        (r#"{"rsp_cd":"0000","data":{"shrn_iscd":"005930 ","stck_prpr":0}}"#, "shrn_iscd", AmbiguousSymbol),
        (r#"{"rsp_cd":"0000","data":{"shrn_iscd":"000660","stck_prpr":10}}"#, "shrn_iscd", AmbiguousSymbol),
    ];
    for (payload, field, kind) in cases {
        let err = decode(Broker::Meritz, "005930", Venue::Krx, payload).unwrap_err();
        assert_eq!((err.field, err.kind), (field, kind));
    }
}

#[test]
fn meritz_code_with_nul_defers_to_the_symbol_echo() {
    let quote = |code: &str, symbol: &str| {
        let payload = format!(
            r#"{{"rsp_cd":"{code}","data":{{"shrn_iscd":"{symbol}","stck_prpr":10}}}}"#
        );
        decode(Broker::Meritz, "005930", Venue::Krx, &payload)
    };
    for code in [r"\u0000", r"0000\u0000", r"\u0000\u0012x"] {
        assert!(quote(code, "005930").is_ok());
        let err = quote(code, "").unwrap_err();
        assert_eq!((err.field, err.kind), ("shrn_iscd", DecodeKind::AmbiguousSymbol));
    }
    for code in ["", " ", "00", "5820", r"\u0001", "EGW00123"] {
        assert_eq!(quote(code, "005930").unwrap_err().kind, DecodeKind::SourceStatus);
    }
    let ls = r#"{"rsp_cd":"00000\u0000","t1102OutBlock":{"shcode":"005930","price":1}}"#;
    let err = decode(Broker::Ls, "005930", Venue::Krx, ls).unwrap_err();
    assert_eq!(err.kind, DecodeKind::SourceStatus);
}

#[test]
fn meritz_accepts_exact_unsigned_integers_including_zero() {
    let quote = offline("meritz", r#"{"rsp_cd":"0000","data":{"shrn_iscd":"005930","stck_prpr":0,"oprc":10,"hprc":9007199254740993,"lprc":0,"acml_vol":0}}"#);
    let prices = &quote.input().prices;
    assert_eq!(prices.last.as_ref().unwrap().as_str(), "0");
    assert_eq!(prices.open.as_ref().unwrap().as_str(), "10");
    assert_eq!(prices.high.as_ref().unwrap().as_str(), "9007199254740993");
    assert_eq!(prices.low.as_ref().unwrap().as_str(), "0");
    assert_eq!(quote.input().volume, Some(0));
    for value in ["-1", "-0", "1.5", "1e2", "true", "18446744073709551616"] {
        let payload = format!(
            r#"{{"rsp_cd":"0000","data":{{"shrn_iscd":"005930","stck_prpr":{value}}}}}"#
        );
        let err = decode(Broker::Meritz, "005930", Venue::Krx, &payload).unwrap_err();
        assert_eq!((err.field, err.kind), ("stck_prpr", DecodeKind::InvalidPrice));
    }
}
