//! One synthetic composite book on stdin. Exclude process start and IPC.
use ktradelink_core::Venue;
use ktradelink_decoders::{decode_order_book_candidate, Broker};
use std::hint::black_box;
use std::io::{self, Read};
use std::time::Instant;

fn measure(payload: &str, depth: usize, events: usize) -> Option<(u128, u128)> {
    if !(1..=10).contains(&depth) || !(20..=10_000).contains(&events) || payload.len() > 8192 {
        return None;
    }
    let mut times = Vec::with_capacity(events);
    for index in 0..events + 10 {
        let start = Instant::now();
        let book = decode_order_book_candidate(
            Broker::Toss, "005930", Venue::BrokerComposite, black_box(payload), None,
        )
        .ok()?;
        let elapsed = start.elapsed().as_nanos();
        let row = book.input();
        for (side, direction) in [(&row.bids, -1_i32), (&row.asks, 1)] {
            if side.len() != depth {
                return None;
            }
            for (i, level) in side.iter().enumerate() {
                let expected = 70_000 + direction * (i as i32 + 1);
                if level.price().as_str() != expected.to_string() || level.quantity() != i as u64 {
                    return None;
                }
            }
        }
        if index >= 10 {
            times.push(elapsed);
        }
    }
    times.sort_unstable();
    Some((times[(50 * events - 1) / 100], times[(95 * events - 1) / 100]))
}

fn run() -> Option<(u128, u128)> {
    let mut args = std::env::args().skip(1);
    let depth = args.next()?.parse().ok()?;
    let events = args.next()?.parse().ok()?;
    if args.next().is_some() {
        return None;
    }
    let mut payload = String::new();
    io::stdin().take(8193).read_to_string(&mut payload).ok()?;
    measure(&payload, depth, events)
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
    fn reject_wrong_content_or_sample_count() {
        let body = r#"{"result":{"currency":"KRW","bids":[{"price":"69999","volume":"0"}],"asks":[{"price":"70001","volume":"0"}]}}"#;
        assert!(measure(body, 1, 20).is_some());
        assert!(measure(body, 2, 20).is_none());
        assert!(measure(body, 1, 19).is_none());
        assert!(measure(&body.replace("69999", "69998"), 1, 20).is_none());
    }
}
