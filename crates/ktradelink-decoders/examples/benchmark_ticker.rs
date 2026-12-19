//! Offline companion to tools/benchmark_market_data.py --decoder-layers.
//! One synthetic payload arrives on stdin. Emit only measured nanoseconds.
use ktradelink_core::{Price, Venue};
use ktradelink_decoders::{decode_ticker_candidate, Broker};
use std::hint::black_box;
use std::io::{self, Read};
use std::time::Instant;

fn measure(broker: &str, payload: &str, samples: usize, warmup: usize) -> Option<(u128, u128)> {
    if !(20..=10_000).contains(&samples) || !(1..=1_000).contains(&warmup) {
        return None;
    }
    let mut times = Vec::with_capacity(samples);
    for index in 0..warmup + samples {
        let start = Instant::now();
        let quote = decode_ticker_candidate(
            Broker::parse(black_box(broker)).ok()?,
            black_box("005930"),
            Venue::parse(black_box("KRX")).ok()?,
            black_box(payload),
        )
        .ok()?;
        let elapsed = start.elapsed().as_nanos();
        let row = quote.input();
        if row.broker != broker
            || row.symbol != "005930"
            || row.venue != Venue::Krx
            || row.prices.last.as_ref().map(Price::as_str) != Some("71000")
        {
            return None;
        }
        if index >= warmup {
            times.push(elapsed);
        }
    }
    times.sort_unstable();
    Some((times[(50 * samples - 1) / 100], times[(95 * samples - 1) / 100]))
}

fn run() -> Option<(u128, u128)> {
    let mut args = std::env::args().skip(1);
    let broker = args.next()?;
    let samples = args.next()?.parse().ok()?;
    let warmup = args.next()?.parse().ok()?;
    if args.next().is_some() {
        return None;
    }
    let mut payload = String::new();
    io::stdin().take(4097).read_to_string(&mut payload).ok()?;
    if payload.len() > 4096 {
        return None;
    }
    measure(&broker, &payload, samples, warmup)
}

fn main() {
    match run() {
        Some((median, tail)) => println!("{median} {tail}"),
        None => std::process::exit(1),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn requires_a_checked_synthetic_quote_and_bounded_counts() {
        let body = r#"{"rsp_cd":"00000","Out":{"Prpr":"71000"}}"#;
        let (p50, p95) = measure("db", body, 20, 1).unwrap();
        assert!(p50 <= p95);
        assert!(measure("db", body, 19, 1).is_none());
        assert!(measure("db", body, 20, 0).is_none());
        assert!(measure("db", &body.replace("71000", "1"), 20, 1).is_none());
        assert!(measure("kiwoom", body, 20, 1).is_none());
    }
}
